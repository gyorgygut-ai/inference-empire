import "server-only"
import { api as voiceSchema, voiceCatalog, voiceIdSchema } from "../../../../dist/voice.schema"
import { config } from "@/config"
import { resolveAvailableForTarget } from "@/chat/voices/resolveAvailableForTarget"
import { createSessionResponse } from "./createSessionResponse"

export async function POST(request: Request) {
  const traceId = request.headers.get("x-voice-trace-id")?.slice(0, 100) ?? crypto.randomUUID()
  const startedAt = Date.now()
  console.info("[voice-trace]", JSON.stringify({
    traceId,
    event: "next.session.request",
    method: request.method,
    path: "/api/voice/session",
    headerNames: ["content-type", "x-voice-trace-id"],
    authorization: request.headers.has("authorization") ? "present; value redacted" : "absent",
  }))
  const parsed = voiceSchema.shape.client_secret_input.unwrap().safeParse(
    await request.json().catch(() => null),
  )
  if (!parsed.success) {
    console.info("[voice-trace]", JSON.stringify({ traceId, event: "next.session.validation", result: "rejected", status: 400 }))
    return Response.json({ error: "Invalid voice session request" }, { status: 400, headers: { "X-Voice-Trace-Id": traceId } })
  }

  if (!config.voiceChatTarget) {
    console.info("[voice-trace]", JSON.stringify({ traceId, event: "next.session.validation", result: "target_missing", status: 503 }))
    return Response.json({ error: "Voice Chat target is not configured" }, { status: 503, headers: { "X-Voice-Trace-Id": traceId } })
  }

  const availableVoices = resolveAvailableForTarget(config.voiceChatTarget, voiceCatalog)
  const session = parsed.data.session ?? voiceSchema.shape.realtime_session.unwrap().parse({})
  const requestedVoice = session.voice ?? voiceSchema.shape.realtime_session.unwrap().parse({}).voice
  const selectedVoice = voiceIdSchema.safeParse(requestedVoice)
  if (
    !selectedVoice.success ||
    !availableVoices.some((voice) => voice.id === selectedVoice.data)
  ) {
    console.info("[voice-trace]", JSON.stringify({ traceId, event: "next.session.validation", result: "voice_unavailable", requestedVoice: typeof requestedVoice === "string" ? requestedVoice : "invalid", status: 400 }))
    return Response.json({ error: "Voice is not available for this target" }, { status: 400, headers: { "X-Voice-Trace-Id": traceId } })
  }

  console.info("[voice-trace]", JSON.stringify({ traceId, event: "next.session.validation", result: "accepted", voice: selectedVoice.data }))
  const result = await createSessionResponse(
    config.voiceWorkerUrl,
    config.voiceWorkerAuthToken,
    { ...session, voice: selectedVoice.data },
    traceId,
  )
  result.headers.set("X-Voice-Trace-Id", traceId)
  console.info("[voice-trace]", JSON.stringify({ traceId, event: "next.session.response", status: result.status, elapsedMs: Date.now() - startedAt }))
  return result
}
