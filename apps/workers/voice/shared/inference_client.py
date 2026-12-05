from __future__ import annotations

import base64
import contextvars
import io
import json
import logging
import os
import time
import wave
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx
import numpy as np

if TYPE_CHECKING:
    from collections.abc import Iterator

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
TRACE_ID: contextvars.ContextVar[str] = contextvars.ContextVar("voice_trace_id", default="-")

INFERENCE_TIMEOUT = httpx.Timeout(connect=2.0, read=120.0, write=2.0, pool=1.0)
LLM_TIMEOUT = httpx.Timeout(connect=2.0, read=120.0, write=2.0, pool=1.0)
TTS_TIMEOUT = httpx.Timeout(connect=2.0, read=600.0, write=2.0, pool=1.0)
STT_MODEL = "parakeet_tdt_0_6b_v3"


@dataclass(frozen=True)
class InferenceEndpoint:
    url: str
    api_key: str
    model: str = "configured"
    max_tokens: int = 256


class InferenceClient:
    def __init__(
        self,
        stt: InferenceEndpoint,
        llm: InferenceEndpoint,
        tts: InferenceEndpoint,
        timeout: httpx.Timeout | float = INFERENCE_TIMEOUT,
        transport: httpx.BaseTransport | None = None,
    ):
        self.stt = stt
        self.llm = llm
        self.tts = tts
        self.timeout = timeout
        self.transport = transport

    @classmethod
    def from_env(cls) -> InferenceClient:
        def endpoint(
            name: str,
            url: str | None,
            api_key: str | None,
            model: str = "configured",
            max_tokens: int = 256,
        ) -> InferenceEndpoint:
            resolved_url = (url or "").strip()
            resolved_key = (api_key or "").strip()
            if not resolved_url or not resolved_key:
                raise RuntimeError(f"{name} endpoint URL and credential must be configured")
            return InferenceEndpoint(
                url=resolved_url,
                api_key=resolved_key,
                model=model,
                max_tokens=max_tokens,
            )

        return cls(
            stt=endpoint(
                "STT Audio Transcriptions",
                os.environ.get("STT_AUDIO_TRANSCRIPTIONS_API_URL"),
                os.environ.get("STT_AUDIO_TRANSCRIPTIONS_API_KEY"),
                model=STT_MODEL,
            ),
            llm=endpoint(
                "LLM Chat Completions",
                os.environ.get("LLM_CHAT_COMPLETIONS_API_URL"),
                os.environ.get("LLM_CHAT_COMPLETIONS_API_KEY"),
                model=os.environ.get("LLM_CHAT_COMPLETIONS_MODEL", "configured"),
                max_tokens=int(os.environ.get("LLM_CHAT_COMPLETIONS_MAX_TOKENS", "256")),
            ),
            tts=endpoint(
                "TTS Audio Speech",
                os.environ.get("TTS_AUDIO_SPEECH_API_URL"),
                os.environ.get("TTS_AUDIO_SPEECH_API_KEY"),
            ),
        )

    def _post(
        self,
        endpoint: InferenceEndpoint,
        path: str,
        timeout: httpx.Timeout | float | None = None,
        **kwargs,
    ) -> httpx.Response:
        url = endpoint.url.rstrip("/")
        if not url.endswith(path):
            url += path
        stage = {
            "/v1/audio/transcriptions": "stt",
            "/v1/chat/completions": "llm",
            "/v1/audio/speech": "tts",
        }.get(path, "inference")
        started = time.monotonic()
        logger.info(
            "[voice-trace] trace_id=%s event=inference.request stage=%s endpoint=%s method=POST path=%s header_names=authorization,content-type authorization=present-redacted",
            TRACE_ID.get(),
            stage,
            urlsplit(url).hostname,
            path,
        )
        try:
            with httpx.Client(
                timeout=self.timeout if timeout is None else timeout,
                transport=self.transport,
                headers={
                    "Authorization": f"Bearer {endpoint.api_key}",
                    "X-Voice-Trace-Id": TRACE_ID.get(),
                },
            ) as client:
                response = client.post(url, **kwargs)
                logger.info(
                    "[voice-trace] trace_id=%s event=inference.response stage=%s status=%d content_type=%s elapsed_ms=%d response_body=not_logged",
                    TRACE_ID.get(),
                    stage,
                    response.status_code,
                    response.headers.get("content-type", "unknown"),
                    round((time.monotonic() - started) * 1000),
                )
                response.raise_for_status()
                return response
        except httpx.TimeoutException as error:
            logger.exception(
                "inference request timed out stage=%s endpoint=%s elapsed_ms=%d",
                stage,
                urlsplit(url).hostname,
                round((time.monotonic() - started) * 1000),
            )
            raise RuntimeError("Inference endpoint timed out") from error
        except httpx.HTTPStatusError as error:
            logger.error(
                "[voice-trace] trace_id=%s event=inference.rejected stage=%s status=%d response_body=not_logged elapsed_ms=%d",
                TRACE_ID.get(),
                stage,
                error.response.status_code,
                round((time.monotonic() - started) * 1000),
            )
            raise RuntimeError(
                f"Inference endpoint returned HTTP {error.response.status_code}"
            ) from error
        except httpx.RequestError as error:
            logger.exception(
                "inference transport failed stage=%s endpoint=%s error_type=%s elapsed_ms=%d",
                stage,
                urlsplit(url).hostname,
                type(error).__name__,
                round((time.monotonic() - started) * 1000),
            )
            raise RuntimeError("Inference endpoint request failed") from error

    def transcribe(self, audio: bytes, filename: str) -> str:
        try:
            with wave.open(io.BytesIO(audio), "rb") as wav:
                frame_count = wav.getnframes()
                frame_rate = wav.getframerate()
                frames = wav.readframes(frame_count)
                pcm = (
                    np.frombuffer(frames, dtype="<i2")
                    if wav.getsampwidth() == 2
                    else np.array([], dtype=np.int16)
                )
                audio_rms = (
                    float(np.sqrt(np.mean(np.square(pcm.astype(np.float64) / 32768.0))))
                    if pcm.size
                    else 0.0
                )
                audio_duration = frame_count / frame_rate if frame_rate else 0.0
                sample_rate, channels = frame_rate, wav.getnchannels()
        except (wave.Error, EOFError):
            sample_rate, channels, audio_duration, audio_rms = 0, 0, 0.0, 0.0
        logger.info(
            "[voice-trace] trace_id=%s event=inference.request-payload stage=stt header_names=model,response_format,file content_type=audio/wav bytes=%d sample_rate=%d channels=%d duration_seconds=%.3f rms=%.6f audio=redacted",
            TRACE_ID.get(),
            len(audio),
            sample_rate,
            channels,
            audio_duration,
            audio_rms,
        )
        response = self._post(
            self.stt,
            "/v1/audio/transcriptions",
            files={"file": (filename, audio, "audio/wav")},
            data={"model": self.stt.model, "response_format": "json"},
        )
        try:
            text = response.json()["text"]
        except (ValueError, KeyError, TypeError) as error:
            raise RuntimeError("Audio Transcriptions returned an invalid response") from error
        if not isinstance(text, str) or not text.strip():
            raise RuntimeError("Audio Transcriptions returned an empty transcript")
        logger.info(
            "[voice-trace] trace_id=%s event=inference.response-payload stage=stt transcript=%s",
            TRACE_ID.get(),
            json.dumps(text.strip(), ensure_ascii=False),
        )
        return text.strip()

    def complete(self, messages: list[dict[str, str]]) -> str:
        payload = self._completion_payload(messages)
        response = self._post(
            self.llm,
            "/v1/chat/completions",
            timeout=LLM_TIMEOUT,
            json=payload,
        )
        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise RuntimeError("Chat Completions returned an invalid response") from error
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("Chat Completions returned an empty reply")
        return content.strip()

    def stream_complete(self, messages: list[dict[str, str]]) -> Iterator[str]:
        url = self.llm.url.rstrip("/")
        path = "/v1/chat/completions"
        if not url.endswith(path):
            url += path
        started = time.monotonic()
        characters = 0
        first_byte = True
        first_content = True
        response_parts: list[str] = []
        logger.info(
            "[voice-trace] trace_id=%s event=inference.request stage=llm endpoint=%s method=POST path=%s header_names=authorization,content-type authorization=present-redacted messages=%s",
            TRACE_ID.get(),
            urlsplit(url).hostname,
            path,
            json.dumps(messages, ensure_ascii=False),
        )
        payload = self._completion_payload(messages)
        payload["stream"] = True
        try:
            with httpx.Client(
                timeout=LLM_TIMEOUT,
                transport=self.transport,
                headers={
                    "Authorization": f"Bearer {self.llm.api_key}",
                    "X-Voice-Trace-Id": TRACE_ID.get(),
                },
            ) as client:
                with client.stream(
                    "POST",
                    url,
                    json=payload,
                ) as response:
                    logger.info(
                        "[voice-trace] trace_id=%s event=inference.response stage=llm status=%d content_type=%s elapsed_ms=%d",
                        TRACE_ID.get(),
                        response.status_code,
                        response.headers.get("content-type", "unknown"),
                        round((time.monotonic() - started) * 1000),
                    )
                    response.raise_for_status()
                    pending = bytearray()
                    for chunk in response.iter_bytes():
                        if first_byte:
                            first_byte = False
                            logger.info(
                                "[voice-trace] trace_id=%s event=inference.first-byte stage=llm time_to_first_byte_ms=%d",
                                TRACE_ID.get(),
                                round((time.monotonic() - started) * 1000),
                            )
                        pending.extend(chunk)
                        while b"\n" in pending:
                            raw_line, _, remainder = pending.partition(b"\n")
                            pending = bytearray(remainder)
                            line = raw_line.decode("utf-8").strip()
                            if not line.startswith("data:"):
                                continue
                            data = line[5:].strip()
                            if data == "[DONE]":
                                logger.info(
                                    "[voice-trace] trace_id=%s event=inference.stream-completed stage=llm chars=%d elapsed_ms=%d response=%s",
                                    TRACE_ID.get(),
                                    characters,
                                    round((time.monotonic() - started) * 1000),
                                    json.dumps("".join(response_parts), ensure_ascii=False),
                                )
                                return
                            try:
                                event = json.loads(data)
                            except ValueError as error:
                                raise RuntimeError(
                                    "Chat Completions returned an invalid stream event"
                                ) from error
                            if "error" in event:
                                raise RuntimeError("Chat Completions streaming failed")
                            try:
                                content = event["choices"][0]["delta"].get("content", "")
                            except (KeyError, IndexError, TypeError, AttributeError) as error:
                                raise RuntimeError(
                                    "Chat Completions returned an invalid stream event"
                                ) from error
                            if content:
                                if not isinstance(content, str):
                                    raise RuntimeError(
                                        "Chat Completions returned non-text stream content"
                                    )
                                if first_content:
                                    first_content = False
                                    logger.info(
                                        "[voice-trace] trace_id=%s event=inference.first-content stage=llm time_to_first_content_ms=%d",
                                        TRACE_ID.get(),
                                        round((time.monotonic() - started) * 1000),
                                    )
                                characters += len(content)
                                response_parts.append(content)
                                yield content
        except httpx.TimeoutException as error:
            logger.exception(
                "inference stream timed out stage=llm elapsed_ms=%d",
                round((time.monotonic() - started) * 1000),
            )
            raise RuntimeError("Inference endpoint timed out") from error
        except httpx.HTTPStatusError as error:
            logger.error(
                "inference stream rejected stage=llm status=%d elapsed_ms=%d",
                error.response.status_code,
                round((time.monotonic() - started) * 1000),
            )
            raise RuntimeError(
                f"Inference endpoint returned HTTP {error.response.status_code}"
            ) from error
        except httpx.RequestError as error:
            logger.exception(
                "inference stream transport failed stage=llm error_type=%s elapsed_ms=%d",
                type(error).__name__,
                round((time.monotonic() - started) * 1000),
            )
            raise RuntimeError("Inference endpoint request failed") from error

    def _completion_payload(self, messages: list[dict[str, str]]) -> dict[str, object]:
        payload: dict[str, object] = {
            "model": self.llm.model,
            "messages": messages,
            "temperature": 0.7,
        }
        if self.llm.model == "openai/gpt-oss-20b":
            payload.update(
                max_completion_tokens=self.llm.max_tokens,
                reasoning_effort="low",
                include_reasoning=False,
            )
        else:
            payload["max_tokens"] = self.llm.max_tokens
        return payload

    def stream_speak(
        self,
        text: str,
        voice: str,
        reference_audio: bytes | None = None,
    ) -> Iterator[np.ndarray]:
        request = {
            "model": "configured",
            "input": text,
            "response_format": "pcm",
            "voice": voice,
        }
        if reference_audio is not None:
            request["reference_audio_base64"] = base64.b64encode(reference_audio).decode("ascii")
        url = self.tts.url.rstrip("/")
        path = "/v1/audio/speech"
        if not url.endswith(path):
            url += path
        started = time.monotonic()
        chunks = 0
        samples_count = 0
        first_byte = True
        logger.info(
            "[voice-trace] trace_id=%s event=inference.request stage=tts endpoint=%s method=POST path=%s header_names=authorization,content-type authorization=present-redacted voice=%s input=%s reference_audio_present=%s reference_audio_bytes=%d",
            TRACE_ID.get(),
            urlsplit(url).hostname,
            path,
            json.dumps(voice),
            json.dumps(text, ensure_ascii=False),
            reference_audio is not None,
            len(reference_audio or b""),
        )
        try:
            with httpx.Client(
                timeout=TTS_TIMEOUT,
                transport=self.transport,
                headers={
                    "Authorization": f"Bearer {self.tts.api_key}",
                    "X-Voice-Trace-Id": TRACE_ID.get(),
                },
            ) as client:
                with client.stream("POST", url, json=request) as response:
                    logger.info(
                        "[voice-trace] trace_id=%s event=inference.response stage=tts status=%d content_type=%s model_load_ms=%s voice_setup_ms=%s elapsed_ms=%d response_body=audio-redacted",
                        TRACE_ID.get(),
                        response.status_code,
                        response.headers.get("content-type", "unknown"),
                        response.headers.get("x-tts-model-load-ms", "unknown"),
                        response.headers.get("x-tts-voice-setup-ms", "unknown"),
                        round((time.monotonic() - started) * 1000),
                    )
                    response.raise_for_status()
                    try:
                        sample_rate = int(response.headers["x-sample-rate"])
                    except (KeyError, ValueError) as error:
                        raise RuntimeError(
                            "Audio Speech returned an invalid sample rate"
                        ) from error
                    if sample_rate != 24_000:
                        raise RuntimeError("Audio Speech returned an unsupported sample rate")
                    pending = bytearray()
                    for data in response.iter_bytes():
                        if first_byte and data:
                            first_byte = False
                            logger.info(
                                "[voice-trace] trace_id=%s event=inference.first-byte stage=tts time_to_first_byte_ms=%d",
                                TRACE_ID.get(),
                                round((time.monotonic() - started) * 1000),
                            )
                        pending.extend(data)
                        complete_bytes = len(pending) & ~1
                        if complete_bytes:
                            pcm = bytes(pending[:complete_bytes])
                            del pending[:complete_bytes]
                            samples = np.frombuffer(pcm, dtype="<i2").copy()
                            chunks += 1
                            samples_count += len(samples)
                            yield samples
                    if pending:
                        raise RuntimeError("Audio Speech ended with an incomplete PCM sample")
                    logger.info(
                        "[voice-trace] trace_id=%s event=inference.stream-completed stage=tts chunks=%d samples=%d elapsed_ms=%d",
                        TRACE_ID.get(),
                        chunks,
                        samples_count,
                        round((time.monotonic() - started) * 1000),
                    )
        except httpx.TimeoutException as error:
            logger.exception(
                "inference stream timed out stage=tts elapsed_ms=%d",
                round((time.monotonic() - started) * 1000),
            )
            raise RuntimeError("Inference endpoint timed out") from error
        except httpx.HTTPStatusError as error:
            logger.error(
                "inference stream rejected stage=tts status=%d elapsed_ms=%d",
                error.response.status_code,
                round((time.monotonic() - started) * 1000),
            )
            raise RuntimeError(
                f"Inference endpoint returned HTTP {error.response.status_code}"
            ) from error
        except httpx.RequestError as error:
            logger.exception(
                "inference stream transport failed stage=tts error_type=%s elapsed_ms=%d",
                type(error).__name__,
                round((time.monotonic() - started) * 1000),
            )
            raise RuntimeError("Inference endpoint request failed") from error


def encode_audio(audio: bytes) -> str:
    return base64.b64encode(audio).decode("ascii")
