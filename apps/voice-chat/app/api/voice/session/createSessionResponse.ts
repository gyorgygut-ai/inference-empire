import type { RealtimeToken } from "@tanstack/ai"
import { api as voiceSchema, type Api } from "../../../../dist/voice.schema"

type RealtimeSession = NonNullable<Api["realtime_session"]>

export async function createSessionResponse(
  workerUrl?: string,
  workerAuthToken?: string,
  session?: RealtimeSession,
  traceId = crypto.randomUUID(),
) {
  if (!workerUrl || !workerAuthToken) {
    console.info("[voice-trace]", JSON.stringify({ traceId, event: "next.worker-session.request", result: "configuration_missing", workerUrlPresent: Boolean(workerUrl), credentialPresent: Boolean(workerAuthToken) }))
    return Response.json({ error: "Voice worker is not configured" }, { status: 503 })
  }

  try {
    const startedAt = Date.now()
    console.info("[voice-trace]", JSON.stringify({ traceId, event: "next.worker-session.request", method: "POST", path: "/v1/realtime/client_secrets", headerNames: ["authorization", "content-type", "x-voice-trace-id"], authorization: "present; value redacted", body: { session: { voice: session?.voice ?? "alloy" } } }))
    const response = await fetch(`${workerUrl.replace(/\/$/, "")}/v1/realtime/client_secrets`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${workerAuthToken}`,
        "Content-Type": "application/json",
        "X-Voice-Trace-Id": traceId,
      },
      body: JSON.stringify({ session }),
      cache: "no-store",
      signal: AbortSignal.timeout(10_000),
    })
    console.info("[voice-trace]", JSON.stringify({ traceId, event: "next.worker-session.response", status: response.status, contentType: response.headers.get("content-type"), elapsedMs: Date.now() - startedAt, body: "credential values redacted" }))

    if (!response.ok) {
      return Response.json({ error: "Unable to create a voice session" }, { status: 502 })
    }

    const result: unknown = await response.json()
    const parsed = voiceSchema.shape.client_secret_output.unwrap().safeParse(result)
    if (!parsed.success) {
      console.info("[voice-trace]", JSON.stringify({ traceId, event: "next.worker-session.validation", result: "rejected", issueCount: parsed.error.issues.length }))
      return Response.json({ error: "Voice worker returned an invalid session" }, { status: 502 })
    }
    console.info("[voice-trace]", JSON.stringify({ traceId, event: "next.worker-session.validation", result: "accepted", tokenPresent: Boolean(parsed.data.value), iceServerCount: parsed.data.rtc_configuration.iceServers.length }))

    const token = {
      provider: "worker-voice",
      token: parsed.data.value,
      expiresAt: parsed.data.expires_at * 1000,
      config: {
        providerOptions: {
          workerUrl,
          rtcConfiguration: parsed.data.rtc_configuration,
        },
      },
    } satisfies RealtimeToken

    return Response.json(token, { headers: { "Cache-Control": "no-store" } })
  } catch (error) {
    console.info("[voice-trace]", JSON.stringify({ traceId, event: "next.worker-session.failure", errorName: error instanceof Error ? error.name : "unknown" }))
    return Response.json({ error: "Voice worker request failed" }, { status: 502 })
  }
}
