import { z } from 'zod'

const runtimeConfig = z.object({
  routerToken: z.string().min(32),
  beamUrl: z.url().optional(),
  beamToken: z.string().min(1).optional(),
  cloudflareUrl: z.url().optional(),
  groqUrl: z.url().optional(),
  groqModel: z.string().min(1).optional(),
  groqToken: z.string().min(1).optional(),
  groqMaxTokens: z.coerce.number().int().positive().optional(),
})

export interface ServiceBinding {
  fetch(request: Request): Promise<Response>
}

export type RuntimeConfig = z.infer<typeof runtimeConfig> & { cloudflareWorker?: ServiceBinding }

export interface RouterEnv {
  AUTH_TOKEN?: unknown
  WORKER_BEAM_URL?: unknown
  SECRET_BEAM_TOKEN?: unknown
  WORKER_CLOUDFLARE_URL?: unknown
  WORKER_CLOUDFLARE?: ServiceBinding
  LLM_CHAT_COMPLETIONS_API_URL?: unknown
  LLM_CHAT_COMPLETIONS_MODEL?: unknown
  LLM_CHAT_COMPLETIONS_API_KEY?: unknown
  LLM_CHAT_COMPLETIONS_MAX_TOKENS?: unknown
}

export function readConfig(env: RouterEnv): RuntimeConfig {
  return {
    ...runtimeConfig.parse({
      routerToken: env.AUTH_TOKEN,
      beamUrl: env.WORKER_BEAM_URL,
      beamToken: env.SECRET_BEAM_TOKEN,
      cloudflareUrl: env.WORKER_CLOUDFLARE_URL,
      groqUrl: env.LLM_CHAT_COMPLETIONS_API_URL,
      groqModel: env.LLM_CHAT_COMPLETIONS_MODEL,
      groqToken: env.LLM_CHAT_COMPLETIONS_API_KEY,
      groqMaxTokens: env.LLM_CHAT_COMPLETIONS_MAX_TOKENS,
    }),
    cloudflareWorker: env.WORKER_CLOUDFLARE,
  }
}
