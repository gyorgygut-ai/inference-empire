import { describe, expect, it } from 'vitest'
import { optionsForModel, parseRoutingOptions, UnknownModelError } from '../src'

describe('routing options', () => {
  it('validates ordered string choices and resolves them by requested model', () => {
    const options = parseRoutingOptions({ flux2: ['beam', 'cloudflare'], 'gpt-idk-666': ['groq/model-a', 'groq/model-b'] })

    expect(optionsForModel(options, 'flux2')).toEqual(['beam', 'cloudflare'])
    expect(optionsForModel(options, 'gpt-idk-666')).toEqual(['groq/model-a', 'groq/model-b'])
  })

  it('rejects empty choices', () => {
    expect(() => parseRoutingOptions({ flux2: [] })).toThrow()
  })

  it('rejects a model without configured choices', () => {
    const options = parseRoutingOptions({ flux2: ['beam'] })

    expect(() => optionsForModel(options, 'unknown')).toThrow(UnknownModelError)
  })
})
