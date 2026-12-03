import type { z } from 'zod'
import { api } from '../dist/api.schema'
import { optionsForModel, type RoutingOptions } from 'router-routing-options'
import { firstOption } from 'router-routing-strategies'

const inputSchema = api.shape.input
const outputSchema = api.shape.output
export type ChatCompletionInput = z.infer<typeof inputSchema>
export type ChatCompletionOutput = z.infer<typeof outputSchema>

export async function completeChat(
  value: unknown,
  options: RoutingOptions,
  execute: (option: string, input: ChatCompletionInput) => Promise<unknown>,
): Promise<ChatCompletionOutput> {
  const input = inputSchema.parse(value)
  const option = firstOption(optionsForModel(options, input.model))
  return outputSchema.parse(await execute(option, input))
}
