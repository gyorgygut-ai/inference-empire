from __future__ import annotations

import asyncio
import os
from fractions import Fraction
from typing import TYPE_CHECKING

import httpx
import numpy as np
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import AudioStreamTrack, AudioFrame
from fastapi import HTTPException

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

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


async def establish_call(ephemeral_token: str, sdp_offer: str) -> str:
    """Establish WebRTC call with ephemeral token and SDP offer.

    The worker responds with a raw SDP answer (application/sdp).
    """
    async with httpx.AsyncClient() as client:
        url = WORKER_URL + "/v1/realtime/calls"
        headers = {
            "Authorization": f"Bearer {ephemeral_token}",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        data = {"sdp": sdp_offer}
        response = await client.post(url, data=data, headers=headers)
        if response.status_code == 401:
            raise HTTPException(status_code=401, detail="Invalid or expired session token")
        if response.status_code == 422:
            raise HTTPException(status_code=422, detail="sdp is required")
        response.raise_for_status()
        return response.text


class _PCMAudioTrack(AudioStreamTrack):
    """Audio track that plays a fixed PCM int16 chunk, then silence."""
    kind = "audio"

    def __init__(self, samples: np.ndarray, sample_rate: int = SAMPLE_RATE):
        super().__init__()
        self._samples = samples.astype(np.int16).reshape(-1)
        self._sample_rate = sample_rate
        self._pos = 0
        self._pts = 0

    async def recv(self) -> AudioFrame:
        frame_size = self._sample_rate // 50  # 20ms frame
        if self._pos >= self._samples.size:
            chunk = np.zeros(frame_size, dtype=np.int16)
        else:
            chunk = self._samples[self._pos:self._pos + frame_size]
            if chunk.size < frame_size:
                chunk = np.pad(chunk, (0, frame_size - chunk.size))
            self._pos += frame_size
        frame = AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = self._sample_rate
        frame.pts = self._pts
        frame.time_base = Fraction(1, self._sample_rate)
        self._pts += frame_size
        await asyncio.sleep(frame_size / self._sample_rate)
        return frame


async def execute_turn(
    ephemeral_token: str,
    rtc_configuration: dict,
    audio_chunk: bytes,
) -> dict:
    """Execute a full WebRTC turn: establish call, send audio, receive reply.

    Args:
        ephemeral_token: valid session token from initiate_session
        rtc_configuration: ICE servers config from initiate_session
        audio_chunk: raw PCM audio bytes (int16, 24kHz mono) to send

    Returns:
        dict with 'sdp_answer' and 'audio_reply' keys
    """
    # Create peer connection with ICE servers
    ice_servers = [
        RTCIceServer(
            urls=ice["urls"],
            username=ice.get("username"),
            credential=ice.get("credential"),
        )
        for ice in rtc_configuration.get("iceServers", [])
    ]
    pc = RTCPeerConnection(RTCConfiguration(iceServers=ice_servers))

    # Create audio track from PCM bytes
    samples = np.frombuffer(audio_chunk, dtype=np.int16)
    if len(samples) == 0:
        raise ValueError("audio_chunk must contain audio data")
    track = _PCMAudioTrack(samples, SAMPLE_RATE)
    pc.addTrack(track)

    # Create and send offer
    offer = await pc.createOffer()
    await pc.setLocalDescription(offer)

    # Send offer via establish_call (returns SDP answer string)
    sdp_answer = await establish_call(ephemeral_token, pc.localDescription.sdp)
    if not sdp_answer or not sdp_answer.strip():
        raise RuntimeError("Failed to get SDP answer")

    # Set remote description with answer
    await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp_answer, type="answer"))

    # Collect received audio
    reply_audio = []

    @pc.on("track")
    def on_track(track: AudioStreamTrack):
        async def consume():
            try:
                while True:
                    frame = await track.recv()
                    if frame is None:
                        break
                    arr = frame.to_ndarray()  # shape (1, N) int16
                    reply_audio.append(arr)
            except Exception:
                pass
        asyncio.create_task(consume())

    @pc.on("connectionstatechange")
    def on_connection_state_change():
        if pc.connectionState == "connected":
            pass

    # Wait for connection
    deadline = asyncio.get_event_loop().time() + 10.0
    while pc.connectionState != "connected" and asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.1)

    # Wait for audio exchange to complete (track ends)
    await asyncio.sleep(2.0)

    # Clean up
    await pc.close()

    if not reply_audio:
        raise RuntimeError("No audio received during turn")

    full_reply = np.concatenate(reply_audio, axis=1)
    return {
        "sdp_answer": sdp_answer,
        "audio_reply": full_reply.tobytes(),
    }
