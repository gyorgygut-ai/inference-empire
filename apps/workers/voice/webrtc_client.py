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


async def establish_call(
    ephemeral_token: str, sdp_offer: str, trace_id: str | None = None
) -> str:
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
    sdp_answer = await establish_call(
        ephemeral_token, pc.localDescription.sdp, trace_id=trace_id
    )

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
