from __future__ import annotations

import json
import os
import time

import httpx

API_URL = os.environ.get(
    "LLM_CHAT_COMPLETIONS_API_URL", "http://127.0.0.1:18762"
).rstrip("/")
API_KEY = os.environ["LLM_CHAT_COMPLETIONS_API_KEY"]
RUNS = int(os.environ.get("LLM_BENCHMARK_RUNS", "3"))
MAX_TOKENS = 32
PAYLOAD = {
    "model": "qwen2_5_3b_instruct",
    "messages": [
        {"role": "user", "content": "Reply in one short sentence: what is a clear sky?"}
    ],
    "stream": True,
    "temperature": 0,
    "max_tokens": MAX_TOKENS,
}


def benchmark_request(client: httpx.Client, run: int) -> None:
    started = time.perf_counter()
    first_content: float | None = None
    chunks = 0
    characters = 0
    completed = False
    with client.stream(
        "POST",
        f"{API_URL}/v1/chat/completions",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json=PAYLOAD,
    ) as response:
        headers_at = time.perf_counter()
        response.raise_for_status()
        for line in response.iter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                completed = True
                break
            event = json.loads(data)
            if "error" in event:
                raise RuntimeError(f"LLM returned an error event: {event['error']}")
            content = event["choices"][0]["delta"].get("content", "")
            if content:
                if first_content is None:
                    first_content = time.perf_counter()
                chunks += 1
                characters += len(content)

    finished = time.perf_counter()
    if not completed or first_content is None:
        raise RuntimeError("LLM stream ended without content and [DONE]")
    print(
        json.dumps(
            {
                "run": "cold" if run == 0 else f"warm-{run}",
                "headers_s": round(headers_at - started, 3),
                "first_content_s": round(first_content - started, 3),
                "stream_after_first_s": round(finished - first_content, 3),
                "total_s": round(finished - started, 3),
                "chunks": chunks,
                "characters": characters,
                "max_tokens": MAX_TOKENS,
            },
            sort_keys=True,
        ),
        flush=True,
    )


def main() -> None:
    if RUNS < 2:
        raise ValueError("LLM_BENCHMARK_RUNS must be at least 2 (one cold and one warm)")
    with httpx.Client(timeout=httpx.Timeout(connect=5, read=300, write=10, pool=5)) as client:
        for run in range(RUNS + 1):
            benchmark_request(client, run)


if __name__ == "__main__":
    main()
