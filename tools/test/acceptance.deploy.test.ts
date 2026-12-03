import { expect, test } from 'vitest'
import { z } from 'zod'
import { resolve } from 'node:path'
import { promisify } from 'node:util'
import { execFile } from 'node:child_process'
import { configSchema } from '../../packages/schemas/config.schema'
import { deploySecretsSchema } from '../../packages/schemas/secrets.schema'
import { deployedUrl, expectImage, generateImage, inferenceTimeout, pingFrontend, pingRouter, pingWorker, queueWithToken } from './acceptance-probes'

const env = { ...configSchema.parse(process.env), ...deploySecretsSchema.parse(process.env) }
const execFileAsync = promisify(execFile)
const workspaceRoot = resolve(process.cwd(), '../..')

async function deployedVoiceTurn() {
  const { stdout: workerUrl } = await execFileAsync(
    'npx', ['tsx', 'tools/get-beam-url.ts', 'worker-voice'],
    { cwd: workspaceRoot, env: process.env, timeout: 30_000 },
  )
  const { stdout } = await execFileAsync(
      'uv', [
        'run', '--locked', 'python', 'tests/probe_webrtc.py',
      '--url', workerUrl.trim(), '--server-token', env.VOICE_WORKER_AUTH_TOKEN,
        '--output-dir', '.proof/deploy',
    ],
    {
      cwd: resolve(workspaceRoot, 'apps/workers/voice'),
      env: process.env,
      timeout: 660_000,
      maxBuffer: 1024 * 1024,
    },
  )
  return JSON.parse(stdout) as { output_rms: number; session_id: string }
}

test('deployed worker-flux2 accepts an authenticated ping', () => pingWorker('worker-flux2', env.SECRET_BEAM_TOKEN))

test('deployed worker-tiny_sd accepts an authenticated ping', () => pingWorker('worker-tiny_sd', env.SECRET_BEAM_TOKEN))

for (const routerName of [
  'router_flux2',
  'router_flux2_image_edits',
  'router_tinysd',
  'router_tinysd_image_generations',
  'router_openai_gpt_oss_20b',
]) {
  test(`deployed ${routerName} serves public readiness`, async () => {
    const response = await fetch(deployedUrl('cf-worker', routerName), { signal: AbortSignal.timeout(30000) })
    expect(response.status).toBe(200)
    expect(await response.json()).toEqual({ status: 'ok' })
  })
}

test('deployed flux2 /q produces a downloadable image with its own token', { timeout: inferenceTimeout + 60000 }, async () => {
  const url = await generateImage('flux2', deployedUrl('cf-worker', 'router_flux2'), env.ROUTER_FLUX2_AUTH_TOKEN)
  await expectImage(url)
})

test('deployed flux2 /q rejects the tinysd token', async () => {
  const response = await queueWithToken(deployedUrl('cf-worker', 'router_flux2'), env.ROUTER_TINYSD_AUTH_TOKEN)
  expect(response.status).toBe(401)
  expect(await response.json()).toEqual({ error: 'Unauthorized' })
})

test('deployed tinysd /q rejects the flux2 token', async () => {
  const response = await queueWithToken(deployedUrl('cf-worker', 'router_tinysd'), env.ROUTER_FLUX2_AUTH_TOKEN)
  expect(response.status).toBe(401)
  expect(await response.json()).toEqual({ error: 'Unauthorized' })
})

test('deployed Flux2 image-edit router rejects the task-queue token', async () => {
  const response = await fetch(`${deployedUrl('cf-worker', 'router_flux2_image_edits')}/v1/images/edits`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${env.ROUTER_FLUX2_AUTH_TOKEN}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({ model: 'flux2', prompt: 'edit', image: 'aW1hZ2U=' }),
    signal: AbortSignal.timeout(30000),
  })
  expect(response.status).toBe(401)
  expect(await response.json()).toEqual({ error: 'Unauthorized' })
})

test('deployed Flux2 task-queue router does not expose image edits', async () => {
  const response = await fetch(`${deployedUrl('cf-worker', 'router_flux2')}/v1/images/edits`, {
    headers: { Authorization: `Bearer ${env.ROUTER_FLUX2_AUTH_TOKEN}` },
    signal: AbortSignal.timeout(30000),
  })
  expect(response.status).toBe(404)
  expect(await response.json()).toEqual({ error: 'Not Found' })
})

test('deployed Flux2 image edits produces a downloadable image', { timeout: inferenceTimeout + 60000 }, async () => {
  const response = await fetch(`${deployedUrl('cf-worker', 'router_flux2_image_edits')}/v1/images/edits`, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${env.ROUTER_FLUX2_IMAGE_EDITS_AUTH_TOKEN}`,
      'Content-Type': 'application/json',
    },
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

test('deployed TinySD image-generation router rejects the task-queue token', async () => {
  const response = await fetch(`${deployedUrl('cf-worker', 'router_tinysd_image_generations')}/v1/images/generations`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${env.ROUTER_TINYSD_AUTH_TOKEN}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({ model: 'tinysd', prompt: 'a red square' }),
    signal: AbortSignal.timeout(30000),
  })
  expect(response.status).toBe(401)
  expect(await response.json()).toEqual({ error: 'Unauthorized' })
})

test('deployed TinySD image generations produces a downloadable image', { timeout: inferenceTimeout + 60000 }, async () => {
  const response = await fetch(`${deployedUrl('cf-worker', 'router_tinysd_image_generations')}/v1/images/generations`, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${env.ROUTER_TINYSD_IMAGE_GENERATIONS_AUTH_TOKEN}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ model: 'tinysd', prompt: 'a red square' }),
    signal: AbortSignal.timeout(inferenceTimeout),
  })
  expect(response.ok, `image generation HTTP ${response.status}: ${await response.clone().text()}`).toBe(true)
  const body = z.object({ data: z.array(z.object({ url: z.url() })).min(1) }).parse(await response.json())
  await expectImage(body.data[0].url)
})

test('deployed GPT-OSS router rejects an invalid token', async () => {
  const response = await fetch(`${deployedUrl('cf-worker', 'router_openai_gpt_oss_20b')}/v1/chat/completions`, {
    method: 'POST',
    headers: { Authorization: 'Bearer invalid-router-token', 'Content-Type': 'application/json' },
    body: '{',
    signal: AbortSignal.timeout(30000),
  })
  expect(response.status).toBe(401)
  expect(await response.json()).toEqual({ error: 'Unauthorized' })
})

test('deployed tinysd /q produces a downloadable image with its own token', { timeout: inferenceTimeout + 60000 }, async () => {
  const url = await generateImage('tinysd', deployedUrl('cf-worker', 'router_tinysd'), env.ROUTER_TINYSD_AUTH_TOKEN)
  await expectImage(url)
})

test('deployed face-value can reach its flux2 router', () => pingRouter(deployedUrl('cf-worker', 'router_flux2'), env.ROUTER_FLUX2_AUTH_TOKEN))

test('deployed GPT-OSS router returns an authenticated Groq chat completion', async () => {
  const response = await fetch(`${deployedUrl('cf-worker', 'router_openai_gpt_oss_20b')}/v1/chat/completions`, {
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

  expect(response.status).toBe(200)
  const body = z.object({
    model: z.literal('openai/gpt-oss-20b'),
    choices: z.array(z.object({ message: z.object({ content: z.string().min(1) }) })).min(1),
  }).parse(await response.json())
  expect(body.choices[0]?.message.content.length).toBeGreaterThan(0)
})

test('deployed face-value serves the app', () => pingFrontend(deployedUrl('vercel', env.SECRET_FACE_VALUE_VERCEL_PROJECT_ID, '--org', env.SECRET_FACE_VALUE_VERCEL_ORG_ID)))

test('deployed worker-voice completes a named-voice WebRTC speech turn', { timeout: 670_000 }, async () => {
  const proof = await deployedVoiceTurn()
  expect(proof.output_rms).toBeGreaterThan(160)
  expect(proof.session_id).toEqual(expect.any(String))
})
