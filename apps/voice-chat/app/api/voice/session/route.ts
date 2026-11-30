import "server-only"
import { api as voiceSchema } from "../../../../dist/voice.schema"
import { config } from "@/config"
import { createSessionResponse } from "./createSessionResponse"

export async function POST(request: Request) {
  const parsed = voiceSchema.shape.client_secret_input.unwrap().safeParse(
    await request.json().catch(() => null),
  )
  if (!parsed.success) {
    return Response.json({ error: "Invalid voice session request" }, { status: 400 })
  }

  const voice = parsed.data.session?.voice
  if (voice != null && !voiceSchema.shape.voice_personas.unwrap().element.safeParse(voice).success) {
    return Response.json({ error: "Unknown voice persona" }, { status: 400 })
  }

  return createSessionResponse(
    config.voiceWorkerUrl,
    config.voiceWorkerAuthToken,
    parsed.data.session,
  )
}
