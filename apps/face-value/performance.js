import http from 'k6/http'
import { check, sleep } from 'k6'

const budgets = JSON.parse(open('../../packages/budgets/budgets.json'))
const project = __ENV.NX_TASK_TARGET_PROJECT
const projectBudgets = budgets.budgets[project]
const metric = Object.keys(projectBudgets)[0]
const budget = projectBudgets[metric]
const percentile = `p(${budget.percentile})`

export const options = {
  vus: 1,
  iterations: 10,
  summaryTrendStats: [percentile],
  thresholds: {
    checks: ['rate==1'],
    http_req_duration: [`${percentile}<${budget.acceptable}`],
  },
}

export default function () {
  const response = http.get(`${__ENV.SUBJECT_UNDER_TEST_URL}${budget.path}`)

  check(response, {
    'website returns a successful response': (result) =>
      result.status >= 200 && result.status < 300,
  })

  sleep(1)
}

export function handleSummary(data) {
  const value = data.metrics.http_req_duration.values[percentile]
  const isItAcceptable = value <= budget.acceptable
  const isItAwesome = value <= budget.awesome

  return {
    stdout: [
      `${project}.${metric}.value=${value.toFixed(2)}ms`,
      `${project}.${metric}.budget.acceptable.value=${budget.acceptable}ms ${isItAcceptable ? '✅' : '❌'}`,
      `${project}.${metric}.budget.awesome.value=${budget.awesome}ms ${isItAwesome ? '✅' : '❌'}`,
    ].join('\n') + '\n',
  }
}
