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

export interface GroqConfig {
  groqUrl?: string
  groqModel?: string
  groqToken?: string
  groqMaxTokens?: number
}

async function completeWithGroq(input: ChatCompletionInput, config: GroqConfig, fetchImpl: typeof fetch): Promise<unknown | Response> {
  if (!config.groqUrl || !config.groqToken || !config.groqModel) {throw new Error('Groq is not configured')}
  if (input.model !== config.groqModel) {throw new Error(`Unsupported model: ${input.model}`)}

  const baseUrl = config.groqUrl.replace(/\/+$/, '')
  const endpoint = baseUrl.endsWith('/v1/chat/completions') ? baseUrl : `${baseUrl}/v1/chat/completions`
  const response = await fetchImpl(endpoint, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${config.groqToken}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      model: input.model,
      messages: input.messages,
      ...(input.stream ? { stream: true } : {}),
      temperature: 0.7,
      max_completion_tokens: config.groqMaxTokens ?? 256,
      reasoning_effort: 'low',
      include_reasoning: false,
    }),
  })
  if (!response.ok) {throw new Error(`Groq returned ${response.status}`)}
  if (input.stream) {
    return new Response(response.body, {
      status: response.status,
      headers: {
        'Content-Type': response.headers.get('Content-Type') ?? 'text/event-stream',
        'Cache-Control': 'no-cache',
      },
    })
  }
  return response.json()
}

export function chatCompletionRoutes<Config extends GroqConfig>(
  options: RoutingOptions,
  fetchImpl: typeof fetch = fetch,
): Readonly<Record<string, (request: Request, config: Config) => Promise<Response>>> {
  return {
    'POST /v1/chat/completions': async (request, config) => {
      let body: unknown
      try {body = await request.json()}
      catch {return Response.json({ error: 'Invalid JSON' }, { status: 400 })}

      const input = inputSchema.safeParse(body)
      if (!input.success) {return Response.json({ error: 'Invalid input' }, { status: 400 })}
      if (input.data.stream) {
        const option = firstOption(optionsForModel(options, input.data.model))
        if (option !== 'groq') {return Response.json({ error: `Unsupported chat provider: ${option}` }, { status: 400 })}
        const output = await completeWithGroq(input.data, config, fetchImpl)
        if (output instanceof Response) {
          return output
        }
        return Response.json({ error: 'Streaming response was not produced' }, { status: 502 })
      }

      const output = await completeChat(input.data, options, (option, value) => {
        const executors: Record<string, (chatInput: ChatCompletionInput) => Promise<unknown>> = {
          groq: (chatInput: ChatCompletionInput) => completeWithGroq(chatInput, config, fetchImpl),
        }
        const executor = executors[option]
        if (!executor) {throw new Error(`Unsupported chat provider: ${option}`)}
        return executor(value)
      })
      return Response.json(output)
    },
  }
}
