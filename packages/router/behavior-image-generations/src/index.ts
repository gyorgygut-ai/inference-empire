import type { z } from 'zod'
import { api } from '../dist/api.schema'
import { optionsForModel, type RoutingOptions } from 'router-routing-options'
import { firstOption } from 'router-routing-strategies'

const inputSchema = api.shape.input
const outputSchema = api.shape.output
export type ImageGenerationInput = z.infer<typeof inputSchema>
export type ImageGenerationOutput = z.infer<typeof outputSchema>
export interface GeneratedArtifact {
  artifact: { presigned_url: string }
}

export async function generateImages(
  value: unknown,
  options: RoutingOptions,
  execute: (option: string, input: ImageGenerationInput) => Promise<readonly GeneratedArtifact[]>,
  created: number,
): Promise<ImageGenerationOutput> {
  const input = inputSchema.parse(value)
  const option = firstOption(optionsForModel(options, input.model))
  const artifacts = await execute(option, input)
  if (artifacts.length !== (input.n ?? 1)) {throw new Error('Generated artifact count does not match requested n')}
  return outputSchema.parse({
    created,
    data: artifacts.map(({ artifact }) => ({ url: artifact.presigned_url })),
  })
}
