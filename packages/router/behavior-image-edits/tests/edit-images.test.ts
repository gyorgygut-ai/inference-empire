import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { editImages } from '../src'
import type { ImageEditInput } from '../src'
import { parseRoutingOptions } from 'router-routing-options'

const fixturesDir = join(import.meta.dirname, 'fixtures')

function fixture<T>(name: string): T {
  return JSON.parse(readFileSync(join(fixturesDir, name), 'utf8')) as T
}

describe('editImages', () => {
  it('selects the first configured option and maps edited artifacts to image URLs', async () => {
    const input = fixture<{ request: ImageEditInput; options: Record<string, string[]>; artifacts: { artifact: { presigned_url: string } }[] }>('edit/input.json')
    const expected = fixture<{ option: string; created: number; output: unknown }>('edit/expected.json')

    const output = await editImages(input.request, parseRoutingOptions(input.options), async (option) => {
      expect(option).toBe(expected.option)
      return input.artifacts
    }, expected.created)

    expect(output).toEqual(expected.output)
  })
})
