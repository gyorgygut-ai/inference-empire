import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { firstOption } from '../src'

const fixturesDir = join(import.meta.dirname, 'fixtures')

function fixture<T>(name: string): T {
  return JSON.parse(readFileSync(join(fixturesDir, name), 'utf8')) as T
}

describe('firstOption', () => {
  it('selects the first configured provider', () => {
    const input = fixture<{ options: string[] }>('select-first/input.json')
    const expected = fixture<{ selected: string }>('select-first/expected.json')

    expect(firstOption(input.options)).toBe(expected.selected)
  })

  it('rejects no configured providers', () => {
    const input = fixture<{ options: string[] }>('no-options/input.json')

    expect(() => firstOption(input.options)).toThrow('No routing options available')
  })
})
