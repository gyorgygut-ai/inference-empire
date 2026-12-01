import { useId, useState } from "react"
import type { ChoiceOption, ChoiceSelectorProps } from "./types"

export const ChoicePopover = <const TOptions extends readonly ChoiceOption[]>({
  label,
  options,
  value,
  onValueChange,
}: ChoiceSelectorProps<TOptions>) => {
  const [isOpen, setIsOpen] = useState(false)
  const listId = useId()
  const selectedOption = options.find((option) => option.id === value)

  return (
    <div className="relative w-full">
      <button
        aria-controls={listId}
        aria-expanded={isOpen}
        aria-label={`${label}: ${selectedOption?.label ?? "Choose"}`}
        className="flex w-full items-center justify-between rounded-2xl border border-border bg-background px-4 py-3 text-left text-foreground shadow-sm hover:border-ring focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
        onClick={() => setIsOpen(!isOpen)}
        type="button"
      >
        <span>
          <span className="block text-xs text-muted-foreground">{label}</span>
          <span className="font-semibold">{selectedOption?.label ?? "Choose"}</span>
        </span>
        <span aria-hidden="true" className="text-lg">{isOpen ? "⌃" : "⌄"}</span>
      </button>
      {isOpen && (
        <div
          aria-label={`${label} choices`}
          className="absolute inset-x-0 top-full z-10 mt-2 max-h-64 overflow-y-auto rounded-2xl border border-border bg-popover p-2 text-popover-foreground shadow-xl"
          id={listId}
          role="group"
        >
          {options.map((option) => (
            <button
              aria-pressed={option.id === value}
              className={`flex w-full items-center justify-between rounded-xl px-3 py-2.5 text-left text-foreground hover:bg-accent hover:text-accent-foreground focus-visible:outline-2 focus-visible:outline-ring ${option.id === value ? "bg-accent text-accent-foreground" : ""}`}
              key={option.id}
              onClick={() => {
                onValueChange(option.id)
                setIsOpen(false)
              }}
              type="button"
            >
              <span>
                <span className="block font-medium">{option.label}</span>
                {option.description && (
                  <span className="text-xs text-muted-foreground">
                    {option.description}
                  </span>
                )}
              </span>
              {option.id === value && <span aria-hidden="true">✓</span>}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
