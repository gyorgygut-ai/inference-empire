import asyncio
import os

import httpx
import numpy as np
import pytest
from fastapi import HTTPException
from webrtc_client import (
    create_silent_audio,
    establish_call,
    execute_interrupted_turn,
    execute_turn,
    initiate_session,
)

SAMPLE_RATE = 24_000


def _audio_metrics(audio_bytes: bytes) -> tuple[float, float]:
    samples = np.frombuffer(audio_bytes, dtype=np.int16)
    if samples.size == 0:
        return 0.0, 0.0
    rms = float(np.sqrt(np.mean(np.square(samples.astype(np.float64)))))
    duration = samples.size / SAMPLE_RATE
    return rms, duration


def _load_happy_audio() -> bytes:
    import wave

    path = os.path.join(os.path.dirname(__file__), "..", "fixtures", "happy_turn.wav")
    with wave.open(path, "rb") as wav:
        nchannels = wav.getnchannels()
        sampwidth = wav.getsampwidth()
        framerate = wav.getframerate()
        assert nchannels == 1, f"fixture must be mono, got {nchannels} channels"
        assert sampwidth == 2, f"fixture must be int16, got sampwidth {sampwidth}"
        assert framerate == SAMPLE_RATE, f"fixture must be {SAMPLE_RATE} Hz, got {framerate}"
        frames = wav.readframes(wav.getnframes())
    samples = np.frombuffer(frames, dtype=np.int16)
    if samples.size == 0 or float(np.max(np.abs(samples.astype(np.float32)))) < 500:
        raise ValueError(f"speech fixture is empty or silent: {path}")
    threshold = 500
    start = 0
    for i, s in enumerate(samples):
        if abs(int(s)) > threshold:
            start = max(0, i - 200)
            break
    trimmed = samples[start:]
    trailing = np.zeros(SAMPLE_RATE // 2, dtype=np.int16)
    normalized = np.concatenate([trimmed, trailing])
    return normalized.tobytes()


def test_e2_invalid_trusted_token():
    with pytest.raises(httpx.HTTPStatusError) as exc:
        asyncio.run(initiate_session("invalid-trusted-token"))
    assert exc.value.response.status_code == 401


def test_e3_invalid_ephemeral_token():
    asyncio.run(initiate_session(os.environ["VOICE_WORKER_AUTH_TOKEN"]))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(establish_call("invalid-ephemeral-token", "v=0"))
    assert exc.value.status_code == 401


def test_e4_missing_sdp():
    session = asyncio.run(initiate_session(os.environ["VOICE_WORKER_AUTH_TOKEN"]))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(establish_call(session["value"], ""))
    assert exc.value.status_code == 422


def test_e1_happy_turn():
    """E1 — Happy turn"""
    trusted = os.environ["VOICE_WORKER_AUTH_TOKEN"]
    session = asyncio.run(initiate_session(trusted))
    assert "rtc_configuration" in session
    assert session["rtc_configuration"].get("iceServers")

    audio = _load_happy_audio()
    result = asyncio.run(execute_turn(session["value"], session["rtc_configuration"], audio))

    rms, duration = _audio_metrics(result["audio_reply"])
    assert rms > 160, f"output_rms {rms} not > 160"
    assert duration > 0.5, f"duration {duration}s not > 0.5s"


def test_e5_silent_turn_error_recovery():
    """E5 — Silent turn → error → recovery"""
    trusted = os.environ["VOICE_WORKER_AUTH_TOKEN"]
    session = asyncio.run(initiate_session(trusted))
    token = session["value"]
    rtc_config = session["rtc_configuration"]

    silent_audio = create_silent_audio(1000)
    with pytest.raises(Exception):
        asyncio.run(execute_turn(token, rtc_config, silent_audio))

    audio = _load_happy_audio()
    result = asyncio.run(execute_turn(token, rtc_config, audio))

    rms, duration = _audio_metrics(result["audio_reply"])
    assert rms > 160, f"output_rms {rms} not > 160"
    assert duration > 0.5, f"duration {duration}s not > 0.5s"


def _frame_rms(frame: np.ndarray) -> float:
    flat = frame.astype(np.float32).reshape(-1)
    return float(np.sqrt(np.mean(flat**2))) if flat.size else 0.0


def test_e6_interruption_stops_reply_and_answers_new_turn():
    """E6 — Interruption yields the turn to the user"""
    trusted = os.environ["VOICE_WORKER_AUTH_TOKEN"]
    session = asyncio.run(initiate_session(trusted))
    audio = _load_happy_audio()

    result = asyncio.run(
        execute_interrupted_turn(session["value"], session["rtc_configuration"], audio, audio)
    )

    assert result["connected"] is True
    assert not result["channel_errors"]
    injected = result["second_injected_at"]
    assert injected is not None, "interrupting utterance was never injected"
    audible = [t for t, arr in result["timeline"] if _frame_rms(arr) > 160]
    assert [t for t in audible if t < injected], "first utterance produced no audible reply"
    after = [t for t in audible if t > injected]
    assert after, "no audible reply after the interrupting utterance"

    clusters: list[list[float]] = []
    for timestamp in after:
        if not clusters or timestamp - clusters[-1][-1] > 0.5:
            clusters.append([timestamp])
        else:
            clusters[-1].append(timestamp)

    assert len(clusters) >= 2, "reply never stopped after the interrupting utterance"
    stop = clusters[0][-1]
    # Budget covers VAD chunking (0.6 s) plus client-side playout/network buffering;
    # letting the first reply finish naturally would leave >3 s of audio after onset.
    assert stop - injected <= 2.0, (
        f"reply kept playing {stop - injected:.3f}s after speech onset"
    )
