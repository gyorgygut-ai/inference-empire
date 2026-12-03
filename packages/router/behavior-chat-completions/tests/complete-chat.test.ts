import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { chatCompletionRoutes, completeChat } from '../src'
import type { ChatCompletionInput } from '../src'
import { parseRoutingOptions } from 'router-routing-options'

const fixturesDir = join(import.meta.dirname, 'fixtures')

function fixture<T>(name: string): T {
  return JSON.parse(readFileSync(join(fixturesDir, name), 'utf8')) as T
}

describe('completeChat', () => {
  it('passes the requested model input to the first configured option and returns its completion', async () => {
    const input = fixture<{ request: ChatCompletionInput; options: Record<string, string[]> }>('completion/input.json')
    const expected = fixture<{ option: string; output: unknown }>('completion/expected.json')

    const output = await completeChat(input.request, parseRoutingOptions(input.options), async (option) => {
      expect(option).toBe(expected.option)
      return expected.output
    })

    expect(output).toEqual(expected.output)
  })

  it('routes the configured model to Groq with the existing GPT-OSS request settings', async () => {
    let sentRequest: Request | undefined
    const fetchImpl: typeof fetch = async (input, init) => {
      sentRequest = new Request(input, init)
      return Response.json({
        id: 'chatcmpl-test',
        object: 'chat.completion',
        model: 'openai/gpt-oss-20b',
        choices: [{ message: { content: 'Hello.' } }],
      })
    }
    const routes = chatCompletionRoutes(parseRoutingOptions({ 'openai/gpt-oss-20b': ['groq'] }), fetchImpl)
    const response = await routes['POST /v1/chat/completions'](
      new Request('http://router/v1/chat/completions', {
        method: 'POST',
        body: JSON.stringify({ model: 'openai/gpt-oss-20b', messages: [{ role: 'user', content: 'Hi' }] }),
      }),
      {
        groqUrl: 'https://api.groq.com/openai',
        groqModel: 'openai/gpt-oss-20b',
        groqToken: 'groq-secret',
        groqMaxTokens: 192,
      },
    )

    expect(response.status).toBe(200)
    expect(sentRequest?.url).toBe('https://api.groq.com/openai/v1/chat/completions')
    expect(sentRequest?.headers.get('Authorization')).toBe('Bearer groq-secret')
    expect(await sentRequest?.json()).toEqual({
      model: 'openai/gpt-oss-20b',
      messages: [{ role: 'user', content: 'Hi' }],
      temperature: 0.7,
      max_completion_tokens: 192,
      reasoning_effort: 'low',
      include_reasoning: false,
    })
  })
})
