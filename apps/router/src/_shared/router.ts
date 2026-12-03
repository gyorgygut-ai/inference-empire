import { Router } from 'itty-router'
import type { RouterEnv, RuntimeConfig } from './config'

export type RouteHandler = (request: Request, config: RuntimeConfig) => Promise<Response>
export type RouteHandlers = Readonly<Record<string, RouteHandler>>

interface Dependencies {
  routes: RouteHandlers
  readConfig: (env: RouterEnv) => RuntimeConfig
}

export function createRouter({ routes, readConfig }: Dependencies) {
  const router = Router()

  router.get('/', () => Response.json({ status: 'ok' }))

  router.all('*', async (request: Request, env: RouterEnv) => {
    let config: RuntimeConfig
    try {
      config = readConfig(env)
    } catch {
      return Response.json({ error: 'Router not configured' }, { status: 503 })
    }

    if (request.headers.get('Authorization') !== `Bearer ${config.routerToken}`) {
      return Response.json({ error: 'Unauthorized' }, { status: 401 })
    }

    const key = `${request.method} ${new URL(request.url).pathname}`
    const handler = routes[key]
    if (!handler) {return Response.json({ error: 'Not Found' }, { status: 404 })}

    try {
      return await handler(request, config)
    } catch (error) {
      // oxlint-disable-next-line no-console
      console.error(JSON.stringify({ message: 'Router request failed', error: String(error) }))
      return Response.json({ error: 'Request failed' }, { status: 502 })
    }
  })

  return router
}
