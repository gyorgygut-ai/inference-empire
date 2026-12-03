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

export interface ImageGenerationWorkerInput {
  prompt: string
  width?: number
  height?: number
}

function workerInput(input: ImageGenerationInput): ImageGenerationWorkerInput {
  if (!input.size) {return { prompt: input.prompt }}
  const dimensions = input.size.split('x').map(Number)
  if (dimensions.length !== 2 || dimensions.some(value => !Number.isInteger(value) || value < 1)) {
    throw new Error('Image size must be formatted as widthxheight')
  }
  const [width, height] = dimensions
  return { prompt: input.prompt, width, height }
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

export function imageGenerationRoutes<Config>(
  options: RoutingOptions,
  execute: (option: string, input: ImageGenerationWorkerInput, config: Config, count: number) => Promise<readonly GeneratedArtifact[]>,
): Readonly<Record<string, (request: Request, config: Config) => Promise<Response>>> {
  return {
    'POST /v1/images/generations': async (request, config) => {
      let body: unknown
      try {body = await request.json()}
      catch {return Response.json({ error: 'Invalid JSON' }, { status: 400 })}

      const input = inputSchema.safeParse(body)
      if (!input.success) {return Response.json({ error: 'Invalid input' }, { status: 400 })}

      const output = await generateImages(
        input.data,
        options,
        (option, value) => execute(option, workerInput(value), config, value.n ?? 1),
        Math.floor(Date.now() / 1000),
      )
      return Response.json(output)
    },
  }
}
