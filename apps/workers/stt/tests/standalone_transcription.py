from __future__ import annotations

import os
import time
from pathlib import Path

import httpx

BASE_URL = os.environ["STT_AUDIO_TRANSCRIPTIONS_API_URL"].rstrip("/")
API_KEY = os.environ["STT_AUDIO_TRANSCRIPTIONS_API_KEY"]
AUDIO_PATH = Path("apps/workers/voice/tests/fixtures/message.wav")
MODEL = "parakeet_tdt_0_6b_v3"


def main() -> None:
    audio = AUDIO_PATH.read_bytes()
    started = time.monotonic()
    response = httpx.post(
        f"{BASE_URL}/v1/audio/transcriptions",
        headers={"Authorization": f"Bearer {API_KEY}"},
        files={"file": (AUDIO_PATH.name, audio, "audio/wav")},
        data={"model": MODEL, "response_format": "json"},
        timeout=180,
    )
    elapsed_ms = round((time.monotonic() - started) * 1000)
    assert response.status_code == 200, response.text
    result = response.json()
    transcript = result.get("text")
    assert isinstance(transcript, str) and transcript.strip(), "transcript was empty"
    assert "presigned_url" not in result, "transcript should be returned inline"
    print(f"model={MODEL} elapsed_ms={elapsed_ms} transcript={transcript.strip()!r}")


if __name__ == "__main__":
    main()
