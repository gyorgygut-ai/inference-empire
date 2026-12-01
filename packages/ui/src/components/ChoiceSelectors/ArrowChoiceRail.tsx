import { useRef } from "react"
import type { ChoiceOption, ChoiceSelectorProps } from "./types"

export const ArrowChoiceRail = <const TOptions extends readonly ChoiceOption[]>({
  label,
  options,
  value,
  onValueChange,
}: ChoiceSelectorProps<TOptions>) => {
  const railRef = useRef<HTMLDivElement>(null)

  const scrollRail = (direction: -1 | 1) => {
    railRef.current?.scrollBy({ left: direction * 180, behavior: "smooth" })
  }

  return (
    <div className="flex min-w-0 items-center gap-2">
      <button
        aria-label={`Scroll ${label} left`}
        className="grid size-10 shrink-0 place-items-center rounded-full border border-border bg-background text-foreground hover:bg-accent hover:text-accent-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
        onClick={() => scrollRail(-1)}
        type="button"
      >
        ‹
      </button>
      <div
        aria-label={label}
        className="flex min-w-0 gap-2 overflow-hidden py-1"
        ref={railRef}
        role="group"
      >
        {options.map((option) => (
          <button
            aria-pressed={option.id === value}
            className={`shrink-0 rounded-full border px-4 py-2 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring ${option.id === value ? "border-primary bg-primary text-primary-foreground" : "border-border bg-background text-foreground hover:bg-accent hover:text-accent-foreground"}`}
            key={option.id}
            onClick={() => onValueChange(option.id)}
            type="button"
          >
            {option.label}
          </button>
        ))}
      </div>
      <button
        aria-label={`Scroll ${label} right`}
        className="grid size-10 shrink-0 place-items-center rounded-full border border-border bg-background text-foreground hover:bg-accent hover:text-accent-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
        onClick={() => scrollRail(1)}
        type="button"
      >
        ›
      </button>
    </div>
  )
}
