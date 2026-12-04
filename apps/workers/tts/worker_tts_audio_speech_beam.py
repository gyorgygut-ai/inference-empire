import os

from beam import Image, QueueDepthAutoscaler, Volume, asgi
from shared.worker_tts_audio_speech import build_app

image = (
    Image(python_version="python3.11")
    .add_python_packages(
        [
            "fastapi==0.141.1",
            "numpy==1.26.4",
            "soundfile==0.14.0",
            "torch==2.1.2",
            "torchaudio==2.1.2",
            "TTS==0.22.0",
            "lingua-language-detector==2.1.1",
            "huggingface-hub[hf-transfer]==0.36.0",
        ]
    )
    .with_envs(
        {
            "HF_HOME": "./hf-cache",
            "HF_HUB_ENABLE_HF_TRANSFER": "1",
            "SECRET_HUGGINGFACE_TOKEN": os.environ["SECRET_HUGGINGFACE_TOKEN"],
            "TTS_AUDIO_SPEECH_API_KEY": os.environ["TTS_AUDIO_SPEECH_API_KEY"],
        }
    )
)
model_volumes = [Volume(name="worker-tts-hf-cache", mount_path="./hf-cache")]


@asgi(
    name="worker-tts",
    image=image,
    volumes=model_volumes,
    gpu="A10G",
    cpu=4,
    memory="32Gi",
    concurrent_requests=1,
    keep_warm_seconds=10,
    timeout=-1,
    authorized=False,
    secrets=[],
    autoscaler=QueueDepthAutoscaler(max_containers=1, min_containers=0),
)
def generate(context):
    del context
    return build_app()
