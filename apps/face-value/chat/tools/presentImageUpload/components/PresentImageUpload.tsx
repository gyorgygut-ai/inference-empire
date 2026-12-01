"use client"
import clsx from "clsx"
import { useChatContext } from "@/chat/contexts"
import { vocabulary } from "@/chat/vocabulary/en"
import { uploadReference } from "../../../thread"
import { isGenerationLocked } from "../../../findLastToolCall"
import type { FormEvent } from "react"
import type { ToolProps } from "@tanstack/ai-react/ui"
import type { ChatOptions } from "../../../options"

type PresentImageUploadProps = ToolProps<ChatOptions, "presentImageUpload"> & {
  inDrawer?: boolean
}

export const PresentImageUpload = ({
  inDrawer = false,
  part,
}: PresentImageUploadProps) => {
  const chat = useChatContext()
  const outcomeId = part.input?.outcomeId
  const locked = isGenerationLocked(chat.messages)
  const disabled = !outcomeId || locked
  const preview = part.output

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()

    const file = new FormData(event.currentTarget).get("reference")
    if (!disabled && file instanceof File && file.size > 0) {
      await uploadReference(chat, part, file)
    }
  }

  if (!inDrawer) {
    return null
  }

  return (
    <form className="group flex flex-col gap-3" onSubmit={handleSubmit}>
      <label
        className={clsx(
          "flex flex-col gap-3 rounded-xl border-2 border-dashed bg-surface p-4 italic transition-colors",
          disabled ? "cursor-not-allowed opacity-50" : "hover:bg-primary/5",
        )}
      >
        <span className="flex items-center justify-center gap-2 text-sm text-secondary-foreground">
          📎 {vocabulary.messages.uploadCta}
        </span>
        <input
          accept="image/*"
          className="block w-full not-italic file:mr-3 file:rounded-full file:border-0 file:bg-primary file:px-4 file:py-2 file:font-semibold file:text-primary-foreground"
          disabled={disabled}
          name="reference"
          required
          type="file"
        />
      </label>
      {preview ? (
        <img
          className="max-w-24 self-end rounded-xl"
          alt={vocabulary.messages.resultAlt}
          src={`data:${preview.mimeType};base64,${preview.base64}`}
        />
      ) : null}
      <button
        className="inline-flex min-h-11 items-center justify-center self-center rounded-full bg-primary px-6 py-3 font-semibold text-primary-foreground transition-opacity group-invalid:cursor-not-allowed group-invalid:opacity-50 disabled:cursor-not-allowed disabled:opacity-50"
        disabled={disabled}
        type="submit"
      >
        {vocabulary.messages.proceedWithImage}
      </button>
    </form>
  )
}
