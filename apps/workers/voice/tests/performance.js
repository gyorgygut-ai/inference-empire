import { browser } from 'k6/browser'
import { check } from 'k6'
import { Counter, Trend } from 'k6/metrics'
import encoding from 'k6/encoding'

const budgets = JSON.parse(open('../../../../packages/budgets/budgets.json'))
const project = __ENV.NX_TASK_TARGET_PROJECT
const projectBudgets = budgets.budgets[project]
const metric = Object.keys(projectBudgets)[0]
const budget = projectBudgets[metric]
const percentile = `p(${budget.percentile})`
const fixture = encoding.b64encode(open(budget.fixture, 'b'))
const firstAudioLatency = new Trend('voice_first_audio_latency', true)
const audibleReplies = new Counter('voice_audible_replies')

export const options = {
  scenarios: {
    browser: {
      executor: 'shared-iterations',
      vus: 1,
      iterations: 5,
      options: {
        browser: {
          type: 'chromium',
          args: [
            '--no-sandbox',
            '--autoplay-policy=no-user-gesture-required',
            '--use-fake-device-for-media-stream',
            '--use-fake-ui-for-media-stream',
          ],
        },
      },
    },
  },
  summaryTrendStats: [percentile],
  thresholds: {
    checks: ['rate==1'],
    voice_first_audio_latency: [`${percentile}<${budget.acceptable}`],
  },
}

export default async function () {
  const page = await browser.newPage()

  try {
    await page.goto(`${__ENV.SUBJECT_UNDER_TEST_URL}${budget.health_path}`)
    await page.setContent('<button id="start">Start</button>')
    await page.locator('#start').click()

    let result
    try {
      result = await page.evaluate(async ({ url, secretPath, callPath, token, wavBase64 }) => {
      const context = new AudioContext()
      await context.resume()

      const binary = atob(wavBase64)
      const bytes = new Uint8Array(binary.length)
      for (let index = 0; index < binary.length; index += 1) {
        bytes[index] = binary.charCodeAt(index)
      }
      const audio = await context.decodeAudioData(bytes.buffer)
      const input = context.createMediaStreamDestination()
      const source = context.createBufferSource()
      source.buffer = audio
      source.connect(input)

      const secretResponse = await fetch(`${url}${secretPath}`, {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${token}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ session: { voice: 'alloy' } }),
      })
      if (!secretResponse.ok) {
        throw new Error(`client_secrets returned ${secretResponse.status}`)
      }
      const secret = await secretResponse.json()

      const peer = new RTCPeerConnection({
        iceServers: secret.rtc_configuration.iceServers,
      })
      const transceiver = peer.addTransceiver('audio', { direction: 'sendrecv' })
      await transceiver.sender.replaceTrack(input.stream.getAudioTracks()[0])
      const dataChannel = peer.createDataChannel('text')

      let endOfSpeechAt
      let firstAudibleReply
      let rejectReply
      const reply = new Promise((resolve, reject) => {
        firstAudibleReply = resolve
        rejectReply = reject
      })

      const analyser = context.createAnalyser()
      analyser.fftSize = 2048
      const samples = new Float32Array(analyser.fftSize)

      peer.ontrack = (event) => {
        context.createMediaStreamSource(event.streams[0]).connect(analyser)
        const inspectAudio = () => {
          analyser.getFloatTimeDomainData(samples)
          const rms = Math.sqrt(samples.reduce((sum, sample) => sum + sample * sample, 0) / samples.length)
          if (endOfSpeechAt !== undefined && rms > 0.001) {
            firstAudibleReply(performance.now() - endOfSpeechAt)
            return
          }
          requestAnimationFrame(inspectAudio)
        }
        requestAnimationFrame(inspectAudio)
      }

      dataChannel.onmessage = (message) => {
        try {
          const payload = JSON.parse(message.data)
          if (payload.type === 'error') {
            rejectReply(new Error(JSON.stringify(payload)))
          }
        } catch (error) {
          if (error instanceof SyntaxError) {
            return
          }
          rejectReply(error)
        }
      }

      try {
        const offer = await peer.createOffer()
        await peer.setLocalDescription(offer)
        if (peer.iceGatheringState !== 'complete') {
          await new Promise((resolve, reject) => {
            const timeout = setTimeout(() => reject(new Error('ICE gathering timed out')), 30000)
            peer.addEventListener('icegatheringstatechange', () => {
              if (peer.iceGatheringState === 'complete') {
                clearTimeout(timeout)
                resolve()
              }
            })
          })
        }

        const form = new FormData()
        form.append('sdp', peer.localDescription.sdp)
        const traceId = crypto.randomUUID()
        const callResponse = await fetch(`${url}${callPath}`, {
          method: 'POST',
          headers: {
            Authorization: `Bearer ${secret.value}`,
            'X-Voice-Trace-Id': traceId,
          },
          body: form,
        })
        if (!callResponse.ok) {
          throw new Error(`realtime call returned ${callResponse.status}`)
        }
        await peer.setRemoteDescription({ type: 'answer', sdp: await callResponse.text() })
        await new Promise((resolve, reject) => {
          if (peer.connectionState === 'connected') {
            resolve()
            return
          }
          const connectedTimeout = setTimeout(
            () => reject(new Error('WebRTC connection timed out before connected')),
            45000,
          )
          const onState = () => {
            if (peer.connectionState === 'connected') {
              clearTimeout(connectedTimeout)
              peer.removeEventListener('connectionstatechange', onState)
              resolve()
            } else if (peer.connectionState === 'failed' || peer.connectionState === 'closed') {
              clearTimeout(connectedTimeout)
              peer.removeEventListener('connectionstatechange', onState)
              reject(new Error(`WebRTC connection entered ${peer.connectionState}`))
            }
          }
          peer.addEventListener('connectionstatechange', onState)
        })

        source.onended = () => {
          endOfSpeechAt = performance.now()
        }
        source.start()

        const timeout = setTimeout(() => rejectReply(new Error('No audible reply before timeout')), 120000)
        const latencyMs = await reply
        clearTimeout(timeout)
        return { latencyMs }
      } finally {
        source.stop()
        await peer.close()
        await context.close()
      }
      }, {
        url: __ENV.SUBJECT_UNDER_TEST_URL,
        secretPath: budget.secret_path,
        callPath: budget.path,
        token: __ENV.VOICE_WORKER_AUTH_TOKEN,
        wavBase64: fixture,
      })
    } catch {
      check(false, {
        'WebRTC returns first audible reply': (value) => value === true,
      })
      throw new Error('WebRTC performance iteration did not produce first audible reply')
    }

    firstAudioLatency.add(result.latencyMs)
    audibleReplies.add(1)
    check(result, {
      'first audible reply was measured': (value) => Number.isFinite(value.latencyMs),
    })
  } finally {
    await page.close()
  }
}

export function handleSummary(data) {
  const value = data.metrics.voice_first_audio_latency?.values?.[percentile]
  const successfulReplies = data.metrics.voice_audible_replies?.values?.count ?? 0
  const wasMeasured = successfulReplies > 0 && Number.isFinite(value)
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
