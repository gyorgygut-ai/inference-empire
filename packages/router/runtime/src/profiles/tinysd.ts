import { taskQueueRoutes } from 'router-behavior-task-queue'
import { api as tinySdApi } from '../../dist/tiny_sd.schema'
import { readConfig, type RouterEnv } from '../config'
import { createRouter } from '../router'

const routes = taskQueueRoutes(tinySdApi, 'beam')
const router = createRouter(routes, readConfig)

export default {
  fetch(request: Request, env: RouterEnv): Promise<Response> {
    return router.fetch(request, env)
  },
}
