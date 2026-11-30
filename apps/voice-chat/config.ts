import "server-only"
import { envSchema } from "./config.schema"

const env = envSchema.parse(process.env)

export const config = {
  voiceWorkerUrl: env.SECRET_WORKER_URL,
  voiceWorkerAuthToken: env.VOICE_WORKER_AUTH_TOKEN,
  voiceChatTarget: env.NEXT_PUBLIC_VOICE_CHAT_TARGET,
}
