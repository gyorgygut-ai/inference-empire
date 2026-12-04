import json
import os
import urllib.request


def main() -> None:
    request = urllib.request.Request(
        f"{os.environ['TTS_AUDIO_SPEECH_API_URL'].rstrip('/')}/v1/audio/speech",
        data=json.dumps(
            {
                "model": "pocket-tts",
                "input": "This is a local Apple Silicon MPS speech test.",
                "response_format": "pcm",
                "voice": "alloy",
            }
        ).encode(),
        headers={
            "Authorization": f"Bearer {os.environ['TTS_AUDIO_SPEECH_API_KEY']}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=600) as response:
        assert response.status == 200, f"TTS returned HTTP {response.status}"
        audio = response.read()
        assert response.headers.get_content_type() == "audio/pcm"
        assert int(response.headers["X-Sample-Rate"]) == 24_000

    assert len(audio) % 2 == 0 and any(audio), "TTS output was empty or silent"

    print(f"PASS: local MPS TTS returned non-silent 24 kHz mono PCM ({len(audio)} bytes)")


if __name__ == "__main__":
    main()
