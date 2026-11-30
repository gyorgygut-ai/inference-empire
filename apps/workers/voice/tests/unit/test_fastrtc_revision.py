import inspect
import re
from pathlib import Path

import fastrtc

PROJECT_ROOT = Path(__file__).parents[2]


def test_fastrtc_revision_matches_project_lock_and_beam_image():
    project = (PROJECT_ROOT / "pyproject.toml").read_text()
    lock = (PROJECT_ROOT / "uv.lock").read_text()
    beam = (PROJECT_ROOT / "worker_voice_realtime_session_beam.py").read_text()

    declared = re.search(r'fastrtc = \{ git = "[^"]+", rev = "([0-9a-f]{40})" \}', project)
    locked = re.search(r'name = "fastrtc"\nversion = "[^"]+"\nsource = \{ git = "[^"]+\?rev=([0-9a-f]{40})#', lock)
    deployed = re.search(r"fastrtc\[vad\] @ git\+https://github\.com/gradio-app/fastrtc@([0-9a-f]{40})", beam)

    assert declared and locked and deployed, "could not identify all FastRTC revisions"
    assert declared.group(1) == locked.group(1) == deployed.group(1)


def test_pinned_fastrtc_exposes_offer_and_live_turn_credentials_endpoint():
    assert fastrtc.get_cloudflare_turn_credentials_async.__globals__[
        "CLOUDFLARE_FASTRTC_TURN_URL"
    ] == "https://fastrtc-turn-service.hf.space/credentials"
    assert list(inspect.signature(fastrtc.Stream.offer).parameters) == ["self", "body"]
