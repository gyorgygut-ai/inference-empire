"use client";
import React from "react";
import { AdjacentChoicePicker } from "@inference/ui/components/ChoiceSelectors/AdjacentChoicePicker";
import { useChatContext } from "@/chat/contexts";
import { selectOutcome } from "../../../thread";
import { vocabulary } from "@/chat/vocabulary/en";
import { isGenerationLocked } from "../../../findLastToolCall";

import type { FormEvent } from "react";
import type { ToolProps } from "@tanstack/ai-react/ui";
import type { ChatOptions } from "../../../options";

type PresentOutcomeOptionsProps = ToolProps<
  ChatOptions,
  "presentOutcomeOptions"
> & { inDrawer?: boolean }

export const PresentOutcomeOptions = ({
  inDrawer = false,
  part,
}: PresentOutcomeOptionsProps) => {
  const chat = useChatContext();
  const { messages } = chat;
  const outcomes = [...(part.input?.outcomes ?? [])].sort(
    (a, b) => a.order - b.order,
  );
  const locked = isGenerationLocked(messages);
  const options = outcomes.map(({ id, title }) => ({ id, label: title }));

  if (!inDrawer || outcomes.length === 0) {
    return null;
  }

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    const outcomeId = new FormData(event.currentTarget).get("outcomeId");
    if (typeof outcomeId !== "string") return;

    const outcome = outcomes.find(({ id }) => id === outcomeId);
    if (!locked && outcome) {
      void selectOutcome(chat, part, outcome);
    }
  };

  return (
    <form
      className="group flex flex-col items-center gap-3"
      onSubmit={handleSubmit}
    >
      <AdjacentChoicePicker
        disabled={locked}
        defaultValue={outcomes[0]?.id}
        label={vocabulary.messages.outcomesAria}
        name="outcomeId"
        options={options}
        required
      />
      <button
        className="inline-flex min-h-11 items-center justify-center rounded-full bg-primary px-6 py-3 font-semibold text-primary-foreground transition-opacity group-invalid:cursor-not-allowed group-invalid:opacity-50 disabled:cursor-not-allowed disabled:opacity-50"
        disabled={locked}
        type="submit"
      >
        {vocabulary.messages.proceedWithOutcome}
      </button>
    </form>
  );
};
