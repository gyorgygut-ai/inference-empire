import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { generateImages, imageGenerationRoutes } from '../src'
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

  it('exposes an HTTP route and maps API size to worker dimensions', async () => {
    const routes = imageGenerationRoutes(
      parseRoutingOptions({ tinysd: ['beam'] }),
      async (option, input) => {
        expect(option).toBe('beam')
        expect(input).toEqual({ prompt: 'a red fox', width: 640, height: 480 })
        return [{ artifact: { presigned_url: 'https://artifacts.example/fox.png' } }]
      },
    )
    const response = await routes['POST /v1/images/generations'](
      new Request('http://router/v1/images/generations', {
        method: 'POST',
        body: JSON.stringify({ model: 'tinysd', prompt: 'a red fox', size: '640x480' }),
      }),
      {},
    )

    expect(response.status).toBe(200)
    expect(await response.json()).toEqual({ created: expect.any(Number), data: [{ url: 'https://artifacts.example/fox.png' }] })
  })
})
