import { api as routingOptionsSchema } from '../dist/routing-options.schema'

export type RoutingOptions = ReturnType<typeof routingOptionsSchema.parse>

export class UnknownModelError extends Error {
  constructor(model: string) {
    super(`No routing options configured for model: ${model}`)
    this.name = 'UnknownModelError'
  }
}

export function parseRoutingOptions(value: unknown): RoutingOptions {
  return routingOptionsSchema.parse(value)
}

export function optionsForModel(options: RoutingOptions, model: string): readonly string[] {
  const choices = options[model]
  if (!Object.hasOwn(options, model) || !choices) {throw new UnknownModelError(model)}
  return choices
}
