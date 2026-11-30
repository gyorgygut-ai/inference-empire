from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from dist.contract_llm_chat_completions import (
    Choice,
    Input,
    Output,
    ResponseMessage,
    Usage,
)
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse

from shared.auth import require_bearer_token

if TYPE_CHECKING:
    from collections.abc import Callable

_MODEL_CACHE_DIR = os.environ.get("LLM_MODEL_CACHE_DIR") or str(
    Path(os.environ.get("HF_HOME", "./hf-cache"))
    / "worker-llm"
    / "qwen2_5_3b_instruct"
)
MODELS = {
    "qwen2_5_3b_instruct": {
        "url": "https://huggingface.co/Qwen/Qwen2.5-3B-Instruct",
        "path": _MODEL_CACHE_DIR,
    },
}
MODEL_LOCK = threading.RLock()
MODEL_STATE: dict[str, Any] | None = None
logger = logging.getLogger(__name__)


def _model_loading_options(torch: Any, bitsandbytes_config: Any) -> tuple[dict[str, Any], str]:
    requested_device = os.environ.get("LLM_DEVICE", "auto")
    if requested_device == "mps":
        if not torch.backends.mps.is_available():
            raise RuntimeError("LLM_DEVICE=mps was requested but PyTorch MPS is unavailable")
        return {"device_map": "mps", "torch_dtype": torch.float16}, "mps"
    if requested_device != "auto":
        raise ValueError(f"Unsupported LLM_DEVICE: {requested_device}")

    use_cuda = torch.cuda.is_available()
    options: dict[str, Any] = {
        "device_map": "auto",
        "torch_dtype": torch.float32,
    }
    if use_cuda:
        options["quantization_config"] = bitsandbytes_config(
            load_in_4bit=True,
            bnb_4bit_compute_dtype=torch.float16,
        )
        options["torch_dtype"] = torch.float16
    return options, "cuda" if use_cuda else "auto"


def _profile(event: str, **metrics: Any) -> None:
    if os.environ.get("LLM_PROFILE_INFERENCE") == "1":
        print(
            "LLM_PROFILE "
            + json.dumps({"event": event, **metrics}, sort_keys=True, default=str),
            flush=True,
        )


def load_model() -> dict[str, Any]:
    global MODEL_STATE

    with MODEL_LOCK:
        if MODEL_STATE is not None:
            return MODEL_STATE

        load_started = time.perf_counter()
        hf_token = os.environ["SECRET_HUGGINGFACE_TOKEN"]
        from huggingface_hub import login, snapshot_download

        login(token=hf_token, add_to_git_credential=False)
        import torch
        from transformers import (
            AutoModelForCausalLM,
            AutoTokenizer,
            BitsAndBytesConfig,
        )

        model_path = Path(
            snapshot_download(
                repo_id=urlparse(MODELS["qwen2_5_3b_instruct"]["url"]).path.strip("/"),
                cache_dir=MODELS["qwen2_5_3b_instruct"]["path"],
                token=hf_token,
            )
        )
        options, selected_device = _model_loading_options(torch, BitsAndBytesConfig)
        model = AutoModelForCausalLM.from_pretrained(
            str(model_path),
            **options,
        )
        device_map = getattr(model, "hf_device_map", {})
        if selected_device == "mps" and any(
            device == "disk" for device in device_map.values()
        ):
            raise RuntimeError(f"MPS model unexpectedly offloaded weights to disk: {device_map}")

        MODEL_STATE = {
            "model": model,
            "tokenizer": AutoTokenizer.from_pretrained(str(model_path)),
        }
        _profile(
            "model_loaded",
            duration_s=round(time.perf_counter() - load_started, 3),
            selected_device=selected_device,
            device_map=device_map,
            dtype=str(options["torch_dtype"]),
        )
        return MODEL_STATE


def generate_reply(
    request: Input,
    model_state: dict[str, Any] | None = None,
) -> tuple[str, int, int]:
    state = model_state if model_state is not None else load_model()
    tokenizer = state["tokenizer"]
    model = state["model"]
    prompt = tokenizer.apply_chat_template(
        [message.model_dump() for message in request.messages],
        tokenize=False,
        add_generation_prompt=True,
    )
    inputs = tokenizer(prompt, return_tensors="pt").to(model.device)
    temperature = request.temperature if request.temperature is not None else 0.7
    max_tokens = request.max_tokens if request.max_tokens is not None else 128
    generation_options: dict[str, Any] = {
        "max_new_tokens": max_tokens,
        "do_sample": temperature > 0,
    }

    if temperature > 0:
        generation_options["temperature"] = temperature

    with MODEL_LOCK:
        generated = model.generate(**inputs, **generation_options)

    prompt_tokens = int(inputs.input_ids.shape[-1])
    completion_tokens = int(generated.shape[-1] - prompt_tokens)
    reply = tokenizer.decode(
        generated[0][prompt_tokens:],
        skip_special_tokens=True,
    ).strip()

    if not reply:
        raise ValueError("Qwen returned an empty response")

    return reply, prompt_tokens, completion_tokens


def stream_reply(request: Input, model_state: dict[str, Any] | None = None):
    request_started = time.perf_counter()
    state = model_state if model_state is not None else load_model()
    tokenizer = state["tokenizer"]
    model = state["model"]
    template_started = time.perf_counter()
    prompt = tokenizer.apply_chat_template(
        [message.model_dump() for message in request.messages],
        tokenize=False,
        add_generation_prompt=True,
    )
    template_finished = time.perf_counter()
    tokenize_started = time.perf_counter()
    inputs = tokenizer(prompt, return_tensors="pt").to(model.device)
    tokenize_finished = time.perf_counter()
    _profile(
        "prompt_preparation",
        template_s=round(template_finished - template_started, 3),
        tokenize_s=round(tokenize_finished - tokenize_started, 3),
        prompt_tokens=int(inputs.input_ids.shape[-1]),
    )
    temperature = request.temperature if request.temperature is not None else 0.7
    max_tokens = request.max_tokens if request.max_tokens is not None else 128
    generation_options: dict[str, Any] = {
        "max_new_tokens": max_tokens,
        "do_sample": temperature > 0,
    }
    if temperature > 0:
        generation_options["temperature"] = temperature

    from transformers import TextIteratorStreamer

    streamer = TextIteratorStreamer(
        tokenizer, skip_prompt=True, skip_special_tokens=True, timeout=None
    )
    generation_error: list[Exception] = []
    generation_started = time.perf_counter()

    def generate() -> None:
        try:
            with MODEL_LOCK:
                generated = model.generate(**inputs, streamer=streamer, **generation_options)
            generation_s = time.perf_counter() - generation_started
            generated_tokens = int(generated.shape[-1] - inputs.input_ids.shape[-1])
            _profile(
                "generation",
                duration_s=round(generation_s, 3),
                generated_tokens=generated_tokens,
                tokens_per_second=round(generated_tokens / generation_s, 3)
                if generation_s
                else None,
            )
        except Exception as error:
            generation_error.append(error)
            streamer.end()

    generation_thread = threading.Thread(target=generate, daemon=True)
    generation_thread.start()
    first_content = True
    try:
        for text in streamer:
            if text:
                if first_content:
                    first_content = False
                    _profile(
                        "first_content",
                        elapsed_s=round(time.perf_counter() - request_started, 3),
                    )
                yield text
    finally:
        generation_thread.join(timeout=1)
        _profile("stream_complete", total_s=round(time.perf_counter() - request_started, 3))
    if generation_error:
        raise RuntimeError("Qwen streaming generation failed") from generation_error[0]


def build_app(
    generator: Callable[[Input], tuple[str, int, int]] = generate_reply,
    api_key: str | None = None,
    stream_generator: Callable[[Input], Any] = stream_reply,
) -> FastAPI:
    app = FastAPI(title="worker-llm")
    expected_api_key = (
        api_key if api_key is not None else os.environ.get("LLM_CHAT_COMPLETIONS_API_KEY")
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/chat/completions", response_model=Output)
    def chat_completions(request: Input, http_request: Request):
        require_bearer_token(http_request, expected_api_key)
        if request.stream:
            def events():
                completion_id = f"chatcmpl-{uuid.uuid4().hex}"
                created = int(time.time())
                try:
                    for content in stream_generator(request):
                        if not content:
                            continue
                        event = {
                            "id": completion_id,
                            "object": "chat.completion.chunk",
                            "created": created,
                            "model": request.model,
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {"content": content},
                                    "finish_reason": None,
                                }
                            ],
                        }
                        yield f"data: {json.dumps(event)}\n\n"
                    yield "data: [DONE]\n\n"
                except Exception:
                    logger.exception("Chat Completions streaming generation failed")
                    event = {
                        "error": {"message": "Chat Completions generation failed"}
                    }
                    yield f"data: {json.dumps(event)}\n\n"

            return StreamingResponse(events(), media_type="text/event-stream")
        try:
            content, prompt_tokens, completion_tokens = generator(request)
        except ValueError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        except Exception as error:
            logger.exception("Chat Completions generation failed")
            raise HTTPException(
                status_code=500,
                detail="Chat Completions generation failed",
            ) from error

        if not content.strip():
            raise HTTPException(
                status_code=502,
                detail="Chat Completions generation returned an empty reply",
            )

        return Output(
            id=f"chatcmpl-{uuid.uuid4().hex}",
            object="chat.completion",
            created=int(time.time()),
            model=request.model,
            choices=[
                Choice(
                    index=0,
                    message=ResponseMessage(role="assistant", content=content),
                    finish_reason="stop",
                )
            ],
            usage=Usage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
            ),
        )

    return app
