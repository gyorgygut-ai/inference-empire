"use client"

import { startTransition, useOptimistic, useRef } from "react"
import type { RealtimeStatus } from "@tanstack/ai"
import { useRealtimeChat } from "@tanstack/ai-react"
import { Draggable } from "@inference/ui/components/Draggable"
import { Toast } from "@inference/ui/components/Toast"
import { useMessageQueue } from "@inference/ui/hooks/useMessageQueue"
import type { VoiceId } from "@/dist/voice.schema"
import { vocabulary } from "@/messages"
import VoiceOrb from "@/chat/parts/voice-orb"
import { fastRtcAdapter, getFastRtcToken } from "./fastRtcAdapter"

const isActiveStatus = (status: RealtimeStatus) =>
  status === "connected" || status === "connecting" || status === "reconnecting"

export const RealtimeVoiceSession = ({
  voice,
}: {
  voice: VoiceId
}) => {
  const { messages, addMessage, removeMessage } = useMessageQueue()
  const { status, mode, connect, disconnect } = useRealtimeChat({
    adapter: fastRtcAdapter,
    getToken: () => getFastRtcToken(voice),
    autoRefreshToken: false,
  })
  const [displayStatus, setDisplayStatus] = useOptimistic(status)
  const connectionQueue = useRef<Promise<void>>(Promise.resolve())

  const toggleConnection = () => {
    const nextStatus = isActiveStatus(displayStatus) ? "idle" : "connecting"
    console.info("[voice-trace]", JSON.stringify({
      event: "client.connection-toggle",
      voice,
      nextStatus,
    }))

    startTransition(async () => {
      setDisplayStatus(nextStatus)
      connectionQueue.current = connectionQueue.current
        .then(() => nextStatus === "idle" ? disconnect() : connect())
        .catch((error: unknown) => {
          console.info("[voice-trace]", JSON.stringify({
            event: "client.connection-error",
            voice,
            errorName: error instanceof Error ? error.name : "unknown",
          }))
          if (error instanceof Error) {
            addMessage(error.message)
          } else {
            addMessage("Voice session request failed")
          }
        })
      await connectionQueue.current
    })
  }

  return (
    <>
      <Draggable
        label={vocabulary.voice.dragHandleLabel}
        pressed={isActiveStatus(displayStatus)}
        onClick={toggleConnection}
        initialPosition={{ x: 0, y: 48 }}
      >
        <VoiceOrb status={displayStatus} mode={mode} label={vocabulary.voice.orbLabel} />
      </Draggable>
      <Toast messages={messages} onRemove={removeMessage} />
    </>
  )
}
