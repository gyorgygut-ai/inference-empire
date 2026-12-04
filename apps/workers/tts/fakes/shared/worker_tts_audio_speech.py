import math
import os

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse

SAMPLE_RATE = 24_000


def _pcm() -> bytes:
    t = np.arange(SAMPLE_RATE, dtype=np.float64) / SAMPLE_RATE
    return (np.sin(2 * math.pi * 440 * t) * 8_000).astype("<i2").tobytes()


def build_app() -> FastAPI:
    app = FastAPI(title="worker-tts-local-stub")
    expected_token = os.environ.get("TTS_AUDIO_SPEECH_API_KEY", "")
    request_count = 0

    def authorize(request: Request) -> None:
        scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
        if scheme.casefold() != "bearer" or not expected_token or supplied != expected_token:
            raise HTTPException(status_code=401, detail="Invalid API key")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/__test__/metrics")
    def metrics() -> dict[str, int]:
        return {"requests": request_count}

    @app.post("/__test__/reset")
    def reset_metrics() -> dict[str, int]:
        nonlocal request_count
        request_count = 0
        return {"requests": request_count}

    @app.post("/v1/audio/speech")
    async def speech(request: Request) -> StreamingResponse:
        nonlocal request_count
        authorize(request)
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get("input"), str) or not body["input"].strip():
            raise HTTPException(status_code=422, detail="input is required")
        if body.get("response_format", "pcm") != "pcm":
            raise HTTPException(status_code=422, detail="Only pcm response_format is supported")
        if (body.get("voice") or "alba").casefold() not in ("alba", "alloy") and not body.get(
            "reference_audio_base64"
        ):
            raise HTTPException(status_code=422, detail="Voice conditioning is required")
        request_count += 1
        return StreamingResponse(
            iter((_pcm(),)),
            media_type="audio/pcm",
            headers={"X-Sample-Rate": str(SAMPLE_RATE)},
        )

    return app
