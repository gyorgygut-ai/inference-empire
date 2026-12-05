import json
from contextlib import nullcontext
from pathlib import Path

import numpy as np
import pytest
from tools.score_reference_voice import score_iteration


class FakeTensor:
    def __init__(self, value=0.73):
        self.value = value

    def squeeze(self):
        return self

    def item(self):
        return self.value


class FakeTorch:
    inference_mode = staticmethod(nullcontext)
    manual_seed = staticmethod(lambda _seed: None)

    @staticmethod
    def from_numpy(value):
        return FakeTorchTensor(value)


class FakeTorchTensor:
    def __init__(self, value):
        self.value = value

    def unsqueeze(self, _dimension):
        return self.value[None, :]


class FakeModel:
    def get_state_for_audio_prompt(self, _audio):
        return object()

    def generate_audio_stream(self, _state, _text, frames_after_eos=None):
        yield FakeTensor()


class FakeVerifier:
    def verify_batch(self, reference, generated):
        assert isinstance(reference, np.ndarray)
        assert isinstance(generated, np.ndarray)
        return FakeTensor(), True


@pytest.fixture
def voice_dir(tmp_path: Path) -> Path:
    import soundfile

    path = tmp_path / "hedwig"
    path.mkdir()
    soundfile.write(path / "reference.wav", np.ones(24_000, dtype=np.float32) * 0.1, 24_000)
    (path / "manifest.json").write_text(json.dumps({"score_history": []}), encoding="utf-8")
    return path


def test_pocket_tts_trial_saves_audio_and_appends_pocket_score(voice_dir, tmp_path, monkeypatch):
    import tools.score_reference_voice as scorer

    monkeypatch.setattr(
        scorer, "generate_audio", lambda *_args: np.ones(24_000, dtype=np.float32) * 0.1
    )
    monkeypatch.setattr(scorer, "_resample", lambda audio, *_rates: audio)
    score = score_iteration(
        voice_dir,
        0.3,
        FakeModel(),
        FakeVerifier(),
        FakeTorch,
        "cpu",
        tmp_path / "output",
    )

    manifest = json.loads((voice_dir / "manifest.json").read_text(encoding="utf-8"))
    entry = manifest["score_history"][0]
    assert score == entry["score"] == 0.73
    assert entry["model"] == "pocket-tts==4.0.1"
    assert entry["settings"]["temperature"] == 0.3
    assert entry["settings"]["sampler_decode_steps"] == 1
    assert entry["settings"]["speed"] == 1.0
    assert entry["settings"]["model_config"] == "english"
    assert entry["settings"]["noise_clamp"] is None
    assert entry["settings"]["eos_threshold"] is None
    assert entry["settings"]["frames_after_eos"] is None
    assert Path(entry["output_file"]).is_file()
    assert manifest["score"] == 0.73
    assert manifest["settings"] == entry["settings"]
    assert manifest["output_file"] == entry["output_file"]
    assert manifest["model"] == entry["model"]


def test_lower_score_keeps_existing_best(voice_dir, tmp_path, monkeypatch):
    import tools.score_reference_voice as scorer

    monkeypatch.setattr(
        scorer, "generate_audio", lambda *_args: np.ones(24_000, dtype=np.float32) * 0.1
    )
    monkeypatch.setattr(scorer, "_resample", lambda audio, *_rates: audio)
    (voice_dir / "manifest.json").write_text(
        json.dumps({"score": 0.9, "score_history": []}), encoding="utf-8"
    )

    score = score_iteration(
        voice_dir,
        0.3,
        FakeModel(),
        FakeVerifier(),
        FakeTorch,
        "cpu",
        tmp_path / "output",
    )

    manifest = json.loads((voice_dir / "manifest.json").read_text(encoding="utf-8"))
    assert score == 0.73
    assert manifest["score"] == 0.9
    assert len(manifest["score_history"]) == 1
