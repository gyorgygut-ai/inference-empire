import { imageEditRoutes } from 'router-behavior-image-edits'
import { inferWorkerArtifacts } from 'router-behavior-task-queue'
import { parseRoutingOptions } from 'router-routing-options'
import { readConfig, type RouterEnv, type RuntimeConfig } from '../config'
import { createRouter } from '../router'

const routes = imageEditRoutes<RuntimeConfig>(
  parseRoutingOptions({ flux2: ['cloudflare'] }),
  (option, input, config, count) => inferWorkerArtifacts(option, input, config, count),
)
const router = createRouter(routes, readConfig)

export default {
  fetch(request: Request, env: RouterEnv): Promise<Response> {
    return router.fetch(request, env)
  },
}
