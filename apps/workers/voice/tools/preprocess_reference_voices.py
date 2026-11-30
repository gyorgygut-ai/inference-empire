from __future__ import annotations

import importlib
import json
import logging
import os
import platform
import sys
from pathlib import Path
from typing import Any, cast

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REFERENCES_DIR = PROJECT_ROOT / "references"
MODEL_ID = "ResembleAI/chatterbox"
GENERATION_SETTINGS = {
    "exaggeration": 0.5,
    "cfg_weight": 0.5,
    "temperature": 0.8,
}
logger = logging.getLogger("preprocess_reference_voices")


def load_model() -> Any:
    token = os.environ.get("SECRET_HUGGINGFACE_TOKEN", "").strip()
    if not token:
        raise RuntimeError("SECRET_HUGGINGFACE_TOKEN is required")

    try:
        perth = cast("Any", importlib.import_module("perth"))
        torch = cast("Any", importlib.import_module("torch"))
        login = importlib.import_module("huggingface_hub").login
    except ImportError as error:
        raise RuntimeError(
            "Install the worker-tts Chatterbox runtime dependencies before preprocessing"
        ) from error

    login(token=token, add_to_git_credential=False)
    if getattr(perth, "PerthImplicitWatermarker", None) is None:
        perth.PerthImplicitWatermarker = perth.DummyWatermarker
    try:
        chatterbox_tts = importlib.import_module("chatterbox.tts")
        ChatterboxTTS = chatterbox_tts.ChatterboxTTS
    except ImportError as error:
        raise RuntimeError(
            "Install the worker-tts Chatterbox runtime dependencies before preprocessing"
        ) from error

    is_apple_silicon = sys.platform == "darwin" and platform.machine() == "arm64"
    if is_apple_silicon:
        original_torch_load = torch.load

        def patched_torch_load(file, map_location=None, **kwargs):
            return original_torch_load(
                file,
                map_location="cpu" if map_location is None else map_location,
                **kwargs,
            )

        torch.load = patched_torch_load
        device = "mps" if torch.backends.mps.is_available() else "cpu"
    else:
        device = "cuda" if torch.cuda.is_available() else "cpu"

    model = ChatterboxTTS.from_pretrained(device=device)
    logger.info("Loaded %s on %s", MODEL_ID, device)
    return model


def process_voice(model: Any, voice_dir: Path) -> None:
    reference_path = voice_dir / "reference.wav"
    conditioning_path = voice_dir / "conditioning.pt"
    manifest_path = voice_dir / "manifest.json"
    prompt_path = voice_dir / "voice-prompt.md"

    if not reference_path.is_file() or reference_path.stat().st_size == 0:
        raise ValueError(f"Missing or empty reference WAV: {reference_path}")
    if not prompt_path.is_file() or not prompt_path.read_text(encoding="utf-8").strip():
        raise ValueError(f"Missing or empty voice prompt: {prompt_path}")

    previous_manifest: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ValueError(f"Invalid manifest: {manifest_path}") from error
        if isinstance(loaded, dict):
            previous_manifest = loaded

    model.prepare_conditionals(
        str(reference_path),
        exaggeration=GENERATION_SETTINGS["exaggeration"],
    )
    conditionals = getattr(model, "conds", None)
    if conditionals is None or not callable(getattr(conditionals, "save", None)):
        raise RuntimeError("Chatterbox did not produce serializable conditionals")
    conditionals.save(conditioning_path)

    manifest = {
        "settings": GENERATION_SETTINGS,
        "score": previous_manifest.get("score"),
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    logger.info("Prepared reference voice %s", voice_dir.name)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    voice_dirs = sorted(
        path
        for path in REFERENCES_DIR.iterdir()
        if path.is_dir() and (path / "reference.wav").is_file()
    )
    if not voice_dirs:
        raise RuntimeError(f"No persona reference WAVs found under {REFERENCES_DIR}")

    model = load_model()
    for voice_dir in voice_dirs:
        process_voice(model, voice_dir)


if __name__ == "__main__":
    main()
