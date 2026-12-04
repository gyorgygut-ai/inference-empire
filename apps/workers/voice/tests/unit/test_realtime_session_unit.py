import asyncio
import base64
import io
import json
import threading
import time

import fastrtc.utils as fastrtc_utils
import httpx
import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient
from fastrtc import ReplyOnPause
from fastrtc.utils import Context, current_channel, current_context
from shared.inference_client import InferenceClient, InferenceEndpoint
from shared.worker_voice import (
    MAX_HISTORY_MESSAGES,
    SAMPLE_RATE,
    SYSTEM_MESSAGE,
    TURN_AUDIO_CHUNK_DURATION,
    TURN_SILENCE_ERROR_DURATION,
    SessionTokens,
    build_app,
)

AUTH_TOKEN = "realtime-test-auth-token"


def make_wav(samples: np.ndarray | None = None) -> bytes:
    if samples is None:
        duration = 0.5
        samples = (
            0.2
            * np.sin(
                2 * np.pi * 440 * np.arange(int(SAMPLE_RATE * duration)) / SAMPLE_RATE
            )
        ).astype(np.float32)
    buffer = io.BytesIO()
    sf.write(buffer, samples, SAMPLE_RATE, format="WAV", subtype="PCM_16")
    return buffer.getvalue()


class StubInferenceClient:
    def __init__(self) -> None:
        self.fail_stage: str | None = None
        self.transcriptions = 0
        self.transcription_durations: list[float] = []
        self.messages: list[list[dict[str, str]]] = []
        self.speech_requests: list[tuple[str, str, bytes | None]] = []
        self.stream_started = threading.Event()
        self.stream_finished = threading.Event()
        self.release_stream = threading.Event()
        self.transcription_started = threading.Event()
        self.release_transcription = threading.Event()
        self.release_stream.set()
        self.release_transcription.set()

    def transcribe(self, audio: bytes, filename: str) -> str:
        self.transcription_started.set()
        self.release_transcription.wait()
        self.transcriptions += 1
        samples, sample_rate = sf.read(io.BytesIO(audio), dtype="float32")
        assert sample_rate == SAMPLE_RATE
        assert samples.ndim == 1
        self.transcription_durations.append(len(samples) / sample_rate)
        if self.fail_stage == "stt":
            raise RuntimeError("stub transcription failure")
        return "fixture transcript"

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.messages.append(messages)
        if self.fail_stage == "llm":
            raise RuntimeError("stub completion failure")
        return "fixture reply"

    def stream_complete(self, messages: list[dict[str, str]]):
        self.messages.append(messages)
        if self.fail_stage == "llm":
            raise RuntimeError("stub completion failure")
        yield "fixture reply"

    def speak(
        self,
        text: str,
        voice: str,
        reference_audio: bytes | None = None,
    ) -> tuple[bytes, int]:
        self.speech_requests.append((text, voice, reference_audio))
        if self.fail_stage == "tts":
            raise RuntimeError("stub speech failure")
        return make_wav(), SAMPLE_RATE

    def stream_speak(
        self,
        text: str,
        voice: str,
        reference_audio: bytes | None = None,
    ):
        self.speech_requests.append((text, voice, reference_audio))
        if self.fail_stage == "tts":
            raise RuntimeError("stub speech failure")
        self.stream_started.set()
        yield np.array([5000, -5000], dtype=np.int16)
        self.release_stream.wait(timeout=2)
        self.stream_finished.set()
        yield np.array([3000, -3000], dtype=np.int16)


class StubDataChannel:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def send(self, message: str) -> None:
        self.messages.append(message)


async def stub_turn_credentials() -> dict[str, object]:
    return {
        "iceServers": [
            {
                "urls": ["turn:stub.example.com:3478"],
                "username": "stub-user",
                "credential": "stub-credential",
                "credentialType": None,
            },
            {
                "urls": ["stun:stub.example.com:3478"],
                "username": None,
                "credential": None,
                "credentialType": None,
            },
        ]
    }


@pytest.fixture
def worker():
    inference = StubInferenceClient()
    app = build_app(
        inference_client=inference,
        client_secret_auth_token=AUTH_TOKEN,
        turn_credentials_provider=stub_turn_credentials,
    )
    with TestClient(app) as client:
        yield client, app, inference


def test_authentication_and_ephemeral_session(worker):
    client, _, _ = worker
    missing = client.post("/v1/realtime/client_secrets", json={"session": {}})
    invalid = client.post(
        "/v1/realtime/client_secrets",
        headers={"Authorization": "Bearer invalid"},
        json={"session": {}},
    )
    assert missing.status_code == invalid.status_code == 401

    response = client.post(
        "/v1/realtime/client_secrets",
        headers={"Authorization": f"Bearer {AUTH_TOKEN}"},
        json={"session": {}},
    )
    assert response.status_code == 200
    result = response.json()
    assert result["expires_at"] - int(time.time()) in (59, 60)
    assert result["session"]["voice"] == "alloy"
    assert result["rtc_configuration"]["iceServers"][0]["urls"][0].startswith("turn:")
    assert "credentialType" not in result["rtc_configuration"]["iceServers"][0]
    assert result["rtc_configuration"]["iceServers"][1] == {
        "urls": ["stun:stub.example.com:3478"]
    }
    rejected_call = client.post(
        "/v1/realtime/calls",
        headers={"Authorization": "Bearer invalid"},
        data={"sdp": "invalid"},
    )
    assert rejected_call.status_code == 401


def test_browser_offer_preflight_allows_authenticated_cross_origin_post(worker):
    client, _, _ = worker
    response = client.options(
        "/v1/realtime/calls",
        headers={
            "Origin": "http://localhost:3051",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"
    assert "POST" in response.headers["access-control-allow-methods"]
    assert "authorization" in response.headers["access-control-allow-headers"].lower()


def test_authenticated_calls_delegate_offer_to_fastrtc_stream(worker, monkeypatch):
    client, app, _ = worker
    secret_response = client.post(
        "/v1/realtime/client_secrets",
        headers={"Authorization": f"Bearer {AUTH_TOKEN}"},
        json={"session": {}},
    )
    token = secret_response.json()["value"]
    calls = []

    async def offer(body):
        calls.append(body)
        return {"sdp": "v=0\\r\\n", "type": "answer"}

    monkeypatch.setattr(app.state.stream, "offer", offer)
    response = client.post(
        "/v1/realtime/calls",
        headers={"Authorization": f"Bearer {token}"},
        data={"sdp": "offer-sdp"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/sdp")
    assert response.text == "v=0\\r\\n"
    assert len(calls) == 1 and calls[0].sdp == "offer-sdp"
    assert {
        (route.path, method)
        for route in app.routes
        for method in getattr(route, "methods", set())
        if route.path.startswith("/v1/realtime/")
    } == {
        ("/v1/realtime/client_secrets", "POST"),
        ("/v1/realtime/calls", "POST"),
    }


def test_secret_huggingface_token_authenticates_hub_and_turn(monkeypatch):
    token = "hf-sentinel"
    calls: dict[str, object] = {}
    monkeypatch.setenv("SECRET_HUGGINGFACE_TOKEN", token)

    def login(*, token: str, add_to_git_credential: bool) -> None:
        calls["login"] = (token, add_to_git_credential)

    async def turn_credentials(*, hf_token: str, ttl: int) -> dict[str, object]:
        calls["turn"] = (hf_token, ttl)
        return await stub_turn_credentials()

    monkeypatch.setattr("huggingface_hub.login", login)
    monkeypatch.setattr("fastrtc.get_cloudflare_turn_credentials_async", turn_credentials)
    app = build_app(
        inference_client=StubInferenceClient(),
        client_secret_auth_token=AUTH_TOKEN,
    )

    with TestClient(app) as client:
        response = client.post(
            "/v1/realtime/client_secrets",
            headers={"Authorization": f"Bearer {AUTH_TOKEN}"},
            json={"session": {}},
        )

    assert response.status_code == 200
    assert calls["login"] == (token, False)
    assert calls["turn"] == (token, 600)


@pytest.mark.parametrize("requested_voice", [None, "alloy"])
def test_client_secret_normalizes_default_voice(worker, requested_voice):
    client, _, _ = worker
    response = client.post(
        "/v1/realtime/client_secrets",
        headers={"Authorization": f"Bearer {AUTH_TOKEN}"},
        json={"session": {"voice": requested_voice}},
    )
    assert response.status_code == 200
    assert response.json()["session"]["voice"] == "alloy"


def test_reference_voice_is_resolved_from_persona_assets(worker, monkeypatch, tmp_path):
    import shared.worker_voice as worker_voice

    persona_dir = tmp_path / "orracle"
    persona_dir.mkdir()
    reference_audio = make_wav()
    (persona_dir / "reference.wav").write_bytes(reference_audio)
    (persona_dir / "voice-prompt.md").write_text("Use the GUT persona.", encoding="utf-8")
    (persona_dir / "manifest.json").write_text(
        json.dumps({"score": 0.7}),
        encoding="utf-8",
    )
    monkeypatch.setattr(worker_voice, "REFERENCE_VOICES_DIR", tmp_path)

    assert worker_voice.resolve_voice("GUT") == worker_voice.ResolvedVoice(
        "GUT",
        f"Use the GUT persona.\n\n{worker_voice.VOICE_RESPONSE_INSTRUCTIONS}",
        reference_audio,
    )


def test_missing_reference_voice_falls_back_to_alloy(worker, monkeypatch, tmp_path):
    import shared.worker_voice as worker_voice

    monkeypatch.setattr(worker_voice, "REFERENCE_VOICES_DIR", tmp_path)
    assert worker_voice.resolve_voice("GUT") == worker_voice.ResolvedVoice(
        "alloy", worker_voice.VOICE_RESPONSE_INSTRUCTIONS
    )


def test_contract_voices_match_reference_assets():
    from pathlib import Path

    import shared.worker_voice as worker_voice

    schema_path = (
        Path(__file__).parents[5]
        / "packages"
        / "schemas"
        / "workers"
        / "voice.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    voices = schema["x-voice-catalog"]

    assert voices[0]["id"] == worker_voice.DEFAULT_VOICE
    for voice in voices:
        if voice["id"] == worker_voice.DEFAULT_VOICE:
            continue
        persona_dir = worker_voice.REFERENCE_VOICES_DIR / voice["id"]
        assert all(
            (persona_dir / filename).is_file()
            for filename in ("reference.wav", "manifest.json", "voice-prompt.md")
        )
        resolved = worker_voice.resolve_voice(voice["id"])
        assert worker_voice.VOICE_RESPONSE_INSTRUCTIONS in resolved.system_message


def test_run_turn_forwards_selected_reference_to_tts(worker, monkeypatch, tmp_path):
    import shared.worker_voice as worker_voice

    persona_dir = tmp_path / "orracle"
    persona_dir.mkdir()
    reference_audio = make_wav()
    (persona_dir / "reference.wav").write_bytes(reference_audio)
    (persona_dir / "voice-prompt.md").write_text("GUT persona", encoding="utf-8")
    (persona_dir / "manifest.json").write_text(
        json.dumps({"score": None}),
        encoding="utf-8",
    )
    monkeypatch.setattr(worker_voice, "REFERENCE_VOICES_DIR", tmp_path)
    voice_config = worker_voice.resolve_voice("GUT")
    _, _, inference = worker

    transcript, reply = worker_voice.run_turn(
        np.full(SAMPLE_RATE // 2, 5_000, dtype=np.int16),
        SAMPLE_RATE,
        inference,
        [{"role": "system", "content": voice_config.system_message}],
    )
    list(
        inference.stream_speak(
            reply,
            voice_config.name,
            voice_config.reference_audio,
        )
    )

    assert transcript == "fixture transcript"
    assert inference.speech_requests[-1][1:] == (
        "GUT",
        reference_audio,
    )


def test_transcribe_turn_pads_short_audio_before_stt(worker):
    import shared.worker_voice as worker_voice

    _, _, inference = worker
    audio = np.full(SAMPLE_RATE // 4, 5_000, dtype=np.int16)

    assert worker_voice.transcribe_turn(audio, SAMPLE_RATE, inference) == "fixture transcript"
    assert inference.transcription_durations == [1.0]


def test_session_tokens_expire(monkeypatch):
    now = 1_000.0
    monkeypatch.setattr("shared.worker_voice.time.time", lambda: now)
    tokens = SessionTokens()
    token, expires_at = tokens.create()
    assert expires_at == 1_060
    assert tokens.validate(token)
    monkeypatch.setattr("shared.worker_voice.time.time", lambda: 1_060.0)
    assert not tokens.validate(token)


def test_session_tokens_prune_expired_entries_when_creating(monkeypatch):
    now = 1_000.0
    monkeypatch.setattr("shared.worker_voice.time.time", lambda: now)
    tokens = SessionTokens()
    expired_token, _ = tokens.create()

    now = 1_060.0
    new_token, _ = tokens.create()

    assert expired_token not in tokens._tokens
    assert tokens.validate(new_token)


def test_session_tokens_retain_effective_voice():
    tokens = SessionTokens()
    token, _ = tokens.create("alloy")
    assert tokens.voice(token) == "alloy"


def process_turn(app, session_id: str, samples: np.ndarray, channel: StubDataChannel):
    async def run():
        context_token = current_context.set(Context(webrtc_id=session_id))
        channel_token = current_channel.set(channel)
        try:
            return [
                item
                async for item in app.state.turn_handler((SAMPLE_RATE, samples))
            ]
        finally:
            await asyncio.sleep(0.01)
            current_channel.reset(channel_token)
            current_context.reset(context_token)

    return asyncio.run(run())


def test_build_app_handler_audio_history_failure_and_cleanup(worker):
    _, app, inference = worker
    handler = app.state.stream.event_handler
    assert isinstance(handler, ReplyOnPause)
    assert app.state.stream.concurrency_limit == 2
    assert handler.can_interrupt is False
    silence = np.zeros(int(SAMPLE_RATE * TURN_AUDIO_CHUNK_DURATION), dtype=np.int16)
    assert handler.determine_pause(silence, SAMPLE_RATE, handler.state.new())
    samples = np.full(SAMPLE_RATE // 2, 5_000, dtype=np.int16)
    channel = StubDataChannel()

    result = process_turn(app, "session-a", samples, channel)
    assert len(result) == 2
    assert all(output_rate == SAMPLE_RATE for output_rate, _ in result)
    assert all(output_audio.dtype == np.int16 for _, output_audio in result)
    assert all(output_audio.ndim == 2 and output_audio.shape[0] == 1 for _, output_audio in result)
    output_audio = np.concatenate([audio for _, audio in result], axis=1)
    output_rms = float(np.sqrt(np.mean(np.square(output_audio.astype(np.float32)))))
    assert output_rms > 32
    assert inference.messages[-1][-1] == {
        "role": "user",
        "content": "fixture transcript",
    }
    assert inference.speech_requests[-1][1:] == ("alloy", None)

    process_turn(app, "session-b", samples, channel)
    second_session_history = inference.messages[-1]
    assert [message["role"] for message in second_session_history] == ["system", "user"]
    assert all("fixture reply" not in message["content"] for message in second_session_history)

    for _ in range(MAX_HISTORY_MESSAGES):
        process_turn(app, "session-a", samples, channel)
    bounded_history = app.state.histories.get("session-a")
    assert bounded_history[0]["role"] == "system"
    assert len(bounded_history) <= MAX_HISTORY_MESSAGES + 1

    app.state.stream.clean_up("session-a")
    assert app.state.histories.get("session-a") == [
        {"role": "system", "content": SYSTEM_MESSAGE}
    ]


def test_handler_emits_audio_before_tts_generation_finishes(worker):
    _, app, inference = worker
    samples = np.full(SAMPLE_RATE // 2, 5_000, dtype=np.int16)
    inference.stream_started.clear()
    inference.stream_finished.clear()
    inference.release_stream.clear()

    async def run():
        context_token = current_context.set(Context(webrtc_id="stream-session"))
        channel = StubDataChannel()
        channel_token = current_channel.set(channel)
        try:
            handler = app.state.turn_handler((SAMPLE_RATE, samples))
            first_rate, first_audio = await anext(handler)
            assert first_rate == SAMPLE_RATE
            assert first_audio.dtype == np.int16
            assert first_audio.shape == (1, 2)
            assert inference.stream_started.is_set()
            assert not inference.stream_finished.is_set()
            inference.release_stream.set()
            remaining = [chunk async for chunk in handler]
            assert len(remaining) == 1
        finally:
            current_channel.reset(channel_token)
            current_context.reset(context_token)

    asyncio.run(run())


def test_handler_delivers_every_tts_chunk_in_order(worker):
    _, app, inference = worker
    expected = [
        np.array([4_000, -4_000], dtype=np.int16),
        np.array([6_000, -6_000], dtype=np.int16),
        np.array([8_000, -8_000], dtype=np.int16),
    ]

    def stream_speak(text, voice, reference_audio=None):
        inference.speech_requests.append((text, voice, reference_audio))
        yield from expected

    inference.stream_speak = stream_speak
    frames = process_turn(
        app,
        "complete-audio-session",
        np.full(SAMPLE_RATE // 2, 5_000, dtype=np.int16),
        StubDataChannel(),
    )
    actual = np.concatenate([audio.reshape(-1) for _, audio in frames])

    np.testing.assert_array_equal(actual, np.concatenate(expected))
    assert actual.size == sum(chunk.size for chunk in expected)


def test_handler_starts_tts_before_llm_stream_finishes(worker, monkeypatch):
    _, app, inference = worker
    llm_started = threading.Event()
    release_llm = threading.Event()
    tts_started = threading.Event()

    def stream_complete(messages):
        llm_started.set()
        yield "First sentence."
        release_llm.wait(timeout=2)
        yield " Second sentence."

    def stream_speak(text, voice, reference_audio=None):
        del reference_audio
        tts_started.set()
        yield np.array([5000, -5000], dtype=np.int16)

    inference.stream_complete = stream_complete
    inference.stream_speak = stream_speak
    samples = np.full(SAMPLE_RATE // 2, 5_000, dtype=np.int16)

    async def run():
        context_token = current_context.set(Context(webrtc_id="llm-tts-stream-session"))
        channel_token = current_channel.set(StubDataChannel())
        handler = app.state.turn_handler((SAMPLE_RATE, samples))
        first_frame = asyncio.create_task(anext(handler))
        try:
            await asyncio.wait_for(asyncio.to_thread(llm_started.wait), timeout=1)
            assert await asyncio.wait_for(asyncio.to_thread(tts_started.wait), timeout=1)
            assert not release_llm.is_set()
            rate, audio = await asyncio.wait_for(first_frame, timeout=1)
            assert rate == SAMPLE_RATE and audio.dtype == np.int16
            release_llm.set()
            chunks = [frame async for frame in handler]
            assert chunks
        finally:
            release_llm.set()
            await handler.aclose()
            current_channel.reset(channel_token)
            current_context.reset(context_token)

    asyncio.run(run())


def test_handler_speech_during_reply_does_not_interrupt_audio(worker, monkeypatch):
    _, app, inference = worker
    handler = app.state.stream.event_handler
    inference.stream_started.clear()
    inference.stream_finished.clear()
    inference.release_stream.clear()
    samples = np.full(SAMPLE_RATE // 2, 5_000, dtype=np.int16)
    async def run():
        loop = asyncio.get_running_loop()
        handler._loop = loop
        context_token = current_context.set(Context(webrtc_id="barge-in-session"))
        channel_token = current_channel.set(StubDataChannel())
        reply = app.state.turn_handler((SAMPLE_RATE, samples))
        handler.generator = reply
        handler.state.responding = True
        monkeypatch.setattr(handler, "determine_pause", lambda *_: True)
        monkeypatch.setattr(handler, "_clear_queue", lambda: None)
        try:
            rate, audio = await asyncio.wait_for(anext(reply), timeout=1)
            assert rate == SAMPLE_RATE and audio.dtype == np.int16
            assert inference.stream_started.wait(timeout=1)
            await asyncio.to_thread(handler.receive, (SAMPLE_RATE, samples))
            assert not inference.stream_finished.is_set()
            inference.release_stream.set()
            remaining = [frame async for frame in reply]
            assert len(remaining) == 1
            assert inference.stream_finished.is_set()
        finally:
            inference.release_stream.set()
            await reply.aclose()
            current_channel.reset(channel_token)
            current_context.reset(context_token)

    asyncio.run(run())

    next_turn = process_turn(
        app, "barge-in-session", samples, StubDataChannel()
    )
    assert next_turn
    assert len(inference.speech_requests) == 2
    assert [message["role"] for message in app.state.histories.get("barge-in-session")] == [
        "system",
        "user",
        "assistant",
        "user",
        "assistant",
    ]


def test_handler_yields_heartbeat_while_inference_is_pending(worker, monkeypatch):
    _, app, inference = worker
    monkeypatch.setattr("shared.worker_voice.TURN_HEARTBEAT_SECONDS", 0.01)
    inference.release_transcription.clear()
    samples = np.full(SAMPLE_RATE // 2, 5_000, dtype=np.int16)

    async def run():
        context_token = current_context.set(Context(webrtc_id="heartbeat-session"))
        channel_token = current_channel.set(StubDataChannel())
        handler = app.state.turn_handler((SAMPLE_RATE, samples))
        try:
            frame = await asyncio.wait_for(anext(handler), timeout=1)
            inference.release_transcription.set()
            await asyncio.wait_for(anext(handler), timeout=1)
            return frame
        finally:
            await handler.aclose()
            inference.release_transcription.set()
            current_channel.reset(channel_token)
            current_context.reset(context_token)

    sample_rate, silence = asyncio.run(run())

    assert sample_rate == SAMPLE_RATE and silence.dtype == np.int16 and not silence.any()


def test_player_worker_decode_does_not_retry_an_inflight_emit():
    active_calls = 0
    max_active_calls = 0
    call_lock = threading.Lock()
    quit_event = asyncio.Event()
    queue = asyncio.Queue()
    def emit():
        nonlocal active_calls, max_active_calls
        with call_lock:
            active_calls += 1
            max_active_calls = max(max_active_calls, active_calls)
        try:
            time.sleep(0.05)
            return SAMPLE_RATE, np.ones((1, 480), dtype=np.int16)
        finally:
            with call_lock:
                active_calls -= 1

    async def run():
        loop = asyncio.get_running_loop()

        def next_frame():
            return loop.run_in_executor(None, emit)

        decoder = asyncio.create_task(
            fastrtc_utils.player_worker_decode(
                next_frame,
                queue,
                quit_event,
                channel=None,
                set_additional_outputs=None,
                sample_rate=SAMPLE_RATE,
                frame_size=480,
            )
        )
        try:
            frame = await asyncio.wait_for(queue.get(), timeout=1)
            quit_event.set()
            await decoder
            return frame
        finally:
            quit_event.set()
            if not decoder.done():
                decoder.cancel()
                await asyncio.gather(decoder, return_exceptions=True)

    frame = asyncio.run(run())

    assert max_active_calls == 1 and frame.samples == 480


@pytest.mark.parametrize("stage", ["stt", "llm", "tts"])
def test_each_inference_failure_emits_stage_error(worker, stage, caplog):
    _, app, inference = worker
    inference.fail_stage = stage
    channel = StubDataChannel()
    samples = np.full(SAMPLE_RATE // 2, 5_000, dtype=np.int16)

    assert process_turn(app, "session", samples, channel) == []
    event = json.loads(channel.messages[-1])
    assert event == {"type": "error", "message": f"{stage} failed"}
    assert f"stage={stage}" in caplog.text
    if stage == "tts":
        assert "stub speech failure" in caplog.text


def test_invalid_audio_emits_turn_error_and_session_recovers(worker):
    _, app, inference = worker
    channel = StubDataChannel()
    silent = np.zeros(SAMPLE_RATE // 2, dtype=np.int16)
    assert process_turn(app, "session", silent, channel) == []
    assert not channel.messages
    continued_silence = np.zeros(
        int(SAMPLE_RATE * (TURN_SILENCE_ERROR_DURATION - 0.5)), dtype=np.int16
    )
    assert process_turn(app, "session", continued_silence, channel) == []
    assert inference.transcriptions == 0
    assert json.loads(channel.messages[-1]) == {
        "type": "error",
        "message": "stt failed",
    }

    audible = np.full(SAMPLE_RATE // 2, 5_000, dtype=np.int16)
    assert process_turn(app, "session", audible, channel)
    assert inference.transcriptions == 1


def test_stt_422_error_is_reported_and_session_recovers(worker):
    _, app, inference = worker
    original_transcribe = inference.transcribe
    attempts = 0

    def reject_once(audio, filename):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("STT endpoint returned HTTP 422")
        return original_transcribe(audio, filename)

    inference.transcribe = reject_once
    channel = StubDataChannel()
    audible = np.full(SAMPLE_RATE // 2, 5_000, dtype=np.int16)

    assert process_turn(app, "stt-recovery-session", audible, channel) == []
    assert json.loads(channel.messages[-1]) == {
        "type": "error",
        "message": "stt failed",
    }
    recovered_audio = process_turn(app, "stt-recovery-session", audible, channel)

    assert recovered_audio
    assert attempts == 2
    assert inference.speech_requests


def test_inference_client_sends_history_to_llm():
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.extensions["timeout"]["read"] == 120.0
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "fixture reply"}}]},
        )

    endpoint = InferenceEndpoint(
        "http://127.0.0.1:3100", "router-key", "openai/gpt-oss-20b", 256
    )
    client = InferenceClient(
        endpoint, endpoint, endpoint, transport=httpx.MockTransport(respond)
    )
    history = [
        {"role": "system", "content": "system prompt"},
        {"role": "user", "content": "previous turn"},
        {"role": "assistant", "content": "previous reply"},
    ]

    assert client.complete(history) == "fixture reply"
    assert json.loads(requests[0].content)["messages"] == history
    assert json.loads(requests[0].content) == {
        "model": "openai/gpt-oss-20b",
        "messages": history,
        "temperature": 0.7,
        "max_completion_tokens": 256,
        "reasoning_effort": "low",
        "include_reasoning": False,
    }
    assert str(requests[0].url) == "http://127.0.0.1:3100/v1/chat/completions"
    assert requests[0].headers["authorization"] == "Bearer router-key"


def test_inference_client_reads_router_settings_from_environment(monkeypatch):
    monkeypatch.setenv("STT_AUDIO_TRANSCRIPTIONS_API_URL", "https://stt.example")
    monkeypatch.setenv("STT_AUDIO_TRANSCRIPTIONS_API_KEY", "stt-key")
    monkeypatch.setenv("LLM_CHAT_COMPLETIONS_API_URL", "http://127.0.0.1:3100")
    monkeypatch.setenv("LLM_CHAT_COMPLETIONS_API_KEY", "router-key")
    monkeypatch.setenv("LLM_CHAT_COMPLETIONS_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setenv("LLM_CHAT_COMPLETIONS_MAX_TOKENS", "256")
    monkeypatch.setenv("TTS_AUDIO_SPEECH_API_URL", "https://tts.example")
    monkeypatch.setenv("TTS_AUDIO_SPEECH_API_KEY", "tts-key")

    client = InferenceClient.from_env()

    assert client.stt == InferenceEndpoint(
        "https://stt.example", "stt-key", "parakeet_tdt_0_6b_v3", 256
    )
    assert client.llm == InferenceEndpoint(
        "http://127.0.0.1:3100", "router-key", "openai/gpt-oss-20b", 256
    )


def test_inference_client_sends_configured_stt_model():
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"text": "fixture transcript"})

    stt = InferenceEndpoint(
        "https://stt.example", "stt-key", "parakeet_tdt_0_6b_v3"
    )
    other = InferenceEndpoint("https://other.example", "other-key")
    client = InferenceClient(
        stt, other, other, transport=httpx.MockTransport(respond)
    )

    assert client.transcribe(make_wav(), "fixture.wav") == "fixture transcript"
    model_part = requests[0].content.split(b'name="model"\r\n\r\n', 1)[1]
    assert model_part.split(b"\r\n", 1)[0] == b"parakeet_tdt_0_6b_v3"


def test_inference_client_streams_llm_content_events():
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(
                'data: {"choices":[{"delta":{"content":"first "}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"sentence."}}]}\n\n'
                "data: [DONE]\n\n"
            ),
        )

    endpoint = InferenceEndpoint(
        "http://127.0.0.1:3100", "router-key", "openai/gpt-oss-20b", 256
    )
    client = InferenceClient(
        endpoint, endpoint, endpoint, transport=httpx.MockTransport(respond)
    )

    assert list(client.stream_complete([{"role": "user", "content": "hello"}])) == [
        "first ",
        "sentence.",
    ]
    assert requests[0].url.path == "/v1/chat/completions"
    assert requests[0].headers["authorization"] == "Bearer router-key"
    payload = json.loads(requests[0].content)
    assert payload["stream"] is True
    assert payload["model"] == "openai/gpt-oss-20b"
    assert payload["temperature"] == 0.7
    assert payload["max_completion_tokens"] == 256
    assert payload["reasoning_effort"] == "low"
    assert payload["include_reasoning"] is False


def test_inference_client_streams_with_tts_read_timeout():
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.extensions["timeout"]["read"] == 120.0
        return httpx.Response(
            200,
            headers={"x-sample-rate": str(SAMPLE_RATE)},
            content=np.array([8192, -8192], dtype="<i2").tobytes(),
        )

    endpoint = InferenceEndpoint("https://worker.example", "test-key")
    client = InferenceClient(
        endpoint, endpoint, endpoint, transport=httpx.MockTransport(respond)
    )

    chunks = list(client.stream_speak("reply", "alloy"))

    assert len(chunks) == 1


def test_inference_client_yields_pcm_chunks_before_tts_stream_finishes():
    requests: list[httpx.Request] = []

    class ChunkedPcmStream(httpx.SyncByteStream):
        finished = False

        def __iter__(self):
            yield np.array([8192], dtype="<i2").tobytes() + b"\x00"
            self.finished = True
            yield np.array([-8192, 16384], dtype="<i2").tobytes()[1:]

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"x-sample-rate": str(SAMPLE_RATE)},
            stream=stream,
        )

    stream = ChunkedPcmStream()
    endpoint = InferenceEndpoint("https://worker.example", "test-key")
    client = InferenceClient(
        endpoint,
        endpoint,
        endpoint,
        transport=httpx.MockTransport(respond),
    )

    chunks = client.stream_speak("reply", "alloy")

    np.testing.assert_array_equal(next(chunks), np.array([8192], dtype=np.int16))
    assert not stream.finished
    np.testing.assert_array_equal(
        next(chunks), np.array([-8192, 16384], dtype=np.int16)
    )
    assert stream.finished
    with pytest.raises(StopIteration):
        next(chunks)
    assert requests[0].url.path == "/v1/audio/speech"
    assert requests[0].headers["authorization"] == "Bearer test-key"
    assert requests[0].headers["x-voice-trace-id"] == "-"
    request_payload = json.loads(requests[0].content)
    assert request_payload["input"] == "reply"
    assert request_payload["response_format"] == "pcm"


def test_inference_client_sends_persona_reference_wav():
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"x-sample-rate": str(SAMPLE_RATE)},
            content=np.array([8192, -8192], dtype="<i2").tobytes(),
        )

    endpoint = InferenceEndpoint("https://worker.example", "test-key")
    client = InferenceClient(
        endpoint,
        endpoint,
        endpoint,
        transport=httpx.MockTransport(respond),
    )
    reference_audio = make_wav()

    list(client.stream_speak("reply", "GUT", reference_audio))

    payload = json.loads(requests[0].content)
    assert payload["reference_audio_base64"] == base64.b64encode(reference_audio).decode(
        "ascii"
    )
    assert "conditioning_base64" not in payload
    assert "settings" not in payload
    assert requests[0].url.path == "/v1/audio/speech"
