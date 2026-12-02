import os

from beam import Image, QueueDepthAutoscaler, asgi
from shared.worker_voice import build_app

image = (
    Image(python_version="python3.11")
    .add_python_packages(
        [
            "aiortc==1.15.0",
            "av==17.1.0",
            "fastapi==0.141.1",
            "fastrtc[vad] @ git+https://github.com/gradio-app/fastrtc@59ca4f77e1669a9599c0895fd0d7c39f356bf89f",
            "httpx==0.28.1",
            "numpy==2.4.3",
            "python-multipart==0.0.32",
            "soundfile==0.14.0",
        ]
    )
)


@asgi(
    name="worker-voice",
    image=image,
    cpu=2,
    memory="4Gi",
    concurrent_requests=2,
    keep_warm_seconds=120,
    timeout=120,
    authorized=False,
    secrets=[],
    env={
        "SECRET_HUGGINGFACE_TOKEN": os.environ["SECRET_HUGGINGFACE_TOKEN"],
        "STT_AUDIO_TRANSCRIPTIONS_API_URL": os.environ[
            "STT_AUDIO_TRANSCRIPTIONS_API_URL"
        ],
        "STT_AUDIO_TRANSCRIPTIONS_API_KEY": os.environ[
            "STT_AUDIO_TRANSCRIPTIONS_API_KEY"
        ],
        "LLM_CHAT_COMPLETIONS_API_URL": os.environ[
            "LLM_CHAT_COMPLETIONS_API_URL"
        ],
        "LLM_CHAT_COMPLETIONS_API_KEY": os.environ[
            "LLM_CHAT_COMPLETIONS_API_KEY"
        ],
        "LLM_CHAT_COMPLETIONS_MODEL": os.environ[
            "LLM_CHAT_COMPLETIONS_MODEL"
        ],
        "LLM_CHAT_COMPLETIONS_MAX_TOKENS": os.environ[
            "LLM_CHAT_COMPLETIONS_MAX_TOKENS"
        ],
        "TTS_AUDIO_SPEECH_API_URL": os.environ["TTS_AUDIO_SPEECH_API_URL"],
        "VOICE_WORKER_AUTH_TOKEN": os.environ[
            "VOICE_WORKER_AUTH_TOKEN"
        ],
        "TTS_AUDIO_SPEECH_API_KEY": os.environ[
            "TTS_AUDIO_SPEECH_API_KEY"
        ],
        "VOICE_REFERENCES_DIR": "./references",
    },
    autoscaler=QueueDepthAutoscaler(max_containers=1, min_containers=0),
)
def generate(context):
    del context
    return build_app()
