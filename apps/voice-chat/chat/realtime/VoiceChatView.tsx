"use client"

import { useState } from "react"
import { Toggle } from "@inference/ui/components/Toggle"
import { vocabulary } from "@/messages"
import { availabilityTargetSchema, voiceCatalog, type VoiceId } from "@/dist/voice.schema"
import { resolveAvailableForTarget } from "@/chat/voices/resolveAvailableForTarget"
import { RealtimeVoiceSession } from "./RealtimeVoiceSession"

export const VoiceChatView = () => {
  const target = availabilityTargetSchema.parse(process.env.NEXT_PUBLIC_VOICE_CHAT_TARGET)
  const availableVoices = resolveAvailableForTarget(target, voiceCatalog)
  const [voice, setVoice] = useState<VoiceId>(() => {
    const [firstVoice] = availableVoices
    if (!firstVoice) throw new Error(`No voices are available for the ${target} target`)
    return firstVoice.id
  })

  return (
    <>
      <div className="absolute left-1/2 top-[calc(50%+10rem)] z-20 -translate-x-1/2">
        <Toggle
          label={vocabulary.voice.selectorLabel}
          options={availableVoices}
          value={voice}
          onValueChange={setVoice}
        />
      </div>
      <RealtimeVoiceSession key={voice} voice={voice} />
    </>
  )
}

export default VoiceChatView
