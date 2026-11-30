import "server-only"
import { api as voiceSchema, voiceCatalog, voiceIdSchema } from "../../../../dist/voice.schema"
import { config } from "@/config"
import { resolveAvailableForTarget } from "@/chat/voices/resolveAvailableForTarget"
import { createSessionResponse } from "./createSessionResponse"

export async function POST(request: Request) {
  const parsed = voiceSchema.shape.client_secret_input.unwrap().safeParse(
    await request.json().catch(() => null),
  )
  if (!parsed.success) {
    return Response.json({ error: "Invalid voice session request" }, { status: 400 })
  }

  if (!config.voiceChatTarget) {
    return Response.json({ error: "Voice Chat target is not configured" }, { status: 503 })
  }

  const availableVoices = resolveAvailableForTarget(config.voiceChatTarget, voiceCatalog)
  const session = parsed.data.session ?? voiceSchema.shape.realtime_session.unwrap().parse({})
  const requestedVoice = session.voice ?? voiceSchema.shape.realtime_session.unwrap().parse({}).voice
  const selectedVoice = voiceIdSchema.safeParse(requestedVoice)
  if (
    !selectedVoice.success ||
    !availableVoices.some((voice) => voice.id === selectedVoice.data)
  ) {
    return Response.json({ error: "Voice is not available for this target" }, { status: 400 })
  }

  return createSessionResponse(
    config.voiceWorkerUrl,
    config.voiceWorkerAuthToken,
    { ...session, voice: selectedVoice.data },
  )
}
