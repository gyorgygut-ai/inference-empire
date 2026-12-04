import http from 'k6/http'
import { check, sleep } from 'k6'

const budgets = JSON.parse(open('../../../../packages/budgets/budgets.json'))
const project = __ENV.NX_TASK_TARGET_PROJECT
const projectBudgets = budgets.budgets[project]
const metric = Object.keys(projectBudgets)[0]
const budget = projectBudgets[metric]
const percentile = `p(${budget.percentile})`
const audio = open(budget.fixture, 'b')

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
  const response = http.post(
    `${__ENV.SUBJECT_UNDER_TEST_URL}${budget.path}`,
    {
      file: http.file(audio, 'message.wav', 'audio/wav'),
      model: budget.model,
      response_format: 'json',
    },
    {
      headers: {
        Authorization: `Bearer ${__ENV.STT_AUDIO_TRANSCRIPTIONS_API_KEY}`,
      },
    },
  )

  check(response, {
    'transcription returns HTTP 200': (result) => result.status === 200,
    'transcription returns text': (result) => {
      if (result.status !== 200) {
        return false
      }
      const body = result.json()
      return typeof body.text === 'string' && body.text.trim().length > 0
    },
  })

  sleep(1)
}

export function handleSummary(data) {
  const value = data.metrics.http_req_duration.values[percentile]
  const wasMeasured = data.metrics.checks?.values?.rate === 1 && Number.isFinite(value)
  const isItAcceptable = wasMeasured && value <= budget.acceptable
  const isItAwesome = wasMeasured && value <= budget.awesome

  return {
    stdout: [
      `${project}.${metric}.value=${wasMeasured ? `${value.toFixed(2)}ms` : 'not measured ❌'}`,
      `${project}.${metric}.budget.acceptable.value=${budget.acceptable}ms ${isItAcceptable ? '✅' : '❌'}`,
      `${project}.${metric}.budget.awesome.value=${budget.awesome}ms ${isItAwesome ? '✅' : '❌'}`,
    ].join('\n') + '\n',
  }
}
