import { describe, expect, it } from 'vitest'
import { z } from 'zod'
import { encodeTaskId, taskQueueRoutes } from '../src'

const workerApi = z.object({
  input: z.object({ prompt: z.string() }),
  output: z.object({ image: z.string().url() }),
})

describe('task queue routes', () => {
  it('preserves authenticated-router queue and completed-status payloads', async () => {
    const requests: Request[] = []
    const responses = [
      Response.json({ task_id: 'task-1' }, { status: 202 }),
      Response.json({ status: 'COMPLETED', output: { image: 'https://artifacts.example/image.png' } }),
    ]
    const fetchImpl: typeof fetch = async (input, init) => {
      requests.push(new Request(input, init))
      return responses.shift() ?? new Response(null, { status: 500 })
    }
    const routes = taskQueueRoutes(workerApi, 'cloudflare', fetchImpl)
    const config = {
      routerToken: 'router-token',
      cloudflareUrl: 'https://worker.example',
    }
    const queued = await routes['POST /q'](
      new Request('http://router/q', { method: 'POST', body: JSON.stringify({ input: { prompt: 'fox' } }) }),
      config,
    )
    const queuedBody = await queued.json()
    const status = await routes['GET /sup'](
      new Request(`http://router/sup?id=${encodeURIComponent(encodeTaskId('cloudflare', 'task-1'))}`),
      config,
    )

    expect(queuedBody).toEqual({ task_id: encodeTaskId('cloudflare', 'task-1') })
    expect(await status.json()).toEqual({ status: 'COMPLETED', output: { image: 'https://artifacts.example/image.png' } })
    expect(await requests[0]?.json()).toEqual({ prompt: 'fox' })
    expect(requests[1]?.url).toBe('https://worker.example/tasks/task-1')
  })
})
