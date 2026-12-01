import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"
import { AdjacentChoicePicker } from "./AdjacentChoicePicker"
import { ArrowChoiceRail } from "./ArrowChoiceRail"
import { ChoicePopover } from "./ChoicePopover"
import { SwipeChoiceRail } from "./SwipeChoiceRail"
import type { ChoiceOption } from "./types"

const createOptions = <const TOptions extends readonly ChoiceOption[]>(
  ...options: TOptions
) => options

const options = createOptions(
  { id: "alloy", label: "Alloy" },
  { id: "nova", label: "Nova" },
  { id: "shimmer", label: "Shimmer" },
)

describe("choice selectors", () => {
  it("changes the selection from the arrow-controlled rail", () => {
    const onValueChange = vi.fn()

    render(
      <ArrowChoiceRail
        label="Voice"
        onValueChange={onValueChange}
        options={options}
        value="alloy"
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: "Nova" }))

    expect(onValueChange).toHaveBeenCalledWith("nova")
  })

  it("changes the selection from the swipe rail", () => {
    const onValueChange = vi.fn()

    render(
      <SwipeChoiceRail
        label="Voice"
        onValueChange={onValueChange}
        options={options}
        value="alloy"
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: "Nova" }))

    expect(onValueChange).toHaveBeenCalledWith("nova")
  })

  it("opens the choice popover and selects an option", () => {
    const onValueChange = vi.fn()

    render(
      <ChoicePopover
        label="Voice"
        onValueChange={onValueChange}
        options={options}
        value="alloy"
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: "Voice: Alloy" }))
    fireEvent.click(screen.getByRole("button", { name: "Nova" }))

    expect(onValueChange).toHaveBeenCalledWith("nova")
  })

  it("updates the controlled native selection when a choice is selected", () => {
    const onValueChange = vi.fn()

    const { rerender } = render(
      <AdjacentChoicePicker
        label="Voice"
        onValueChange={onValueChange}
        options={options}
        value="alloy"
      />,
    )

    expect(screen.queryByText("NOW SPEAKING")).toBeNull()
    fireEvent.click(screen.getByRole("radio", { name: "Nova" }))

    expect(onValueChange).toHaveBeenCalledWith("nova")

    rerender(
      <AdjacentChoicePicker
        label="Voice"
        onValueChange={onValueChange}
        options={options}
        value="nova"
      />,
    )

    expect(screen.getByRole("radio", { name: "Nova" })).toHaveProperty(
      "checked",
      true,
    )
  })

  it("only submits a selected choice and wraps adjacent navigation", () => {
    const onSubmit = vi.fn()
    render(
      <form
        aria-label="Outcome selection"
        onSubmit={(event) => {
          event.preventDefault()
          onSubmit(new FormData(event.currentTarget).get("outcomeId"))
        }}
      >
        <AdjacentChoicePicker
          defaultValue="alloy"
          label="Outcome"
          name="outcomeId"
          options={options}
          required
        />
        <button type="submit">Submit outcome</button>
      </form>,
    )

    expect(screen.getByRole("radio", { name: "Alloy" })).toHaveProperty(
      "checked",
      true,
    )
    fireEvent.click(screen.getByRole("button", { name: "Submit outcome" }))
    expect(onSubmit).toHaveBeenLastCalledWith("alloy")
    fireEvent.click(screen.getByRole("radio", { name: "Nova" }))
    expect(onSubmit).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole("button", { name: "Submit outcome" }))
    expect(onSubmit).toHaveBeenLastCalledWith("nova")
    fireEvent.click(screen.getByLabelText("Next: Shimmer"))
    expect(screen.getByRole("radio", { name: "Shimmer" })).toHaveProperty("checked", true)
    fireEvent.click(screen.getByLabelText("Next: Alloy"))
    expect(screen.getByRole("radio", { name: "Alloy" })).toHaveProperty("checked", true)
  })

  it("disables all native adjacent choices while locked", () => {
    render(
      <AdjacentChoicePicker
        disabled
        label="Outcome"
        name="outcomeId"
        onValueChange={vi.fn()}
        options={options}
        value="alloy"
      />,
    )

    const radios = screen.getAllByRole("radio")

    expect(radios.every((radio) => radio.hasAttribute("disabled"))).toBe(true)
  })

})
