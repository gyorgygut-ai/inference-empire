import { imageEditRoutes } from 'router-behavior-image-edits'
import { inferWorkerArtifacts, taskQueueRoutes } from 'router-behavior-task-queue'
import { parseRoutingOptions } from 'router-routing-options'
import { api as flux2Api } from '../dist/flux2.schema'
import { readConfig, type RouterEnv, type RuntimeConfig } from './_shared/config'
import { createRouter } from './_shared/router'

const routes = {
  ...taskQueueRoutes(flux2Api, 'cloudflare'),
  ...imageEditRoutes<RuntimeConfig>(
    parseRoutingOptions({ flux2: ['cloudflare'] }),
    (option, input, config, count) => inferWorkerArtifacts(option, input, config, count),
  ),
}

const router = createRouter({ routes, readConfig })

export default {
  fetch(request: Request, env: RouterEnv): Promise<Response> {
    return router.fetch(request, env)
  },
}
