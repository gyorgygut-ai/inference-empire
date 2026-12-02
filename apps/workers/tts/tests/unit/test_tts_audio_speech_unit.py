import base64
import io
import os
import threading
import wave
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np
import pytest
from dist.contract_tts_audio_speech import Input, Output
from fastapi.testclient import TestClient
from shared.worker_tts_audio_speech import (
    build_app,
    encode_audio,
    select_device,
    stream_synthesize,
    synthesize,
)
from tests.stub_services import tts_generator_stub

TTS_API_KEY = "tts-test-key"


def test_local_device_auto_selects_mps_on_apple_silicon():
    torch = SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: False),
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: True)),
    )

    assert select_device(torch, "auto", is_apple_silicon=True) == "mps"


def test_device_auto_falls_back_to_cpu_without_accelerator():
    torch = SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: False),
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: False)),
    )

    assert select_device(torch, None, is_apple_silicon=True) == "cpu"


def test_device_auto_prefers_cuda_when_available():
    torch = SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: True),
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: True)),
    )

    assert select_device(torch, "auto", is_apple_silicon=True) == "cuda"


def test_device_override_rejects_unavailable_accelerator():
    torch = SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: False),
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: False)),
    )

    with pytest.raises(RuntimeError, match="TTS_DEVICE='mps' is unavailable"):
        select_device(torch, "mps", is_apple_silicon=True)


@pytest.fixture
def client():
    os.environ["TTS_AUDIO_SPEECH_API_KEY"] = TTS_API_KEY
    app = build_app(generator=tts_generator_stub)
    return TestClient(app)


def test_tts_health_returns_200(client):
    r = client.get("/health")
    assert r.status_code == 200, "health check failed"


def test_tts_health_response_ok(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_tts_missing_or_invalid_token_returns_401(client):
    # Missing auth header
    r = client.post(
        "/v1/audio/speech",
        json={"model": "resembleai_chatterbox_tts", "input": "hello"},
    )
    assert r.status_code == 401, "missing token not rejected"

    # Invalid token
    r = client.post(
        "/v1/audio/speech",
        headers={"Authorization": "Bearer bad"},
        json={"model": "resembleai_chatterbox_tts", "input": "hello"},
    )
    assert r.status_code == 401, "invalid token not rejected"


def test_tts_missing_or_invalid_token_response_error(client):
    r = client.post(
        "/v1/audio/speech",
        headers={"Authorization": "Bearer bad"},
        json={"model": "resembleai_chatterbox_tts", "input": "hello"},
    )
    assert r.status_code == 401
    assert "detail" in r.json(), "missing detail in error response"


def test_tts_unsupported_format_returns_422(client):
    # response_format: json is unsupported
    r = client.post(
        "/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_API_KEY}"},
        json={
            "model": "resembleai_chatterbox_tts",
            "input": "hello",
            "response_format": "json",
        },
    )
    assert r.status_code == 422, "unsupported format not rejected"


def test_tts_unsupported_format_response_error(client):
    r = client.post(
        "/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_API_KEY}"},
        json={
            "model": "resembleai_chatterbox_tts",
            "input": "hello",
            "response_format": "json",
        },
    )
    assert r.status_code == 422
    assert "detail" in r.json(), "missing detail in error response"


def test_tts_valid_text_wav_returns_200(client):
    r = client.post(
        "/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_API_KEY}"},
        json={
            "model": "resembleai_chatterbox_tts",
            "input": "hello world",
            "response_format": "wav",
        },
    )
    assert r.status_code == 200, "valid text request failed"


def test_tts_null_voice_uses_alloy_default(client):
    response = client.post(
        "/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_API_KEY}"},
        json={
            "model": "resembleai_chatterbox_tts",
            "input": "hello world",
            "voice": None,
            "response_format": "wav",
        },
    )
    assert response.status_code == 200


def test_tts_response_contains_inline_audio_base64(client):
    r = client.post(
        "/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_API_KEY}"},
        json={
            "model": "resembleai_chatterbox_tts",
            "input": "hello world",
            "response_format": "wav",
        },
    )
    assert r.status_code == 200
    assert r.headers.get("content-type", "").startswith("application/json")
    assert isinstance(r.json().get("audio_base64"), str)


def test_tts_stream_endpoint_yields_pcm_chunks_and_sample_rate():
    chunks = [np.array([100, -100], dtype=np.int16), np.array([200], dtype=np.int16)]

    def streaming_generator(_request):
        yield from (chunk.tobytes() for chunk in chunks)

    app = build_app(
        generator=tts_generator_stub,
        streaming_generator=streaming_generator,
        api_key=TTS_API_KEY,
    )
    with TestClient(app) as client:
        response = client.post(
            "/v1/audio/speech/stream",
            headers={"Authorization": f"Bearer {TTS_API_KEY}"},
            json={
                "model": "resembleai_chatterbox_tts",
                "input": "hello world",
                "response_format": "wav",
            },
        )

    assert response.status_code == 200
    assert response.headers["x-sample-rate"] == "24000"
    np.testing.assert_array_equal(
        np.frombuffer(response.content, dtype=np.int16),
        np.concatenate(chunks),
    )


def test_tts_stream_rejects_invalid_conditioning_before_response(monkeypatch):
    import shared.worker_tts_audio_speech as worker_tts

    def fail_conditioning(_conditioning, _device):
        raise ValueError("Voice conditioning is invalid")

    class FakeModel:
        conds = None
        device = "cpu"

    monkeypatch.setattr(worker_tts, "load_model", lambda: FakeModel())
    monkeypatch.setattr(worker_tts, "load_conditionals", fail_conditioning)
    app = build_app(
        generator=tts_generator_stub,
        api_key=TTS_API_KEY,
    )
    with TestClient(app) as client:
        response = client.post(
            "/v1/audio/speech/stream",
            headers={"Authorization": f"Bearer {TTS_API_KEY}"},
            json={
                "model": "resembleai_chatterbox_tts",
                "input": "hello",
                "voice": "GUT",
                "conditioning_base64": base64.b64encode(b"invalid").decode("ascii"),
            },
        )

    assert response.status_code == 502
    assert response.json() == {"detail": "Voice conditioning is invalid"}


def test_tts_stream_primes_audio_before_sending_success_headers():
    class FailedStream:
        def __iter__(self):
            return self

        def __next__(self):
            raise ValueError("model failed before first audio")

    def failed_stream(_request):
        return FailedStream()

    app = build_app(
        generator=tts_generator_stub,
        streaming_generator=failed_stream,
        api_key=TTS_API_KEY,
    )
    with TestClient(app) as client:
        response = client.post(
            "/v1/audio/speech/stream",
            headers={"Authorization": f"Bearer {TTS_API_KEY}"},
            json={"model": "resembleai_chatterbox_tts", "input": "hello"},
        )

    assert response.status_code == 502
    assert response.json() == {"detail": "model failed before first audio"}


def test_tts_stream_logs_failures_after_response_starts(caplog):
    def failed_stream(_request):
        yield b"first audio chunk"
        raise RuntimeError("later model failure")

    app = build_app(
        generator=tts_generator_stub,
        streaming_generator=failed_stream,
        api_key=TTS_API_KEY,
    )
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post(
            "/v1/audio/speech/stream",
            headers={"Authorization": f"Bearer {TTS_API_KEY}"},
            json={"model": "resembleai_chatterbox_tts", "input": "hello"},
        )

    assert response.status_code == 200
    assert "Audio Speech stream failed after response started" in caplog.text
    assert "later model failure" in caplog.text


def test_tts_health_remains_responsive_while_first_audio_is_generated():
    generation_started = threading.Event()
    allow_generation = threading.Event()

    def slow_stream(_request):
        generation_started.set()
        assert allow_generation.wait(timeout=2)
        yield b"audio"

    app = build_app(
        generator=tts_generator_stub,
        streaming_generator=slow_stream,
        api_key=TTS_API_KEY,
    )
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        request = pool.submit(
            client.post,
            "/v1/audio/speech/stream",
            headers={"Authorization": f"Bearer {TTS_API_KEY}"},
            json={"model": "resembleai_chatterbox_tts", "input": "hello"},
        )
        try:
            assert generation_started.wait(timeout=2)
            health = client.get("/health")
            assert health.status_code == 200
        finally:
            allow_generation.set()
        assert request.result(timeout=3).status_code == 200


def test_tts_mps_stream_advances_chunks_on_one_thread(monkeypatch):
    monkeypatch.setenv("TTS_EXPECT_DEVICE", "mps")
    thread_ids = []

    def streaming_generator(_request):
        thread_ids.append(threading.get_ident())
        yield np.array([100], dtype=np.int16).tobytes()
        thread_ids.append(threading.get_ident())
        yield np.array([200], dtype=np.int16).tobytes()

    app = build_app(
        generator=tts_generator_stub,
        streaming_generator=streaming_generator,
        api_key=TTS_API_KEY,
    )
    with TestClient(app) as client:
        response = client.post(
            "/v1/audio/speech/stream",
            headers={"Authorization": f"Bearer {TTS_API_KEY}"},
            json={
                "model": "resembleai_chatterbox_tts",
                "input": "hello world",
                "response_format": "wav",
            },
        )

    assert response.status_code == 200
    assert len(thread_ids) == 2
    assert len(set(thread_ids)) == 1
    np.testing.assert_array_equal(
        np.frombuffer(response.content, dtype=np.int16), np.array([100, 200])
    )


def test_stream_synthesize_yields_each_model_chunk_as_pcm16():
    class AudioChunk:
        def __init__(self, samples):
            self.samples = samples

        def squeeze(self):
            return self

        def detach(self):
            return self

        def cpu(self):
            return self

        def __array__(self, dtype=None):
            return np.asarray(self.samples, dtype=dtype)

    class StreamingModel:
        sr = 24_000
        conds = None

        def generate_stream(self, text, **kwargs):
            assert text == "hello streaming"
            assert kwargs == {"chunk_size": 25}
            yield AudioChunk(np.array([[0.25, -0.25]], dtype=np.float32)), None
            yield AudioChunk(np.array([[0.5]], dtype=np.float32)), None

    chunks = list(
        stream_synthesize(
            Input(model="resembleai_chatterbox_tts", input="hello streaming"),
            model=StreamingModel(),
        )
    )

    assert len(chunks) == 2
    np.testing.assert_array_equal(
        np.frombuffer(chunks[0], dtype=np.int16), np.array([8191, -8191], dtype=np.int16)
    )
    np.testing.assert_array_equal(
        np.frombuffer(chunks[1], dtype=np.int16), np.array([16383], dtype=np.int16)
    )


def test_stream_synthesize_loads_conditioning_once(monkeypatch):
    import shared.worker_tts_audio_speech as worker_tts

    conditioned = object()
    calls = []

    class AudioChunk:
        def squeeze(self):
            return self

        def detach(self):
            return self

        def cpu(self):
            return self

        def __array__(self, dtype=None):
            return np.asarray([0.25, 0.5], dtype=dtype)

    class Model:
        conds = "default"
        device = "cpu"
        sr = 24_000

        def generate_stream(self, _text, **_kwargs):
            assert self.conds is conditioned
            yield AudioChunk(), None

    monkeypatch.setattr(
        worker_tts,
        "load_conditionals",
        lambda _encoded, _device: calls.append("loaded") or conditioned,
    )
    request = Input(
        model="resembleai_chatterbox_tts",
        input="conditioned stream",
        voice="GUT",
        conditioning_base64=base64.b64encode(b"conditioning").decode("ascii"),
    )
    assert len(list(stream_synthesize(request, model=Model()))) == 1
    assert calls == ["loaded"]


def test_stream_synthesize_applies_speed_to_pcm_duration():
    class AudioChunk:
        def squeeze(self):
            return self

        def detach(self):
            return self

        def cpu(self):
            return self

        def __array__(self, dtype=None):
            return np.asarray([0.1, 0.2, 0.3, 0.4], dtype=dtype)

    class Model:
        sr = 24_000
        conds = None

        def generate_stream(self, _text, **_kwargs):
            yield AudioChunk(), None

    chunks = list(
        stream_synthesize(
            Input(model="resembleai_chatterbox_tts", input="faster", speed=2),
            model=Model(),
        )
    )
    assert len(chunks) == 1
    assert len(chunks[0]) // 2 == 2


def test_stream_synthesize_releases_model_lock_while_waiting_for_client():
    import shared.worker_tts_audio_speech as worker_tts

    class AudioChunk:
        def squeeze(self):
            return self

        def detach(self):
            return self

        def cpu(self):
            return self

        def __array__(self, dtype=None):
            return np.asarray([0.25], dtype=dtype)

    class Model:
        sr = 24_000
        conds = None

        def generate_stream(self, _text, **_kwargs):
            yield AudioChunk(), None
            yield AudioChunk(), None

    chunks = stream_synthesize(
        Input(model="resembleai_chatterbox_tts", input="lock scope"),
        model=Model(),
    )
    try:
        assert next(chunks)
        assert worker_tts.MODEL_LOCK.acquire(blocking=False)
        worker_tts.MODEL_LOCK.release()
    finally:
        chunks.close()


def test_tts_valid_text_wav_response_non_silent(client):
    r = client.post(
        "/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_API_KEY}"},
        json={
            "model": "resembleai_chatterbox_tts",
            "input": "hello world",
            "response_format": "wav",
        },
    )
    assert r.status_code == 200
    audio_bytes = base64.b64decode(r.json()["audio_base64"], validate=True)
    assert len(audio_bytes) > 0, "empty audio response"

    with wave.open(io.BytesIO(audio_bytes), "rb") as wav:
        assert wav.getframerate() == 24_000
        assert wav.getnchannels() == 1
        frames = wav.readframes(wav.getnframes())
        assert any(frames), "audio is silent"


def test_tts_encode_audio_normalizes_to_mono_24khz():
    result = encode_audio(np.ones((2, 1600), dtype=np.float32) * 0.25, 16_000)
    audio_bytes = base64.b64decode(result.audio_base64, validate=True)
    with wave.open(io.BytesIO(audio_bytes), "rb") as wav:
        assert result.sample_rate == wav.getframerate() == 24_000
        assert wav.getnchannels() == 1
        assert wav.getnframes() == 2400


def test_tts_encode_audio_rejects_silence():
    with pytest.raises(ValueError, match="silent"):
        encode_audio(np.zeros(100, dtype=np.float32), 24_000)


def test_tts_endpoint_rejects_malformed_wav():
    def malformed_generator(_request) -> Output:
        return Output(
            format="wav",
            audio_base64=base64.b64encode(b"not wav").decode("ascii"),
            sample_rate=24_000,
        )

    app = build_app(generator=malformed_generator, api_key=TTS_API_KEY)
    with TestClient(app) as client:
        response = client.post(
            "/v1/audio/speech",
            headers={"Authorization": f"Bearer {TTS_API_KEY}"},
            json={
                "model": "resembleai_chatterbox_tts",
                "input": "hello",
                "response_format": "wav",
            },
        )
    assert response.status_code == 502


def test_synthesize_loads_conditioning_and_applies_persona_settings(monkeypatch):
    import shared.worker_tts_audio_speech as worker_tts

    conditioning_object = object()

    class Conditionals:
        @classmethod
        def load(cls, file, map_location):
            assert file.read() == b"conditioning bytes"
            assert map_location == "cpu"
            return cls()

        def to(self, device):
            assert device == "cpu"
            return conditioning_object

    original_import = worker_tts.importlib.import_module
    monkeypatch.setattr(
        worker_tts.importlib,
        "import_module",
        lambda name: (
            SimpleNamespace(Conditionals=Conditionals)
            if name == "chatterbox.tts"
            else original_import(name)
        ),
    )

    class FakeGenerated:
        def squeeze(self):
            return self

        def detach(self):
            return self

        def cpu(self):
            return self

        def __array__(self, dtype=None):
            return np.asarray(np.ones(240, dtype=np.float32) * 0.1, dtype=dtype)

    class FakeModel:
        sr = 24_000
        device = "cpu"
        conds = "default conditionals"

        def generate(self, text, **kwargs):
            assert text == "hello from a reference voice"
            assert kwargs == {"exaggeration": 0.3, "temperature": 0.7}
            assert self.conds is conditioning_object
            return FakeGenerated()

    model = FakeModel()
    request = Input(
        model="resembleai_chatterbox_tts",
        input="hello from a reference voice",
        voice="GUT",
        conditioning_base64=base64.b64encode(b"conditioning bytes").decode("ascii"),
        settings={"exaggeration": 0.3, "temperature": 0.7},
    )

    response = synthesize(request, model=model)
    assert response.format == "wav"
    assert response.sample_rate == 24_000
    assert model.conds == "default conditionals"


def test_load_conditionals_logs_original_loader_error(monkeypatch, caplog):
    import shared.worker_tts_audio_speech as worker_tts

    def fail_import(_name):
        raise ImportError("incompatible dependency version")

    monkeypatch.setattr(worker_tts.importlib, "import_module", fail_import)
    conditioning = base64.b64encode(b"conditioning bytes").decode("ascii")

    with pytest.raises(ValueError, match="Voice conditioning is invalid"):
        worker_tts.load_conditionals(conditioning, "cpu")

    assert "Unable to load reference voice conditioning" in caplog.text
    assert "incompatible dependency version" in caplog.text
    assert "conditioning bytes" not in caplog.text


def test_synthesize_null_voice_uses_alloy_without_reference():
    class FakeGenerated:
        def squeeze(self):
            return self

        def detach(self):
            return self

        def cpu(self):
            return self

        def __array__(self, dtype=None):
            return np.asarray(np.ones(240, dtype=np.float32) * 0.1, dtype=dtype)

    class FakeModel:
        sr = 24_000
        conds = None

        def generate(self, text, **kwargs):
            assert text == "alloy output"
            assert kwargs == {}
            return FakeGenerated()

    response = synthesize(
        Input(
            model="resembleai_chatterbox_tts",
            input="alloy output",
            voice=None,
        ),
        model=FakeModel(),
    )
    assert response.format == "wav"
    assert response.sample_rate == 24_000
