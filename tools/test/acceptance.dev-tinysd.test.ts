import { expect, test } from 'vitest'
import { z } from 'zod'
import { configSchema } from '../../packages/schemas/config.schema'
import { devSecretsSchema } from '../../packages/schemas/secrets.schema'
import { expectImage, generateImage, inferenceTimeout, pingWorker, queueWithToken } from './acceptance-probes'

const env = { ...configSchema.parse(process.env), ...devSecretsSchema.parse(process.env) }
const routerUrl = `http://127.0.0.1:${env.DEV_ROUTER_TINYSD_PORT}`
const imageGenerationsRouterUrl = `http://127.0.0.1:${env.DEV_ROUTER_TINYSD_IMAGE_GENERATIONS_PORT}`

test('worker-tiny_sd accepts an authenticated ping', () => pingWorker('worker-tiny_sd', env.SECRET_BEAM_TOKEN))

test('tinysd /q rejects the flux2 token', async () => {
  const response = await queueWithToken(routerUrl, env.ROUTER_FLUX2_AUTH_TOKEN)
  expect(response.status).toBe(401)
  expect(await response.json()).toEqual({ error: 'Unauthorized' })
})

test('tinysd /q produces a downloadable image with its own token', { timeout: inferenceTimeout + 60000 }, async () => {
  const url = await generateImage('tinysd', routerUrl, env.ROUTER_TINYSD_AUTH_TOKEN)
  await expectImage(url)
})

test('tinysd image generations produces a downloadable image', { timeout: inferenceTimeout + 60000 }, async () => {
  const response = await fetch(`${imageGenerationsRouterUrl}/v1/images/generations`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${env.ROUTER_TINYSD_IMAGE_GENERATIONS_AUTH_TOKEN}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({ model: 'tinysd', prompt: 'a red square' }),
    signal: AbortSignal.timeout(inferenceTimeout),
  })
  expect(response.ok, `image generation HTTP ${response.status}: ${await response.clone().text()}`).toBe(true)
  const body = z.object({ data: z.array(z.object({ url: z.url() })).min(1) }).parse(await response.json())
  await expectImage(body.data[0].url)
})

test('tinysd image-generation router rejects the task-queue router token', async () => {
  const response = await fetch(`${imageGenerationsRouterUrl}/v1/images/generations`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${env.ROUTER_TINYSD_AUTH_TOKEN}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({ model: 'tinysd', prompt: 'a red square' }),
  })
  expect(response.status).toBe(401)
  expect(await response.json()).toEqual({ error: 'Unauthorized' })
})
