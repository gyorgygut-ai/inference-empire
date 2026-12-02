from __future__ import annotations

import asyncio
import base64
import importlib
import io
import logging
import os
import platform
import sys
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import numpy as np
from dist.contract_tts_audio_speech import Input, Output
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import StreamingResponse

from shared.auth import require_bearer_token

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

MODELS = {
    "resembleai_chatterbox_tts": {
        "url": "https://huggingface.co/ResembleAI/chatterbox",
        "path": "./hf-cache/resembleai_chatterbox_tts",
    },
}
MODEL_LOCK = threading.RLock()
MODEL_STATE: Any | None = None
SAMPLE_RATE = 24_000
STREAM_CHUNK_SIZE = 25
logger = logging.getLogger(__name__)
STREAM_END = object()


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


def encode_audio(audio: np.ndarray, sample_rate: int) -> Output:
    samples = np.asarray(audio, dtype=np.float32)
    samples = np.squeeze(samples)
    if samples.ndim == 2:
        if samples.shape[0] <= 8 < samples.shape[1]:
            samples = samples.mean(axis=0)
        elif samples.shape[1] <= 8 < samples.shape[0]:
            samples = samples.mean(axis=1)
        else:
            raise ValueError("TTS returned audio with ambiguous channel dimensions")
    samples = samples.reshape(-1)
    if samples.size == 0 or not np.isfinite(samples).all():
        raise ValueError("TTS returned invalid audio")
    if sample_rate <= 0:
        raise ValueError("TTS returned an invalid sample rate")
    if sample_rate != SAMPLE_RATE:
        output_size = max(1, round(samples.size * SAMPLE_RATE / sample_rate))
        samples = np.interp(
            np.linspace(0, samples.size - 1, output_size),
            np.arange(samples.size),
            samples,
        ).astype(np.float32)
    if float(np.max(np.abs(samples))) < 0.001:
        raise ValueError("TTS returned silent audio")
    pcm_samples = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm_samples.tobytes())
    return Output(
        audio_base64=base64.b64encode(buffer.getvalue()).decode("ascii"),
        format="wav",
        sample_rate=SAMPLE_RATE,
    )


def select_device(torch: Any, requested_device: str | None, is_apple_silicon: bool) -> str:
    requested = (requested_device or "auto").strip().casefold()
    if requested == "auto":
        if torch.cuda.is_available():
            return "cuda"
        if is_apple_silicon and torch.backends.mps.is_available():
            return "mps"
        return "cpu"
    if requested == "cpu":
        return "cpu"
    if requested == "cuda" and torch.cuda.is_available():
        return "cuda"
    if requested == "mps" and is_apple_silicon and torch.backends.mps.is_available():
        return "mps"
    raise RuntimeError(f"Requested TTS_DEVICE={requested!r} is unavailable")


def load_model() -> Any:
    global MODEL_STATE
    with MODEL_LOCK:
        if MODEL_STATE is not None:
            return MODEL_STATE
        hub_constants = importlib.import_module("huggingface_hub.constants")
        hub_auth = importlib.import_module("huggingface_hub")
        previous_cache = hub_constants.HF_HUB_CACHE
        hub_constants.HF_HUB_CACHE = MODELS["resembleai_chatterbox_tts"]["path"]
        try:
            hub_auth.login(
                token=os.environ["SECRET_HUGGINGFACE_TOKEN"], add_to_git_credential=False
            )
            import torch

            is_apple_silicon = sys.platform == "darwin" and platform.machine() == "arm64"
            device = select_device(torch, os.environ.get("TTS_DEVICE"), is_apple_silicon)
            if is_apple_silicon:
                original_torch_load = torch.load

                def patched_torch_load(f, map_location=None, **kwargs):
                    if map_location is None:
                        map_location = "cpu"
                    return original_torch_load(
                        f,
                        map_location=map_location,
                        **kwargs,
                    )

                setattr(torch, "load", patched_torch_load)

            perth = importlib.import_module("perth")
            if getattr(perth, "PerthImplicitWatermarker", None) is None:
                setattr(perth, "PerthImplicitWatermarker", perth.DummyWatermarker)
            chatterbox = importlib.import_module("chatterbox.tts")
            repo_id = urlparse(MODELS["resembleai_chatterbox_tts"]["url"]).path.strip("/")
            if chatterbox.REPO_ID != repo_id:
                raise RuntimeError("Chatterbox package repo differs from the declared model")

            if is_apple_silicon:
                model = chatterbox.ChatterboxTTS.from_pretrained(device="cpu")
                if device != "cpu":
                    model.t3 = model.t3.to(device)
                    model.s3gen = model.s3gen.to(device)
                    model.ve = model.ve.to(device)
                if model.conds is not None:
                    model.conds = model.conds.to(device)
                model.device = device
                MODEL_STATE = model
            else:
                MODEL_STATE = chatterbox.ChatterboxTTS.from_pretrained(device=device)
            logger.info("Loaded Chatterbox model on %s", device)
        finally:
            hub_constants.HF_HUB_CACHE = previous_cache
        return MODEL_STATE


def load_conditionals(conditioning_base64: str, device: str) -> Any:
    try:
        conditioning = base64.b64decode(conditioning_base64, validate=True)
    except ValueError as error:
        raise ValueError("Voice conditioning is not valid base64") from error
    if not conditioning:
        raise ValueError("Voice conditioning is empty")
    try:
        chatterbox = importlib.import_module("chatterbox.tts")
        conditionals = chatterbox.Conditionals.load(
            io.BytesIO(conditioning),
            map_location="cpu",
        )
    except Exception as error:
        logger.exception("Unable to load reference voice conditioning")
        raise ValueError("Voice conditioning is invalid") from error
    return conditionals.to(device)


def synthesize(request: Input, model: Any | None = None) -> Output:
    if request.response_format not in (None, "wav"):
        raise ValueError("Only wav response_format is supported")
    engine = model if model is not None else load_model()
    voice = request.voice or "alloy"
    conditioning_base64 = request.conditioning_base64
    if voice.casefold() != "alloy" and not conditioning_base64:
        raise ValueError("Voice conditioning is required for a reference voice")
    settings = request.settings.model_dump(exclude_none=True) if request.settings else {}
    with MODEL_LOCK:
        previous_conditionals = engine.conds
        try:
            if conditioning_base64:
                engine.conds = load_conditionals(
                    conditioning_base64,
                    str(getattr(engine, "device", "cpu")),
                )
            generated = engine.generate(request.input, **settings)
        finally:
            engine.conds = previous_conditionals
    audio = np.asarray(generated.squeeze().detach().cpu(), dtype=np.float32).reshape(-1)
    speed = float(request.speed) if request.speed is not None else 1.0
    if speed != 1.0 and audio.size:
        output_size = max(1, round(audio.size / speed))
        audio = np.interp(
            np.linspace(0, audio.size - 1, output_size), np.arange(audio.size), audio
        ).astype(np.float32)
    rate = int(getattr(engine, "sr", SAMPLE_RATE))
    return encode_audio(audio, rate)


def stream_synthesize(request: Input, model: Any | None = None) -> Iterator[bytes]:
    if request.response_format not in (None, "wav"):
        raise ValueError("Only wav response_format is supported")
    engine = model if model is not None else load_model()
    voice = request.voice or "alloy"
    conditioning_base64 = request.conditioning_base64
    if voice.casefold() != "alloy" and not conditioning_base64:
        raise ValueError("Voice conditioning is required for a reference voice")

    settings = request.settings.model_dump(exclude_none=True) if request.settings else {}
    settings.setdefault("chunk_size", STREAM_CHUNK_SIZE)
    speed = float(request.speed) if request.speed is not None else 1.0
    previous_conditionals = None
    try:
        with MODEL_LOCK:
            previous_conditionals = engine.conds
            reference_conditionals = (
                load_conditionals(
                    conditioning_base64,
                    str(getattr(engine, "device", "cpu")),
                )
                if conditioning_base64
                else previous_conditionals
            )
            engine.conds = reference_conditionals
            chunks = iter(engine.generate_stream(request.input, **settings))
        emitted_audio = False
        while True:
            try:
                with MODEL_LOCK:
                    engine.conds = reference_conditionals
                    try:
                        audio_chunk, _metrics = next(chunks)
                        samples = np.asarray(
                            audio_chunk.squeeze().detach().cpu(), dtype=np.float32
                        ).reshape(-1)
                        if samples.size == 0 or not np.isfinite(samples).all():
                            raise ValueError("TTS returned invalid audio chunk")
                        rate = int(getattr(engine, "sr", SAMPLE_RATE))
                        if rate != SAMPLE_RATE:
                            output_size = max(1, round(samples.size * SAMPLE_RATE / rate))
                            samples = np.interp(
                                np.linspace(0, samples.size - 1, output_size),
                                np.arange(samples.size),
                                samples,
                            ).astype(np.float32)
                        if speed != 1.0 and samples.size:
                            output_size = max(1, round(samples.size / speed))
                            samples = np.interp(
                                np.linspace(0, samples.size - 1, output_size),
                                np.arange(samples.size),
                                samples,
                            ).astype(np.float32)
                    finally:
                        engine.conds = previous_conditionals
            except StopIteration:
                break
            if float(np.max(np.abs(samples))) < 0.001:
                continue
            emitted_audio = True
            yield (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        if not emitted_audio:
            raise ValueError("TTS returned empty or silent audio")
    finally:
        with MODEL_LOCK:
            engine.conds = previous_conditionals


def build_app(
    generator: Callable[[Input], Output] = synthesize,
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
        issues = [{"location": ".".join(str(part) for part in item["loc"]), "type": item["type"]} for item in error.errors()]
        logger.warning("[voice-trace] trace_id=%s event=tts.rejected reason=schema_validation status=422 issues=%s input=redacted", trace_id, issues)
        return await request_validation_exception_handler(http_request, error)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/audio/speech")
    def audio_speech(request: Input, http_request: Request) -> Output:
        trace_id = http_request.headers.get("x-voice-trace-id", "")[:100] or "unavailable"
        started = time.monotonic()
        logger.info("[voice-trace] trace_id=%s event=tts.request method=POST path=/v1/audio/speech header_names=authorization,content-type,x-voice-trace-id authorization=%s body_fields=model,input,voice,response_format,conditioning_base64,settings input_chars=%d voice=%s conditioning_present=%s conditioning_bytes=%d settings_keys=%s input=redacted conditioning=redacted", trace_id, "present-redacted" if http_request.headers.get("authorization") else "absent", len(request.input), request.voice or "alloy", bool(request.conditioning_base64), len(request.conditioning_base64 or "") * 3 // 4, sorted(request.settings.model_dump(exclude_none=True)) if request.settings else [])
        try:
            require_bearer_token(http_request, expected_api_key)
        except HTTPException as error:
            logger.warning("[voice-trace] trace_id=%s event=tts.rejected reason=authentication status=%d", trace_id, error.status_code)
            raise
        if request.response_format not in (None, "wav"):
            logger.warning("[voice-trace] trace_id=%s event=tts.rejected reason=unsupported_response_format status=422", trace_id)
            raise HTTPException(status_code=422, detail="Only wav response_format is supported")
        voice = request.voice or "alloy"
        if voice.casefold() != "alloy" and not request.conditioning_base64:
            logger.warning("[voice-trace] trace_id=%s event=tts.rejected reason=missing_reference_conditioning status=422 voice=%s", trace_id, voice)
            raise HTTPException(
                status_code=422,
                detail="Voice conditioning is required for a reference voice",
            )
        try:
            result = generator(request)
            if result.format != "wav":
                raise ValueError("TTS returned an unsupported audio format")
            audio = base64.b64decode(result.audio_base64, validate=True)
            try:
                wav = wave.open(io.BytesIO(audio), "rb")
            except (wave.Error, EOFError) as error:
                raise ValueError("TTS returned invalid WAV audio") from error
            with wav:
                frames = wav.readframes(wav.getnframes())
                if (
                    wav.getframerate() != SAMPLE_RATE
                    or wav.getnchannels() != 1
                    or wav.getsampwidth() != 2
                    or result.sample_rate != SAMPLE_RATE
                ):
                    raise ValueError("TTS returned invalid WAV metadata")
                if not frames or not any(frames):
                    raise ValueError("TTS returned empty or silent audio")
                pcm = np.frombuffer(frames, dtype="<i2")
                audio_rms = float(np.sqrt(np.mean(np.square(pcm.astype(np.float64) / 32768.0)))) if pcm.size else 0.0
                duration = wav.getnframes() / wav.getframerate()
        except ValueError as error:
            message = str(error)
            reason = "silent_or_empty_audio" if "silent" in message or "empty" in message else "invalid_audio_metadata"
            logger.warning("[voice-trace] trace_id=%s event=tts.failed reason=%s status=502", trace_id, reason)
            raise HTTPException(status_code=502, detail=str(error)) from error
        except Exception as error:
            logger.exception("[voice-trace] trace_id=%s event=tts.failed reason=inference_failure", trace_id)
            raise HTTPException(status_code=500, detail="Audio Speech generation failed") from error
        logger.info("[voice-trace] trace_id=%s event=tts.response status=200 format=wav sample_rate=%d channels=1 duration_seconds=%.3f rms=%.6f audio_bytes=%d audio=redacted elapsed_ms=%d", trace_id, result.sample_rate, duration, audio_rms, len(audio), round((time.monotonic() - started) * 1000))
        return result

    @app.post("/v1/audio/speech/stream")
    async def audio_speech_stream(request: Input, http_request: Request) -> StreamingResponse:
        require_bearer_token(http_request, expected_api_key)
        if request.response_format not in (None, "wav"):
            raise HTTPException(status_code=422, detail="Only wav response_format is supported")
        if (request.voice or "alloy").casefold() != "alloy" and not request.conditioning_base64:
            raise HTTPException(
                status_code=422,
                detail="Voice conditioning is required for a reference voice",
            )
        audio_chunks = _stream_in_single_thread(streaming_generator(request))
        try:
            first_chunk = await anext(audio_chunks)
        except StopAsyncIteration as error:
            raise HTTPException(status_code=502, detail="TTS returned empty audio") from error
        except ValueError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        except Exception as error:
            logger.exception("Audio Speech failed before first audio chunk")
            raise HTTPException(status_code=500, detail="Audio Speech generation failed") from error

        async def response_chunks():
            yield first_chunk
            try:
                async for chunk in audio_chunks:
                    yield chunk
            except Exception:
                logger.exception("Audio Speech stream failed after response started")
                raise

        return StreamingResponse(
            response_chunks(),
            media_type="application/octet-stream",
            headers={"X-Sample-Rate": str(SAMPLE_RATE)},
        )

    return app
