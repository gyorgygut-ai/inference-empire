import { z } from 'zod'
import { api } from './env/router-deploy.schema'

const routerToken = api.pick({ AUTH_TOKEN: true })

export const flux2RouterDeployEnvSchema = routerToken.extend({
  WORKER_CLOUDFLARE_URL: z.url(),
})

export const flux2ImageEditsRouterDeployEnvSchema = routerToken.extend({
  WORKER_CLOUDFLARE_URL: z.url(),
  WORKER_CLOUDFLARE_AUTH_TOKEN: z.string().min(1),
})

export const tinysdRouterDeployEnvSchema = routerToken.extend({
  WORKER_BEAM_URL: z.url(),
  SECRET_BEAM_TOKEN: z.string().min(1),
})

export const tinySdImageGenerationsRouterDeployEnvSchema = routerToken.extend({
  WORKER_BEAM_URL: z.url(),
  SECRET_BEAM_TOKEN: z.string().min(1),
})

export const groqRouterDeployEnvSchema = routerToken.extend({
  LLM_CHAT_COMPLETIONS_API_KEY: z.string().min(1),
})
