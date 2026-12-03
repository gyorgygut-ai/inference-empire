import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { generateImages } from '../src'
import type { ImageGenerationInput } from '../src'
import { parseRoutingOptions } from 'router-routing-options'

const fixturesDir = join(import.meta.dirname, 'fixtures')

function fixture<T>(name: string): T {
  return JSON.parse(readFileSync(join(fixturesDir, name), 'utf8')) as T
}

describe('generateImages', () => {
  it('selects the first configured option and maps worker artifacts to image URLs', async () => {
    const input = fixture<{ request: ImageGenerationInput; options: Record<string, string[]>; artifacts: { artifact: { presigned_url: string } }[] }>('generation/input.json')
    const expected = fixture<{ option: string; created: number; output: unknown }>('generation/expected.json')

    const output = await generateImages(input.request, parseRoutingOptions(input.options), async (option) => {
      expect(option).toBe(expected.option)
      return input.artifacts
    }, expected.created)

    expect(output).toEqual(expected.output)
  })
})
