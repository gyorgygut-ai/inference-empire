import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { completeChat } from '../src'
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
})
