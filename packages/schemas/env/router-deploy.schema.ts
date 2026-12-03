import { z } from "zod"

export const api = z.object({ "AUTH_TOKEN": z.string().min(32), "WORKER_CLOUDFLARE_URL": z.string().url().optional(), "WORKER_CLOUDFLARE_AUTH_TOKEN": z.string().min(1).optional(), "WORKER_BEAM_URL": z.string().url().optional(), "SECRET_BEAM_TOKEN": z.string().min(1).optional(), "LLM_CHAT_COMPLETIONS_API_KEY": z.string().min(1).optional() })
export type Api = z.infer<typeof api>
