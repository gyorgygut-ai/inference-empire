import json
from types import SimpleNamespace

import numpy as np

from tools import score_reference_voice


class FakeTensor:
    def __init__(self, value):
        self.value = np.asarray(value)

    def float(self):
        return self

    def detach(self):
        return self

    def cpu(self):
        return self

    def numpy(self):
        return self.value

    def unsqueeze(self, _dimension):
        return self

    def squeeze(self):
        return self

    def item(self):
        return float(self.value)


def test_scoring_uses_fixed_benchmark_and_persists_round(monkeypatch, tmp_path):
    persona = tmp_path / "orracle"
    persona.mkdir()
    (persona / "reference.wav").write_bytes(b"reference wav fixture")
    (persona / "conditioning.pt").write_bytes(b"conditioning fixture")
    manifest_path = persona / "manifest.json"
    manifest_path.write_text(
        json.dumps({"settings": {"temperature": 0.7}, "score": 0.2}),
        encoding="utf-8",
    )
    generated_text: list[str] = []
    loaded_device: list[str] = []
    verify_calls: list[None] = []

    class FakeConditionals:
        def to(self, _device):
            return self

    class FakeModel:
        sr = 24_000

        def generate(self, text, **settings):
            generated_text.append(text)
            assert settings == {"temperature": 0.7}
            return FakeTensor(np.ones(240, dtype=np.float32))

    class FakeSpeakerModel:
        @classmethod
        def from_hparams(cls, **_kwargs):
            return cls()

        def verify_batch(self, _reference, _generated):
            verify_calls.append(None)
            return FakeTensor(0.73), None

    fake_torch = SimpleNamespace(
        load=lambda *_args, **_kwargs: None,
        manual_seed=lambda _seed: None,
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: False)),
        cuda=SimpleNamespace(is_available=lambda: False),
        from_numpy=lambda value: FakeTensor(value),
        inference_mode=lambda: __import__("contextlib").nullcontext(),
    )
    fake_chatterbox = SimpleNamespace(
        ChatterboxTTS=SimpleNamespace(
            from_pretrained=lambda device: loaded_device.append(device) or FakeModel()
        ),
        Conditionals=SimpleNamespace(load=lambda _path, **_kwargs: FakeConditionals()),
    )
    fake_librosa = SimpleNamespace(
        resample=lambda samples, **_kwargs: samples,
        load=lambda _path, sr, **_kwargs: (np.ones(240, dtype=np.float32), sr),
    )
    modules = {
        "torch": fake_torch,
        "librosa": fake_librosa,
        "perth": SimpleNamespace(
            PerthImplicitWatermarker=object,
            DummyWatermarker=object,
        ),
        "huggingface_hub": SimpleNamespace(login=lambda **_kwargs: None),
        "chatterbox.tts": fake_chatterbox,
        "speechbrain.inference.speaker": SimpleNamespace(SpeakerRecognition=FakeSpeakerModel),
    }
    monkeypatch.setattr(
        score_reference_voice.importlib,
        "import_module",
        lambda name: modules[name],
    )
    monkeypatch.setattr(score_reference_voice.platform, "machine", lambda: "x86_64")
    monkeypatch.setenv("SECRET_HUGGINGFACE_TOKEN", "test-token")

    score = score_reference_voice.score_voice(persona)

    assert score == 0.73
    assert generated_text == [score_reference_voice.GOLD_TEXT]
    assert loaded_device == ["cpu"]
    assert len(verify_calls) == 1
    updated_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert updated_manifest["score"] == 0.73
    assert updated_manifest["score_history"] == [
        {
            "benchmark_version": score_reference_voice.BENCHMARK_VERSION,
            "generation_seed": score_reference_voice.GENERATION_SEED,
            "settings": {"temperature": 0.7},
            "benchmark_text": score_reference_voice.GOLD_TEXT,
            "score": 0.73,
        }
    ]
    assert score_reference_voice.score_voice(persona) == 0.73
    updated_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert len(updated_manifest["score_history"]) == 2


def test_scoring_appends_low_score_without_rejecting_it(monkeypatch, tmp_path):
    persona = tmp_path / "orracle"
    persona.mkdir()
    (persona / "reference.wav").write_bytes(b"reference wav fixture")
    (persona / "conditioning.pt").write_bytes(b"conditioning fixture")
    manifest_path = persona / "manifest.json"
    manifest_path.write_text(json.dumps({"settings": {}}), encoding="utf-8")
    generated_text: list[str] = []

    class FakeConditionals:
        def to(self, _device):
            return self

    class FakeModel:
        sr = 24_000

        def generate(self, text, **_settings):
            generated_text.append(text)
            return FakeTensor(np.ones(240, dtype=np.float32))

    class FakeSpeakerModel:
        @classmethod
        def from_hparams(cls, **_kwargs):
            return cls()

        def verify_batch(self, _reference, _generated):
            return FakeTensor(0.3), None

    fake_torch = SimpleNamespace(
        load=lambda *_args, **_kwargs: None,
        manual_seed=lambda _seed: None,
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: False)),
        cuda=SimpleNamespace(is_available=lambda: False),
        from_numpy=lambda value: FakeTensor(value),
        inference_mode=lambda: __import__("contextlib").nullcontext(),
    )
    modules = {
        "torch": fake_torch,
        "librosa": SimpleNamespace(
            resample=lambda samples, **_kwargs: samples,
            load=lambda _path, sr, **_kwargs: (np.ones(240, dtype=np.float32), sr),
        ),
        "perth": SimpleNamespace(
            PerthImplicitWatermarker=object,
            DummyWatermarker=object,
        ),
        "huggingface_hub": SimpleNamespace(login=lambda **_kwargs: None),
        "chatterbox.tts": SimpleNamespace(
            ChatterboxTTS=SimpleNamespace(from_pretrained=lambda **_kwargs: FakeModel()),
            Conditionals=SimpleNamespace(load=lambda _path, **_kwargs: FakeConditionals()),
        ),
        "speechbrain.inference.speaker": SimpleNamespace(SpeakerRecognition=FakeSpeakerModel),
    }
    monkeypatch.setattr(
        score_reference_voice.importlib,
        "import_module",
        lambda name: modules[name],
    )
    monkeypatch.setattr(score_reference_voice.platform, "machine", lambda: "x86_64")
    monkeypatch.setenv("SECRET_HUGGINGFACE_TOKEN", "test-token")

    assert score_reference_voice.score_voice(persona) == 0.3
    assert generated_text == [score_reference_voice.GOLD_TEXT]
    updated_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert updated_manifest["score"] == 0.3
    assert len(updated_manifest["score_history"]) == 1
