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
- Keep public API behaviors in separate router profiles: Flux2 queue, Flux2 image edits, TinySD queue, TinySD image generations, and GPT-OSS chat completions.
- The Flux2 image-edit router is `router_flux2_image_edits`, configured by `wrangler.flux2-image-edits.toml` and `flux2-image-edits.ts`; it serves `POST /v1/images/edits` only.
- Flux2 image edits use their own ingress token; the router separately authenticates to the Flux2 worker with `WORKER_CLOUDFLARE_AUTH_TOKEN` mapped from `SECRET_ROUTER_FLUX2_AUTH_TOKEN`.
- The TinySD image-generation router is `router_tinysd_image_generations`, configured by `wrangler.tinysd-image-generations.toml` and `tinysd-image-generations.ts`; it serves `POST /v1/images/generations` only.
- Each separate router has its own auth secret and dev/inspector ports. Their deploy schemas emit only that router's required auth and provider values.
- Dev/deploy targets are `dev-flux2-image-edits` / `deploy-flux2-image-edits` and `dev-tinysd-image-generations` / `deploy-tinysd-image-generations`.
- `dev-tinysd-image-generations-local` is for readiness/auth-only acceptance without Beam availability; it points at a deliberately unavailable upstream and must not be used to claim successful generation.

---

**Endpoints**:

- POST `/q`: queue task; Auth against `AUTH_TOKEN`
- GET `/sup`: fetch task; Auth against `AUTH_TOKEN`
- `POST /v1/images/edits` is served only by the standalone Flux2 image-edit router.
- `POST /v1/images/generations` is served only by the standalone TinySD image-generation router.

**Business Logic**:

- Status: `PENDING | PROCESSING | COMPLETED | FAILED | CANCELLED`
- Task ID: `base64("provider:originalTaskId")`
