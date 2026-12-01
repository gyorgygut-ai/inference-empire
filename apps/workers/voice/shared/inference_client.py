from __future__ import annotations

import base64
import json
import logging
import os
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx
import numpy as np

if TYPE_CHECKING:
    from collections.abc import Iterator

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

INFERENCE_TIMEOUT = httpx.Timeout(connect=2.0, read=120.0, write=2.0, pool=1.0)
LLM_TIMEOUT = httpx.Timeout(connect=2.0, read=120.0, write=2.0, pool=1.0)
TTS_TIMEOUT = httpx.Timeout(connect=2.0, read=120.0, write=2.0, pool=1.0)


@dataclass(frozen=True)
class InferenceEndpoint:
    url: str
    api_key: str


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
        def endpoint(name: str, url: str | None, api_key: str | None) -> InferenceEndpoint:
            resolved_url = (url or "").strip()
            resolved_key = (api_key or "").strip()
            if not resolved_url or not resolved_key:
                raise RuntimeError(f"{name} endpoint URL and credential must be configured")
            return InferenceEndpoint(url=resolved_url, api_key=resolved_key)

        return cls(
            stt=endpoint(
                "STT Audio Transcriptions",
                os.environ.get("STT_AUDIO_TRANSCRIPTIONS_API_URL"),
                os.environ.get("STT_AUDIO_TRANSCRIPTIONS_API_KEY"),
            ),
            llm=endpoint(
                "LLM Chat Completions",
                os.environ.get("LLM_CHAT_COMPLETIONS_API_URL"),
                os.environ.get("LLM_CHAT_COMPLETIONS_API_KEY"),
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
            "inference request started stage=%s endpoint=%s",
            stage,
            urlsplit(url).hostname,
        )
        try:
            with httpx.Client(
                timeout=self.timeout if timeout is None else timeout,
                transport=self.transport,
                headers={"Authorization": f"Bearer {endpoint.api_key}"},
            ) as client:
                response = client.post(url, **kwargs)
                logger.info(
                    "inference response stage=%s status=%d elapsed_ms=%d",
                    stage,
                    response.status_code,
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
                "inference request rejected stage=%s status=%d elapsed_ms=%d",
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
        response = self._post(
            self.stt,
            "/v1/audio/transcriptions",
            files={"file": (filename, audio, "audio/wav")},
            data={"model": "configured", "response_format": "json"},
        )
        try:
            text = response.json()["text"]
        except (ValueError, KeyError, TypeError) as error:
            raise RuntimeError("Audio Transcriptions returned an invalid response") from error
        if not isinstance(text, str) or not text.strip():
            raise RuntimeError("Audio Transcriptions returned an empty transcript")
        return text.strip()

    def complete(self, messages: list[dict[str, str]]) -> str:
        response = self._post(
            self.llm,
            "/v1/chat/completions",
            timeout=LLM_TIMEOUT,
            json={
                "model": "configured",
                "messages": messages,
            },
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
        logger.info("inference request started stage=llm endpoint=%s", urlsplit(url).hostname)
        try:
            with httpx.Client(
                timeout=LLM_TIMEOUT,
                transport=self.transport,
                headers={"Authorization": f"Bearer {self.llm.api_key}"},
            ) as client:
                with client.stream(
                    "POST",
                    url,
                    json={"model": "configured", "messages": messages, "stream": True},
                ) as response:
                    logger.info(
                        "inference response stage=llm status=%d elapsed_ms=%d",
                        response.status_code,
                        round((time.monotonic() - started) * 1000),
                    )
                    response.raise_for_status()
                    for line in response.iter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            logger.info(
                                "inference stream completed stage=llm chars=%d elapsed_ms=%d",
                                characters,
                                round((time.monotonic() - started) * 1000),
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
                            yield content
                            characters += len(content)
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

    def stream_speak(
        self,
        text: str,
        voice: str,
        conditioning: bytes | None = None,
        settings: dict[str, float] | None = None,
    ) -> Iterator[np.ndarray]:
        request = {
            "model": "configured",
            "input": text,
            "response_format": "wav",
            "voice": voice,
        }
        if conditioning is not None:
            request["conditioning_base64"] = base64.b64encode(conditioning).decode(
                "ascii"
            )
            request["settings"] = settings or {}
        url = self.tts.url.rstrip("/")
        path = "/v1/audio/speech/stream"
        if not url.endswith(path):
            url += path
        started = time.monotonic()
        chunks = 0
        samples_count = 0
        logger.info("inference request started stage=tts endpoint=%s", urlsplit(url).hostname)
        try:
            with httpx.Client(
                timeout=TTS_TIMEOUT,
                transport=self.transport,
                headers={"Authorization": f"Bearer {self.tts.api_key}"},
            ) as client:
                with client.stream("POST", url, json=request) as response:
                    logger.info(
                        "inference response stage=tts status=%d elapsed_ms=%d",
                        response.status_code,
                        round((time.monotonic() - started) * 1000),
                    )
                    response.raise_for_status()
                    try:
                        sample_rate = int(response.headers["x-sample-rate"])
                    except (KeyError, ValueError) as error:
                        raise RuntimeError(
                            "Audio Speech stream returned an invalid sample rate"
                        ) from error
                    if sample_rate != 24_000:
                        raise RuntimeError(
                            "Audio Speech stream returned an unsupported sample rate"
                        )
                    pending = bytearray()
                    for data in response.iter_bytes():
                        pending.extend(data)
                        complete_bytes = len(pending) & ~1
                        if complete_bytes:
                            samples = bytes(pending[:complete_bytes])
                            del pending[:complete_bytes]
                            decoded = np.frombuffer(samples, dtype="<i2").copy()
                            chunks += 1
                            samples_count += len(decoded)
                            yield decoded
                    if pending:
                        raise RuntimeError(
                            "Audio Speech stream ended with an incomplete PCM sample"
                        )
                    logger.info(
                        "inference stream completed stage=tts chunks=%d samples=%d elapsed_ms=%d",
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
