import { describe, expect, it, vi } from 'vitest'
import { readConfig } from './config'
import { createRouter } from './router'

const env = { AUTH_TOKEN: 'secret-token-12345678901234567890' }

describe('createRouter', () => {
  it('serves readiness without requiring auth', async () => {
    const router = createRouter({ routes: {}, readConfig })
    const response = await router.fetch(new Request('http://localhost/'), env)

    expect(response.status).toBe(200)
    expect(await response.json()).toEqual({ status: 'ok' })
  })

  it('authenticates before dispatching to an injected route handler', async () => {
    const handler = vi.fn(async (_request: Request, _config: Awaited<ReturnType<typeof readConfig>>) => Response.json({ accepted: true }))
    const router = createRouter({ routes: { 'POST /surface': handler }, readConfig })
    const unauthorized = await router.fetch(new Request('http://localhost/surface', { method: 'POST' }), env)
    const accepted = await router.fetch(new Request('http://localhost/surface', {
      method: 'POST', headers: { Authorization: `Bearer ${env.AUTH_TOKEN}` },
    }), env)

    expect(unauthorized.status).toBe(401)
    expect(accepted.status).toBe(200)
    expect(await accepted.json()).toEqual({ accepted: true })
    expect(handler).toHaveBeenCalledOnce()
  })

  it('returns 503 for invalid router configuration and 404 for an unmapped route', async () => {
    const router = createRouter({ routes: {}, readConfig })
    const unconfigured = await router.fetch(new Request('http://localhost/missing'), {})
    const missing = await router.fetch(new Request('http://localhost/missing', {
      headers: { Authorization: `Bearer ${env.AUTH_TOKEN}` },
    }), env)

    expect(unconfigured.status).toBe(503)
    expect(missing.status).toBe(404)
  })
})
