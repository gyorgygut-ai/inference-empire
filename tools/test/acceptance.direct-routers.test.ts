import { expect, test } from 'vitest'
import { z } from 'zod'
import { configSchema } from '../../packages/schemas/config.schema'
import { devSecretsSchema } from '../../packages/schemas/secrets.schema'

const env = { ...configSchema.parse(process.env), ...devSecretsSchema.parse(process.env) }
const routers = [
  { name: 'Flux2', url: `http://127.0.0.1:${env.DEV_ROUTER_FLUX2_PORT}`, token: env.ROUTER_FLUX2_AUTH_TOKEN, path: '/q' },
  { name: 'TinySD', url: `http://127.0.0.1:${env.DEV_ROUTER_TINYSD_PORT}`, token: env.ROUTER_TINYSD_AUTH_TOKEN, path: '/q' },
  { name: 'Groq', url: `http://127.0.0.1:${env.DEV_ROUTER_OPENAI_GPT_OSS_20B_PORT}`, token: env.ROUTER_FLUX2_AUTH_TOKEN, path: '/v1/chat/completions' },
  { name: 'Flux2 image edits', url: `http://127.0.0.1:${env.DEV_ROUTER_FLUX2_IMAGE_EDITS_PORT}`, token: env.ROUTER_FLUX2_IMAGE_EDITS_AUTH_TOKEN, path: '/v1/images/edits' },
  { name: 'TinySD image generations', url: `http://127.0.0.1:${env.DEV_ROUTER_TINYSD_IMAGE_GENERATIONS_PORT}`, token: env.ROUTER_TINYSD_IMAGE_GENERATIONS_AUTH_TOKEN, path: '/v1/images/generations' },
] as const

async function probe(name: string, url: string, init?: RequestInit) {
  const request = new Request(url, init)
  const response = await fetch(request)
  const body = await response.text()
  const authorization = request.headers.get('Authorization')
  console.info(JSON.stringify({
    router: name,
    request: {
      method: request.method,
      path: new URL(request.url).pathname,
      authorization: authorization === null ? 'none' : authorization === 'Bearer invalid-router-token' ? 'invalid bearer' : 'valid bearer',
      body: init?.body ?? null,
    },
    status: response.status,
    response: body,
  }))
  return { status: response.status, body }
}

for (const router of routers) {
  test(`${router.name} readiness is public`, async () => {
    const result = await probe(router.name, router.url)
    expect(result.status).toBe(200)
    expect(JSON.parse(result.body)).toEqual({ status: 'ok' })
  })

  test(`${router.name} authenticates before rejecting malformed JSON`, async () => {
    const result = await probe(router.name, `${router.url}${router.path}`, {
      method: 'POST', headers: { Authorization: `Bearer ${router.token}`, 'Content-Type': 'application/json' }, body: '{',
    })
    expect(result.status).toBe(400)
    expect(JSON.parse(result.body)).toEqual({ error: 'Invalid JSON' })
  })

  test(`${router.name} rejects invalid and missing credentials`, async () => {
    const invalid = await probe(router.name, `${router.url}${router.path}`, { method: 'POST', headers: { Authorization: 'Bearer invalid-router-token' } })
    const missing = await probe(router.name, `${router.url}${router.path}`, { method: 'POST' })
    expect([invalid.status, missing.status]).toEqual([401, 401])
  })
}

test('Flux2 task-queue router does not expose the standalone image-edit endpoint', async () => {
  const router = routers[0]
  const result = await probe(router.name, `${router.url}/v1/images/edits`, {
    headers: { Authorization: `Bearer ${router.token}` },
  })
  expect(result.status).toBe(404)
  expect(JSON.parse(result.body)).toEqual({ error: 'Not Found' })
})

test('TinySD task-queue router does not expose the standalone image-generation endpoint', async () => {
  const router = routers[1]
  const result = await probe(router.name, `${router.url}/v1/images/generations`, {
    headers: { Authorization: `Bearer ${router.token}` },
  })
  expect(result.status).toBe(404)
  expect(JSON.parse(result.body)).toEqual({ error: 'Not Found' })
})

test('Flux2 forwards a valid queue request and returns its task ID', async () => {
  const router = routers[0]
  const result = await probe(router.name, `${router.url}/q`, {
    method: 'POST', headers: { Authorization: `Bearer ${router.token}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ input: { prompt: 'router acceptance probe' } }),
  })
  expect(result.status).toBe(200)
  expect(z.object({ task_id: z.string().min(1) }).parse(JSON.parse(result.body)).task_id).toBeTruthy()
})

test('TinySD routes a valid queue request to Beam and reports its unavailable upstream', async () => {
  const router = routers[1]
  const result = await probe(router.name, `${router.url}/q`, {
    method: 'POST', headers: { Authorization: `Bearer ${router.token}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ input: { prompt: 'router acceptance probe' } }),
  })
  expect(result.status).toBe(502)
  expect(JSON.parse(result.body)).toEqual({ error: 'Request failed' })
})

test('Groq returns a valid chat completion', async () => {
  const router = routers[2]
  const result = await probe(router.name, `${router.url}${router.path}`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${router.token}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({ model: 'openai/gpt-oss-20b', messages: [{ role: 'user', content: 'Reply with one short greeting.' }] }),
    signal: AbortSignal.timeout(60000),
  })
  expect(result.status).toBe(200)
  expect(z.object({ model: z.literal('openai/gpt-oss-20b'), choices: z.array(z.object({ message: z.object({ content: z.string().min(1) }) })).min(1) }).parse(JSON.parse(result.body)).choices[0]?.message.content).toBeTruthy()
})
