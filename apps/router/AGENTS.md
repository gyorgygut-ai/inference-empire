# Router App

Stateless task queue api router, routing across worker urls.

---

## dev-flux2 ENV

**env**:
  - `PORT`: `${DEV_ROUTER_FLUX2_PORT}`
  - `AUTH_TOKEN`: `${SECRET_ROUTER_FLUX2_AUTH_TOKEN}`

**NX**:
  - **Cmd**: `wrangler dev` directly
  - **Readiness**: `{ continuous, readyWhen": { "url": "http://localhost:{env.DEV_ROUTER_FLUX2_PORT}" }}`
  - **Depends**: `predev`, `worker-flux2/deploy-beam`
  - **Types**: `predev` -> `prebuild` -> `^prebuild`
  - **WORKER_BEAM_URL**: get directly `{get-beam-url.ts(worker-flux2)}`

## deploy-flux2 ENV

**dotenv**:
  - `AUTH_TOKEN`: `${SECRET_ROUTER_FLUX2_AUTH_TOKEN}`

**NX**:
  - **Cmd**: `wrangler deploy`
  - **Depends**: `worker-flux2/deploy-beam`
  - **Types**: `build` -> `prebuild` -> `^prebuild`
  - **WORKER_BEAM_URL**: get directly `{get-beam-url.ts(worker-flux2)}`

# Other tasks

- **dev-tinysd**: Same as `dev-flux2`, but with `tinysd`
- **deploy-tinysd**: Same as `deploy-flux2`, but with `tinysd`
- **dev**: dependsOn `["dev-flux2", "dev-tinysd"]`
- **deploy**: dependsOn `["deploy-flux2", "deploy-krea"]`

---

## Runtime ownership

- Router runtime, configuration, and behavior composition live in `packages/router/`.
- The Wrangler TOML files select package-owned profile modules under `packages/router/runtime/src/profiles/`.
- Do not add behavior-specific entry points or behavior composition under `apps/router/src/`.
- Flux2 uses a configured worker URL; do not add a Cloudflare service binding between the router and worker.
- Deploy with `deploy-flux2`, `deploy-tinysd`, and `deploy-openai-gpt-oss-20b`; each deploy target validates and uploads only its profile's required runtime values.
- The GPT-OSS/Groq profile owns its Groq URL, model, and completion-token limit in `packages/router/runtime/src/profiles/openai-gpt-oss-20b.ts`; only its router token and Groq API key are deployment inputs.

---

**Endpoints**:

- POST `/q`: queue task; Auth against `AUTH_TOKEN`
- GET `/sup`: fetch task; Auth against `AUTH_TOKEN`

**Business Logic**:

- Status: `PENDING | PROCESSING | COMPLETED | FAILED | CANCELLED`
- Task ID: `base64("provider:originalTaskId")`
