from __future__ import annotations

import base64
import binascii
import json
import logging
import math
import os
import tempfile
import threading
import time
import wave
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any, NotRequired, TypedDict
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request as UrlRequest
from urllib.request import urlopen

from dist.contract_stt_audio_transcriptions import Input, Output
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError

from shared.auth import require_bearer_token

if TYPE_CHECKING:
    from collections.abc import Callable

MODEL_NAME = "parakeet_tdt_0_6b_v3"
class ModelConfig(TypedDict):
    url: str
    path: str
    files: NotRequired[list[str]]


MODELS: dict[str, ModelConfig] = {
    "parakeet_tdt_0_6b_v3": {
        "url": "https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3",
        "path": "./hf-cache/parakeet_tdt_0_6b_v3",
        "files": ["parakeet-tdt-0.6b-v3.nemo"],
    },
}
MODEL_LOCK = threading.RLock()
MODEL_STATE: Any | None = None
logger = logging.getLogger(__name__)


def decode_audio(request: Input) -> bytes:
    try:
        audio = base64.b64decode(request.file_base64, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError("Audio file must be valid base64") from error
    if not audio:
        raise ValueError("Audio file is empty")
    validate_audio(audio)
    return audio


def validate_audio(audio: bytes) -> None:
    if not audio:
        raise ValueError("Audio file is empty")

    try:
        with wave.open(BytesIO(audio), "rb") as wav:
            if wav.getcomptype() != "NONE":
                raise ValueError("Audio file must be uncompressed WAV")
            if wav.getframerate() != 24_000 or wav.getnchannels() != 1:
                raise ValueError("Audio file must be 24 kHz mono WAV")
            sample_width = wav.getsampwidth()
            frame_count = wav.getnframes()
            frames = wav.readframes(frame_count)
    except (wave.Error, EOFError) as error:
        raise ValueError("Audio file must be valid WAV") from error

    if frame_count == 0 or not frames:
        raise ValueError("Audio file contains no samples")
    if sample_width not in (1, 2, 3, 4):
        raise ValueError("Audio file has an unsupported sample width")

    full_scale = 1 << (sample_width * 8 - 1)
    sample_count = 0
    sum_squares = 0.0
    for offset in range(0, len(frames), sample_width):
        sample = (
            (frames[offset] - 128) / 128
            if sample_width == 1
            else int.from_bytes(
                frames[offset : offset + sample_width], "little", signed=True
            )
            / full_scale
        )
        sample_count += 1
        sum_squares += sample * sample
    if not sample_count or math.sqrt(sum_squares / sample_count) <= 0.001:
        raise ValueError("Audio file is silent")


def transcription_output(text: str) -> Output:
    transcript = text.strip()
    if not transcript:
        raise ValueError("Transcription returned an empty transcript")
    return Output(text=transcript)


def load_model() -> Any:
    global MODEL_STATE
    with MODEL_LOCK:
        if MODEL_STATE is not None:
            return MODEL_STATE
        from huggingface_hub import snapshot_download
        from nemo.collections.asr.models import ASRModel

        model_snapshot = Path(
            snapshot_download(
                repo_id=urlparse(MODELS[MODEL_NAME]["url"]).path.strip("/"),
                cache_dir=MODELS[MODEL_NAME]["path"],
                token=os.environ["SECRET_HUGGINGFACE_TOKEN"],
                allow_patterns=["*.nemo"],
            )
        )
        checkpoint = model_snapshot / "parakeet-tdt-0.6b-v3.nemo"
        MODEL_STATE = ASRModel.restore_from(
            restore_path=str(checkpoint), map_location=os.environ.get("STT_DEVICE", "cuda")
        )
        return MODEL_STATE


def transcribe(request: Input, model: Any | None = None) -> Output:
    audio = decode_audio(request)
    if request.model != MODEL_NAME:
        raise ValueError(f"Unsupported model: {request.model}")
    if os.environ.get("STT_BACKEND", "nemo") == "fluidaudio":
        bridge_url = os.environ.get("STT_FLUIDAUDIO_URL", "http://127.0.0.1:18765/transcribe")
        bridge_request = UrlRequest(
            bridge_url,
            data=json.dumps({"audio_base64": base64.b64encode(audio).decode("ascii")}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(bridge_request, timeout=120) as response:
                return transcription_output(json.load(response)["text"])
        except HTTPError as error:
            bridge_error = error.read().decode("utf-8", errors="replace")
            if error.code == 422 and "Transcription was empty" in bridge_error:
                raise ValueError("Transcription returned an empty transcript") from error
            raise
    engine = model if model is not None else load_model()
    suffix = Path(request.filename or "audio.wav").suffix or ".audio"
    with tempfile.NamedTemporaryFile(suffix=suffix) as audio_file:
        audio_file.write(audio)
        audio_file.flush()
        result = engine.transcribe(
            [audio_file.name], batch_size=1, return_hypotheses=True
        )
        hypothesis = result[0][0] if isinstance(result[0], list) else result[0]
        text = hypothesis.text if hasattr(hypothesis, "text") else str(hypothesis)
    return transcription_output(text)


def build_app(transcriber: Callable[[Input], Output] = transcribe, api_key: str | None = None) -> FastAPI:
    app = FastAPI(title="worker-stt")
    expected_api_key = api_key if api_key is not None else os.environ.get("STT_AUDIO_TRANSCRIPTIONS_API_KEY")

    @app.exception_handler(RequestValidationError)
    async def log_validation_error(http_request: Request, error: RequestValidationError):
        trace_id = http_request.headers.get("x-voice-trace-id", "")[:100] or "unavailable"
        issues = [{"location": ".".join(str(part) for part in item["loc"]), "type": item["type"]} for item in error.errors()]
        logger.warning("[voice-trace] trace_id=%s event=stt.rejected reason=schema_validation status=422 issues=%s input=redacted", trace_id, issues)
        return await request_validation_exception_handler(http_request, error)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/audio/transcriptions", response_model=Output)
    async def audio_transcriptions(http_request: Request, file: UploadFile = File(...), model: str = Form(...), language: str = Form("en"), prompt: str = Form(""), temperature: float = Form(0.0), response_format: str = Form("json")) -> Output:
        trace_id = http_request.headers.get("x-voice-trace-id", "")[:100] or "unavailable"
        started = time.monotonic()
        logger.info("[voice-trace] trace_id=%s event=stt.request method=POST path=/v1/audio/transcriptions header_names=authorization,content-type,x-voice-trace-id authorization=%s form_fields=file,model,language,prompt,temperature,response_format", trace_id, "present-redacted" if http_request.headers.get("authorization") else "absent")
        try:
            require_bearer_token(http_request, expected_api_key)
        except HTTPException as error:
            logger.warning("[voice-trace] trace_id=%s event=stt.rejected reason=authentication status=%d", trace_id, error.status_code)
            raise
        try:
            if response_format != "json":
                raise ValueError("Only json response_format is supported")
            payload = await file.read()
            validate_audio(payload)
            with wave.open(BytesIO(payload), "rb") as wav:
                duration = wav.getnframes() / wav.getframerate()
                sample_rate, channels = wav.getframerate(), wav.getnchannels()
            logger.info("[voice-trace] trace_id=%s event=stt.payload.accepted bytes=%d sample_rate=%d channels=%d duration_seconds=%.3f model_chars=%d language=%s prompt_chars=%d audio=redacted prompt=redacted", trace_id, len(payload), sample_rate, channels, duration, len(model), language, len(prompt))
            request = Input(model=model, file_base64=base64.b64encode(payload).decode("ascii"), filename=file.filename or "audio.wav", language=language, prompt=prompt, temperature=temperature, response_format=response_format)
            result = transcriber(request)
            logger.info("[voice-trace] trace_id=%s event=stt.response status=200 transcript_chars=%d transcript=redacted elapsed_ms=%d", trace_id, len(result.text), round((time.monotonic() - started) * 1000))
            return result
        except ValueError as error:
            message = str(error)
            reason = "unsupported_response_format" if "response_format" in message else "silent_audio" if "silent" in message else "empty_audio" if "empty" in message or "no samples" in message else "invalid_audio_format"
            logger.warning("[voice-trace] trace_id=%s event=stt.rejected reason=%s status=422", trace_id, reason)
            raise HTTPException(status_code=422, detail=str(error)) from error
        except Exception as error:
            logger.exception("[voice-trace] trace_id=%s event=stt.failed reason=inference_failure", trace_id)
            raise HTTPException(status_code=500, detail="Audio Transcriptions failed") from error
        finally:
            await file.close()
    return app
