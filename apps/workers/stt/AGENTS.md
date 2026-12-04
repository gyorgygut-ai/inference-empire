
# STT Audio Transcriptions

STT Audio Transcriptions worker. OpenAI-compatible Audio Transcriptions API.

## SPECS

## Hugging Face authentication

Authenticate every Hugging Face Hub request with `SECRET_HUGGINGFACE_TOKEN`. Pass the token directly to Hub APIs and initialize Hub authentication before libraries perform internal downloads.

**Authentication**:

- **Problem**: Requests need authentication without exposing Beam credentials.
- **Acceptance**:
  - Require Bearer token `STT_AUDIO_TRANSCRIPTIONS_API_KEY` on `POST /v1/audio/transcriptions`.
  - Map it in `project.json` from the root `SECRET_STT_AUDIO_TRANSCRIPTIONS_API_KEY` credential.
  - Reject missing or invalid tokens with `401`.
- **Outcome**: Only callers with the configured API key can submit transcriptions.

**Audio contract**:

- **Problem**: Realtime callers need to submit audio without unnecessary conversion and receive a transcript.
- **Acceptance**:
  - Accept `24 kHz` mono WAV as-is; do not re-encode it.
  - Reject empty or non-audio payloads with `422`.
  - Reject silent audio with `422`.
  - For authenticated audio, return non-empty `text` with no artifact upload.
- **Outcome**: Valid audio produces a transcript directly; invalid audio is rejected.

**Health**:

- **Problem**: Deployment health checks must not trigger inference.
- **Acceptance**:
  - `GET /health` succeeds without triggering inference.
- **Outcome**: Health checks do not run transcription.

## DEPLOY

**Task**: `worker-stt:deploy-beam`
apps/workers/tts/AGENTS.md
# TTS Audio Speech

TTS Audio Speech worker. OpenAI-compatible Audio Speech API.

## SPECS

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

**Health**:

- **Problem**: Deployment health checks must not trigger inference.
- **Acceptance**:
  - `GET /health` succeeds without triggering inference.
- **Outcome**: Health checks do not run synthesis.

## DEPLOY

**Task**: `worker-tts:deploy-beam`
