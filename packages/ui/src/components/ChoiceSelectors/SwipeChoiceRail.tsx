import type { ChoiceOption, ChoiceSelectorProps } from "./types"

export const SwipeChoiceRail = <const TOptions extends readonly ChoiceOption[]>({
  label,
  options,
  value,
  onValueChange,
}: ChoiceSelectorProps<TOptions>) => (
  <div
    aria-label={`${label}; scroll horizontally for more choices`}
    className="flex snap-x snap-mandatory gap-2 overflow-x-auto overscroll-x-contain pb-2 pt-1 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
    role="group"
    tabIndex={0}
  >
    {options.map((option) => (
      <button
        aria-pressed={option.id === value}
        className={`shrink-0 snap-start rounded-full border px-4 py-2 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring ${option.id === value ? "border-primary bg-primary text-primary-foreground" : "border-border bg-background text-foreground hover:bg-accent hover:text-accent-foreground"}`}
        key={option.id}
        onClick={() => onValueChange(option.id)}
        type="button"
      >
        {option.label}
      </button>
    ))}
  </div>
)
