import asyncio
import io
import json
import math
import os
import time
import wave
from pathlib import Path

import httpx
import numpy as np
import pytest
from aioice import TransportPolicy
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from aiortc.contrib.media import MediaPlayer
from aiortc.mediastreams import MediaStreamError
from av.audio.resampler import AudioResampler

BASE = os.environ["VOICE_REALTIME_SESSION_API_URL"].rstrip("/")
SERVER_TOKEN = os.environ["VOICE_WORKER_AUTH_TOKEN"]
STT_BASE = os.environ["STT_AUDIO_TRANSCRIPTIONS_API_URL"].rstrip("/")
STT_TOKEN = os.environ["STT_AUDIO_TRANSCRIPTIONS_API_KEY"]
TTS_BASE = os.environ["TTS_AUDIO_SPEECH_API_URL"].rstrip("/")
TTS_TOKEN = os.environ["TTS_AUDIO_SPEECH_API_KEY"]
FIXTURES = Path(__file__).parent.parent / "fixtures"
MESSAGE_AUDIO = FIXTURES / "message.wav"
CLIENT_TIMEOUT = httpx.Timeout(connect=2.0, read=30.0, write=5.0, pool=2.0)
VOICE_END_SILENCE_SECONDS = 15.0
UNSET = object()


def _output_rms(samples: np.ndarray) -> float:
    normalized = samples.astype(np.float32)
    if np.issubdtype(samples.dtype, np.floating):
        normalized *= 32767
    return math.sqrt(float(np.mean(np.square(normalized))))


def _client_audio_wav(frames: list[np.ndarray]) -> bytes:
    samples = np.concatenate(frames).astype("<i2", copy=False)
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(24_000)
        audio.writeframes(samples.tobytes())
    return output.getvalue()


def _transcribe_client_audio(audio: bytes, filename: str) -> str:
    response = httpx.post(
        f"{STT_BASE}/v1/audio/transcriptions",
        headers={"Authorization": f"Bearer {STT_TOKEN}"},
        files={"file": (filename, audio, "audio/wav")},
        data={"model": "parakeet_tdt_0_6b_v3", "response_format": "json"},
        timeout=CLIENT_TIMEOUT,
    )
    assert response.status_code == 200, response.text
    text = response.json().get("text")
    assert isinstance(text, str) and text.strip(), "client audio transcript was empty"
    return text.strip()


def _run_async(coroutine):
    return asyncio.run(coroutine)


def _set_relay_only_policy(peer: RTCPeerConnection) -> list:
    # aiortc does not expose aioice's relay policy through RTCConfiguration.
    transports = peer._RTCPeerConnection__iceTransports
    connections = [transport.iceGatherer._connection for transport in transports]
    for connection in connections:
        connection._transport_policy = TransportPolicy.RELAY
    return connections


def _restrict_to_relay_protocols(connections: list) -> None:
    for connection in connections:
        connection._protocols[:] = [
            protocol
            for protocol in connection._protocols
            if protocol.local_candidate.type == "relay"
        ]
        if not any(candidate.type == "relay" for candidate in connection.local_candidates):
            raise AssertionError("ICE gathering produced no TURN relay candidate")


def _relay_only_sdp(sdp: str) -> str:
    lines = sdp.splitlines()
    candidates = [line for line in lines if line.startswith("a=candidate:")]
    relay_candidates = [line for line in candidates if " typ relay " in line]
    if not relay_candidates:
        raise AssertionError("ICE offer contains no TURN relay candidate")
    filtered = [
        line
        for line in lines
        if not line.startswith("a=candidate:") or " typ relay " in line
    ]
    return "\r\n".join(filtered) + "\r\n"


async def _client_secret(client: httpx.AsyncClient, voice: object = UNSET):
    session = {} if voice is UNSET else {"voice": voice}
    response = await client.post(
        f"{BASE}/v1/realtime/client_secrets",
        headers={"Authorization": f"Bearer {SERVER_TOKEN}"},
        json={"session": session},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _start_call(
    voice: object = UNSET,
    audio_path: Path = MESSAGE_AUDIO,
    relay_only: bool = False,
    timings: dict[str, float] | None = None,
    voice_finished: asyncio.Event | None = None,
    received_frames: list[np.ndarray] | None = None,
):
    setup_started = time.perf_counter()
    async with httpx.AsyncClient(timeout=CLIENT_TIMEOUT) as client:
        phase_started = time.perf_counter()
        secret = await _client_secret(client, voice)
        if timings is not None:
            timings["client_secret_ms"] = (time.perf_counter() - phase_started) * 1000
        configuration = RTCConfiguration(
            iceServers=[
                RTCIceServer(
                    urls=server["urls"],
                    username=server.get("username"),
                    credential=server.get("credential"),
                )
                for server in secret["rtc_configuration"]["iceServers"]
            ]
        )
        peer = RTCPeerConnection(configuration=configuration)
        player = MediaPlayer(str(audio_path), format="wav")
        assert player.audio is not None, "audio input could not be sent"
        sender = peer.addTrack(player.audio)
        channel = peer.createDataChannel("text")
        received_audio = asyncio.Event()
        output_rms: list[float] = []
        channel_messages: list[str] = []
        voice_end_timer: asyncio.TimerHandle | None = None
        output_resampler = AudioResampler(format="s16", layout="mono", rate=24_000)

        def capture_frame(frame) -> None:
            if received_frames is None:
                return
            samples = frame.to_ndarray().reshape(-1)
            if _output_rms(samples) > 32:
                received_frames.append(samples.copy())

        @peer.on("connectionstatechange")
        async def connection_state_changed():
            if peer.connectionState == "connected" and timings is not None:
                timings.setdefault("connected_at", time.perf_counter())

        @channel.on("message")
        def receive_message(message):
            if isinstance(message, str):
                channel_messages.append(message)
                print(f"[voice-client] data_channel_payload={message}")

        @peer.on("track")
        async def receive_audio(track):
            nonlocal voice_end_timer
            while True:
                try:
                    frame = await track.recv()
                except MediaStreamError:
                    for output_frame in output_resampler.resample(None):
                        capture_frame(output_frame)
                    return
                rms = _output_rms(frame.to_ndarray())
                output_rms.append(rms)
                for output_frame in output_resampler.resample(frame):
                    capture_frame(output_frame)
                if rms > 32:
                    if timings is not None:
                        timings.setdefault("first_audible_at", time.perf_counter())
                        timings["last_audible_at"] = time.perf_counter()
                        timings["audible_samples"] = timings.get("audible_samples", 0) + frame.to_ndarray().size
                        timings["audible_seconds"] = timings.get("audible_seconds", 0) + frame.samples / frame.sample_rate
                    received_audio.set()
                    if voice_finished is not None:
                        if voice_end_timer is not None:
                            voice_end_timer.cancel()
                        voice_end_timer = asyncio.get_running_loop().call_later(
                            VOICE_END_SILENCE_SECONDS,
                            voice_finished.set,
                        )

        try:
            offer = await peer.createOffer()
            relay_connections = _set_relay_only_policy(peer) if relay_only else []
            phase_started = time.perf_counter()
            await peer.setLocalDescription(offer)
            if relay_only:
                _restrict_to_relay_protocols(relay_connections)
            deadline = asyncio.get_running_loop().time() + 30
            while peer.iceGatheringState != "complete":
                if asyncio.get_running_loop().time() >= deadline:
                    raise TimeoutError("ICE gathering timed out")
                await asyncio.sleep(0.1)
            if timings is not None:
                timings["ice_gathering_ms"] = (time.perf_counter() - phase_started) * 1000
            phase_started = time.perf_counter()
            answer = await client.post(
                f"{BASE}/v1/realtime/calls",
                headers={"Authorization": f"Bearer {secret['value']}"},
                data={
                    "sdp": (
                        _relay_only_sdp(peer.localDescription.sdp)
                        if relay_only
                        else peer.localDescription.sdp
                    )
                },
            )
            assert answer.status_code == 200, answer.text
            assert answer.headers.get("content-type", "").startswith("application/sdp")
            if timings is not None:
                timings["offer_roundtrip_ms"] = (time.perf_counter() - phase_started) * 1000
            phase_started = time.perf_counter()
            await peer.setRemoteDescription(
                RTCSessionDescription(
                    sdp=answer.text, type="answer"
                )
            )
            if timings is not None:
                timings["remote_description_ms"] = (time.perf_counter() - phase_started) * 1000
                timings["setup_total_ms"] = (time.perf_counter() - setup_started) * 1000
            return (
                peer,
                player,
                sender,
                received_audio,
                output_rms,
                channel_messages,
                secret,
            )
        except BaseException:
            await peer.close()
            player.audio.stop()
            raise


async def _wait_for_audio(received_audio: asyncio.Event, messages: list[str]) -> None:
    waiter = asyncio.create_task(received_audio.wait())
    try:
        deadline = asyncio.get_running_loop().time() + 30
        while not waiter.done():
            for message in messages:
                try:
                    event = json.loads(message)
                except ValueError:
                    continue
                if event.get("type") == "error":
                    raise AssertionError(f"realtime turn failed: {event}")
            if asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError("realtime audio response timed out")
            await asyncio.sleep(0.1)
    finally:
        if not waiter.done():
            waiter.cancel()


async def _run_audio_turn(
    voice: object = UNSET,
    audio_path: Path = MESSAGE_AUDIO,
    received_frames: list[np.ndarray] | None = None,
) -> tuple[float, str]:
    peer, player, _, received_audio, output_rms, messages, secret = await _start_call(
        voice, audio_path, received_frames=received_frames
    )
    try:
        await _wait_for_audio(received_audio, messages)
        return max(output_rms, default=0), secret["session"]["voice"]
    finally:
        await peer.close()
        player.audio.stop()


async def _valid_client_secret() -> bool:
    async with httpx.AsyncClient(timeout=CLIENT_TIMEOUT) as client:
        secret = await _client_secret(client)
        now = int(time.time())
    servers = secret["rtc_configuration"].get("iceServers", [])
    urls = [server["urls"] for server in servers]
    urls = [url for group in urls for url in (group if isinstance(group, list) else [group])]

    return (
        secret["value"] != SERVER_TOKEN
        and 0 < secret["expires_at"] - now <= 60
        and any("turn:" in url for url in urls)
    )


def test_client_secrets_with_valid_server_token_returns_ephemeral_token_expiry_and_turn_config():
    assert _run_async(_valid_client_secret())


async def _client_secret_rejects(authorization: str | None) -> bool:
    headers = {} if authorization is None else {"Authorization": authorization}
    async with httpx.AsyncClient(timeout=CLIENT_TIMEOUT) as client:
        response = await client.post(
            f"{BASE}/v1/realtime/client_secrets", headers=headers, json={"session": {}}
        )
    return response.status_code == 401


@pytest.mark.parametrize("authorization", [None, "Bearer invalid"])
def test_client_secrets_with_missing_or_invalid_server_token_returns_401(authorization):
    assert _run_async(_client_secret_rejects(authorization))


async def _call_rejects_missing_and_invalid_tokens() -> bool:
    async with httpx.AsyncClient(timeout=CLIENT_TIMEOUT) as client:
        responses = [
            await client.post(
                f"{BASE}/v1/realtime/calls", headers=headers, data={"sdp": "invalid"}
            )
            for headers in ({}, {"Authorization": "Bearer invalid"})
        ]
    return all(response.status_code == 401 for response in responses)


def test_call_with_missing_or_invalid_session_token_returns_401():
    assert _run_async(_call_rejects_missing_and_invalid_tokens())


async def _call_returns_audio() -> bool:
    timings: dict[str, float] = {}
    voice_finished = asyncio.Event()
    received_frames: list[np.ndarray] = []
    peer, player, _, received_audio, output_rms, messages, _ = await _start_call(
        relay_only=True,
        timings=timings,
        voice_finished=voice_finished,
        received_frames=received_frames,
    )
    try:
        await _wait_for_audio(received_audio, messages)
        await asyncio.wait_for(voice_finished.wait(), timeout=30)
        connected_at = timings.get("connected_at")
        first_audible_at = timings.get("first_audible_at")
        last_audible_at = timings.get("last_audible_at")
        print(
            "[voice-perf] "
            + " ".join(
                f"{key}={value:.1f}"
                for key, value in timings.items()
                if key.endswith("_ms")
            )
            + " connection_to_first_audible_ms="
            + (
                f"{(first_audible_at - connected_at) * 1000:.1f}"
                if connected_at is not None and first_audible_at is not None
                else "unavailable"
            )
            + f" output_rms={max(output_rms, default=0):.2f}"
            + f" audible_audio_seconds={timings.get('audible_samples', 0) / 24_000:.2f}"
            + " connection_to_full_voice_ms="
            + (
                f"{(last_audible_at - connected_at) * 1000:.1f}"
                if connected_at is not None and last_audible_at is not None
                else "unavailable"
            )
            + f" end_confirmed_after_silence_seconds={VOICE_END_SILENCE_SECONDS:.1f}"
        )
        ice_transport = peer.sctp.transport._transport
        selected_pairs = ice_transport._connection._nominated.values()
        relayed = any(
            pair.local_candidate.type == "relay"
            or pair.remote_candidate.type == "relay"
            for pair in selected_pairs
        )
        connected = peer.connectionState == "connected"
        audible_rms = max(output_rms, default=0)
        if not (connected and audible_rms > 32 and relayed):
            pairs = [
                (pair.local_candidate.type, pair.remote_candidate.type)
                for pair in ice_transport._connection._nominated.values()
            ]
            raise AssertionError(
                "valid realtime call failed acceptance: "
                f"connection={peer.connectionState}, "
                f"ice={ice_transport.state}, "
                f"output_rms={audible_rms:.2f}, "
                f"nominated_pairs={pairs}"
            )
        assert received_frames, "client received no non-silent response frames"
        input_transcript = _transcribe_client_audio(MESSAGE_AUDIO.read_bytes(), "fixture-input.wav")
        response_transcript = _transcribe_client_audio(
            _client_audio_wav(received_frames), "client-received-response.wav"
        )
        assert timings.get("audible_seconds", 0) >= 0.5, "received response audio was truncated"
        assert response_transcript.strip(), "received response audio contained no recognizable speech"
        print(f"[voice-client] input_transcript={input_transcript}")
        print(f"[voice-client] received_response_transcript={response_transcript}")
        return True
    finally:
        await peer.close()
        player.audio.stop()


def test_call_with_valid_session_token_returns_audible_audio():
    assert _run_async(_call_returns_audio())


async def _voice_input_returns_audio(voice: object, expected: str) -> bool:
    rms, selected_voice = await _run_audio_turn(voice)
    return selected_voice == expected and rms > 32


@pytest.mark.parametrize(
    ("voice", "expected"),
    [(UNSET, "alloy"), (None, "alloy"), ("alloy", "alloy"), ("GUT", "GUT")],
    ids=["omitted", "null", "alloy", "reference"],
)
def test_turn_with_voice_input_returns_audible_audio(voice, expected):
    assert _run_async(_voice_input_returns_audio(voice, expected))


async def _hungarian_voice_turn_is_transcribed_and_spoken_in_hungarian(
    tmp_path: Path,
) -> bool:
    prompt = "Szia, kérlek, válaszolj magyarul, egy mondatban."
    source = httpx.post(
        f"{TTS_BASE}/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_TOKEN}"},
        json={"model": "xtts-v2", "input": prompt, "voice": "alloy", "response_format": "pcm"},
        timeout=httpx.Timeout(connect=2.0, read=600.0, write=30.0, pool=2.0),
    )
    assert source.status_code == 200, source.text
    assert int(source.headers["x-sample-rate"]) == 24_000
    samples = np.frombuffer(source.content, dtype="<i2")
    assert samples.size and _output_rms(samples) > 32
    input_path = tmp_path / "hungarian-input.wav"
    input_path.write_bytes(_client_audio_wav([samples]))
    input_transcript = _transcribe_client_audio(input_path.read_bytes(), input_path.name)
    assert "magyar" in input_transcript.casefold(), input_transcript

    received_frames: list[np.ndarray] = []
    peer, player, _, received_audio, output_rms, messages, _ = await _start_call(
        "alloy", input_path, received_frames=received_frames
    )
    try:
        await _wait_for_audio(received_audio, messages)
        await asyncio.sleep(2)
        assert max(output_rms, default=0) > 32
        response_transcript = _transcribe_client_audio(
            _client_audio_wav(received_frames), "hungarian-response.wav"
        )
        assert "magyar" in response_transcript.casefold(), response_transcript
        return True
    finally:
        await peer.close()
        player.audio.stop()


def test_hungarian_turn_is_transcribed_and_spoken_in_hungarian(tmp_path):
    assert _run_async(_hungarian_voice_turn_is_transcribed_and_spoken_in_hungarian(tmp_path))


async def _requested_english_reply_is_spoken_in_english(tmp_path: Path) -> bool:
    prompt = "Kérlek, angolul válaszolj: Mi Magyarország fővárosa?"
    source = httpx.post(
        f"{TTS_BASE}/v1/audio/speech",
        headers={"Authorization": f"Bearer {TTS_TOKEN}"},
        json={"model": "xtts-v2", "input": prompt, "voice": "alloy", "response_format": "pcm"},
        timeout=httpx.Timeout(connect=2.0, read=600.0, write=30.0, pool=2.0),
    )
    assert source.status_code == 200, source.text
    samples = np.frombuffer(source.content, dtype="<i2")
    assert samples.size and _output_rms(samples) > 32
    input_path = tmp_path / "hungarian-english-request.wav"
    input_path.write_bytes(_client_audio_wav([samples]))
    input_transcript = _transcribe_client_audio(input_path.read_bytes(), input_path.name)
    assert "magyar" in input_transcript.casefold(), input_transcript

    received_frames: list[np.ndarray] = []
    peer, player, _, received_audio, output_rms, messages, _ = await _start_call(
        "alloy", input_path, received_frames=received_frames
    )
    try:
        await _wait_for_audio(received_audio, messages)
        await asyncio.sleep(2)
        assert max(output_rms, default=0) > 32
        response_transcript = _transcribe_client_audio(
            _client_audio_wav(received_frames), "english-response.wav"
        )
        assert "hungary" in response_transcript.casefold(), response_transcript
        return True
    finally:
        await peer.close()
        player.audio.stop()


def test_hungarian_request_for_english_reply_is_spoken_in_english(tmp_path):
    assert _run_async(_requested_english_reply_is_spoken_in_english(tmp_path))


async def _silent_turn_recovers(tmp_path: Path) -> bool:
    silence_path = tmp_path / "silence.wav"
    with wave.open(str(silence_path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24_000)
        wav.writeframes(bytes(int(24_000 * 3.6 * 2)))

    peer, player, sender, received_audio, output_rms, messages, _ = await _start_call(
        "alloy", silence_path
    )
    valid_player = None
    try:
        deadline = asyncio.get_running_loop().time() + 30
        while asyncio.get_running_loop().time() < deadline:
            if any(
                json.loads(message).get("type") == "error"
                for message in messages
                if message.startswith("{")
            ):
                break
            await asyncio.sleep(0.1)
        else:
            return False

        valid_player = MediaPlayer(str(MESSAGE_AUDIO), format="wav")
        if valid_player.audio is None:
            return False
        sender.replaceTrack(valid_player.audio)
        await asyncio.wait_for(received_audio.wait(), timeout=30)
        return max(output_rms, default=0) > 32
    finally:
        await peer.close()
        player.audio.stop()
        if valid_player and valid_player.audio:
            valid_player.audio.stop()


def test_turn_with_silent_audio_emits_error_and_same_call_recovers(tmp_path):
    assert _run_async(_silent_turn_recovers(tmp_path))


async def _concurrent_turns_return_audio() -> bool:
    results = await asyncio.gather(
        _run_audio_turn("alloy"),
        _run_audio_turn("GUT"),
    )
    return [(voice, rms > 32) for rms, voice in results] == [("alloy", True), ("GUT", True)]


def test_turns_with_two_concurrent_clients_both_return_audible_audio():
    assert _run_async(_concurrent_turns_return_audio())
