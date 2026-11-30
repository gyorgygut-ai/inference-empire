import { z } from "zod"
import { availabilityTargetSchema } from "./dist/voice.schema"

export const envSchema = z.object({
  SECRET_WORKER_URL: z.url().optional(),
  VOICE_WORKER_AUTH_TOKEN: z.string().min(1).optional(),
  NEXT_PUBLIC_VOICE_CHAT_TARGET: availabilityTargetSchema.optional(),
})
