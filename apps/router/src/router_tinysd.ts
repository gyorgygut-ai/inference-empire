import { imageGenerationRoutes } from 'router-behavior-image-generations'
import { inferWorkerArtifacts, taskQueueRoutes } from 'router-behavior-task-queue'
import { parseRoutingOptions } from 'router-routing-options'
import { api as tinySdApi } from '../dist/tiny_sd.schema'
import { readConfig, type RouterEnv, type RuntimeConfig } from './_shared/config'
import { createRouter } from './_shared/router'

const routes = {
  ...taskQueueRoutes(tinySdApi, 'beam'),
  ...imageGenerationRoutes<RuntimeConfig>(
    parseRoutingOptions({ tinysd: ['beam'] }),
    (option, input, config, count) => inferWorkerArtifacts(option, input, config, count),
  ),
}

const router = createRouter({ routes, readConfig })

export default {
  fetch(request: Request, env: RouterEnv): Promise<Response> {
    return router.fetch(request, env)
  },
}
