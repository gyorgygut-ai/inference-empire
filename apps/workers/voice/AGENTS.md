# Voice Realtime Session

Realtime voice worker. Client connects directly over WebRTC.

## LLM provider

- Route OpenAI-compatible Chat Completions requests through the GPT-OSS/Groq router profile; do not call Groq directly.
- In dev, use the local router at `http://127.0.0.1:${DEV_ROUTER_OPENAI_GPT_OSS_20B_PORT}` and its `SECRET_ROUTER_FLUX2_AUTH_TOKEN` credential.
- On deploy, use `router_openai_gpt_oss_20b` and the same router credential; the voice worker must not receive the Groq API key.
- Keep `openai/gpt-oss-20b`, streaming, temperature `0.7`, low reasoning effort, hidden reasoning, and the configured completion-token cap.
- The router must pass upstream SSE responses through without buffering so the voice worker can consume streamed content.
- Every default and persona system prompt must preserve the shared spoken-response instructions: concise natural speech, usually one to three short sentences, no Markdown/lists/tables/emoji, answer directly, and ask follow-up questions only when needed.

---

## SPECS

**Reference Voices**:

- **Problem**: I want to use reference voices for voice generation
- **Structure**: 
  - A `./references/{voice}` folder per persona
  - `{voice}/reference.wav`: local, untracked reference audio sent to Pocket TTS
  - `{voice}/transcript.md`: optional local transcript
  - `{voice}/voice-prompt.md`: personality prompt to be used for that voice
  - `{voice}/manifest.json`: persona metadata and historical voice-score records
- **Approach**: 
  - Default voice: `alloy` 
  - Untracked: `reference.wav`, `transcript.md`
  - Tracked: `voice-prompt.md`, `manifest.json`
  - Voice generation: send `reference.wav` directly to Pocket TTS as `reference_audio_base64`; use `voice-prompt.md` as the persona prompt
  - Reference WAV files are local-only; deployed named reference voices require WAV assets to be supplied separately
- **Outcome**: Voice generation uses the selected local reference audio and persona prompt

**Authentication**:

- **Problem**: Browser clients need worker access without receiving the trusted server credential.
- **Acceptance**:
  - Public Beam ingress allows the browser to connect directly to the worker.
  - Require `VOICE_WORKER_AUTH_TOKEN` on `POST /v1/realtime/client_secrets`.
  - Map it in `project.json` from the root `SECRET_VOICE_WORKER_AUTH_TOKEN` credential.
  - Issue an in-process ephemeral session token with a `60s` TTL.
  - Run one instance (`max_containers=1`); token persistence is not guaranteed beyond that running instance.
  - Require the session token on `POST /v1/realtime/calls`.
  - Reject missing or invalid server credentials with `401`.
  - Reject invalid or expired session tokens with `401`.
  - With a trusted token, return an ephemeral token, `expires_at`, and TURN `rtc_configuration`.
  - Normalize omitted or `null` session voice to `alloy`.
- **Outcome**: The trusted credential stays server-side; the browser receives only a short-lived session token.

**Transport**:

- **Problem**: Realtime media needs browser-compatible ICE configuration, negotiation, and teardown.
- **FastRTC TURN endpoint**: Since September 10, 2026, the live credentials proxy is `https://fastrtc-turn-service.hf.space/credentials`. Do not use the obsolete `turn.fastrtc.org` endpoint; verify the pinned FastRTC revision uses the live proxy.
- **Acceptance**:
  - Use `fastrtc.Stream` for negotiation, teardown, and RTC configuration, following the documented API for the pinned FastRTC revision.
  - Set `rtc_configuration=get_cloudflare_turn_credentials_async`; TURN is required, STUN alone is insufficient.
  - The worker API contract owns exactly `POST /v1/realtime/client_secrets` and `POST /v1/realtime/calls`; these are not OpenAI routes. The authenticated `/calls` route delegates negotiation to FastRTC's `Stream.offer()`.
  - FastRTC owns SDP negotiation; the route may authenticate and adapt the request/response but must not implement SDP negotiation, add a second negotiation route, or re-validate FastRTC’s normalized config.
  - `Stream.mount()` registers FastRTC's default routes, including `/webrtc/offer`, so do not use it when it would add routes or change the required `/v1/realtime/calls` contract. Verify the `Stream.offer()` API against the pinned FastRTC revision.
  - Prove a WebRTC call through TURN relay using fixture audio.
- **Outcome**: FastRTC owns transport negotiation, teardown, and configuration.

**Turn detection**:

- **Problem**: A single RMS threshold cannot reliably distinguish turns from pauses and silence.
- **Acceptance**:
  - Pass `ReplyOnPause` to `Stream(handler=...)` at construction; do not assign it afterward.
  - Tune turn detection through `AlgoOptions` or `SileroVADOptions` (`fastrtc[vad]`).
  - Name each turn-detection constant once in `shared/`.
  - Use `warmup()` only when a real model requires it.
  - Do not add custom VAD classes.
  - Interrupt an in-progress reply on the speech-onset edge, not only on the next detected pause.
  - Clear queued reply audio on onset and stop the reply generator cooperatively; do not close it from the receive thread.
  - Preserve the interrupting utterance across the interrupted turn so the next reply transcribes all of it.
- **Outcome**: Turn boundaries use a documented, configurable detector; barge-in stops the reply at speech onset.

**Audio contract**:

- **Problem**: Incorrect audio dtype or sample rate can silently produce near-silence.
- **Acceptance**:
  - Yield `(sample_rate, np.int16)` from the handler; keep float32 internal to processing.
  - Use `24 kHz` mono end to end and resample once at the boundary.
  - Reject empty, silent, or non-finite input before STT.
  - Reject silent TTS output.
  - After a completed STT → LLM → TTS turn, produce non-silent `int16` reply audio, proven with `output_rms`.
- **Outcome**: Each completed turn returns audible audio under a consistent contract.

**Voice selection**:

- **Problem**: Callers need a stable default voice and selectable reference voices.
- **Acceptance**:
  - The contract default is `alloy`; omitted and `null` values resolve to `alloy`.
  - `alloy` uses default synthesis without a reference WAV.
  - A configured reference voice uses the matching WAV and its manifest prompt.
  - The worker remains functional when no reference voices are present.
- **Outcome**: Voice selection is explicit and reference audio is used only for configured voices.

**Concurrency**:

- **Problem**: Blocking inference or audio I/O in an async handler can serialize sessions.
- **Acceptance**:
  - Run synchronous inference off the event loop.
  - Set `concurrent_requests` to the measured number of simultaneous turns.
  - Do not share mutable state without a per-session key.
  - Prove two clients talking at once both receive replies.
- **Outcome**: Concurrent sessions make progress without unkeyed shared mutable state.

**Session state**:

- **Problem**: Conversation state must not leak between clients or grow without bound.
- **Acceptance**:
  - Get session identity from `get_current_context().webrtc_id` inside the handler.
  - Keep history per session, bound it with `max_history`, and drop it when the session ends.
  - Keep the LLM stateless; history must not live on the worker beyond the session.
  - Prove concurrent sessions receive replies reflecting only their own history.
- **Outcome**: Session history is bounded and isolated; reconnects start clean.

**Failure handling**:

- **Problem**: A failed turn must not terminate the call.
- **Acceptance**:
  - Treat empty transcript, empty reply, invalid audio, or silent audio as an error event for that turn.
  - Keep the session open; do not send `500` errors over the data channel.
  - Log the failing stage as `stt`, `llm`, or `tts`; do not log bare exceptions.
  - Prove silent input produces an error event and leaves the session usable.
- **Outcome**: Clients can retry failed turns; the stream remains usable and logs identify the failing stage.

### E1 — Happy turn

**Setup**
- `dev-local` ready: voice, STT, router, TTS
- trusted token available
- fixture normalized: leading silence trimmed, trailing silence appended

**Acceptance**
- session opens with TURN configuration
- call reaches `connected`
- reply is audible `int16` 24 kHz, RMS > 160, duration > 0.5 s
- no turn failure is reported

### E2 — Invalid trusted token

**Setup**
- worker running
- no valid trusted credential

**Acceptance**
- no session token is issued
- the rejection is an authentication failure

### E3 — Invalid ephemeral token

**Setup**
- valid session token obtained from `POST /v1/realtime/client_secrets` using trusted `VOICE_WORKER_AUTH_TOKEN`

**Acceptance**
- the call is rejected
- no peer connection is established

### E4 — Missing SDP

**Setup**
- valid session token obtained from `POST /v1/realtime/client_secrets` using trusted `VOICE_WORKER_AUTH_TOKEN`

**Acceptance**
- the call is rejected as an invalid request
- no peer connection is established

### E5 — Silent turn → error → recovery

**Setup**
- valid session + call
- fixture normalized: leading silence trimmed, trailing silence appended

**Acceptance**
- silent input is rejected before STT
- the call remains usable
- the next spoken turn returns audible reply audio

### E6 — Barge-in on speech onset

**Setup**
- `dev-local` ready: voice, STT, router, TTS
- valid session + call
- first utterance playing while the second is injected

**Acceptance**
- the first reply stops within 1 s of the second utterance's onset
- the reply is not resumed after the interruption
- a new audible reply answers the interrupting utterance
- the call stays connected with no data-channel errors

## DEPLOY

**Task**: `worker-voice:deploy-beam`
