import { describe, expect, it } from 'vitest'
import { decodeTaskId, encodeTaskId } from '../src'

describe('task id encoding', () => {
  it('round-trips both configured providers', () => {
    expect(decodeTaskId(encodeTaskId('beam', 'task-123'))).toEqual({ provider: 'beam', originalTaskId: 'task-123' })
    expect(decodeTaskId(encodeTaskId('cloudflare', 'task-123'))).toEqual({ provider: 'cloudflare', originalTaskId: 'task-123' })
  })

  it('rejects invalid encodings, unknown providers, and empty task IDs', () => {
    expect(() => decodeTaskId('YmVhbTp0YXNrLTEyMw')).toThrow()
    expect(() => decodeTaskId(btoa('unknown:task-123'))).toThrow()
    expect(() => encodeTaskId('beam', '')).toThrow()
    expect(() => decodeTaskId(btoa('beam:'))).toThrow()
  })
})
