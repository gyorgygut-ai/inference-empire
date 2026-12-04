# TTS Audio Speech

TTS Audio Speech worker. OpenAI-compatible Audio Speech API.

## SPECS

## Hugging Face authentication

Authenticate every Hugging Face Hub request with `SECRET_HUGGINGFACE_TOKEN`. Pass the token directly to Hub APIs and initialize Hub authentication before libraries perform internal downloads.

**Authentication**:

- **Problem**: Requests need authentication without exposing Beam credentials.
- **Acceptance**:
  - Require Bearer token `TTS_AUDIO_SPEECH_API_KEY` on `POST /v1/audio/speech`.
  - Map it in `project.json` from the root `SECRET_TTS_AUDIO_SPEECH_API_KEY` credential.
  - Reject missing or invalid tokens with `401`.
- **Outcome**: Only callers with the configured API key can request speech synthesis.

**Streaming audio response**:

- **Problem**: Callers need usable speech audio in the response without an R2 artifact.
- **Acceptance**:
  - Return streaming `audio/pcm` bytes from `POST /v1/audio/speech` at `24 kHz` mono, signed 16-bit little-endian PCM.
  - Reject unsupported `response_format` values with `422`; only `pcm` is supported.
  - Begin the response only after the first audio chunk is available; stream subsequent chunks as generated.
  - Authenticated valid text produces non-silent audio.
- **Outcome**: One OpenAI-compatible speech endpoint streams non-silent PCM audio.

**Voice selection**:

- `voice` defaults to `alloy`; `null` is normalized to `alloy`.
- `alloy` maps to XTTS-v2's built-in `Ana Florence` voice and does not require reference audio.
- A named reference voice requires valid inline `reference_audio_base64` WAV data and synthesizes with that prompt.
- Infer the synthesis language from the input text; XTTS-v2 supports Hungarian among its documented languages.
- XTTS-v2 is licensed under the Coqui Public Model License, which permits non-commercial use only; include its license URL with generated audio responses.
- Chatterbox-only synthesis settings are not accepted or silently ignored.

**Health**:

- **Problem**: Deployment health checks must not trigger inference.
- **Acceptance**:
  - `GET /health` succeeds without triggering inference.
- **Outcome**: Health checks do not run synthesis.

## DEPLOY

**Task**: `worker-tts:deploy-beam`
