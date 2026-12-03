import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { fetchTaskStatus, submitTask } from '../src'
import type { QueueInput } from '../src'

const fixturesDir = join(import.meta.dirname, 'fixtures')

function fixture<T>(name: string): T {
  return JSON.parse(readFileSync(join(fixturesDir, name), 'utf8')) as T
}

describe('task queue behavior', () => {
  it('submits the existing { input } request and returns its task ID', async () => {
    const input = fixture<QueueInput>('submit/input.json')
    const expected = fixture<{ queued: unknown; output: unknown }>('submit/expected.json')

    const output = await submitTask(input, async (workerInput) => {
      expect(workerInput).toEqual(input.input)
      return expected.queued
    })

    expect(output).toEqual(expected.output)
  })

  it('returns the existing task status and output response', async () => {
    const input = fixture<{ taskId: string }>('status/input.json')
    const expected = fixture<{ upstream: unknown; output: unknown }>('status/expected.json')

    const output = await fetchTaskStatus(input.taskId, async (taskId) => {
      expect(taskId).toBe(input.taskId)
      return expected.upstream
    })

    expect(output).toEqual(expected.output)
  })
})
