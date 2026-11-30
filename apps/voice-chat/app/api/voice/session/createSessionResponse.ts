import type { RealtimeToken } from "@tanstack/ai"
import { api as voiceSchema, type Api } from "../../../../dist/voice.schema"

type RealtimeSession = NonNullable<Api["realtime_session"]>

export async function createSessionResponse(
  workerUrl?: string,
  workerAuthToken?: string,
  session?: RealtimeSession,
) {
  if (!workerUrl || !workerAuthToken) {
    return Response.json({ error: "Voice worker is not configured" }, { status: 503 })
  }

  try {
    const response = await fetch(`${workerUrl.replace(/\/$/, "")}/v1/realtime/client_secrets`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${workerAuthToken}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ session }),
      cache: "no-store",
      signal: AbortSignal.timeout(10_000),
    })

    if (!response.ok) {
      return Response.json({ error: "Unable to create a voice session" }, { status: 502 })
    }

    const result: unknown = await response.json()
    const parsed = voiceSchema.shape.client_secret_output.unwrap().safeParse(result)
    if (!parsed.success) {
      return Response.json({ error: "Voice worker returned an invalid session" }, { status: 502 })
    }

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
  } catch {
    return Response.json({ error: "Voice worker request failed" }, { status: 502 })
  }
}
