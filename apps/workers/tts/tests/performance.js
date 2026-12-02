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
      input: 'Say hello.',
      response_format: 'wav',
    }),
    {
      headers: {
        Authorization: `Bearer ${__ENV.TTS_AUDIO_SPEECH_API_KEY}`,
        'Content-Type': 'application/json',
      },
    },
  )
  if (response.status === 200 && response.body.length > 0) {
    timeToFirstOutput.add(response.timings.waiting)
  }

  check(response, {
    'speech request returns HTTP 200': (result) => result.status === 200,
    'speech response streams audio': (result) =>
      result.status === 200 && result.body.length > 0,
  })

  sleep(1)
}

export function handleSummary(data) {
  const value = data.metrics.time_to_first_output?.values?.[percentile]
  const wasMeasured = data.metrics.checks?.values?.rate === 1 && Number.isFinite(value)
  const isItBareMinimum = wasMeasured && value <= budget.minimum
  const isItAwesome = wasMeasured && value <= budget.awesome

  return {
    stdout: [
      `${project}.${metric}.value=${wasMeasured ? `${value.toFixed(2)}ms` : 'not measured ❌'}`,
      `${project}.${metric}.budget.minimum.value=${budget.minimum}ms ${isItBareMinimum ? '✅' : '❌'}`,
      `${project}.${metric}.budget.awesome.value=${budget.awesome}ms ${isItAwesome ? '✅' : '❌'}`,
    ].join('\n') + '\n',
  }
}
