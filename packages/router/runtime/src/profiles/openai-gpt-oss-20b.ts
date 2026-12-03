import { chatCompletionRoutes } from 'router-behavior-chat-completions'
import { parseRoutingOptions } from 'router-routing-options'
import { readConfig, type RouterEnv, type RuntimeConfig } from '../config'
import { createRouter } from '../router'

const routes = chatCompletionRoutes<RuntimeConfig>(parseRoutingOptions({ 'openai/gpt-oss-20b': ['groq'] }))
const router = createRouter(routes, env => readConfig({
  ...env,
  LLM_CHAT_COMPLETIONS_API_URL: 'https://api.groq.com/openai',
  LLM_CHAT_COMPLETIONS_MODEL: 'openai/gpt-oss-20b',
  LLM_CHAT_COMPLETIONS_MAX_TOKENS: 256,
}))

export default {
  fetch(request: Request, env: RouterEnv): Promise<Response> {
    return router.fetch(request, env)
  },
}
