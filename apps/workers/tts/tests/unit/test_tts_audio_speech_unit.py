import base64
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np
import pytest
from dist.contract_tts_audio_speech import Input
from fastapi.testclient import TestClient
from shared.worker_tts_audio_speech import (
    build_app,
    stream_synthesize,
)
from tests.stub_services import tts_stream_generator_stub

TTS_API_KEY = "tts-test-key"


@pytest.fixture
def client():
    os.environ["TTS_AUDIO_SPEECH_API_KEY"] = TTS_API_KEY
    app = build_app(streaming_generator=tts_stream_generator_stub)
    return TestClient(app)


def test_tts_health_returns_200(client):
    r = client.get("/health")
    assert r.status_code == 200, "health check failed"


def test_tts_health_response_ok(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_tts_exposes_one_speech_endpoint(client):
    speech_routes = [
        route.path
        for route in client.app.routes
        if route.path.startswith("/v1/audio/speech")
    ]

    assert speech_routes == ["/v1/audio/speech"]


def test_tts_missing_or_invalid_token_returns_401(client):
    # Missing auth header
    r = client.post(
        "/v1/audio/speech",
        json={"model": "xtts-v2", "input": "hello"},
    )
    assert r.status_code == 401, "missing token not rejected"

    # Invalid token
    r = client.post(
        "/v1/audio/speech",
        headers={"Authorization": "Bearer bad"},
        json={"model": "xtts-v2", "input": "hello"},
    )
    assert r.status_code == 401, "invalid token not rejected"


def test_tts_missing_or_invalid_token_response_error(client):
    r = client.post(
        "/v1/audio/speech",
        headers={"Authorization": "Bearer bad"},
        json={"model": "xtts-v2", "input": "hello"},
    )
    assert r.status_code == 401
    assert "detail" in r.json(), "missing detail in error response"


def test_tts_unsupported_format_returns_422(client):
    # response_format: json is unsupported
    r = client.post(
        "/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_API_KEY}"},
        json={
            "model": "xtts-v2",
            "input": "hello",
            "response_format": "wav",
        },
    )
    assert r.status_code == 422, "unsupported format not rejected"


def test_tts_unsupported_format_response_error(client):
    r = client.post(
        "/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_API_KEY}"},
        json={
            "model": "xtts-v2",
            "input": "hello",
            "response_format": "wav",
        },
    )
    assert r.status_code == 422
    assert "detail" in r.json(), "missing detail in error response"


def test_tts_named_reference_voice_requires_reference_wav(client):
    response = client.post(
        "/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_API_KEY}"},
        json={"model": "xtts-v2", "input": "hello", "voice": "peppuccino"},
    )

    assert response.status_code == 422
    assert "reference_audio_base64" in response.json()["detail"]


def test_tts_rejects_chatterbox_only_settings(client):
    response = client.post(
        "/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_API_KEY}"},
        json={
            "model": "xtts-v2",
            "input": "hello",
            "settings": {"exaggeration": 0.3},
        },
    )

    assert response.status_code == 422


def test_tts_valid_text_pcm_returns_200(client):
    r = client.post(
        "/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_API_KEY}"},
        json={
            "model": "xtts-v2",
            "input": "hello world",
            "response_format": "pcm",
        },
    )
    assert r.status_code == 200, "valid text request failed"


def test_tts_null_voice_uses_alloy_default(client):
    response = client.post(
        "/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_API_KEY}"},
        json={
            "model": "xtts-v2",
            "input": "hello world",
            "voice": None,
            "response_format": "pcm",
        },
    )
    assert response.status_code == 200


def test_tts_response_streams_pcm_audio(client):
    r = client.post(
        "/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_API_KEY}"},
        json={
            "model": "xtts-v2",
            "input": "hello world",
            "response_format": "pcm",
        },
    )
    assert r.status_code == 200
    assert r.headers.get("content-type", "").startswith("audio/pcm")
    assert r.headers.get("x-sample-rate") == "24000"
    assert r.headers.get("x-model-license") == "https://coqui.ai/cpml.txt"
    assert r.content


def test_tts_stream_endpoint_yields_pcm_chunks_and_sample_rate():
    chunks = [np.array([100, -100], dtype=np.int16), np.array([200], dtype=np.int16)]

    def streaming_generator(_request):
        yield from (chunk.tobytes() for chunk in chunks)

    app = build_app(
        streaming_generator=streaming_generator,
        api_key=TTS_API_KEY,
    )
    with TestClient(app) as client:
        response = client.post(
            "/v1/audio/speech",
            headers={"Authorization": f"Bearer {TTS_API_KEY}"},
            json={
                "model": "xtts-v2",
                "input": "hello world",
                "response_format": "pcm",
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

    def fail_conditioning(*_args):
        raise ValueError("Voice conditioning is invalid")

    monkeypatch.setattr(worker_tts, "load_model", lambda: object())
    monkeypatch.setattr(worker_tts, "_load_voice_state", lambda *_args: fail_conditioning())
    app = build_app(
        api_key=TTS_API_KEY,
    )
    with TestClient(app) as client:
        response = client.post(
            "/v1/audio/speech",
            headers={"Authorization": f"Bearer {TTS_API_KEY}"},
            json={
                "model": "xtts-v2",
                "input": "hello",
                "voice": "GUT",
                "reference_audio_base64": base64.b64encode(b"invalid").decode("ascii"),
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
        streaming_generator=failed_stream,
        api_key=TTS_API_KEY,
    )
    with TestClient(app) as client:
        response = client.post(
            "/v1/audio/speech",
            headers={"Authorization": f"Bearer {TTS_API_KEY}"},
            json={"model": "xtts-v2", "input": "hello"},
        )

    assert response.status_code == 502
    assert response.json() == {"detail": "model failed before first audio"}


def test_tts_stream_logs_failures_after_response_starts(caplog):
    def failed_stream(_request):
        yield b"first audio chunk"
        raise RuntimeError("later model failure")

    app = build_app(
        streaming_generator=failed_stream,
        api_key=TTS_API_KEY,
    )
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post(
            "/v1/audio/speech",
            headers={"Authorization": f"Bearer {TTS_API_KEY}"},
            json={"model": "xtts-v2", "input": "hello"},
        )

    assert response.status_code == 200
    assert "XTTS-v2 stream failed after response started" in caplog.text
    assert "later model failure" in caplog.text


def test_tts_health_remains_responsive_while_first_audio_is_generated():
    generation_started = threading.Event()
    allow_generation = threading.Event()

    def slow_stream(_request):
        generation_started.set()
        assert allow_generation.wait(timeout=2)
        yield b"audio"

    app = build_app(
        streaming_generator=slow_stream,
        api_key=TTS_API_KEY,
    )
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        request = pool.submit(
            client.post,
            "/v1/audio/speech",
            headers={"Authorization": f"Bearer {TTS_API_KEY}"},
            json={"model": "xtts-v2", "input": "hello"},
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
        streaming_generator=streaming_generator,
        api_key=TTS_API_KEY,
    )
    with TestClient(app) as client:
        response = client.post(
            "/v1/audio/speech",
            headers={"Authorization": f"Bearer {TTS_API_KEY}"},
            json={
                "model": "xtts-v2",
                "input": "hello world",
                "response_format": "pcm",
            },
        )

    assert response.status_code == 200
    assert len(thread_ids) == 2
    assert len(set(thread_ids)) == 1
    np.testing.assert_array_equal(
        np.frombuffer(response.content, dtype=np.int16), np.array([100, 200])
    )


def test_stream_synthesize_yields_each_model_chunk_as_pcm16(monkeypatch):
    import shared.worker_tts_audio_speech as worker_tts

    monkeypatch.setattr(worker_tts, "_load_voice_state", lambda *_args: (object(), object()))
    monkeypatch.setattr(worker_tts, "_language_for_text", lambda *_args: "en")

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
        config = SimpleNamespace(languages=["en"])

        def inference_stream(self, text, language, _latent, _embedding, speed):
            assert text == "hello streaming"
            assert language == "en"
            assert speed == 1
            yield AudioChunk(np.array([[0.25, -0.25]], dtype=np.float32))
            yield AudioChunk(np.array([[0.5]], dtype=np.float32))

    chunks = list(
        stream_synthesize(
            Input(model="xtts-v2", input="hello streaming"),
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


def test_alloy_uses_xtts_builtin_speaker(monkeypatch):
    import shared.worker_tts_audio_speech as worker_tts

    state = {"gpt_cond_latent": object(), "speaker_embedding": object()}

    class Model:
        speaker_manager = SimpleNamespace(speakers={"Ana Florence": state})

    monkeypatch.setattr(worker_tts, "DEFAULT_VOICE_STATE", None)

    assert worker_tts._load_voice_state(Model(), "alloy", None) == tuple(state.values())


def test_stream_synthesize_loads_reference_voice_state_once(monkeypatch):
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
        config = SimpleNamespace(languages=["en"])

        def inference_stream(self, *_args, **_kwargs):
            yield AudioChunk()

    def load_reference_state(_model, _voice, encoded):
        assert encoded == base64.b64encode(b"conditioning").decode("ascii")
        calls.append("loaded")
        return conditioned, object()

    monkeypatch.setattr(
        worker_tts,
        "_load_voice_state",
        load_reference_state,
    )
    monkeypatch.setattr(worker_tts, "_language_for_text", lambda *_args: "en")
    request = Input(
        model="xtts-v2",
        input="conditioned stream",
        voice="GUT",
        reference_audio_base64=base64.b64encode(b"conditioning").decode("ascii"),
    )
    assert len(list(stream_synthesize(request, model=Model()))) == 1
    assert calls == ["loaded"]


def test_stream_synthesize_passes_speed_to_xtts(monkeypatch):
    import shared.worker_tts_audio_speech as worker_tts

    monkeypatch.setattr(worker_tts, "_load_voice_state", lambda *_args: (object(), object()))
    monkeypatch.setattr(worker_tts, "_language_for_text", lambda *_args: "en")
    speeds = []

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
        config = SimpleNamespace(languages=["en"])

        def inference_stream(self, _text, _language, _latent, _embedding, speed):
            speeds.append(speed)
            yield AudioChunk()

    chunks = list(
        stream_synthesize(
            Input(model="xtts-v2", input="faster", speed=2),
            model=Model(),
        )
    )
    assert len(chunks) == 1
    assert speeds == [2]


def test_stream_synthesize_releases_model_lock_while_waiting_for_client(monkeypatch):
    import shared.worker_tts_audio_speech as worker_tts

    monkeypatch.setattr(worker_tts, "_load_voice_state", lambda *_args: (object(), object()))
    monkeypatch.setattr(worker_tts, "_language_for_text", lambda *_args: "en")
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
        config = SimpleNamespace(languages=["en"])

        def inference_stream(self, *_args, **_kwargs):
            yield AudioChunk()
            yield AudioChunk()

    chunks = stream_synthesize(
        Input(model="xtts-v2", input="lock scope"),
        model=Model(),
    )
    try:
        assert next(chunks)
        assert worker_tts.MODEL_LOCK.acquire(blocking=False)
        worker_tts.MODEL_LOCK.release()
    finally:
        chunks.close()


def test_tts_valid_text_pcm_response_non_silent(client):
    r = client.post(
        "/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_API_KEY}"},
        json={
            "model": "xtts-v2",
            "input": "hello world",
            "response_format": "pcm",
        },
    )
    assert r.status_code == 200
    assert r.headers.get("content-type", "").startswith("audio/pcm")
    samples = np.frombuffer(r.content, dtype="<i2")
    assert samples.size > 0
    assert float(np.sqrt(np.mean(np.square(samples.astype(np.float64))))) > 32


def test_reference_audio_rejects_malformed_base64():
    import shared.worker_tts_audio_speech as worker_tts

    with pytest.raises(ValueError, match="valid base64"):
        worker_tts._decode_reference_audio("not-base64!")
