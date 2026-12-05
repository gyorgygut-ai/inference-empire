from __future__ import annotations

import asyncio
import json
import os
from fractions import Fraction

import av
import httpx
import numpy as np
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import AudioFrame, AudioStreamTrack, MediaStreamError
from fastapi import HTTPException

WORKER_URL = os.getenv("WORKER_URL", "http://localhost:8000")
SAMPLE_RATE = 24_000


async def initiate_session(trusted_token: str) -> dict:
    """Get ephemeral session token from voice worker."""
    async with httpx.AsyncClient() as client:
        url = WORKER_URL + "/v1/realtime/client_secrets"
        headers = {
            "Authorization": f"Bearer {trusted_token}",
            "Content-Type": "application/json",
        }
        response = await client.post(url, json={}, headers=headers)
        response.raise_for_status()
        return response.json()


async def establish_call(ephemeral_token: str, sdp_offer: str, trace_id: str | None = None) -> str:
    """Establish WebRTC call with ephemeral token and SDP offer.

    Mirrors browser FormData POST. The worker responds with raw SDP.
    """
    import uuid

    resolved_trace_id = trace_id or str(uuid.uuid4())
    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=45.0)) as client:
        url = WORKER_URL + "/v1/realtime/calls"
        headers = {
            "Authorization": f"Bearer {ephemeral_token}",
            "X-Voice-Trace-Id": resolved_trace_id,
        }
        files = {"sdp": (None, sdp_offer)}
        response = await client.post(url, headers=headers, files=files)
        if response.status_code == 401:
            raise HTTPException(status_code=401, detail="Invalid or expired session token")
        if response.status_code == 422:
            raise HTTPException(status_code=422, detail="sdp is required")
        response.raise_for_status()
        text = response.text
        if not text or not text.strip():
            raise RuntimeError("Voice worker returned an empty WebRTC answer")
        return text


def create_silent_audio(duration_ms: int = 1000) -> bytes:
    """Create silent PCM int16 audio bytes at 24kHz mono."""
    sample_rate = SAMPLE_RATE
    samples = int(sample_rate * duration_ms / 1000)
    return np.zeros(samples, dtype=np.int16).tobytes()


class _PCMAudioTrack(AudioStreamTrack):
    """Absolute-clock PCM track at 24kHz mono, then silence."""

    kind = "audio"
    RATE = 24_000
    FRAME = 480

    def __init__(self, samples_24k: np.ndarray):
        super().__init__()
        mono = np.asarray(samples_24k, dtype=np.int16).reshape(-1)
        if mono.size == 0:
            raise ValueError("speech fixture is empty or silent")
        if float(np.max(np.abs(mono.astype(np.float32)))) < 500:
            raise ValueError("speech fixture is empty or silent")
        self.audio = np.concatenate([mono, np.zeros(self.RATE, dtype=np.int16)])
        self.offset = 0
        self.pts = 0
        self._started: float | None = None

    async def recv(self) -> AudioFrame:
        import time as _time

        if self.offset >= len(self.audio):
            self.stop()
            raise MediaStreamError

        if self._started is None:
            self._started = _time.monotonic()

        chunk = np.zeros(self.FRAME, dtype=np.int16)
        end = min(self.FRAME, len(self.audio) - self.offset)
        if end > 0:
            chunk[:end] = self.audio[self.offset : self.offset + end]
            self.offset += end
        self.pts += self.FRAME
        delay = self._started + self.pts / self.RATE - _time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        frame = AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = self.RATE
        frame.pts = self.pts - self.FRAME
        frame.time_base = Fraction(1, self.RATE)
        return frame


class _InterruptAudioTrack(AudioStreamTrack):
    """Play first utterance, wait for a reply to become audible, then play second."""

    kind = "audio"
    RATE = 24_000
    FRAME = 480
    TAIL_SAMPLES = 24_000 // 2

    def __init__(
        self,
        first: np.ndarray,
        second: np.ndarray,
        reply_audible: asyncio.Event,
        wait_timeout: float = 20.0,
    ):
        super().__init__()
        self._first = np.asarray(first, dtype=np.int16).reshape(-1)
        self._second = np.asarray(second, dtype=np.int16).reshape(-1)
        if self._first.size == 0 or self._second.size == 0:
            raise ValueError("interrupt utterances must contain audio")
        self._reply_audible = reply_audible
        self._wait_timeout = wait_timeout
        self._phase = "first"
        self._first_offset = 0
        self._second_offset = 0
        self._tail = 0
        self._wait_started = 0.0
        self._pts = 0
        self._started: float | None = None
        self.second_injected_at: float | None = None

    async def recv(self) -> AudioFrame:
        import time as _time

        if self._started is None:
            self._started = _time.monotonic()

        chunk = np.zeros(self.FRAME, dtype=np.int16)
        if self._phase == "first":
            end = min(self.FRAME, self._first.size - self._first_offset)
            if end > 0:
                chunk[:end] = self._first[self._first_offset : self._first_offset + end]
                self._first_offset += end
            if self._first_offset >= self._first.size:
                self._phase = "first_tail"
                self._tail = self.TAIL_SAMPLES
        elif self._phase == "first_tail":
            self._tail -= min(self.FRAME, self._tail)
            if self._tail <= 0:
                self._phase = "wait"
                self._wait_started = _time.monotonic()
        elif self._phase == "wait":
            if (
                self._reply_audible.is_set()
                or (_time.monotonic() - self._wait_started) >= self._wait_timeout
            ):
                self._phase = "second"
                self.second_injected_at = _time.monotonic()
        elif self._phase == "second":
            end = min(self.FRAME, self._second.size - self._second_offset)
            if end > 0:
                chunk[:end] = self._second[self._second_offset : self._second_offset + end]
                self._second_offset += end
            if self._second_offset >= self._second.size:
                self._phase = "second_tail"
                self._tail = self.TAIL_SAMPLES
        elif self._phase == "second_tail":
            self._tail -= min(self.FRAME, self._tail)
            if self._tail <= 0:
                self._phase = "done"
        else:
            self.stop()
            raise MediaStreamError

        self._pts += self.FRAME
        delay = self._started + self._pts / self.RATE - _time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        frame = AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = self.RATE
        frame.pts = self._pts - self.FRAME
        frame.time_base = Fraction(1, self.RATE)
        return frame


async def execute_interrupted_turn(
    ephemeral_token: str,
    rtc_configuration: dict,
    first_audio: bytes,
    second_audio: bytes,
) -> dict:
    """Run a call where the second utterance is injected while the first reply plays."""
    import time
    import uuid

    trace_id = str(uuid.uuid4())
    ice_servers = _filter_turn_servers(rtc_configuration)
    pc = RTCPeerConnection(RTCConfiguration(iceServers=ice_servers))

    transceiver = pc.addTransceiver("audio", direction="sendrecv")
    data_channel = pc.createDataChannel("text")
    assert data_channel.label == "text"

    first_samples = np.frombuffer(first_audio, dtype=np.int16)
    second_samples = np.frombuffer(second_audio, dtype=np.int16)
    if first_samples.size == 0 or second_samples.size == 0:
        raise ValueError("interrupt utterances must contain audio")
    reply_audible = asyncio.Event()
    track = _InterruptAudioTrack(first_samples, second_samples, reply_audible)
    transceiver.sender.replaceTrack(track)

    timeline: list[tuple[float, np.ndarray]] = []
    consumers: list[asyncio.Task] = []
    connected = asyncio.Event()
    channel_errors: list[str] = []

    @data_channel.on("message")
    def on_data_channel_message(message: object) -> None:
        if not isinstance(message, str):
            return
        try:
            payload = json.loads(message)
        except ValueError:
            return
        if isinstance(payload, dict) and payload.get("type") == "error":
            channel_errors.append(
                str(payload.get("message") or payload.get("data") or "unknown error")
            )

    @pc.on("track")
    def on_track(remote: AudioStreamTrack):
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)

        async def consume() -> None:
            while True:
                try:
                    frame = await remote.recv()
                except MediaStreamError:
                    return
                except Exception:
                    return
                if not isinstance(frame, av.AudioFrame):
                    return
                for resampled in resampler.resample(frame):
                    arr = resampled.to_ndarray().copy()
                    timeline.append((time.monotonic(), arr))
                    flat = arr.astype(np.float32).reshape(-1)
                    if flat.size and float(np.sqrt(np.mean(flat**2))) > 160:
                        reply_audible.set()

        consumers.append(asyncio.create_task(consume()))

    @pc.on("connectionstatechange")
    def on_connection_state_change():
        if pc.connectionState == "connected":
            connected.set()

    offer = await pc.createOffer()
    await pc.setLocalDescription(offer)
    await _wait_ice_complete(pc, timeout=30.0)

    if pc.localDescription is None or not pc.localDescription.sdp:
        raise RuntimeError("Unable to create WebRTC offer")
    sdp_answer = await establish_call(ephemeral_token, pc.localDescription.sdp, trace_id=trace_id)

    await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp_answer, type="answer"))
    try:
        await asyncio.wait_for(connected.wait(), timeout=45.0)
        deadline = time.monotonic() + 90.0
        while time.monotonic() < deadline:
            injected = track.second_injected_at
            if injected is not None:
                if any(
                    t > injected
                    and float(np.sqrt(np.mean(arr.astype(np.float32).reshape(-1) ** 2))) > 160
                    for t, arr in timeline
                ):
                    break
            await asyncio.sleep(0.25)
        await asyncio.sleep(6.0)
    finally:
        try:
            await pc.close()
        finally:
            for c in consumers:
                c.cancel()

    audio = (
        np.concatenate([arr for _, arr in timeline], axis=1)
        if timeline
        else np.zeros((1, 0), dtype=np.int16)
    )
    return {
        "sdp_answer": sdp_answer,
        "connected": connected.is_set(),
        "channel_errors": channel_errors,
        "timeline": timeline,
        "second_injected_at": track.second_injected_at,
        "audio_reply": audio.tobytes(),
    }


def _filter_turn_servers(rtc_configuration: dict) -> list[RTCIceServer]:
    raw = rtc_configuration.get("iceServers", [])
    valid: list[RTCIceServer] = []
    for server in raw:
        urls = server.get("urls", [])
        urls = [urls] if isinstance(urls, str) else urls
        if not urls or not all(isinstance(u, str) for u in urls):
            continue
        username = server.get("username")
        credential = server.get("credential")
        if username is not None and not isinstance(username, str):
            continue
        if credential is not None and not isinstance(credential, str):
            continue
        valid.append(RTCIceServer(urls=urls, username=username, credential=credential))
    has_turn = any(
        u.startswith("turn:") or u.startswith("turns:")
        for s in valid
        for u in (s.urls if isinstance(s.urls, list) else [s.urls])
    )
    if not has_turn:
        raise RuntimeError("Voice session does not include a TURN relay")
    # Match frontend readRtcConfiguration: keep all valid servers, require TURN.
    return valid


async def _wait_ice_complete(peer: RTCPeerConnection, timeout: float = 30.0) -> None:
    if peer.iceGatheringState == "complete":
        return
    done = asyncio.Event()

    @peer.on("icegatheringstatechange")
    def _on_gather():
        if peer.iceGatheringState == "complete":
            done.set()

    @peer.on("connectionstatechange")
    def _on_conn():
        if peer.connectionState == "failed":
            done.set()

    await asyncio.wait_for(done.wait(), timeout)


async def execute_turn(
    ephemeral_token: str,
    rtc_configuration: dict,
    audio_chunk: bytes,
) -> dict:
    """Execute a full WebRTC turn: establish call, send audio, receive reply.

    Mirrors browser adapter: transceiver sendrecv + dataChannel text,
    listeners before offer, ICE-complete wait, FormData POST, connected
    event plus voiced RMS gate, proof artifacts saved.

    Args:
        ephemeral_token: valid session token from initiate_session
        rtc_configuration: ICE servers config from initiate_session
        audio_chunk: raw PCM audio bytes (int16, 24kHz mono) to send

    Returns:
        dict with 'sdp_answer' and 'audio_reply' keys
    """
    import hashlib
    import time
    import uuid
    import wave
    from pathlib import Path

    trace_id = str(uuid.uuid4())
    ice_servers = _filter_turn_servers(rtc_configuration)
    pc = RTCPeerConnection(RTCConfiguration(iceServers=ice_servers))

    transceiver = pc.addTransceiver("audio", direction="sendrecv")
    data_channel = pc.createDataChannel("text")
    assert data_channel.label == "text"

    samples = np.frombuffer(audio_chunk, dtype=np.int16)
    if len(samples) == 0:
        raise ValueError("audio_chunk must contain audio data")
    track = _PCMAudioTrack(samples)
    transceiver.sender.replaceTrack(track)

    reply_audio: list[np.ndarray] = []
    consumers: list[asyncio.Task] = []
    connected = asyncio.Event()
    voiced = asyncio.Event()
    channel_errors: list[str] = []

    @data_channel.on("message")
    def on_data_channel_message(message: object) -> None:
        if not isinstance(message, str):
            return
        try:
            payload = json.loads(message)
        except ValueError:
            return
        if isinstance(payload, dict) and payload.get("type") == "error":
            err_msg = str(payload.get("message") or payload.get("data") or "unknown error")
            channel_errors.append(err_msg)
            voiced.set()

    @pc.on("track")
    def on_track(remote: AudioStreamTrack):
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)

        async def consume() -> None:
            while True:
                try:
                    frame = await remote.recv()
                except MediaStreamError:
                    return
                except Exception:
                    return
                if not isinstance(frame, av.AudioFrame):
                    return
                for resampled in resampler.resample(frame):
                    arr = resampled.to_ndarray().copy()
                    reply_audio.append(arr)
                    try:
                        rms = float(np.sqrt(np.mean(arr.astype(np.float32) ** 2)))
                    except Exception:
                        rms = 0.0
                    if rms > 160:
                        voiced.set()

        consumers.append(asyncio.create_task(consume()))

    @pc.on("connectionstatechange")
    def on_connection_state_change():
        if pc.connectionState == "connected":
            connected.set()

    offer = await pc.createOffer()
    await pc.setLocalDescription(offer)
    await _wait_ice_complete(pc, timeout=30.0)

    if pc.localDescription is None or not pc.localDescription.sdp:
        raise RuntimeError("Unable to create WebRTC offer")
    sdp_answer = await establish_call(ephemeral_token, pc.localDescription.sdp, trace_id=trace_id)

    await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp_answer, type="answer"))
    try:
        await asyncio.wait_for(connected.wait(), timeout=45.0)
        try:
            await asyncio.wait_for(voiced.wait(), timeout=120.0)
        except TimeoutError as error:
            raise TimeoutError(
                f"no response audio; trace_id={trace_id}, connection={pc.connectionState}, frames={len(reply_audio)}"
            ) from error
        if channel_errors:
            raise RuntimeError(
                f"turn failed over data channel; trace_id={trace_id}, errors={channel_errors}"
            )
        await asyncio.sleep(8.0)
        if channel_errors:
            raise RuntimeError(
                f"turn failed over data channel; trace_id={trace_id}, errors={channel_errors}"
            )
    finally:
        try:
            await pc.close()
        finally:
            for c in consumers:
                c.cancel()

    if not reply_audio:
        raise RuntimeError("No audio received during turn")
    full = np.concatenate(reply_audio, axis=1) if len(reply_audio) > 1 else reply_audio[0]
    audio_bytes = full.tobytes()

    # Proof artifacts: input.wav + output.wav + json with RMS + duration.
    proof_dir = Path("/tmp/voice-e1-proof")
    proof_dir.mkdir(parents=True, exist_ok=True)
    session_id = str(uuid.uuid4())
    input_path = proof_dir / f"{session_id}-input.wav"
    output_path = proof_dir / f"{session_id}-output.wav"
    with wave.open(str(input_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(audio_chunk)
    with wave.open(str(output_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(audio_bytes)
    flat = np.frombuffer(audio_bytes, dtype=np.int16)
    rms_all = float(np.sqrt(np.mean(flat.astype(np.float64) ** 2))) if flat.size else 0.0
    duration = flat.size / SAMPLE_RATE if flat.size else 0.0
    if rms_all <= 160:
        raise AssertionError("WebRTC returned no non-silent response audio")
    report = {
        "session_id": session_id,
        "input_audio": str(input_path),
        "input_sha256": hashlib.sha256(input_path.read_bytes()).hexdigest(),
        "output_audio": str(output_path),
        "output_sha256": hashlib.sha256(output_path.read_bytes()).hexdigest(),
        "output_samples": int(flat.size),
        "output_rms": round(rms_all, 2),
        "output_duration": round(duration, 3),
    }
    (proof_dir / f"{session_id}.json").write_text(json.dumps(report, indent=2))
    _ = time.time()
    return {
        "sdp_answer": sdp_answer,
        "audio_reply": audio_bytes,
    }
