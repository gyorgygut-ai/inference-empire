import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from tools.score_reference_voice import (
    BENCHMARK_TEXT,
    GENERATION_SEED,
    score_voice,
    select_device,
)


class FakeTensor:
    def detach(self):
        return self

    def to(self, _device):
        return self

    def reshape(self, *_shape):
        return self

    def numel(self):
        return 4

    def abs(self):
        return self

    def max(self):
        return self

    def item(self):
        return 1.0

    def all(self):
        return True

    def __bool__(self):
        return True


class FakeTorch:
    inference_mode = staticmethod(nullcontext)
    isfinite = staticmethod(lambda _tensor: FakeTensor())
    manual_seed = staticmethod(lambda _seed: None)
    mps = SimpleNamespace(synchronize=lambda: None)


def test_select_device_prefers_cuda_then_mps_then_cpu():
    def mps_available():
        return True

    assert select_device(
        SimpleNamespace(
            cuda=SimpleNamespace(is_available=lambda: True),
            backends=SimpleNamespace(mps=SimpleNamespace(is_available=mps_available)),
        )
    ) == "cuda"
    assert select_device(
        SimpleNamespace(
            cuda=SimpleNamespace(is_available=lambda: False),
            backends=SimpleNamespace(mps=SimpleNamespace(is_available=mps_available)),
        )
    ) == "mps"
    assert select_device(
        SimpleNamespace(
            cuda=SimpleNamespace(is_available=lambda: False),
            backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: False)),
        )
    ) == "cpu"


def test_generates_once_with_saved_conditionals_and_updates_manifest(tmp_path: Path):
    voice_dir = tmp_path / "voice"
    voice_dir.mkdir()
    for filename in ("reference.wav", "conditioning.pt"):
        (voice_dir / filename).write_bytes(b"fixture")
    (voice_dir / "manifest.json").write_text(
        json.dumps(
            {
                "settings": {"temperature": 0.7},
                "score": 0.4,
                "score_history": [{"score": 0.4}],
            }
        ),
        encoding="utf-8",
    )

    class FakeConditionals:
        @classmethod
        def load(cls, path, map_location):
            assert path == voice_dir / "conditioning.pt"
            assert map_location == "cpu"
            return cls()

        def to(self, device):
            assert device == "mps"
            return self

    class FakeModel:
        sr = 24_000
        conds = None

        def __init__(self):
            self.calls = []

        def generate(self, text, **settings):
            self.calls.append((text, settings))
            return FakeTensor()

    class FakeVerifier:
        def verify_files(self, reference, generated):
            assert reference == str(voice_dir / "reference.wav")
            assert Path(generated).is_file()
            return 0.71, True

    class FakeAudio:
        @staticmethod
        def save(path, _audio, sample_rate):
            assert sample_rate == 24_000
            Path(path).write_bytes(b"generated")

    model = FakeModel()
    score = score_voice(
        voice_dir,
        model,
        FakeVerifier(),
        FakeConditionals,
        FakeTorch,
        FakeAudio,
        "mps",
    )

    manifest = json.loads((voice_dir / "manifest.json").read_text(encoding="utf-8"))
    assert score == manifest["score"] == 0.71
    assert len(model.calls) == 1
    assert model.calls[0] == (BENCHMARK_TEXT, {"temperature": 0.8})
    assert manifest["score_history"][0] == {"score": 0.4}
    assert manifest["score_history"][-1]["generation_seed"] == GENERATION_SEED
    assert manifest["score_history"][-1]["benchmark_text"] == BENCHMARK_TEXT
    assert manifest["score_history"][-1]["model"] == "chatterbox-turbo"


def test_requires_reference_conditioning_and_manifest(tmp_path: Path):
    with pytest.raises(ValueError, match="Missing or empty required voice file"):
        score_voice(tmp_path, None, None, None, None, None, "cpu")
