import { useId } from "react"
import type { ReactNode } from "react"
import type { ChoiceOption } from "./types"

export type AdjacentChoicePickerProps<
  TOptions extends readonly ChoiceOption[],
> = {
  contextLabel?: ReactNode
  disabled?: boolean
  itemTransitionClassName?: string
  label: string
  name?: string
  onValueChange?: (value: TOptions[number]["id"]) => void
  options: TOptions
  required?: boolean
  defaultValue?: TOptions[number]["id"]
  value?: TOptions[number]["id"]
}

export const AdjacentChoicePicker = <const TOptions extends readonly ChoiceOption[]>(
  {
    contextLabel,
    defaultValue,
    disabled = false,
    itemTransitionClassName = "",
    label,
    name,
    onValueChange,
    options,
    required = false,
    value,
  }: AdjacentChoicePickerProps<TOptions>,
) => {
  const generatedId = useId()

  if (options.length === 0) return null

  const groupName = name ?? `${generatedId}-choices`
  const ids = new Map(
    options.map((option, index) => [option.id, `${generatedId}-choice-${index}`]),
  )

  return (
    <fieldset
      aria-label={label}
      className="adjacent-choice-picker"
      disabled={disabled}
    >
      <legend className="sr-only">{label}</legend>
      <div className="adjacent-choice-picker__track">
        {options.map((option) => {
          const optionIndex = options.findIndex(({ id }) => id === option.id)
          const previousOption =
            options[(optionIndex - 1 + options.length) % options.length]
          const nextOption = options[(optionIndex + 1) % options.length]
          const optionId = ids.get(option.id)
          const previousId = ids.get(previousOption.id)
          const nextId = ids.get(nextOption.id)

          if (!optionId || !previousId || !nextId) return null

          return (
            <div
              className="adjacent-choice-picker__slide"
              data-choice-id={option.id}
              key={option.id}
            >
              <input
                aria-labelledby={`${optionId}-label`}
                className="adjacent-choice-picker__radio"
                {...(value === undefined
                  ? { defaultChecked: option.id === defaultValue }
                  : { checked: option.id === value })}
                disabled={disabled}
                id={optionId}
                name={groupName}
                onChange={() => onValueChange?.(option.id)}
                required={required}
                type="radio"
                value={option.id}
              />
              <div className="adjacent-choice-picker__side adjacent-choice-picker__side--previous">
                <label
                  aria-label={`Previous: ${previousOption.label}`}
                  className="adjacent-choice-picker__arrow"
                  htmlFor={previousId}
                >
                  ‹
                </label>
                <label
                  className={`adjacent-choice-picker__neighbor ${itemTransitionClassName}`}
                  htmlFor={previousId}
                >
                  {previousOption.label}
                </label>
              </div>
              <label
                className={`adjacent-choice-picker__current ${itemTransitionClassName}`}
                htmlFor={optionId}
                id={`${optionId}-label`}
              >
                {contextLabel ? (
                  <span className="adjacent-choice-picker__context">
                    {contextLabel}
                  </span>
                ) : null}
                <span className="adjacent-choice-picker__title">
                  {option.label}
                </span>
              </label>
              <div className="adjacent-choice-picker__side adjacent-choice-picker__side--next">
                <label
                  className={`adjacent-choice-picker__neighbor ${itemTransitionClassName}`}
                  htmlFor={nextId}
                >
                  {nextOption.label}
                </label>
                <label
                  aria-label={`Next: ${nextOption.label}`}
                  className="adjacent-choice-picker__arrow"
                  htmlFor={nextId}
                >
                  ›
                </label>
              </div>
            </div>
          )
        })}
      </div>
    </fieldset>
  )
}
