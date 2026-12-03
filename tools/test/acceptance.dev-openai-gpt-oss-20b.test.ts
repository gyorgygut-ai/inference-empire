import { z } from 'zod'
import { test, expect } from 'vitest'
import { configSchema } from '../../packages/schemas/config.schema'
import { devSecretsSchema } from '../../packages/schemas/secrets.schema'

const env = { ...configSchema.parse(process.env), ...devSecretsSchema.parse(process.env) }
const routerUrl = `http://127.0.0.1:${env.DEV_ROUTER_OPENAI_GPT_OSS_20B_PORT}`

test('Groq chat completions uses the configured openai/gpt-oss-20b router', async () => {
  const response = await fetch(`${routerUrl}/v1/chat/completions`, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${env.ROUTER_FLUX2_AUTH_TOKEN}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      model: 'openai/gpt-oss-20b',
      messages: [{ role: 'user', content: 'Reply with one short greeting.' }],
    }),
    signal: AbortSignal.timeout(60000),
  })

  expect(response.ok, `chat completion HTTP ${response.status}: ${await response.clone().text()}`).toBe(true)
  const completion = z.object({
    model: z.literal('openai/gpt-oss-20b'),
    choices: z.array(z.object({ message: z.object({ content: z.string().min(1) }) })).min(1),
  }).parse(await response.json())
  expect(completion.choices[0]?.message.content).toBeTruthy()
})
