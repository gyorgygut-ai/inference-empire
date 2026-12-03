import type { z } from 'zod'
import { api } from '../dist/api.schema'
import { optionsForModel, type RoutingOptions } from 'router-routing-options'
import { firstOption } from 'router-routing-strategies'

const inputSchema = api.shape.input
const outputSchema = api.shape.output
export type ImageEditInput = z.infer<typeof inputSchema>
export type ImageEditOutput = z.infer<typeof outputSchema>
export interface EditedArtifact {
  artifact: { presigned_url: string }
}

export async function editImages(
  value: unknown,
  options: RoutingOptions,
  execute: (option: string, input: ImageEditInput) => Promise<readonly EditedArtifact[]>,
  created: number,
): Promise<ImageEditOutput> {
  const input = inputSchema.parse(value)
  const option = firstOption(optionsForModel(options, input.model))
  const artifacts = await execute(option, input)
  if (artifacts.length !== (input.n ?? 1)) {throw new Error('Edited artifact count does not match requested n')}
  return outputSchema.parse({
    created,
    data: artifacts.map(({ artifact }) => ({ url: artifact.presigned_url })),
  })
}
