import { z } from 'zod'
import { api } from './env/router-deploy.schema'

export const flux2RouterDeployEnvSchema = api.pick({
  AUTH_TOKEN: true,
}).extend({
  WORKER_CLOUDFLARE_URL: z.url(),
})

export const tinysdRouterDeployEnvSchema = api.pick({
  AUTH_TOKEN: true,
}).extend({
  WORKER_BEAM_URL: z.url(),
  SECRET_BEAM_TOKEN: z.string().min(1),
})

export const groqRouterDeployEnvSchema = api.pick({
  AUTH_TOKEN: true,
}).extend({
  LLM_CHAT_COMPLETIONS_API_KEY: z.string().min(1),
})
