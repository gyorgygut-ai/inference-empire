from __future__ import annotations

import asyncio
import contextlib
import hmac
import io
import json
import logging
import os
import queue
import re
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import numpy as np
from dist.contract_voice import ClientSecretInput, ClientSecretOutput, RealtimeSession
from fastapi import FastAPI, HTTPException, Request, Response
from fastrtc.utils import current_channel
from starlette.middleware.cors import CORSMiddleware

from shared.inference_client import TRACE_ID, InferenceClient

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

SAMPLE_RATE = 24_000
TOKEN_TTL_SECONDS = 60
MAX_HISTORY_MESSAGES = 20
DEFAULT_VOICE = "alloy"
LEGACY_VOICE_ALIASES = {
    "gut": "orracle",
    "gutai": "orracle",
    "bo": "master",
    "bp": "peppuccino",
    "ff": "hedwig",
    "sa": "lucian",
}
REFERENCE_VOICES_DIR = Path(
    os.environ.get(
        "VOICE_REFERENCES_DIR",
        str(Path(__file__).resolve().parents[1] / "references"),
    )
).resolve()
TURN_AUDIO_CHUNK_DURATION = 0.6
MIN_STT_AUDIO_DURATION_SECONDS = 1.0
# Seconds of speech in a chunk before the user is considered to have started talking.
TURN_STARTED_TALKING_THRESHOLD = 0.1
TURN_SPEECH_THRESHOLD = 0.1
TURN_MIN_SPEECH_DURATION_MS = 50
TURN_HEARTBEAT_SECONDS = 15
TURN_SILENCE_ERROR_DURATION = 2.0
TURN_ACTIVE_AUDIO_RMS_THRESHOLD = 0.005
VOICE_RESPONSE_INSTRUCTIONS = (
    "You are a real-time spoken voice assistant. Answer as if speaking aloud in a natural conversation. "
    "Reply in the same language as the user's message unless they explicitly request another language. "
    "Be concise: usually one to three short sentences. Do not use Markdown, headings, lists, tables, or emoji. "
    "Answer the user's main question directly first. Ask at most one brief follow-up question, only when necessary."
)
SYSTEM_MESSAGE = VOICE_RESPONSE_INSTRUCTIONS
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def emit_turn_error(stage: str) -> None:
    channel = current_channel.get()
    if channel is not None:
        channel.send(json.dumps({"type": "error", "message": f"{stage} failed"}))


@dataclass(frozen=True)
class ResolvedVoice:
    name: str
    system_message: str
    reference_audio: bytes | None = None


class InferencePipeline(Protocol):
    def transcribe(self, audio: bytes, filename: str) -> str: ...

    def complete(self, messages: list[dict[str, str]]) -> str: ...

    def stream_complete(self, messages: list[dict[str, str]]) -> Iterator[str]: ...

    def stream_speak(
        self,
        text: str,
        voice: str,
        reference_audio: bytes | None = None,
    ) -> Iterator[np.ndarray]: ...


class TurnError(Exception):
    def __init__(self, stage: str, reason: str):
        super().__init__(reason)
        self.stage = stage


class SessionTokens:
    def __init__(self, ttl_seconds: int = TOKEN_TTL_SECONDS):
        self.ttl_seconds = ttl_seconds
        self._tokens: dict[str, tuple[float, str]] = {}

    def create(self, voice: str = DEFAULT_VOICE) -> tuple[str, int]:
        now = time.time()
        expires_at = int(now) + self.ttl_seconds
        self._tokens = {token: entry for token, entry in self._tokens.items() if entry[0] > now}
        token = secrets.token_urlsafe(32)
        self._tokens[token] = (float(expires_at), voice)
        return token, expires_at

    def validate(self, token: str) -> bool:
        entry = self._tokens.get(token)
        if entry is None:
            return False
        expires_at, _ = entry
        if expires_at <= time.time():
            del self._tokens[token]
            return False
        return True

    def voice(self, token: str) -> str | None:
        entry = self._tokens.get(token)
        if entry is None or entry[0] <= time.time():
            return None
        return entry[1]


class SessionHistories:
    def __init__(self) -> None:
        self._histories: dict[str, list[dict[str, str]]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def get(
        self,
        session_id: str,
        system_message: str = SYSTEM_MESSAGE,
    ) -> list[dict[str, str]]:
        return list(
            self._histories.get(session_id, [{"role": "system", "content": system_message}])
        )

    def lock(self, session_id: str) -> asyncio.Lock:
        return self._locks.setdefault(session_id, asyncio.Lock())

    def append(
        self,
        session_id: str,
        transcript: str,
        reply: str,
        system_message: str = SYSTEM_MESSAGE,
    ) -> None:
        history = self.get(session_id, system_message)
        history.extend(
            [
                {"role": "user", "content": transcript},
                {"role": "assistant", "content": reply},
            ]
        )
        self._histories[session_id] = [history[0], *history[1:][-MAX_HISTORY_MESSAGES:]]

    def remove(self, session_id: str) -> None:
        self._histories.pop(session_id, None)
        self._locks.pop(session_id, None)


def _wav_bytes(audio: np.ndarray) -> bytes:
    import soundfile as sf

    buffer = io.BytesIO()
    sf.write(buffer, audio, SAMPLE_RATE, format="WAV", subtype="PCM_16")
    return buffer.getvalue()


def resolve_voice(voice: str | None) -> ResolvedVoice:
    requested = (voice or DEFAULT_VOICE).strip()
    if not requested or requested.casefold() == DEFAULT_VOICE:
        return ResolvedVoice(DEFAULT_VOICE, SYSTEM_MESSAGE)

    persona_name = LEGACY_VOICE_ALIASES.get(requested.casefold(), requested)
    persona_dir = (
        next(
            (
                path
                for path in REFERENCE_VOICES_DIR.iterdir()
                if path.is_dir() and path.name.casefold() == persona_name.casefold()
            ),
            None,
        )
        if REFERENCE_VOICES_DIR.is_dir()
        else None
    )
    if persona_dir is None:
        return ResolvedVoice(DEFAULT_VOICE, SYSTEM_MESSAGE)

    manifest_path = persona_dir / "manifest.json"
    prompt_path = persona_dir / "voice-prompt.md"
    reference_audio_path = persona_dir / "reference.wav"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        prompt = prompt_path.read_text(encoding="utf-8").strip()
        reference_audio = reference_audio_path.read_bytes()
    except (OSError, ValueError):
        logger.exception("Unable to load persona assets for %s", persona_dir.name)
        return ResolvedVoice(DEFAULT_VOICE, SYSTEM_MESSAGE)

    if not isinstance(manifest, dict) or not prompt or not reference_audio:
        logger.error("Persona assets are incomplete for %s", persona_dir.name)
        return ResolvedVoice(DEFAULT_VOICE, SYSTEM_MESSAGE)
    return ResolvedVoice(
        requested,
        f"{prompt}\n\n{VOICE_RESPONSE_INSTRUCTIONS}",
        reference_audio,
    )


def _float_audio(audio: np.ndarray) -> np.ndarray:
    samples = np.asarray(audio)
    if samples.ndim > 1:
        if samples.shape[0] == 1:
            samples = samples.reshape(-1)
        elif samples.shape[-1] == 1:
            samples = samples.reshape(-1)
        else:
            raise TurnError("stt", "input audio must be mono")
    samples = samples.reshape(-1)
    if samples.dtype == np.int16:
        values = samples.astype(np.float32) / 32768.0
    else:
        values = samples.astype(np.float32)
    if values.size == 0 or not np.isfinite(values).all():
        raise TurnError("stt", "input audio is empty or invalid")
    if float(np.max(np.abs(values))) < 0.005:
        raise TurnError("stt", "input audio is silent")
    return values


def run_turn(
    audio: np.ndarray,
    sample_rate: int,
    client: InferencePipeline,
    history: list[dict[str, str]],
) -> tuple[str, str]:
    transcript = transcribe_turn(audio, sample_rate, client)

    messages = [*history, {"role": "user", "content": transcript}]
    try:
        reply = client.complete(messages)
        if not reply.strip():
            raise ValueError("empty reply")
    except Exception as error:
        raise TurnError("llm", "completion failed") from error

    return transcript, reply


def transcribe_turn(
    audio: np.ndarray,
    sample_rate: int,
    client: InferencePipeline,
) -> str:
    if sample_rate != SAMPLE_RATE:
        raise TurnError("stt", "input sample rate is not 24 kHz")
    samples = _float_audio(audio)
    minimum_sample_count = int(SAMPLE_RATE * MIN_STT_AUDIO_DURATION_SECONDS)
    if samples.size < minimum_sample_count:
        padding = minimum_sample_count - samples.size
        samples = np.pad(samples, (padding // 2, padding - padding // 2))
    try:
        transcript = client.transcribe(_wav_bytes(samples), "audio.wav")
        if not transcript.strip():
            raise ValueError("empty transcript")
    except Exception as error:
        raise TurnError("stt", "transcription failed") from error
    return transcript.strip()


def build_app(
    inference_client: InferencePipeline | None = None,
    token_store: SessionTokens | None = None,
    client_secret_auth_token: str | None = None,
    turn_credentials_provider: Callable[[], Any] | None = None,
) -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    from fastrtc import (
        AlgoOptions,
        ReplyOnPause,
        SileroVadOptions,
        Stream,
        get_cloudflare_turn_credentials,
        get_cloudflare_turn_credentials_async,
        get_current_context,
    )
    from fastrtc.stream import Body

    client = inference_client if inference_client is not None else InferenceClient.from_env()
    tokens = token_store if token_store is not None else SessionTokens()
    trusted_server_token = client_secret_auth_token or os.environ.get("VOICE_WORKER_AUTH_TOKEN")
    huggingface_token = os.environ.get("SECRET_HUGGINGFACE_TOKEN")
    if turn_credentials_provider is None:
        if not huggingface_token:
            raise RuntimeError("SECRET_HUGGINGFACE_TOKEN is required for TURN credentials")
        from huggingface_hub import login

        login(token=huggingface_token, add_to_git_credential=False)

    server_turn_configuration = (
        get_cloudflare_turn_credentials(hf_token=huggingface_token, ttl=360_000)
        if turn_credentials_provider is None
        else None
    )

    async def get_turn_configuration() -> dict[str, Any]:
        if turn_credentials_provider is not None:
            return await turn_credentials_provider()
        return await get_cloudflare_turn_credentials_async(
            hf_token=huggingface_token,
            ttl=600,
        )

    histories = SessionHistories()
    session_voices: dict[str, str] = {}
    session_trace_ids: dict[str, str] = {}
    quiet_turn_audio: dict[str, np.ndarray] = {}
    heartbeat = np.zeros((1, SAMPLE_RATE // 10), dtype=np.int16)

    class InterruptOnSpeechHandler(ReplyOnPause):
        """Stop an in-progress reply when the user starts talking.

        ``ReplyOnPause`` only interrupts on a detected pause. This handler also
        bumps a per-turn epoch on the speech-onset edge so ``on_turn`` can stop
        producing audio while the interrupting utterance is still being spoken.
        """

        def __init__(self, on_turn, *args, **kwargs):
            self._on_turn = on_turn
            self.turn_epoch = 0
            self._interrupted = False

            async def turn(audio):
                async for item in on_turn(audio, self):
                    yield item

            super().__init__(turn, *args, **kwargs)

        def copy(self):
            return InterruptOnSpeechHandler(
                self._on_turn,
                startup_fn=self.startup_fn,
                algo_options=self.algo_options,
                model_options=self.model_options,
                can_interrupt=self.can_interrupt,
                expected_layout=self.expected_layout,
                output_sample_rate=self.output_sample_rate,
                output_frame_size=self.output_frame_size,
                input_sample_rate=self.input_sample_rate,
                model=self.model,
                needs_args=self.needs_args,
            )

        def receive(self, frame):
            was_talking = self.state.started_talking
            super().receive(frame)
            if self.can_interrupt and self.state.started_talking and not was_talking:
                self.turn_epoch += 1
                self.clear_queue()

        def reset(self):
            stream = self.state.stream if self._interrupted else None
            sampling_rate = self.state.sampling_rate
            super().reset()
            if stream is not None:
                self.state.stream = stream
                self.state.sampling_rate = sampling_rate
                self.state.started_talking = True
            self._interrupted = False

    async def wait_with_heartbeat(task: asyncio.Task[Any]):
        while not task.done():
            done, _ = await asyncio.wait({task}, timeout=TURN_HEARTBEAT_SECONDS)
            if not done:
                yield SAMPLE_RATE, heartbeat

    async def on_turn(audio: tuple[int, np.ndarray], handler: InterruptOnSpeechHandler):
        turn_started = time.monotonic()
        session_id = get_current_context().webrtc_id
        trace_id = session_trace_ids.get(session_id, session_id)
        turn_epoch = handler.turn_epoch

        def abort_if_interrupted(stage: str) -> bool:
            if handler.turn_epoch == turn_epoch:
                return False
            handler._interrupted = True
            logger.info(
                "[voice-trace] trace_id=%s event=turn.interrupted stage=%s session=%s",
                trace_id,
                stage,
                session_id,
            )
            return True

        logger.info(
            "[voice-trace] trace_id=%s event=turn.audio.received session=%s", trace_id, session_id
        )
        sample_rate, samples = audio
        lock = histories.lock(session_id)
        voice_config = await asyncio.to_thread(
            resolve_voice,
            session_voices.get(session_id),
        )
        voice_name = voice_config.name
        system_message = voice_config.system_message
        try:
            async with lock:
                samples = np.asarray(samples).reshape(-1)
                pending_audio = quiet_turn_audio.get(session_id)
                if pending_audio is not None:
                    samples = np.concatenate((pending_audio, samples))

                normalized_samples = samples.astype(np.float32)
                if samples.dtype == np.int16:
                    normalized_samples /= 32768.0
                input_rms = float(np.sqrt(np.mean(np.square(normalized_samples, dtype=np.float64))))
                if input_rms < TURN_ACTIVE_AUDIO_RMS_THRESHOLD:
                    if samples.size / sample_rate < TURN_SILENCE_ERROR_DURATION:
                        quiet_turn_audio[session_id] = samples.copy()
                        return
                    quiet_turn_audio.pop(session_id, None)
                    raise TurnError("stt", "input audio is silent")
                quiet_turn_audio.pop(session_id, None)
                history_snapshot = histories.get(session_id, system_message)

            logger.info(
                "[voice-trace] trace_id=%s event=turn.audio.accepted session=%s sample_rate=%d samples=%d rms=%.6f",
                trace_id,
                session_id,
                sample_rate,
                samples.size,
                input_rms,
            )

            def transcribe_traced() -> str:
                worker_trace_token = TRACE_ID.set(trace_id)
                try:
                    return transcribe_turn(samples, sample_rate, client)
                finally:
                    TRACE_ID.reset(worker_trace_token)

            turn_task = asyncio.create_task(asyncio.to_thread(transcribe_traced))
            logger.info(
                "[voice-trace] trace_id=%s event=turn.stage.started stage=stt session=%s",
                trace_id,
                session_id,
            )
            async for frame in wait_with_heartbeat(turn_task):
                yield frame
            transcript = await turn_task
            logger.info(
                "[voice-trace] trace_id=%s event=turn.stage.completed stage=stt session=%s transcript=%s",
                trace_id,
                session_id,
                json.dumps(transcript, ensure_ascii=False),
            )
            if abort_if_interrupted("stt"):
                return
            audio_queue: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)
            stop_stream = threading.Event()
            reply_parts: list[str] = []

            def send_stream_item(item: tuple[str, Any]) -> bool:
                while not stop_stream.is_set():
                    try:
                        audio_queue.put(item, timeout=0.1)
                        return True
                    except queue.Full:
                        continue
                return False

            def transcribe_reply_text() -> None:
                text_queue: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=8)

                def produce_text() -> None:
                    worker_trace_token = TRACE_ID.set(trace_id)
                    try:
                        messages = [
                            *history_snapshot,
                            {"role": "user", "content": transcript},
                        ]
                        for text in client.stream_complete(messages):
                            if not isinstance(text, str) or not text:
                                continue
                            while not stop_stream.is_set():
                                try:
                                    text_queue.put(("text", text), timeout=0.1)
                                    break
                                except queue.Full:
                                    continue
                    except Exception as error:
                        while not stop_stream.is_set():
                            try:
                                text_queue.put(("error", error), timeout=0.1)
                                break
                            except queue.Full:
                                continue
                    finally:
                        while not stop_stream.is_set():
                            try:
                                text_queue.put(("done", None), timeout=0.1)
                                break
                            except queue.Full:
                                continue
                        TRACE_ID.reset(worker_trace_token)

                llm_thread = threading.Thread(target=produce_text, daemon=True)
                logger.info(
                    "[voice-trace] trace_id=%s event=turn.stage.started stage=llm session=%s history_messages=%d input=%s",
                    trace_id,
                    session_id,
                    len(history_snapshot),
                    json.dumps(transcript, ensure_ascii=False),
                )
                llm_thread.start()
                pending = ""
                try:
                    while True:
                        item_type, item = text_queue.get()
                        if item_type == "error":
                            raise TurnError("llm", "streaming completion failed") from item
                        if item_type == "text":
                            reply_parts.append(item)
                            pending += item
                            while match := re.search(r"[.!?](?:[ \t\n]|$)", pending):
                                segment = pending[: match.end()].strip()
                                pending = pending[match.end() :].lstrip()
                                if segment:
                                    for chunk in client.stream_speak(
                                        segment,
                                        voice_name,
                                        voice_config.reference_audio,
                                    ):
                                        if not send_stream_item(("chunk", chunk)):
                                            return
                        else:
                            if pending.strip():
                                for chunk in client.stream_speak(
                                    pending.strip(),
                                    voice_name,
                                    voice_config.reference_audio,
                                ):
                                    if not send_stream_item(("chunk", chunk)):
                                        return
                            break
                    if not "".join(reply_parts).strip():
                        raise TurnError("llm", "completion returned an empty reply")
                finally:
                    llm_thread.join(timeout=1)

            def produce_audio() -> None:
                worker_trace_token = TRACE_ID.set(trace_id)
                try:
                    transcribe_reply_text()
                except TurnError as error:
                    send_stream_item(("error", error))
                except Exception:
                    send_stream_item(("error", TurnError("tts", "speech synthesis failed")))
                    logger.exception("realtime turn producer failed stage=tts")
                finally:
                    send_stream_item(("done", None))
                    TRACE_ID.reset(worker_trace_token)

            producer_task = asyncio.create_task(asyncio.to_thread(produce_audio))
            logger.info(
                "[voice-trace] trace_id=%s event=turn.response-pipeline.started session=%s elapsed_ms=%d",
                trace_id,
                session_id,
                round((time.monotonic() - turn_started) * 1000),
            )
            total_square_sum = 0.0
            total_samples = 0
            audio_chunks = 0
            audible = False
            while True:
                try:
                    item_type, chunk = await asyncio.to_thread(
                        audio_queue.get, True, TURN_HEARTBEAT_SECONDS
                    )
                except queue.Empty:
                    if abort_if_interrupted("tts"):
                        return
                    yield SAMPLE_RATE, heartbeat
                    continue
                if abort_if_interrupted("tts"):
                    return
                if item_type == "done":
                    break
                if item_type == "error":
                    if isinstance(chunk, TurnError):
                        raise chunk
                    if isinstance(chunk, Exception):
                        raise chunk
                    raise RuntimeError("TTS stream failed")
                chunk_samples = np.asarray(chunk)
                if (
                    chunk_samples.dtype != np.int16
                    or chunk_samples.ndim != 1
                    or chunk_samples.size == 0
                ):
                    raise ValueError("TTS stream returned invalid audio chunk")
                if not np.isfinite(chunk_samples).all():
                    raise ValueError("TTS stream returned non-finite audio")
                if float(np.max(np.abs(chunk_samples.astype(np.float32)))) < 32:
                    continue
                audible = True
                total_square_sum += float(np.sum(np.square(chunk_samples.astype(np.float64))))
                total_samples += chunk_samples.size
                audio_chunks += 1
                if audio_chunks == 1:
                    logger.info(
                        "[voice-trace] trace_id=%s event=turn.audio.first-chunk session=%s samples=%d peak=%d",
                        trace_id,
                        session_id,
                        chunk_samples.size,
                        int(np.max(np.abs(chunk_samples.astype(np.int32)))),
                    )
                yield SAMPLE_RATE, chunk_samples.reshape(1, -1)
            await producer_task
            logger.info(
                "[voice-trace] trace_id=%s event=turn.response-pipeline.finished session=%s elapsed_ms=%d response=%s",
                trace_id,
                session_id,
                round((time.monotonic() - turn_started) * 1000),
                json.dumps("".join(reply_parts).strip(), ensure_ascii=False),
            )
            if not audible:
                raise TurnError("tts", "speech synthesis returned empty or silent audio")
            logger.info(
                "[voice-trace] trace_id=%s event=turn.audio.completed sample_rate=%d samples=%d output_rms=%.6f elapsed_ms=%d",
                trace_id,
                SAMPLE_RATE,
                total_samples,
                float(np.sqrt(total_square_sum / total_samples)) if total_samples else 0.0,
                round((time.monotonic() - turn_started) * 1000),
            )
            reply = "".join(reply_parts).strip()
            async with lock:
                histories.append(session_id, transcript, reply, system_message)
        except TurnError as error:
            logger.warning(
                "[voice-trace] trace_id=%s event=turn.failed stage=%s reason=%s",
                trace_id,
                error.stage,
                str(error),
            )
            quiet_turn_audio.pop(session_id, None)
            emit_turn_error(error.stage)
            return
        except Exception:
            logger.exception(
                "[voice-trace] trace_id=%s event=turn.failed stage=tts reason=speech synthesis failed",
                trace_id,
            )
            emit_turn_error("tts")
            return
        finally:
            if "stop_stream" in locals():
                stop_stream.set()
            producer = locals().get("producer_task")
            if producer is not None:
                producer.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await producer
        logger.info(
            "[voice-trace] trace_id=%s event=turn.completed transcript=%s response=%s output_rms=%.6f elapsed_ms=%d",
            trace_id,
            json.dumps(transcript, ensure_ascii=False),
            json.dumps(reply, ensure_ascii=False),
            float(np.sqrt(total_square_sum / total_samples)),
            round((time.monotonic() - turn_started) * 1000),
        )

    reply_handler = InterruptOnSpeechHandler(
        on_turn,
        algo_options=AlgoOptions(
            audio_chunk_duration=TURN_AUDIO_CHUNK_DURATION,
            started_talking_threshold=TURN_STARTED_TALKING_THRESHOLD,
            speech_threshold=TURN_SPEECH_THRESHOLD,
        ),
        model_options=SileroVadOptions(
            min_speech_duration_ms=TURN_MIN_SPEECH_DURATION_MS,
        ),
        can_interrupt=True,
        expected_layout="mono",
        input_sample_rate=SAMPLE_RATE,
        output_sample_rate=SAMPLE_RATE,
    )

    class SessionStream(Stream):
        def clean_up(self, webrtc_id: str):
            histories.remove(webrtc_id)
            session_voices.pop(webrtc_id, None)
            session_trace_ids.pop(webrtc_id, None)
            quiet_turn_audio.pop(webrtc_id, None)
            return super().clean_up(webrtc_id)

    stream = SessionStream(
        handler=reply_handler,
        modality="audio",
        mode="send-receive",
        concurrency_limit=2,
        rtc_configuration=get_turn_configuration,
        server_rtc_configuration=server_turn_configuration,
    )
    app = FastAPI(title="worker-voice")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["POST"],
        allow_headers=["Authorization", "Content-Type", "X-Voice-Trace-Id"],
    )
    app.state.stream = stream
    app.state.turn_handler = on_turn
    app.state.histories = histories

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(
        "/v1/realtime/client_secrets",
        response_model=ClientSecretOutput,
        response_model_exclude_none=True,
    )
    async def create_client_secret(
        request: ClientSecretInput, http_request: Request, response: Response
    ) -> ClientSecretOutput:
        trace_id = http_request.headers.get("x-voice-trace-id", "")[:100] or uuid.uuid4().hex
        logger.info(
            "[voice-trace] trace_id=%s event=client-secrets.request method=POST path=/v1/realtime/client_secrets header_names=authorization,content-type,x-voice-trace-id authorization=%s voice=%s",
            trace_id,
            "present-redacted" if http_request.headers.get("authorization") else "absent",
            request.session.voice if request.session and request.session.voice else "alloy",
        )
        authorization = http_request.headers.get("authorization", "")
        scheme, _, supplied_token = authorization.partition(" ")
        if not trusted_server_token:
            logger.warning(
                "[voice-trace] trace_id=%s event=client-secrets.rejected reason=auth_not_configured",
                trace_id,
            )
            raise HTTPException(status_code=503, detail="Session authentication is not configured")
        if scheme.casefold() != "bearer" or not hmac.compare_digest(
            supplied_token.encode(), trusted_server_token.encode()
        ):
            logger.warning(
                "[voice-trace] trace_id=%s event=client-secrets.rejected reason=invalid_server_credential",
                trace_id,
            )
            raise HTTPException(status_code=401, detail="Invalid server credential")
        logger.info(
            "[voice-trace] trace_id=%s event=client-secrets.authenticated resolving_turn=true",
            trace_id,
        )
        try:
            rtc_configuration = await stream.resolve_rtc_configuration()
        except Exception as error:
            logger.exception(
                "[voice-trace] trace_id=%s event=client-secrets.failed reason=turn_credentials_unavailable",
                trace_id,
            )
            raise HTTPException(
                status_code=503,
                detail="TURN credentials are unavailable",
            ) from error
        logger.info(
            "[voice-trace] trace_id=%s event=client-secrets.turn-resolved ice_servers=%d",
            trace_id,
            len(rtc_configuration.get("iceServers", [])),
        )
        requested_voice = request.session.voice if request.session is not None else None
        voice_config = await asyncio.to_thread(resolve_voice, requested_voice)
        token, expires_at = tokens.create(voice_config.name)
        logger.info(
            "[voice-trace] trace_id=%s event=client-secrets.completed voice=%s token=issued-redacted expires_at=%d",
            trace_id,
            voice_config.name,
            expires_at,
        )
        response.headers["Cache-Control"] = "no-store"
        session = request.session or RealtimeSession()
        session = session.model_copy(update={"voice": voice_config.name})
        return ClientSecretOutput(
            value=token,
            expires_at=expires_at,
            session=session,
            rtc_configuration=rtc_configuration,
        )

    @app.post("/v1/realtime/calls")
    async def realtime_call(request: Request) -> Response:
        trace_id = request.headers.get("x-voice-trace-id", "")[:100] or uuid.uuid4().hex
        started_at = time.monotonic()
        logger.info(
            "[voice-trace] trace_id=%s event=rtc.offer.request method=POST path=/v1/realtime/calls header_names=authorization,content-type,x-voice-trace-id authorization=%s",
            trace_id,
            "present-redacted" if request.headers.get("authorization") else "absent",
        )
        authorization = request.headers.get("authorization", "")
        scheme, _, token = authorization.partition(" ")
        if scheme.casefold() != "bearer" or not tokens.validate(token):
            logger.warning(
                "[voice-trace] trace_id=%s event=rtc.offer.rejected reason=invalid_or_expired_session_token",
                trace_id,
            )
            raise HTTPException(status_code=401, detail="Invalid or expired session token")
        form = await request.form()
        sdp = form.get("sdp")
        if not isinstance(sdp, str) or not sdp.strip():
            logger.warning(
                "[voice-trace] trace_id=%s event=rtc.offer.rejected reason=missing_sdp form_fields=%s",
                trace_id,
                sorted(form.keys()),
            )
            raise HTTPException(status_code=422, detail="sdp is required")
        webrtc_id = uuid.uuid4().hex
        voice_name = tokens.voice(token)
        if voice_name is None:
            raise HTTPException(status_code=401, detail="Invalid or expired session token")
        session_voices[webrtc_id] = voice_name
        session_trace_ids[webrtc_id] = trace_id
        body = Body(sdp=sdp, type="offer", webrtc_id=webrtc_id)
        logger.info(
            "[voice-trace] trace_id=%s event=rtc.offer.accepted session=%s form_fields=%s sdp_chars=%d sdp=redacted",
            trace_id,
            webrtc_id,
            sorted(form.keys()),
            len(sdp),
        )
        try:
            answer = await stream.offer(body)
        except Exception as error:
            session_voices.pop(webrtc_id, None)
            logger.exception(
                "[voice-trace] trace_id=%s event=rtc.offer.failed session=%s error_type=%s",
                trace_id,
                webrtc_id,
                type(error).__name__,
            )
            raise HTTPException(
                status_code=502,
                detail="WebRTC offer negotiation failed",
            ) from error
        if not isinstance(answer, dict) or not isinstance(answer.get("sdp"), str):
            answer_type = type(answer).__name__
            answer_status = getattr(answer, "status_code", None)
            answer_body = getattr(answer, "body", b"")
            answer_body_bytes = len(answer_body) if isinstance(answer_body, bytes) else None
            logger.error(
                "[voice-trace] trace_id=%s event=rtc.offer.failed session=%s reason=invalid_answer answer_type=%s answer_status=%s answer_body_bytes=%s answer=redacted",
                trace_id,
                webrtc_id,
                answer_type,
                answer_status,
                answer_body_bytes,
            )
            raise HTTPException(
                status_code=502,
                detail="WebRTC negotiation returned an invalid answer",
            )
        logger.info(
            "[voice-trace] trace_id=%s event=rtc.offer.response session=%s status=200 content_type=application/sdp answer_chars=%d answer=redacted elapsed_ms=%d",
            trace_id,
            webrtc_id,
            len(answer["sdp"]),
            round((time.monotonic() - started_at) * 1000),
        )
        response = Response(content=answer["sdp"], media_type="application/sdp")
        response.headers["X-Voice-Trace-Id"] = trace_id
        return response

    return app
