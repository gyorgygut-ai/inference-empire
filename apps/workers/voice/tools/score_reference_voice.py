from __future__ import annotations

import argparse
import importlib
import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any, cast

VERIFIER_ID = "speechbrain/spkrec-ecapa-voxceleb"
BENCHMARK_VERSION = 4
GENERATION_SEED = 2026
GENERATION_SETTINGS = {"temperature": 0.8}
BENCHMARK_TEXT = (
    "Early this morning, bright blue birds flew over the quiet garden. Could you bring the small "
    "silver box from the kitchen? Wait, did you hear that? A quick knock came from the front "
    "door! She laughed and said, \u201cI\u2019m glad you stayed; we still have plenty of time.\u201d By sunset, "
    "the rain had stopped, and the whole street smelled fresh."
)
logger = logging.getLogger("score_reference_voice")


def select_device(torch: Any) -> str:
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def load_models() -> tuple[Any, Any, Any, str, float, float]:
    started = time.perf_counter()
    torch = cast("Any", importlib.import_module("torch"))
    hub = importlib.import_module("huggingface_hub")
    perth = importlib.import_module("perth")
    if getattr(perth, "PerthImplicitWatermarker", None) is None:
        setattr(perth, "PerthImplicitWatermarker", perth.DummyWatermarker)
    hub.login(
        token=os.environ["SECRET_HUGGINGFACE_TOKEN"],
        add_to_git_credential=False,
    )
    device = select_device(torch)
    turbo = importlib.import_module("chatterbox.tts_turbo")
    model = turbo.ChatterboxTurboTTS.from_pretrained(device=device)
    loaded_at = time.perf_counter()
    verifier_path = hub.snapshot_download(
        repo_id=VERIFIER_ID,
        token=os.environ["SECRET_HUGGINGFACE_TOKEN"],
    )
    verifier_type = importlib.import_module("speechbrain.inference.speaker").SpeakerRecognition
    verifier = verifier_type.from_hparams(
        source=verifier_path,
        savedir=Path.home() / ".cache" / "speechbrain" / "spkrec-ecapa-voxceleb",
        run_opts={"device": device},
    )
    finished_at = time.perf_counter()
    return model, verifier, turbo.Conditionals, device, loaded_at - started, finished_at - loaded_at


def score_voice(
    voice_dir: Path,
    model: Any,
    verifier: Any,
    conditionals_type: Any,
    torch: Any,
    torchaudio: Any,
    device: str,
) -> float:
    voice_dir = voice_dir.expanduser().resolve()
    reference = voice_dir / "reference.wav"
    conditioning_path = voice_dir / "conditioning.pt"
    manifest_path = voice_dir / "manifest.json"
    for required in (reference, conditioning_path, manifest_path):
        if not required.is_file() or required.stat().st_size == 0:
            raise ValueError(f"Missing or empty required voice file: {required}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError(f"Manifest must contain a JSON object: {manifest_path}")

    conditionals = conditionals_type.load(conditioning_path, map_location="cpu").to(device)
    model.conds = conditionals
    torch.manual_seed(GENERATION_SEED)
    if device == "mps":
        torch.mps.synchronize()
    started = time.perf_counter()
    with torch.inference_mode():
        generated = model.generate(BENCHMARK_TEXT, **GENERATION_SETTINGS)
    if device == "mps":
        torch.mps.synchronize()
    generation_seconds = time.perf_counter() - started

    output = generated.detach().to("cpu").reshape(1, -1)
    if output.numel() == 0 or not torch.isfinite(output).all() or output.abs().max().item() == 0:
        raise ValueError("Chatterbox Turbo generated empty, non-finite, or silent audio")

    with tempfile.TemporaryDirectory(prefix="voice-score-") as temporary_dir:
        generated_path = Path(temporary_dir) / "generated.wav"
        torchaudio.save(str(generated_path), output, int(model.sr))
        score_value, _same_speaker = verifier.verify_files(str(reference), str(generated_path))
        score = float(score_value.item() if hasattr(score_value, "item") else score_value)

    entry = {
        "benchmark_version": BENCHMARK_VERSION,
        "generation_seed": GENERATION_SEED,
        "model": "chatterbox-turbo",
        "settings": GENERATION_SETTINGS,
        "benchmark_text": BENCHMARK_TEXT,
        "score": score,
        "device": device,
        "generation_seconds": generation_seconds,
    }
    history = manifest.get("score_history", [])
    if not isinstance(history, list):
        raise ValueError(f"Manifest score_history must be a list: {manifest_path}")
    history.append(entry)
    manifest["model"] = "chatterbox-turbo"
    manifest["settings"] = GENERATION_SETTINGS
    manifest["score"] = score
    manifest["score_history"] = history
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    logger.info(
        "Scored %s: similarity=%.6f generation=%.2fs device=%s",
        voice_dir.name,
        score,
        generation_seconds,
        device,
    )
    return score


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate and score one Turbo voice sample.")
    parser.add_argument("reference_voice_folders", type=Path, nargs="+")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    model, verifier, conditionals_type, device, model_seconds, verifier_seconds = load_models()
    logger.info(
        "Loaded Chatterbox Turbo and SpeechBrain on %s (%.2fs, %.2fs)",
        device,
        model_seconds,
        verifier_seconds,
    )
    torch = importlib.import_module("torch")
    torchaudio = importlib.import_module("torchaudio")
    for voice_dir in args.reference_voice_folders:
        score_voice(
            voice_dir,
            model,
            verifier,
            conditionals_type,
            torch,
            torchaudio,
            device,
        )


if __name__ == "__main__":
    main()
