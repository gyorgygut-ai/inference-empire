# /// script
# requires-python = ">=3.11,<3.12"
# dependencies = [
#   "pocket-tts==4.0.1",
#   "speechbrain==1.1.2",
#   "soundfile==0.14.0",
#   "scipy>=1.13,<2",
# ]
# ///

from __future__ import annotations

import argparse
import importlib
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, cast

BENCHMARK_VERSION = 5
GENERATION_SEED = 2026
BENCHMARK_TEXT = (
    "Early this morning, bright blue birds flew over the quiet garden. Could you bring the small "
    "silver box from the kitchen? Wait, did you hear that? A quick knock came from the front "
    'door! She laughed and said, "I\'m glad you stayed; we still have plenty of time." By '
    "sunset, the rain had stopped, and the whole street smelled fresh."
)
SAMPLE_RATE = 24_000
VERIFIER_SAMPLE_RATE = 16_000
SPEAKER_MODEL_ID = "speechbrain/spkrec-ecapa-voxceleb"
ARTIFACT_DIR = Path(__file__).resolve().parents[1] / "references" / ".artifacts"
logger = logging.getLogger("score_reference_voice")


def load_models(token: str) -> tuple[Any, Any, Any, str, float, float]:
    started = time.perf_counter()
    torch = cast("Any", importlib.import_module("torch"))
    hub = importlib.import_module("huggingface_hub")
    hub.login(token=token, add_to_git_credential=False)
    device = (
        "cuda"
        if torch.cuda.is_available()
        else "mps"
        if torch.backends.mps.is_available()
        else "cpu"
    )
    pocket_tts = importlib.import_module("pocket_tts")
    verifier_type = importlib.import_module("speechbrain.inference.speaker").SpeakerRecognition
    model_seconds = time.perf_counter() - started
    verifier = verifier_type.from_hparams(
        source=SPEAKER_MODEL_ID,
        savedir=Path.home() / ".cache" / "speechbrain" / "spkrec-ecapa-voxceleb",
        run_opts={"device": device},
    )
    return (
        pocket_tts.TTSModel,
        verifier,
        torch,
        device,
        model_seconds,
        time.perf_counter() - started - model_seconds,
    )


def _resample(audio: Any, source_rate: int, target_rate: int) -> Any:
    if source_rate == target_rate:
        return audio
    scipy_signal = importlib.import_module("scipy.signal")
    import numpy as np

    divisor = int(np.gcd(source_rate, target_rate))
    return scipy_signal.resample_poly(audio, target_rate // divisor, source_rate // divisor).astype(
        np.float32
    )


def generate_audio(
    model: Any,
    reference_path: Path,
    text: str,
    torch: Any,
    frames_after_eos: int | None = None,
) -> Any:
    import numpy as np

    soundfile = importlib.import_module("soundfile")

    samples, sample_rate = soundfile.read(reference_path, dtype="float32", always_2d=True)
    if samples.size == 0 or not np.isfinite(samples).all():
        raise ValueError(f"Invalid reference audio: {reference_path}")
    mono = samples.mean(axis=1, dtype=np.float32)
    if mono.size / sample_rate > 30:
        mono = mono[: sample_rate * 30]
    if float(np.max(np.abs(mono))) < 0.001:
        raise ValueError(f"Silent reference audio: {reference_path}")
    mono = _resample(mono, int(sample_rate), SAMPLE_RATE)
    state = model.get_state_for_audio_prompt(torch.from_numpy(mono.copy()).unsqueeze(0))
    chunks = [
        chunk.detach().cpu().reshape(-1)
        for chunk in model.generate_audio_stream(
            state,
            text,
            frames_after_eos=frames_after_eos,
        )
    ]
    if not chunks:
        raise ValueError("Pocket TTS generated no audio")
    audio = torch.cat(chunks).numpy().astype(np.float32, copy=False)
    if audio.size == 0 or not np.isfinite(audio).all() or float(np.max(np.abs(audio))) < 0.001:
        raise ValueError("Pocket TTS generated empty, invalid, or silent audio")
    return audio


def apply_speed(audio: Any, speed: float) -> Any:
    import numpy as np

    if speed == 1.0:
        return audio
    output_size = max(1, round(audio.size / speed))
    return np.interp(
        np.linspace(0, audio.size - 1, output_size),
        np.arange(audio.size),
        audio,
    ).astype(np.float32)


def score_iteration(
    voice_dir: Path,
    temperature: float,
    model: Any,
    verifier: Any,
    torch: Any,
    device: str,
    output_dir: Path,
    *,
    sampler_decode_steps: int = 1,
    speed: float = 1.0,
    reference_path: Path | None = None,
    model_config: str = "english",
    noise_clamp: float | None = None,
    eos_threshold: float | None = None,
    frames_after_eos: int | None = None,
) -> float:
    import numpy as np

    soundfile = importlib.import_module("soundfile")

    voice_dir = voice_dir.expanduser().resolve(strict=True)
    reference = (reference_path or voice_dir / "reference.wav").expanduser().resolve(strict=True)
    manifest_path = voice_dir / "manifest.json"
    if not reference.is_file() or not manifest_path.is_file():
        raise FileNotFoundError(f"Expected reference.wav and manifest.json in {voice_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or not isinstance(manifest.get("score_history"), list):
        raise ValueError(f"Manifest must contain a score_history list: {manifest_path}")

    torch.manual_seed(GENERATION_SEED)
    started = time.perf_counter()
    audio = generate_audio(model, reference, BENCHMARK_TEXT, torch, frames_after_eos)
    audio = apply_speed(audio, speed)
    generation_seconds = time.perf_counter() - started

    output_dir.mkdir(parents=True, exist_ok=True)
    reference_label = (
        "reference"
        if reference == (voice_dir / "reference.wav").resolve()
        else f"reference-{reference.stem}"
    )
    noise_label = "noclamp" if noise_clamp is None else f"noise-{noise_clamp:.2f}"
    eos_label = "eos-default" if eos_threshold is None else f"eos-{eos_threshold:.2f}"
    frames_label = "frames-auto" if frames_after_eos is None else f"frames-{frames_after_eos}"
    output_path = output_dir / (
        f"{voice_dir.name}-temp-{temperature:.2f}-steps-{sampler_decode_steps}"
        f"-speed-{speed:.2f}-{noise_label}-{eos_label}-{frames_label}"
        f"-{model_config}-{reference_label}.wav"
    )
    soundfile.write(output_path, audio, SAMPLE_RATE, subtype="PCM_16")
    reference_audio, reference_rate = soundfile.read(reference, dtype="float32")
    if reference_audio.ndim > 1:
        reference_audio = reference_audio.mean(axis=1, dtype=np.float32)
    reference_audio = _resample(reference_audio, int(reference_rate), VERIFIER_SAMPLE_RATE)
    generated_audio = _resample(audio, SAMPLE_RATE, VERIFIER_SAMPLE_RATE)
    reference_tensor = torch.from_numpy(np.asarray(reference_audio, dtype=np.float32)).unsqueeze(0)
    generated_tensor = torch.from_numpy(np.asarray(generated_audio, dtype=np.float32)).unsqueeze(0)
    with torch.inference_mode():
        score_value, _same_speaker = verifier.verify_batch(reference_tensor, generated_tensor)
    score = float(score_value.squeeze().item())
    entry = {
        "benchmark_version": BENCHMARK_VERSION,
        "generation_seed": GENERATION_SEED,
        "model": "pocket-tts==4.0.1",
        "settings": {
            "temperature": temperature,
            "sampler_decode_steps": sampler_decode_steps,
            "speed": speed,
            "reference_audio": str(reference),
            "model_config": model_config,
            "noise_clamp": noise_clamp,
            "eos_threshold": eos_threshold,
            "frames_after_eos": frames_after_eos,
        },
        "benchmark_text": BENCHMARK_TEXT,
        "score": score,
        "device": device,
        "generation_seconds": generation_seconds,
        "output_file": str(output_path),
    }
    manifest["score_history"].append(entry)
    best_score = manifest.get("score")
    if not isinstance(best_score, (int, float)) or score > best_score:
        manifest["score"] = score
        manifest["settings"] = entry["settings"]
        manifest["output_file"] = str(output_path)
        manifest["model"] = entry["model"]
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    logger.info(
        "%s temp=%.2f similarity=%.6f output=%s", voice_dir.name, temperature, score, output_path
    )
    return score


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate and score Pocket TTS reference-voice samples."
    )
    parser.add_argument("voice_dirs", nargs="+", type=Path)
    parser.add_argument("--temperature", action="append", type=float, dest="temperatures")
    parser.add_argument("--sampler-decode-steps", type=int, default=1)
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--reference-audio", type=Path)
    parser.add_argument("--language", default=None)
    parser.add_argument("--noise-clamp", type=float, default=None)
    parser.add_argument("--eos-threshold", type=float, default=None)
    parser.add_argument("--frames-after-eos", type=int, default=None)
    parser.add_argument("--output-dir", type=Path, default=ARTIFACT_DIR)
    args = parser.parse_args()
    token = os.environ.get("SECRET_HUGGINGFACE_TOKEN", "").strip()
    if not token:
        raise SystemExit("SECRET_HUGGINGFACE_TOKEN is required")
    temperatures = args.temperatures or [0.2, 0.3, 0.4]
    if args.sampler_decode_steps < 1:
        parser.error("--sampler-decode-steps must be at least 1")
    if not 0.25 <= args.speed <= 4.0:
        parser.error("--speed must be between 0.25 and 4.0")
    if args.noise_clamp is not None and args.noise_clamp <= 0:
        parser.error("--noise-clamp must be positive")
    if args.frames_after_eos is not None and args.frames_after_eos < 0:
        parser.error("--frames-after-eos must not be negative")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    model_type, verifier, torch, device, model_seconds, verifier_seconds = load_models(token)
    logger.info(
        "Loaded Pocket TTS and SpeechBrain on %s (%.2fs, %.2fs)",
        device,
        model_seconds,
        verifier_seconds,
    )
    for temperature in temperatures:
        model = model_type.load_model(
            language=args.language,
            temp=temperature,
            sampler_decode_steps=args.sampler_decode_steps,
            noise_clamp=args.noise_clamp,
            eos_threshold=args.eos_threshold,
        )
        for voice_dir in args.voice_dirs:
            score_iteration(
                voice_dir,
                temperature,
                model,
                verifier,
                torch,
                device,
                args.output_dir,
                sampler_decode_steps=args.sampler_decode_steps,
                speed=args.speed,
                reference_path=args.reference_audio,
                model_config=args.language or "english",
                noise_clamp=args.noise_clamp,
                eos_threshold=args.eos_threshold,
                frames_after_eos=args.frames_after_eos,
            )


if __name__ == "__main__":
    main()
