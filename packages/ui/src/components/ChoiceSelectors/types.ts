import type { ReactNode } from "react"

export type ChoiceOption<TId extends string = string> = {
  id: TId
  label: string
  description?: ReactNode
}

export type ChoiceSelectorProps<TOptions extends readonly ChoiceOption[]> = {
  label: string
  options: TOptions
  value: TOptions[number]["id"]
  onValueChange: (value: TOptions[number]["id"]) => void
}
