import http from 'k6/http'
import { check, sleep } from 'k6'
import { Trend } from 'k6/metrics'

const budgets = JSON.parse(open('../../../../packages/budgets/budgets.json'))
const project = __ENV.NX_TASK_TARGET_PROJECT
const projectBudgets = budgets.budgets[project]
const metric = Object.keys(projectBudgets)[0]
const budget = projectBudgets[metric]
const percentile = `p(${budget.percentile})`
const timeToFirstOutput = new Trend('time_to_first_output', true)

export const options = {
  vus: 1,
  iterations: 10,
  summaryTrendStats: [percentile],
  thresholds: {
    checks: ['rate==1'],
    time_to_first_output: [`${percentile}<${budget.minimum}`],
  },
}

export default function () {
  const response = http.post(
      `${__ENV.SUBJECT_UNDER_TEST_URL}${budget.path}`,
      JSON.stringify({
      model: budget.model,
      messages: [{ role: 'user', content: 'Reply with a short greeting.' }],
      stream: true,
    }),
    {
      headers: {
        Authorization: `Bearer ${__ENV.LLM_CHAT_COMPLETIONS_API_KEY}`,
        'Content-Type': 'application/json',
      },
    },
  )
  timeToFirstOutput.add(response.timings.waiting)

  if (response.status !== 200 || !response.body.includes('[DONE]')) {
    console.error(
      `LLM performance request failed: status=${response.status} body=${response.body.slice(0, 300)}`,
    )
  }

  check(response, {
    'completion returns HTTP 200': (result) => result.status === 200,
    'completion returns a streamed response': (result) =>
      result.status === 200 && result.body.includes('data:') && result.body.includes('[DONE]'),
  })

  sleep(1)
}

export function handleSummary(data) {
  const value = data.metrics.time_to_first_output.values[percentile]
  const isItBareMinimum = value <= budget.minimum
  const isItAwesome = value <= budget.awesome

  return {
    stdout: [
      `${project}.${metric}.value=${value.toFixed(2)}ms`,
      `${project}.${metric}.budget.minimum.value=${budget.minimum}ms ${isItBareMinimum ? '✅' : '❌'}`,
      `${project}.${metric}.budget.awesome.value=${budget.awesome}ms ${isItAwesome ? '✅' : '❌'}`,
    ].join('\n') + '\n',
  }
}
