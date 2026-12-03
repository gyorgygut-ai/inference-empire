import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { editImages, imageEditRoutes } from '../src'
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

  it('exposes an HTTP route and maps the edited image to the worker input contract', async () => {
    const routes = imageEditRoutes(
      parseRoutingOptions({ flux2: ['cloudflare'] }),
      async (option, input) => {
        expect(option).toBe('cloudflare')
        expect(input).toEqual({ prompt: 'add a hat', input_image: 'aW1hZ2U=', width: 512, height: 512 })
        return [{ artifact: { presigned_url: 'https://artifacts.example/edited.png' } }]
      },
    )
    const response = await routes['POST /v1/images/edits'](
      new Request('http://router/v1/images/edits', {
        method: 'POST',
        body: JSON.stringify({ model: 'flux2', prompt: 'add a hat', image: 'aW1hZ2U=', size: '512x512' }),
      }),
      {},
    )

    expect(response.status).toBe(200)
    expect(await response.json()).toEqual({ created: expect.any(Number), data: [{ url: 'https://artifacts.example/edited.png' }] })
  })
})
