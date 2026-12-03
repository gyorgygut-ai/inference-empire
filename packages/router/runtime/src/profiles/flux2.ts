import { taskQueueRoutes } from 'router-behavior-task-queue'
import { api as flux2Api } from '../../dist/flux2.schema'
import { readConfig, type RouterEnv } from '../config'
import { createRouter } from '../router'

const routes = taskQueueRoutes(flux2Api, 'cloudflare')
const router = createRouter(routes, readConfig)

export default {
  fetch(request: Request, env: RouterEnv): Promise<Response> {
    return router.fetch(request, env)
  },
}
