import { chatCompletionRoutes } from 'router-behavior-chat-completions'
import { parseRoutingOptions } from 'router-routing-options'
import { readConfig, type RouterEnv, type RuntimeConfig } from './_shared/config'
import { createRouter } from './_shared/router'

const routes = chatCompletionRoutes<RuntimeConfig>(parseRoutingOptions({ 'openai/gpt-oss-20b': ['groq'] }))
const router = createRouter({ routes, readConfig })

export default {
  fetch(request: Request, env: RouterEnv): Promise<Response> {
    return router.fetch(request, env)
  },
}
