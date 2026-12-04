import os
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
    assert r.json() == {"status": "ok"}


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
    assert "detail" in r.json(), "missing detail in error response"


def test_tts_unsupported_format_returns_422(client):
    # response_format: wav is unsupported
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
    assert "detail" in r.json(), "missing detail in error response"


def test_tts_named_reference_voice_requires_reference_wav(client):
    response = client.post(
        "/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_API_KEY}"},
        json={"model": "xtts-v2", "input": "hello", "voice": "peppuccino"},
    )

    assert response.status_code == 422
    assert "reference_audio_base64" in response.json()["detail"]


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
    assert r.headers.get("content-type", "").startswith("audio/pcm")
    assert r.headers.get("x-sample-rate") == "24000"
    assert r.headers.get("x-model-license") == "https://coqui.ai/cpml.txt"
    samples = np.frombuffer(r.content, dtype="<i2")
    assert samples.size > 0
    assert float(np.sqrt(np.mean(np.square(samples.astype(np.float64))))) > 32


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
