from __future__ import annotations

import asyncio
import base64
import hashlib
import importlib
import io
import logging
import os
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import soundfile
from dist.contract_tts_audio_speech import Input  # noqa: TC002
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import StreamingResponse

from shared.auth import require_bearer_token

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

SAMPLE_RATE = 24_000
MODEL_CACHE = Path(__file__).resolve().parents[1] / "hf-cache"
MODEL_LOCK = threading.RLock()
MODEL_STATE: Any | None = None
DEFAULT_VOICE_STATE: Any | None = None
MODEL_LOAD_SECONDS = 0.0
VOICE_SETUP_SECONDS = 0.0
REFERENCE_VOICE_STATES: OrderedDict[str, Any] = OrderedDict()
REFERENCE_VOICE_CACHE_SIZE = 8
STREAM_END = object()
logger = logging.getLogger(__name__)


async def _stream_in_single_thread(chunks: Iterator[bytes]):
    executor = ThreadPoolExecutor(max_workers=1)
    loop = asyncio.get_running_loop()

    def next_chunk():
        try:
            return next(chunks)
        except StopIteration:
            return STREAM_END

    try:
        while (chunk := await loop.run_in_executor(executor, next_chunk)) is not STREAM_END:
            yield chunk
    finally:
        close = getattr(chunks, "close", None)
        if close is not None:
            await loop.run_in_executor(executor, close)
        executor.shutdown(wait=True)


def load_model() -> Any:
    global MODEL_LOAD_SECONDS, MODEL_STATE
    with MODEL_LOCK:
        if MODEL_STATE is not None:
            return MODEL_STATE

        token = os.environ.get("SECRET_HUGGINGFACE_TOKEN", "").strip()
        if not token:
            raise RuntimeError("SECRET_HUGGINGFACE_TOKEN is required to load Pocket TTS")

        started = time.perf_counter()
        os.environ["HF_HOME"] = str(MODEL_CACHE.resolve())
        MODEL_CACHE.mkdir(parents=True, exist_ok=True)
        hub = importlib.import_module("huggingface_hub")
        hub.login(token=token, add_to_git_credential=False)
        pocket_tts = importlib.import_module("pocket_tts")
        model = pocket_tts.TTSModel.load_model()
        if not getattr(model, "has_voice_cloning", False):
            raise RuntimeError(
                "Pocket TTS loaded without voice-cloning weights. Accept the model terms at "
                "https://huggingface.co/kyutai/pocket-tts and verify SECRET_HUGGINGFACE_TOKEN."
            )
        MODEL_STATE = model
        MODEL_LOAD_SECONDS = time.perf_counter() - started
        logger.info(
            "Loaded Pocket TTS with reference voice cloning in %.3f seconds; cache=%s",
            MODEL_LOAD_SECONDS,
            MODEL_CACHE,
        )
        return MODEL_STATE


def _decode_reference_audio(encoded_audio: str) -> tuple[bytes, np.ndarray, int]:
    try:
        wav_bytes = base64.b64decode(encoded_audio, validate=True)
    except ValueError as error:
        raise ValueError("Reference audio is not valid base64") from error
    if not wav_bytes:
        raise ValueError("Reference audio is empty")
    try:
        samples, sample_rate = soundfile.read(
            io.BytesIO(wav_bytes), dtype="float32", always_2d=True
        )
    except (RuntimeError, ValueError, soundfile.LibsndfileError) as error:
        raise ValueError("Reference audio must be a valid WAV file") from error
    if sample_rate <= 0 or samples.size == 0 or not np.isfinite(samples).all():
        raise ValueError("Reference audio is invalid")
    samples = samples.mean(axis=1, dtype=np.float32)
    if samples.size / sample_rate > 30:
        samples = samples[: sample_rate * 30]
    if float(np.max(np.abs(samples))) < 0.001:
        raise ValueError("Reference audio is silent")
    return wav_bytes, samples, int(sample_rate)


def _load_voice_state(model: Any, voice: str, reference_audio_base64: str | None) -> Any:
    global DEFAULT_VOICE_STATE, VOICE_SETUP_SECONDS
    started = time.perf_counter()
    if voice.casefold() in ("alba", "alloy"):
        with MODEL_LOCK:
            if DEFAULT_VOICE_STATE is None:
                DEFAULT_VOICE_STATE = model.get_state_for_audio_prompt("alba")
            VOICE_SETUP_SECONDS = time.perf_counter() - started
            logger.info("Pocket TTS default voice setup took %.3f seconds", VOICE_SETUP_SECONDS)
            return DEFAULT_VOICE_STATE
    if not reference_audio_base64:
        raise ValueError("reference_audio_base64 is required for a named reference voice")

    wav_bytes, samples, sample_rate = _decode_reference_audio(reference_audio_base64)
    cache_key = hashlib.sha256(wav_bytes).hexdigest()
    with MODEL_LOCK:
        if state := REFERENCE_VOICE_STATES.get(cache_key):
            REFERENCE_VOICE_STATES.move_to_end(cache_key)
            VOICE_SETUP_SECONDS = time.perf_counter() - started
            return state
        if sample_rate != SAMPLE_RATE:
            scipy_signal = importlib.import_module("scipy.signal")
            divisor = int(np.gcd(sample_rate, SAMPLE_RATE))
            samples = scipy_signal.resample_poly(
                samples, SAMPLE_RATE // divisor, sample_rate // divisor
            ).astype(np.float32)
        torch = importlib.import_module("torch")
        state = model.get_state_for_audio_prompt(torch.from_numpy(samples.copy()).unsqueeze(0))
        REFERENCE_VOICE_STATES[cache_key] = state
        REFERENCE_VOICE_STATES.move_to_end(cache_key)
        while len(REFERENCE_VOICE_STATES) > REFERENCE_VOICE_CACHE_SIZE:
            REFERENCE_VOICE_STATES.popitem(last=False)
        VOICE_SETUP_SECONDS = time.perf_counter() - started
        logger.info("Pocket TTS reference voice setup took %.3f seconds", VOICE_SETUP_SECONDS)
        return state


def stream_synthesize(request: Input, model: Any | None = None) -> Iterator[bytes]:
    if request.response_format not in (None, "pcm"):
        raise ValueError("Only pcm response_format is supported")
    engine = model if model is not None else load_model()
    voice_state = _load_voice_state(
        engine,
        request.voice or "alba",
        request.reference_audio_base64,
    )
    speed = float(request.speed) if request.speed is not None else 1.0
    emitted_audio = False
    try:
        chunks = iter(engine.generate_audio_stream(voice_state, request.input))
        while True:
            try:
                with MODEL_LOCK:
                    audio_chunk = next(chunks)
            except StopIteration:
                break
            samples = np.asarray(audio_chunk.detach().cpu(), dtype=np.float32).reshape(-1)
            if samples.size == 0 or not np.isfinite(samples).all():
                raise ValueError("Pocket TTS returned an invalid audio chunk")
            if speed != 1.0:
                output_size = max(1, round(samples.size / speed))
                samples = np.interp(
                    np.linspace(0, samples.size - 1, output_size),
                    np.arange(samples.size),
                    samples,
                ).astype(np.float32)
            if float(np.max(np.abs(samples))) < 0.001:
                continue
            emitted_audio = True
            yield (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        if not emitted_audio:
            raise ValueError("Pocket TTS returned empty or silent audio")
    finally:
        close = getattr(locals().get("chunks"), "close", None)
        if close is not None:
            close()


def build_app(
    api_key: str | None = None,
    streaming_generator: Callable[[Input], Iterator[bytes]] = stream_synthesize,
) -> FastAPI:
    app = FastAPI(title="worker-tts")
    expected_api_key = (
        api_key if api_key is not None else os.environ.get("TTS_AUDIO_SPEECH_API_KEY")
    )

    @app.exception_handler(RequestValidationError)
    async def log_validation_error(http_request: Request, error: RequestValidationError):
        trace_id = http_request.headers.get("x-voice-trace-id", "")[:100] or "unavailable"
        issues = [
            {"location": ".".join(str(part) for part in item["loc"]), "type": item["type"]}
            for item in error.errors()
        ]
        logger.warning(
            "[voice-trace] trace_id=%s event=tts.rejected reason=schema_validation "
            "status=422 issues=%s input=redacted",
            trace_id,
            issues,
        )
        return await request_validation_exception_handler(http_request, error)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/audio/speech")
    async def audio_speech(request: Input, http_request: Request) -> StreamingResponse:
        global MODEL_LOAD_SECONDS, VOICE_SETUP_SECONDS
        require_bearer_token(http_request, expected_api_key)
        if request.response_format not in (None, "pcm"):
            raise HTTPException(status_code=422, detail="Only pcm response_format is supported")
        if (request.voice or "alba").casefold() not in ("alba", "alloy") and not request.reference_audio_base64:
            raise HTTPException(
                status_code=422,
                detail="reference_audio_base64 is required for a named reference voice",
            )
        audio_chunks = _stream_in_single_thread(streaming_generator(request))
        try:
            first_chunk = await anext(audio_chunks)
        except StopAsyncIteration as error:
            raise HTTPException(status_code=502, detail="TTS returned empty audio") from error
        except ValueError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        except Exception as error:
            logger.exception("Pocket TTS failed before first audio chunk")
            raise HTTPException(status_code=500, detail="Audio Speech generation failed") from error

        async def response_chunks():
            yield first_chunk
            try:
                async for chunk in audio_chunks:
                    yield chunk
            except Exception:
                logger.exception("Pocket TTS stream failed after response started")
                raise

        return StreamingResponse(
            response_chunks(),
            media_type="audio/pcm",
            headers={
                "X-Sample-Rate": str(SAMPLE_RATE),
                "X-TTS-Model-Load-Ms": str(round(MODEL_LOAD_SECONDS * 1000)),
                "X-TTS-Voice-Setup-Ms": str(round(VOICE_SETUP_SECONDS * 1000)),
            },
        )

    return app
