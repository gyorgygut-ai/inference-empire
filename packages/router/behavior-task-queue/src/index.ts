import type { z } from 'zod'
import { z as zod } from 'zod'
import { api } from '../dist/api.schema'

const inputSchema = api.shape.input
const outputSchema = api.shape.output
export type QueueInput = z.infer<typeof inputSchema>
export type QueueOutput = z.infer<typeof outputSchema>

export const workerProviderSchema = zod.enum(['beam', 'cloudflare'])
export type WorkerProvider = z.infer<typeof workerProviderSchema>

export interface WorkerConfig {
  routerToken: string
  beamUrl?: string
  beamToken?: string
  cloudflareUrl?: string
  cloudflareWorker?: { fetch(request: Request): Promise<Response> }
}

export interface WorkerStrategy {
  pushToTaskQueue(input: unknown): Promise<{ task_id: string }>
  fetchTaskStatus(taskId: string): Promise<{ status: z.infer<typeof taskStatusSchema>; output?: unknown }>
}

export interface WorkerApi {
  shape: {
    input: zod.ZodType
    output: zod.ZodType
  }
}

const taskStatusSchema = zod.enum(['PENDING', 'PROCESSING', 'COMPLETED', 'FAILED', 'CANCELLED'])
const beamStatusSchema = zod.enum(['PENDING', 'RETRY', 'RUNNING', 'COMPLETE', 'ERROR', 'CANCELLED', 'TIMEOUT'])
const queueResponseSchema = zod.object({ task_id: zod.string().min(1) })
const beamWorkspaceSchema = zod.object({ external_id: zod.string().min(1) })
const beamTaskSchema = zod.object({ status: beamStatusSchema, result: zod.unknown().nullable().optional() })
const cloudflareStatusSchema = zod.object({ status: taskStatusSchema, output: zod.unknown().optional() })
const artifactSchema = zod.object({ artifact: zod.object({ presigned_url: zod.url() }) })
const beamStatuses = {
  PENDING: 'PENDING', RETRY: 'PENDING', RUNNING: 'PROCESSING', COMPLETE: 'COMPLETED',
  ERROR: 'FAILED', CANCELLED: 'CANCELLED', TIMEOUT: 'FAILED',
} as const

export function createWorkerStrategy(provider: WorkerProvider, config: WorkerConfig, fetchImpl: typeof fetch = fetch): WorkerStrategy {
  if (provider === 'beam') {
    return {
      async pushToTaskQueue(input) {
        if (!config.beamUrl || !config.beamToken) {throw new Error('Beam is not configured')}
        const response = await fetchImpl(config.beamUrl, {
          method: 'POST',
          headers: { Authorization: `Bearer ${config.beamToken}`, 'Content-Type': 'application/json' },
          body: JSON.stringify(input),
        })
        if (!response.ok) {throw new Error(`Beam queue returned ${response.status}`)}
        return queueResponseSchema.parse(await response.json())
      },
      async fetchTaskStatus(taskId) {
        if (!config.beamToken) {throw new Error('Beam is not configured')}
        const headers = { Authorization: `Bearer ${config.beamToken}` }
        const workspaceResponse = await fetchImpl('https://app.beam.cloud/api/v1/workspace/current', { headers })
        if (!workspaceResponse.ok) {throw new Error(`Beam workspace returned ${workspaceResponse.status}`)}
        const workspaceId = beamWorkspaceSchema.parse(await workspaceResponse.json()).external_id
        const response = await fetchImpl(`https://app.beam.cloud/api/v1/task/${encodeURIComponent(workspaceId)}/${encodeURIComponent(taskId)}`, { headers })
        if (!response.ok) {throw new Error(`Beam task returned ${response.status}`)}
        const task = beamTaskSchema.parse(await response.json())
        return { status: taskStatusSchema.parse(beamStatuses[task.status]), output: task.result ?? undefined }
      },
    }
  }

  async function fetchWorker(path: string, init: RequestInit) {
    if (!config.cloudflareUrl) {throw new Error('Cloudflare worker is not configured')}
    const request = new Request(new URL(path, config.cloudflareUrl), init)
    return config.cloudflareWorker ? config.cloudflareWorker.fetch(request) : fetchImpl(request)
  }

  const headers = { Authorization: `Bearer ${config.routerToken}` }
  return {
    async pushToTaskQueue(input) {
      const response = await fetchWorker('/generate', {
        method: 'POST', headers: { ...headers, 'Content-Type': 'application/json' }, body: JSON.stringify(input),
      })
      if (!response.ok) {throw new Error(`Cloudflare generate returned ${response.status}`)}
      return queueResponseSchema.parse(await response.json())
    },
    async fetchTaskStatus(taskId) {
      const response = await fetchWorker(`/tasks/${encodeURIComponent(taskId)}`, { headers })
      if (!response.ok) {throw new Error(`Cloudflare task returned ${response.status}`)}
      return cloudflareStatusSchema.parse(await response.json())
    },
  }
}

function encodeBase64(text: string): string {
  let binary = ''
  for (const byte of new TextEncoder().encode(text)) {binary += String.fromCharCode(byte)}
  return btoa(binary)
}

function decodeBase64(encoded: string): string {
  const binary = atob(encoded)
  if (btoa(binary) !== encoded) {throw new Error('Invalid task id encoding')}
  return new TextDecoder('utf-8', { fatal: true }).decode(Uint8Array.from(binary, char => char.charCodeAt(0)))
}

export function encodeTaskId(provider: WorkerProvider, originalTaskId: string): string {
  if (!originalTaskId) {throw new Error('Empty task id')}
  return encodeBase64(`${provider}:${originalTaskId}`)
}

export function decodeTaskId(encoded: string) {
  const decoded = decodeBase64(encoded)
  const separator = decoded.indexOf(':')
  if (separator < 1 || !decoded.slice(separator + 1)) {throw new Error('Invalid task id format')}
  return { provider: workerProviderSchema.parse(decoded.slice(0, separator)), originalTaskId: decoded.slice(separator + 1) }
}

export async function submitTask(
  value: unknown,
  enqueue: (input: QueueInput['input']) => Promise<unknown>,
): Promise<QueueOutput> {
  const input = inputSchema.parse(value)
  const output = outputSchema.parse(await enqueue(input.input))
  if (!('task_id' in output)) {throw new Error('Queue returned a status response instead of a task ID')}
  return output
}

export async function fetchTaskStatus(
  taskId: string,
  fetchStatus: (taskId: string) => Promise<unknown>,
): Promise<QueueOutput> {
  const output = outputSchema.parse(await fetchStatus(taskId))
  if (!('status' in output)) {throw new Error('Task status lookup returned a queue response instead of status')}
  return output
}

export async function inferWorker<Input extends object>(
  provider: string,
  input: Input,
  config: WorkerConfig,
  fetchImpl: typeof fetch = fetch,
): Promise<unknown> {
  const strategy = createWorkerStrategy(workerProviderSchema.parse(provider), config, fetchImpl)
  const taskId = (await strategy.pushToTaskQueue(input)).task_id
  const deadline = Date.now() + 15 * 60 * 1000

  while (Date.now() < deadline) {
    const result = await strategy.fetchTaskStatus(taskId)
    if (result.status === 'COMPLETED') {return result.output}
    if (result.status === 'FAILED' || result.status === 'CANCELLED') {throw new Error(`Worker task ${result.status.toLowerCase()}`)}
    await new Promise(resolve => setTimeout(resolve, 2000))
  }

  throw new Error('Worker task timed out')
}

export async function inferWorkerArtifacts<Input extends object>(
  provider: string,
  input: Input,
  config: WorkerConfig,
  count = 1,
): Promise<readonly { artifact: { presigned_url: string } }[]> {
  return Promise.all(Array.from({ length: count }, async () => artifactSchema.parse(await inferWorker(provider, input, config))))
}

export function taskQueueRoutes<Config extends WorkerConfig>(
  apiContract: WorkerApi,
  provider: WorkerProvider,
  fetchImpl: typeof fetch = fetch,
): Readonly<Record<string, (request: Request, config: Config) => Promise<Response>>> {
  return {
    'POST /q': async (request, config) => {
      let body: unknown
      try {body = await request.json()}
      catch {return Response.json({ error: 'Invalid JSON' }, { status: 400 })}

      const envelope = inputSchema.safeParse(body)
      if (!envelope.success) {return Response.json({ error: 'Invalid input' }, { status: 400 })}
      const workerInput = apiContract.shape.input.safeParse(envelope.data.input)
      if (!workerInput.success) {return Response.json({ error: 'Invalid input' }, { status: 400 })}

      const strategy = createWorkerStrategy(provider, config, fetchImpl)
      const result = await submitTask(envelope.data, async () => {
        const queued = await strategy.pushToTaskQueue(workerInput.data)
        return { task_id: encodeTaskId(provider, queued.task_id) }
      })
      return Response.json(result)
    },
    'GET /sup': async (request, config) => {
      const encodedId = new URL(request.url).searchParams.get('id')
      if (!encodedId) {return Response.json({ error: 'Missing task id' }, { status: 400 })}

      let decoded: ReturnType<typeof decodeTaskId>
      try {decoded = decodeTaskId(encodedId)}
      catch {return Response.json({ error: 'Invalid task id' }, { status: 400 })}

      const strategy = createWorkerStrategy(decoded.provider, config, fetchImpl)
      const result = await strategy.fetchTaskStatus(decoded.originalTaskId)
      const status = await fetchTaskStatus(encodedId, async () => ({ status: result.status, output: result.output }))
      if (!('status' in status) || status.status !== 'COMPLETED') {
        return Response.json('status' in status ? { status: status.status } : status)
      }

      const output = apiContract.shape.output.safeParse(status.output)
      if (!output.success) {return Response.json({ error: 'Invalid worker output' }, { status: 502 })}
      return Response.json({ status: status.status, output: output.data })
    },
  }
}
