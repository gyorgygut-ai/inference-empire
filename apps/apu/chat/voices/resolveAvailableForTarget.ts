import type { AvailabilityTarget } from "@/dist/voice.schema"
import { availabilityTargets } from "@/dist/voice.schema"

export const resolveAvailableForTarget = <T extends { target?: AvailabilityTarget }>(
  target: AvailabilityTarget,
  entries: readonly T[],
): T[] => {
  const targetIndex = availabilityTargets.indexOf(target)

  return entries.filter((entry) => {
    if (entry.target === undefined) return false
    return targetIndex <= availabilityTargets.indexOf(entry.target)
  })
}
