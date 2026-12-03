import { test } from 'vitest'
import { z } from 'zod'
import { configSchema } from '../../packages/schemas/config.schema'
import { devSecretsSchema } from '../../packages/schemas/secrets.schema'
import { expectImage, generateImage, inferenceTimeout, pingFrontend, pingRouter, pingWorker } from './acceptance-probes'

const env = { ...configSchema.parse(process.env), ...devSecretsSchema.parse(process.env) }
const routerUrl = `http://127.0.0.1:${env.DEV_ROUTER_FLUX2_PORT}`
const imageEditsRouterUrl = `http://127.0.0.1:${env.DEV_ROUTER_FLUX2_IMAGE_EDITS_PORT}`

test('worker-flux2 accepts an authenticated ping', () => pingWorker('worker-flux2', env.SECRET_BEAM_TOKEN))

test('flux2 /q produces a downloadable image with its own token', { timeout: inferenceTimeout + 60000 }, async () => {
  const url = await generateImage('flux2', routerUrl, env.ROUTER_FLUX2_AUTH_TOKEN)
  await expectImage(url)
})

test('flux2 image edits produces a downloadable image', { timeout: inferenceTimeout + 60000 }, async () => {
  const response = await fetch(`${imageEditsRouterUrl}/v1/images/edits`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${env.ROUTER_FLUX2_IMAGE_EDITS_AUTH_TOKEN}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({
      model: 'flux2',
      prompt: 'add a blue hat',
      image: 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p1sAAAAASUVORK5CYII=',
    }),
    signal: AbortSignal.timeout(inferenceTimeout),
  })
  expect(response.ok, `image edit HTTP ${response.status}: ${await response.clone().text()}`).toBe(true)
  const body = z.object({ data: z.array(z.object({ url: z.url() })).min(1) }).parse(await response.json())
  await expectImage(body.data[0].url)
})

test('flux2 image-edit router rejects the task-queue router token', async () => {
  const response = await fetch(`${imageEditsRouterUrl}/v1/images/edits`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${env.ROUTER_FLUX2_AUTH_TOKEN}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({ model: 'flux2', prompt: 'edit', image: 'aW1hZ2U=' }),
  })
  expect(response.status).toBe(401)
  expect(await response.json()).toEqual({ error: 'Unauthorized' })
})

test('face-value dev can reach its flux2 router', () => pingRouter(routerUrl, env.ROUTER_FLUX2_AUTH_TOKEN))

test('face-value dev serves the app', () => pingFrontend(`http://127.0.0.1:${env.DEV_FACE_VALUE_PORT}`))
