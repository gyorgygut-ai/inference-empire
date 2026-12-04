import os
import struct

import httpx

BASE = os.environ["TTS_AUDIO_SPEECH_API_URL"].rstrip("/")
TOKEN = os.environ["TTS_AUDIO_SPEECH_API_KEY"]
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def main():
    with httpx.Client(timeout=120) as client:
        response = client.post(
            f"{BASE}/v1/audio/speech",
            headers=HEADERS,
            json={"model": "pocket-tts", "input": "Say hello.", "response_format": "pcm"},
        )
        assert response.status_code == 200, "valid speech request failed"
        assert response.headers["content-type"].startswith("audio/pcm")
        assert int(response.headers["x-sample-rate"]) == 24_000
        samples = response.content
        decoded = struct.unpack(f"<{len(samples) // 2}h", samples)
        assert decoded and max(abs(sample) for sample in decoded) > 32, "audio is silent"


if __name__ == "__main__":
    main()
