"use client"

import {
  createRealtimeEventEmitter,
  type AudioVisualization,
  type RealtimeAdapter,
  type RealtimeToken,
} from "@tanstack/ai"
import type { VoiceId } from "@/dist/voice.schema"

const emptyAudioData = () => new Uint8Array(0)
const traceIdsByToken = new WeakMap<RealtimeToken, string>()

const trace = (traceId: string, event: string, details: Record<string, unknown> = {}) => {
  console.info("[voice-trace]", JSON.stringify({ traceId, event, ...details }))
}

const audioVisualization: AudioVisualization = {
  inputLevel: 0,
  outputLevel: 0,
  inputSampleRate: 0,
  outputSampleRate: 0,
  getInputFrequencyData: emptyAudioData,
  getOutputFrequencyData: emptyAudioData,
  getInputTimeDomainData: emptyAudioData,
  getOutputTimeDomainData: emptyAudioData,
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value)

const isIceServer = (value: unknown): value is RTCIceServer => {
  if (!isRecord(value)) return false
  const urls = value.urls
  const validUrls = typeof urls === "string" ||
    (Array.isArray(urls) && urls.length > 0 && urls.every((url) => typeof url === "string"))
  return validUrls &&
    (value.username === undefined || typeof value.username === "string") &&
    (value.credential === undefined || typeof value.credential === "string") &&
    (value.credentialType === undefined ||
      value.credentialType === "password" ||
      value.credentialType === "oauth")
}

const readRtcConfiguration = (value: unknown): RTCConfiguration => {
  if (!isRecord(value) || !Array.isArray(value.iceServers)) {
    throw new Error("Voice session is missing TURN configuration")
  }
  const iceServers = value.iceServers.filter(isIceServer)
  const hasTurnRelay = iceServers.some((server) => {
    const urls = typeof server.urls === "string" ? [server.urls] : server.urls
    return urls.some((url) => /^turns?:/i.test(url))
  })
  if (!hasTurnRelay) throw new Error("Voice session does not include a TURN relay")

  const policy = value.iceTransportPolicy
  if (policy !== undefined && policy !== "all" && policy !== "relay") {
    throw new Error("Voice session has an invalid ICE transport policy")
  }
  return {
    iceServers,
    ...(policy === undefined ? {} : { iceTransportPolicy: policy }),
  }
}

const waitForPeerState = (
  peer: RTCPeerConnection,
  expectedState: RTCPeerConnectionState,
) =>
  new Promise<void>((resolve, reject) => {
    const timeout = setTimeout(() => {
      peer.removeEventListener("connectionstatechange", onStateChange)
      reject(new Error(`WebRTC connection timed out before ${expectedState}`))
    }, 45_000)

    const onStateChange = () => {
      if (peer.connectionState === expectedState) {
        clearTimeout(timeout)
        peer.removeEventListener("connectionstatechange", onStateChange)
        resolve()
      } else if (peer.connectionState === "failed" || peer.connectionState === "closed") {
        clearTimeout(timeout)
        peer.removeEventListener("connectionstatechange", onStateChange)
        reject(new Error(`WebRTC connection entered ${peer.connectionState}`))
      }
    }

    if (peer.connectionState === expectedState) {
      clearTimeout(timeout)
      resolve()
    } else {
      peer.addEventListener("connectionstatechange", onStateChange)
      onStateChange()
    }
  })

const waitForIceGathering = (peer: RTCPeerConnection) =>
  new Promise<void>((resolve, reject) => {
    const timeout = setTimeout(() => {
      peer.removeEventListener("icegatheringstatechange", onStateChange)
      peer.removeEventListener("connectionstatechange", onStateChange)
      reject(new Error("WebRTC ICE gathering timed out"))
    }, 30_000)

    const onStateChange = () => {
      if (peer.iceGatheringState === "complete") {
        clearTimeout(timeout)
        peer.removeEventListener("icegatheringstatechange", onStateChange)
        peer.removeEventListener("connectionstatechange", onStateChange)
        resolve()
      } else if (peer.connectionState === "failed") {
        clearTimeout(timeout)
        peer.removeEventListener("icegatheringstatechange", onStateChange)
        peer.removeEventListener("connectionstatechange", onStateChange)
        reject(new Error("WebRTC ICE negotiation failed"))
      }
    }

    if (peer.iceGatheringState === "complete") {
      clearTimeout(timeout)
      resolve()
      return
    }

    peer.addEventListener("icegatheringstatechange", onStateChange)
    peer.addEventListener("connectionstatechange", onStateChange)
  })

export const playRemoteAudio = async (
  audio: Pick<HTMLAudioElement, "srcObject" | "play" | "paused" | "muted" | "volume" | "readyState">,
  stream: MediaStream,
  traceId: string,
  onPlaybackError: (error: Error) => void,
) => {
  audio.srcObject = stream
  try {
    await audio.play()
    trace(traceId, "audio.play.resolved", {
      paused: audio.paused,
      muted: audio.muted,
      volume: audio.volume,
      readyState: audio.readyState,
    })
  } catch (error) {
    trace(traceId, "audio.play.rejected", {
      errorName: error instanceof DOMException ? error.name : "unknown",
      paused: audio.paused,
      muted: audio.muted,
      volume: audio.volume,
      readyState: audio.readyState,
    })
    onPlaybackError(error instanceof Error ? error : new Error("Audio playback failed"))
  }
}

export const postFastRtcOffer = async (
  workerUrl: string,
  token: string,
  sdp: string,
  traceId = crypto.randomUUID(),
) => {
  const form = new FormData()
  form.set("sdp", sdp)

  const url = `${workerUrl.replace(/\/$/, "")}/v1/realtime/calls`
  const startedAt = performance.now()
  trace(traceId, "rtc.offer.request", {
    method: "POST",
    path: "/v1/realtime/calls",
    headerNames: ["authorization", "content-type", "x-voice-trace-id"],
    authorization: "present; value redacted",
    contentType: "multipart/form-data",
    formFields: ["sdp"],
    sdpCharacters: sdp.length,
  })
  let response: Response
  try {
    response = await fetch(url, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "X-Voice-Trace-Id": traceId,
      },
      body: form,
      cache: "no-store",
      signal: AbortSignal.timeout(45_000),
    })
  } catch (error) {
    trace(traceId, "rtc.offer.network-failure", {
      errorName: error instanceof Error ? error.name : "unknown",
      elapsedMs: Math.round(performance.now() - startedAt),
    })
    throw error
  }

  trace(traceId, "rtc.offer.response", {
    status: response.status,
    contentType: response.headers.get("content-type"),
    elapsedMs: Math.round(performance.now() - startedAt),
    body: "SDP response value redacted",
  })
  if (!response.ok) throw new Error("Voice worker rejected the WebRTC offer")
  const answer = await response.text()
  trace(traceId, "rtc.offer.answer", { answerCharacters: answer.length })
  if (!answer.trim()) throw new Error("Voice worker returned an empty WebRTC answer")
  return answer
}

const connectFastRtc = async (
  workerUrl: string,
  token: string,
  rtcConfiguration: RTCConfiguration,
  traceId: string,
  onPlaybackError: (error: Error) => void,
) => {
  if (!workerUrl) throw new Error("Voice worker URL is not configured")

  trace(traceId, "rtc.peer.create", {
    iceServerCount: rtcConfiguration.iceServers?.length ?? 0,
    iceTransportPolicy: rtcConfiguration.iceTransportPolicy ?? "all",
  })
  const peer = new RTCPeerConnection(rtcConfiguration)
  const audioTransceiver = peer.addTransceiver("audio", { direction: "sendrecv" })
  const dataChannel = peer.createDataChannel("text")
  const audio = document.createElement("audio")
  audio.autoplay = true
  let statsTimer: number | undefined

  try {
    peer.addEventListener("track", ({ streams, track }) => {
      trace(traceId, "rtc.remote-track", {
        kind: track.kind,
        readyState: track.readyState,
        muted: track.muted,
        streamCount: streams.length,
      })
      const [stream] = streams
      if (!stream) return
      void playRemoteAudio(audio, stream, traceId, onPlaybackError)
    })
    peer.addEventListener("connectionstatechange", () => trace(traceId, "rtc.connection-state", {
      connectionState: peer.connectionState,
      iceConnectionState: peer.iceConnectionState,
      iceGatheringState: peer.iceGatheringState,
    }))
    peer.addEventListener("iceconnectionstatechange", () => trace(traceId, "rtc.ice-state", {
      connectionState: peer.connectionState,
      iceConnectionState: peer.iceConnectionState,
    }))
    dataChannel.addEventListener("open", () => trace(traceId, "rtc.data-channel.open"))
    dataChannel.addEventListener("close", () => trace(traceId, "rtc.data-channel.close"))
    dataChannel.addEventListener("message", (event) => trace(traceId, "rtc.data-channel.message", {
      payloadType: typeof event.data,
      payloadCharacters: typeof event.data === "string" ? event.data.length : undefined,
      payloadValue: "redacted",
    }))

    const offer = await peer.createOffer()
    await peer.setLocalDescription(offer)
    await waitForIceGathering(peer)

    const localDescription = peer.localDescription
    if (!localDescription?.sdp || !localDescription.type) {
      throw new Error("Unable to create WebRTC offer")
    }

    const answer = await postFastRtcOffer(workerUrl, token, localDescription.sdp, traceId)
    await peer.setRemoteDescription({ sdp: answer, type: "answer" })
    await waitForPeerState(peer, "connected")

    statsTimer = window.setInterval(() => {
      void peer.getStats().then((reports) => {
        let inboundAudioBytes = 0
        let inboundAudioLevel: number | undefined
        let inboundAudioSamples = 0
        let inboundAudioSampleDuration = 0
        let inboundAudioPacketsLost = 0
        let inboundAudioJitterBufferEmitted = 0
        const reportById = new Map<string, RTCStats>()
        for (const report of reports.values()) {
          reportById.set(report.id, report)
          if (report.type === "inbound-rtp" && "bytesReceived" in report &&
            (report.kind === "audio" || report.mediaType === "audio")) {
            inboundAudioBytes += report.bytesReceived
            if ("totalSamplesReceived" in report && typeof report.totalSamplesReceived === "number") {
              inboundAudioSamples += report.totalSamplesReceived
            }
            if ("totalSamplesDuration" in report && typeof report.totalSamplesDuration === "number") {
              inboundAudioSampleDuration += report.totalSamplesDuration
            }
            if ("packetsLost" in report && typeof report.packetsLost === "number") {
              inboundAudioPacketsLost += report.packetsLost
            }
            if ("jitterBufferEmittedCount" in report && typeof report.jitterBufferEmittedCount === "number") {
              inboundAudioJitterBufferEmitted += report.jitterBufferEmittedCount
            }
            if ("audioLevel" in report && typeof report.audioLevel === "number") {
              inboundAudioLevel = report.audioLevel
            }
          }
        }
        const selectedPair = [...reports.values()].find((report) =>
          report.type === "candidate-pair" && "state" in report && report.state === "succeeded" &&
          "selected" in report && report.selected === true,
        )
        const candidateType = (candidateId: unknown) => {
          if (typeof candidateId !== "string") return undefined
          const candidate = reportById.get(candidateId)
          return candidate && "candidateType" in candidate ? candidate.candidateType : undefined
        }
        trace(traceId, "rtc.media-stats", {
          inboundAudioBytes,
          inboundAudioSamples,
          inboundAudioSampleDuration,
          inboundAudioPacketsLost,
          inboundAudioJitterBufferEmitted,
          inboundAudioLevel,
          localCandidateType: selectedPair && "localCandidateId" in selectedPair
            ? candidateType(selectedPair.localCandidateId)
            : undefined,
          remoteCandidateType: selectedPair && "remoteCandidateId" in selectedPair
            ? candidateType(selectedPair.remoteCandidateId)
            : undefined,
          audio: {
            paused: audio.paused,
            muted: audio.muted,
            volume: audio.volume,
            readyState: audio.readyState,
            currentTimeSeconds: Math.round(audio.currentTime),
          },
        })
      }).catch(() => trace(traceId, "rtc.media-stats.failed"))
    }, 3_000)

    return { peer, audioTransceiver, dataChannel, audio, statsTimer }
  } catch (error) {
    if (statsTimer !== undefined) window.clearInterval(statsTimer)
    trace(traceId, "rtc.peer.setup-failed", {
      errorName: error instanceof Error ? error.name : "unknown",
    })
    dataChannel.close()
    audio.pause()
    audio.srcObject = null
    peer.close()
    throw error
  }
}

export const fastRtcAdapter: RealtimeAdapter = {
  provider: "worker-voice",

  async connect(token: RealtimeToken) {
    const traceId = traceIdsByToken.get(token) ?? crypto.randomUUID()
    const workerUrl: unknown = token.config.providerOptions?.workerUrl
    if (typeof workerUrl !== "string" || !workerUrl) {
      throw new Error("Voice worker URL is not configured")
    }
    const rtcConfiguration = readRtcConfiguration(
      token.config.providerOptions?.rtcConfiguration,
    )
    const events = createRealtimeEventEmitter()
    const { peer, audioTransceiver, dataChannel, audio, statsTimer } = await connectFastRtc(
      workerUrl,
      token.token,
      rtcConfiguration,
      traceId,
      (error) => events.emit("error", { error }),
    )
    let localStream: MediaStream | undefined

    peer.addEventListener("connectionstatechange", () => {
      if (peer.connectionState === "connected") {
        trace(traceId, "client.status", { status: "connected" })
        events.emit("status_change", { status: "connected" })
      } else if (peer.connectionState === "failed") {
        trace(traceId, "client.status", { status: "error" })
        events.emit("status_change", { status: "error" })
        events.emit("error", { error: new Error("Voice connection failed") })
      } else if (peer.connectionState === "disconnected") {
        trace(traceId, "client.status", { status: "reconnecting" })
        events.emit("status_change", { status: "reconnecting" })
      }
    })

    dataChannel.addEventListener("message", ({ data }) => {
      if (typeof data !== "string") return

      let message: unknown
      try {
        message = JSON.parse(data)
      } catch {
        return
      }

      if (
        typeof message !== "object" ||
        message === null ||
        !("type" in message) ||
        (!("data" in message) && !("message" in message))
      ) {
        return
      }

      if (message.type === "error") {
        trace(traceId, "rtc.data-channel.worker-error", { payloadValue: "redacted" })
        const detail = "data" in message ? message.data : message.message
        const error = typeof detail === "string" ? detail : "Voice worker error"
        events.emit("error", { error: new Error(error) })
      } else if (message.type === "log" && message.data === "response_starting") {
        trace(traceId, "client.mode", { mode: "thinking" })
        events.emit("mode_change", { mode: "thinking" })
      } else if (message.type === "log" && message.data === "started_talking") {
        trace(traceId, "client.mode", { mode: "speaking" })
        events.emit("mode_change", { mode: "speaking" })
      }
    })

    return {
      async startAudioCapture() {
        if (!localStream) {
          localStream = await navigator.mediaDevices.getUserMedia({ audio: true })
          const [track] = localStream.getAudioTracks()
          if (!track) throw new Error("Microphone did not provide an audio track")
          const settings = track.getSettings()
          trace(traceId, "microphone.track", {
            kind: track.kind,
            readyState: track.readyState,
            enabled: track.enabled,
            sampleRate: settings.sampleRate,
            channelCount: settings.channelCount,
            echoCancellation: settings.echoCancellation,
            noiseSuppression: settings.noiseSuppression,
            autoGainControl: settings.autoGainControl,
          })
          await audioTransceiver.sender.replaceTrack(track)
        }
        localStream.getAudioTracks().forEach((track) => {
          track.enabled = true
        })
        events.emit("mode_change", { mode: "listening" })
        trace(traceId, "client.mode", { mode: "listening" })
      },

      stopAudioCapture() {
        localStream?.getAudioTracks().forEach((track) => {
          track.enabled = false
        })
      },

      sendText() {
        throw new Error("The worker-voice WebRTC contract does not support text input")
      },

      sendImage() {
        throw new Error("The worker-voice WebRTC contract does not support image input")
      },

      sendToolResult() {
        throw new Error("The worker-voice WebRTC contract does not support tool results")
      },

      updateSession() {
        // FastRTC exposes no session-update operation in the worker contract.
      },

      interrupt() {
        // FastRTC exposes no remote interruption operation in the worker contract.
      },

      on: events.on,
      getAudioVisualization: () => audioVisualization,

      async disconnect() {
        trace(traceId, "client.disconnect", {
          connectionState: peer.connectionState,
          audio: { paused: audio.paused, muted: audio.muted, volume: audio.volume },
        })
        if (statsTimer !== undefined) window.clearInterval(statsTimer)
        localStream?.getTracks().forEach((track) => track.stop())
        dataChannel.close()
        audio.pause()
        audio.srcObject = null
        peer.close()
        events.emit("status_change", { status: "idle" })
      },
    }
  },
}

export const getFastRtcToken = async (voice: VoiceId): Promise<RealtimeToken> => {
  const requestedTraceId = crypto.randomUUID()
  const startedAt = performance.now()
  trace(requestedTraceId, "session.request", {
    method: "POST",
    path: "/api/voice/session",
    headerNames: ["content-type", "x-voice-trace-id"],
    requestBody: { session: { voice } },
  })
  let response: Response
  try {
    response = await fetch("/api/voice/session", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Voice-Trace-Id": requestedTraceId,
      },
      body: JSON.stringify({ session: { voice } }),
      cache: "no-store",
      signal: AbortSignal.timeout(10_000),
    })
  } catch (error) {
    trace(requestedTraceId, "session.network-failure", {
      errorName: error instanceof Error ? error.name : "unknown",
      elapsedMs: Math.round(performance.now() - startedAt),
    })
    throw error
  }
  const traceId = response.headers.get("x-voice-trace-id") ?? requestedTraceId
  trace(traceId, "session.response", {
    status: response.status,
    contentType: response.headers.get("content-type"),
    elapsedMs: Math.round(performance.now() - startedAt),
    body: "session token and TURN credentials redacted",
  })
  if (!response.ok) throw new Error("Unable to start a voice session")

  const token: unknown = await response.json()
  if (
    typeof token !== "object" ||
    token === null ||
    !("provider" in token) ||
    token.provider !== "worker-voice" ||
    !("token" in token) ||
    typeof token.token !== "string" ||
    !("expiresAt" in token) ||
    typeof token.expiresAt !== "number" ||
    !("config" in token) ||
    typeof token.config !== "object" ||
    token.config === null ||
    !("providerOptions" in token.config) ||
    typeof token.config.providerOptions !== "object" ||
    token.config.providerOptions === null ||
    !("workerUrl" in token.config.providerOptions) ||
    typeof token.config.providerOptions.workerUrl !== "string" ||
    !("rtcConfiguration" in token.config.providerOptions)
  ) {
    throw new Error("Voice session route returned an invalid session")
  }

  const rtcConfiguration = readRtcConfiguration(
    token.config.providerOptions.rtcConfiguration,
  )
  const realtimeToken: RealtimeToken = {
    provider: token.provider,
    token: token.token,
    expiresAt: token.expiresAt,
    config: {
      providerOptions: {
        workerUrl: token.config.providerOptions.workerUrl,
        rtcConfiguration,
      },
    },
  }
  traceIdsByToken.set(realtimeToken, traceId)
  trace(traceId, "session.validated", {
    provider: realtimeToken.provider,
    tokenPresent: Boolean(realtimeToken.token),
    iceServerCount: rtcConfiguration.iceServers?.length ?? 0,
    turnUrls: rtcConfiguration.iceServers?.filter((server) => {
      const urls = typeof server.urls === "string" ? [server.urls] : server.urls ?? []
      return urls.some((url) => /^turns?:/i.test(url))
    }).length ?? 0,
  })
  return realtimeToken
}
