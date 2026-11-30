# /// script
# requires-python = ">=3.11,<3.12"
# dependencies = [
#   "chatterbox-streaming==0.1.2",
#   "conformer==0.3.2",
#   "diffusers==0.29.0",
#   "hf_xet==1.6.0",
#   "huggingface-hub==0.36.0",
#   "librosa==0.10.0",
#   "numpy==1.26.4",
#   "omegaconf==2.3.0",
#   "pyloudnorm==0.2.0",
#   "pykakasi==2.3.0",
#   "resemble-perth==1.0.1",
#   "s3tokenizer==0.3.0",
#   "safetensors==0.5.3",
#   "setuptools==80.9.0",
#   "soundfile==0.14.0",
#   "speechbrain==1.1.2",
#   "spacy-pkuseg==1.0.1",
#   "torch==2.6.0",
#   "torchaudio==2.6.0",
#   "transformers==4.46.3",
# ]
# [tool.uv]
# override-dependencies = ["torch==2.6.0", "torchaudio==2.6.0"]
# ///

from __future__ import annotations

import argparse
import importlib
import json
import logging
import os
import platform
import sys
import time
from pathlib import Path
from typing import Any, cast

GOLD_TEXT = (
    "Early this morning, bright blue birds flew over the quiet garden. "
    "Could you bring the small silver box from the kitchen? "
    "Wait, did you hear that? A quick knock came from the front door! "
    "She laughed and said, \u201cI\u2019m glad you stayed; we still have plenty of time.\u201d "
    "By sunset, the rain had stopped, and the whole street smelled fresh."
)
BENCHMARK_VERSION = 3
GENERATION_SEED = 2026
SAMPLE_RATE = 16_000
SPEAKER_MODEL_ID = "speechbrain/spkrec-ecapa-voxceleb"
logger = logging.getLogger("score_reference_voice")


def score_voice(voice_dir: Path, requested_device: str = "auto") -> float:
    voice_dir = voice_dir.resolve(strict=True)
    if not voice_dir.is_dir():
        raise ValueError(f"Persona path is not a directory: {voice_dir}")

    reference_path = voice_dir / "reference.wav"
    conditioning_path = voice_dir / "conditioning.pt"
    manifest_path = voice_dir / "manifest.json"
    for path in (reference_path, conditioning_path, manifest_path):
        if not path.is_file():
            raise FileNotFoundError(f"Required persona file is missing: {path}")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"Invalid manifest: {manifest_path}") from error
    if not isinstance(manifest, dict) or not isinstance(manifest.get("settings"), dict):
        raise ValueError(f"Manifest must contain a settings object: {manifest_path}")

    token = os.environ.get("SECRET_HUGGINGFACE_TOKEN", "").strip()
    if not token:
        raise RuntimeError("SECRET_HUGGINGFACE_TOKEN is required")

    try:
        torch = cast("Any", importlib.import_module("torch"))
        librosa = cast("Any", importlib.import_module("librosa"))
        perth = cast("Any", importlib.import_module("perth"))
        huggingface_hub = importlib.import_module("huggingface_hub")
        chatterbox = importlib.import_module("chatterbox.tts")
        speaker_recognition = importlib.import_module(
            "speechbrain.inference.speaker"
        ).SpeakerRecognition
    except ImportError as error:
        raise RuntimeError(
            "Run this script with its declared dependencies: "
            "uv run --script apps/workers/voice/tools/score_reference_voice.py"
        ) from error

    huggingface_hub.login(token=token, add_to_git_credential=False)
    if getattr(perth, "PerthImplicitWatermarker", None) is None:
        perth.PerthImplicitWatermarker = perth.DummyWatermarker

    is_apple_silicon = sys.platform == "darwin" and platform.machine() == "arm64"
    if requested_device == "auto":
        tts_device = (
            "mps"
            if is_apple_silicon and torch.backends.mps.is_available()
            else "cuda"
            if torch.cuda.is_available()
            else "cpu"
        )
    else:
        tts_device = requested_device

    if is_apple_silicon:
        original_torch_load = torch.load

        def patched_torch_load(file, map_location=None, **kwargs):
            return original_torch_load(
                file,
                map_location="cpu" if map_location is None else map_location,
                **kwargs,
            )

        torch.load = patched_torch_load
    logger.info("Loading Chatterbox on %s", tts_device)
    started = time.perf_counter()
    tts_model = chatterbox.ChatterboxTTS.from_pretrained(device=tts_device)
    conditionals = chatterbox.Conditionals.load(
        conditioning_path,
        map_location="cpu",
    )
    tts_model.conds = conditionals.to(tts_device)
    logger.info(
        "Chatterbox and persona conditioning loaded in %.1fs",
        time.perf_counter() - started,
    )

    started = time.perf_counter()
    verification_model = speaker_recognition.from_hparams(
        source=SPEAKER_MODEL_ID,
        savedir=str(Path.home() / ".cache" / "speechbrain" / "spkrec-ecapa-voxceleb"),
        run_opts={"device": "cpu"},
    )
    logger.info("SpeechBrain loaded in %.1fs", time.perf_counter() - started)

    settings = manifest["settings"]
    reference_audio, _ = librosa.load(
        str(reference_path),
        sr=SAMPLE_RATE,
        mono=True,
    )
    if reference_audio.size == 0:
        raise ValueError("Cannot score empty reference audio")
    reference_tensor = torch.from_numpy(reference_audio).float().unsqueeze(0)
    torch.manual_seed(GENERATION_SEED)
    started = time.perf_counter()
    generated = tts_model.generate(GOLD_TEXT, **settings)
    generated_audio = generated.detach().float().cpu().squeeze().numpy()
    if generated_audio.size == 0:
        raise ValueError("Chatterbox generated empty audio")
    generated_audio = librosa.resample(
        generated_audio,
        orig_sr=tts_model.sr,
        target_sr=SAMPLE_RATE,
    )
    logger.info(
        "English synthesis completed in %.1fs",
        time.perf_counter() - started,
    )
    generated_tensor = torch.from_numpy(generated_audio).float().unsqueeze(0)
    started = time.perf_counter()
    with torch.inference_mode():
        score, _ = verification_model.verify_batch(
            reference_tensor,
            generated_tensor,
        )
    latest_score = float(score.squeeze().item())
    logger.info(
        "SpeechBrain comparison completed in %.1fs (score=%.6f)",
        time.perf_counter() - started,
        latest_score,
    )

    manifest["score"] = latest_score
    history = manifest.get("score_history", [])
    if not isinstance(history, list):
        raise ValueError(f"Manifest score_history must be a list: {manifest_path}")
    history.append(
        {
            "benchmark_version": BENCHMARK_VERSION,
            "generation_seed": GENERATION_SEED,
            "settings": settings,
            "benchmark_text": GOLD_TEXT,
            "score": latest_score,
        }
    )
    manifest["score_history"] = history
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return latest_score


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate and score the fixed reference text for one persona."
    )
    parser.add_argument("voice_dir", type=Path, help="One persona reference directory")
    parser.add_argument(
        "--device",
        choices=("auto", "cpu", "mps", "cuda"),
        default="auto",
        help="Chatterbox device (default: auto-detect)",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    score = score_voice(args.voice_dir, args.device)
    logger.info("%s: score=%.6f", args.voice_dir.name, score)


if __name__ == "__main__":
    main()
