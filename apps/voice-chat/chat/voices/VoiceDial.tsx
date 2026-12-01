import { AdjacentChoicePicker } from "@inference/ui/components/ChoiceSelectors/AdjacentChoicePicker"
import type { VoiceCatalogEntry, VoiceId } from "@/dist/voice.schema"

export type VoiceDialProps = {
  label: string
  options: readonly VoiceCatalogEntry[]
  value: VoiceId
  onValueChange: (voice: VoiceId) => void
}

export const VoiceDial = ({
  label,
  options,
  value,
  onValueChange,
}: VoiceDialProps) => (
  <AdjacentChoicePicker
    contextLabel="NOW SPEAKING"
    itemTransitionClassName="animate-in fade-in slide-in-from-bottom-1 duration-200 motion-reduce:animate-none"
    label={label}
    onValueChange={onValueChange}
    options={options.map(({ id, name }) => ({ id, label: name }))}
    value={value}
  />
)
