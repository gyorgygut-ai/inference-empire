# APU

NextJS app for realtime voice chat.

---

## Non-negotiables

- USE `@tanstack/ai/*`; utilize the library fully, no hand-rolling
- NO hand-rolled chat state; `@tanstack/ai` owns conversation state
- NO `useEffect`; `Draggable` may use `useRef` for transient pointer mechanics, voice UI may use `useOptimistic<RealtimeStatus>` for presentation only
- NO multiple components per file; NO `deprecated` component usage
- NO inline component customization in chat config; extract it
- DO let TS infer types; NO `any`, NO `as`; NO `lib|helpers|util`
- NO API credentials or other secrets exposed to the browser

---

## Server ENV

- `SECRET_WORKER_URL`: server-side voice worker URL; used to request ephemeral sessions
- `SECRET_BEAM_TOKEN`: workspace secret used by deployment tooling to resolve the worker URL
- `VOICE_WORKER_AUTH_TOKEN`: static server-to-worker credential used to request an ephemeral session token

---

## Structure

**{projectRoot} files**:

- `./app/page.tsx`: only `CenteredLayout`
- `./chat/shell/CenteredLayout.tsx`: full-width centered APU voice-chat content
- `@inference/ui/components/Draggable`: generic draggable and activatable wrapper
- `./chat/realtime/RealtimeVoiceSession.tsx`: keyed realtime client session
- `./config.ts`: server-only validated application environment
- `./config.schema.ts`: APU application environment contract
- `./chat/realtime/fastRtcAdapter.ts`: voice worker adapter
- `./chat/parts/`: a `part factory` per file
- `./messages/`: vocabulary entrypoint (re-exports default locale)
- `./chat/vocabulary/`: `en.ts` (default)

---

## Voice Worker

**Problem**: Connect the browser directly to the realtime-session worker without exposing Beam credentials.

**Approach**:
- Browser requests `/api/voice/session`
- Server requests token from `POST /v1/realtime/client_secrets` using `VOICE_WORKER_AUTH_TOKEN`
- Server returns the ephemeral token, worker URL, and short-lived TURN credentials to the browser
- Browser sends its offer directly to the worker URL from the server response at `/v1/realtime/calls`
- Browser configures `RTCPeerConnection` with the returned TURN configuration; fail closed if it is missing
- The temporary TURN credentials are browser-visible by design; `SECRET_HUGGINGFACE_TOKEN` and permanent credentials remain server-side
- Worker handles WebRTC and routes completed turns to configured STT -> LLM -> TTS endpoints
- Inference endpoint URLs and credentials stay server-side
- Text, image, and tool input are unsupported; session updates are unsupported; interruption is handled server-side by the voice worker

**Outcome**:
- Browser connects directly to the worker
- Inference providers can change without changing the client adapter

---

## Frontend Flow

**Problem**: Start and control a realtime voice conversation.

**Approach**:
- Read and validate APU server environment through `config.ts`; app routes must not access `process.env` directly
- Call `connect` to start a session and establish WebRTC
- Call `disconnect` to close the session
- Show connection status and conversation mode from adapter events
- Capture microphone audio and play received audio

**Outcome**:

<!-- BEGIN:nextjs-agent-rules -->

## This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->
