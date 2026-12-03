import { describe, expect, it } from 'vitest'
import { createWorkerStrategy } from '../src'

const config = {
  routerToken: 'router-token',
  beamUrl: 'https://worker.beam.cloud/taskqueue',
  beamToken: 'beam-token',
  cloudflareUrl: 'https://worker-flux2.example.workers.dev',
}

describe('worker task execution', () => {
  it('submits to Cloudflare and retrieves the completed output', async () => {
    const requests: Request[] = []
    const responses = [
      Response.json({ task_id: 'cf-task' }, { status: 202 }),
      Response.json({ status: 'COMPLETED', output: { artifact: { presigned_url: 'https://artifacts.example/image.png' } } }),
    ]
    const fetchImpl: typeof fetch = async (input, init) => {
      requests.push(new Request(input, init))
      return responses.shift() ?? new Response(null, { status: 500 })
    }
    const strategy = createWorkerStrategy('cloudflare', config, fetchImpl)
    const queued = await strategy.pushToTaskQueue({ prompt: 'fox' })
    const completed = await strategy.fetchTaskStatus(queued.task_id)

    expect(requests.map(request => request.url)).toEqual([
      `${config.cloudflareUrl}/generate`,
      `${config.cloudflareUrl}/tasks/cf-task`,
    ])
    expect(completed).toEqual({ status: 'COMPLETED', output: { artifact: { presigned_url: 'https://artifacts.example/image.png' } } })
  })

  it('maps Beam task statuses and returns its task output', async () => {
    const calls: string[] = []
    const responses = [
      Response.json({ external_id: 'workspace-id' }),
      Response.json({ status: 'COMPLETE', result: { artifact: { presigned_url: 'https://artifacts.example/image.png' } } }),
    ]
    const fetchImpl: typeof fetch = async input => {
      calls.push(String(input))
      return responses.shift() ?? new Response(null, { status: 500 })
    }
    const strategy = createWorkerStrategy('beam', config, fetchImpl)
    const result = await strategy.fetchTaskStatus('task/id')

    expect(calls).toEqual([
      'https://app.beam.cloud/api/v1/workspace/current',
      'https://app.beam.cloud/api/v1/task/workspace-id/task%2Fid',
    ])
    expect(result).toEqual({ status: 'COMPLETED', output: { artifact: { presigned_url: 'https://artifacts.example/image.png' } } })
  })
})
