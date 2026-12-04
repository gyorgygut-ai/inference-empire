import os

from beam import Image, QueueDepthAutoscaler, Volume, asgi
from shared.worker_stt_audio_transcriptions import build_app

image = (
    Image(python_version="python3.11")
    .add_python_packages(
        [
            "fastapi==0.141.1",
            "nemo_toolkit[asr]==2.6.1",
            "huggingface-hub==1.33.0",
            "python-multipart==0.0.32",
        ]
    )
    .with_envs(
        {
            "HF_HOME": "./hf-cache",
            "NEMO_CACHE_DIR": "./hf-cache/nemo",
            "SECRET_HUGGINGFACE_TOKEN": os.environ["SECRET_HUGGINGFACE_TOKEN"],
            "STT_AUDIO_TRANSCRIPTIONS_API_KEY": os.environ["STT_AUDIO_TRANSCRIPTIONS_API_KEY"],
        }
    )
)
model_volumes = [
    Volume(
        name="model-cache-parakeet_tdt_0_6b_v3",
        mount_path="./hf-cache/parakeet_tdt_0_6b_v3",
    )
]


@asgi(
    name="worker-stt",
    image=image,
    volumes=model_volumes,
    gpu="A10G",
    cpu=4,
    memory="16Gi",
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
