import math
import struct

SAMPLE_RATE = 24_000


def tts_stream_generator_stub(_request):
    """Yield deterministic non-silent 24 kHz mono PCM audio."""
    samples = [
        int(32767 * 0.5 * math.sin(2 * math.pi * 440 * index / SAMPLE_RATE))
        for index in range(int(SAMPLE_RATE * 0.1))
    ]
    yield struct.pack(f"<{len(samples)}h", *samples)
