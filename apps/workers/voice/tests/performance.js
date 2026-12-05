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
    voice_first_audio_latency: [`${percentile}<${budget.acceptable}`, `${percentile}<${budget.awesome}`],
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
      if (audio.numberOfChannels !== 1) {
        throw new Error(`Voice fixture must be mono, got ${audio.numberOfChannels} channels`)
      }
      const channelData = audio.getChannelData(0)
      let peak = 0
      for (let index = 0; index < channelData.length; index += 1) {
        const abs = Math.abs(channelData[index])
        if (abs > peak) {
          peak = abs
        }
      }
      if (peak < 500 / 32768) {
        throw new Error(`Voice fixture is silent peak=${peak}`)
      }
      let startOffset = 0
      while (startOffset < channelData.length && Math.abs(channelData[startOffset]) < 500 / 32768) {
        startOffset += 1
      }
      const trailingSamples = audio.sampleRate
      const normalized = context.createBuffer(1, channelData.length - startOffset + trailingSamples, audio.sampleRate)
      normalized.getChannelData(0).set(channelData.subarray(startOffset))
      const input = context.createMediaStreamDestination()
      const source = context.createBufferSource()
      source.buffer = normalized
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
      const rawIceServers = secret.rtc_configuration?.iceServers
      const turnServers = Array.isArray(rawIceServers) ? rawIceServers.filter((server) => {
        const urls = typeof server.urls === 'string' ? [server.urls] : server.urls
        const hasTurnUrl = Array.isArray(urls) && urls.some((value) => typeof value === 'string' && /^turns?:/i.test(value))
        return hasTurnUrl && typeof server.username === 'string' && server.username.length > 0 && typeof server.credential === 'string' && server.credential.length > 0
      }) : []
      if (turnServers.length === 0) {
        throw new Error('Voice session does not include a TURN relay')
      }

      const peerConfig = { iceServers: turnServers }
      if (typeof secret.rtc_configuration?.iceTransportPolicy === 'string') {
        peerConfig.iceTransportPolicy = secret.rtc_configuration.iceTransportPolicy
      }
      const peer = new RTCPeerConnection(peerConfig)
      const transceiver = peer.addTransceiver('audio', { direction: 'sendrecv' })
      await transceiver.sender.replaceTrack(input.stream.getAudioTracks()[0])
      const dataChannel = peer.createDataChannel('text')

      let endOfSpeechAt
      let frameCount = 0
      let audibleFrames = 0
      let settled = false
      let statsTimer = 0
      let audioTimer = 0
      let rafId = 0
      let firstAudibleReply
      let rejectReply
      const channelErrors = []
      const reply = new Promise((resolve, reject) => {
        firstAudibleReply = (value) => {
          if (!settled) {
            settled = true
            resolve(value)
          }
        }
        rejectReply = (error) => {
          if (!settled) {
            settled = true
            reject(error)
          }
        }
      })

      const analyser = context.createAnalyser()
      analyser.fftSize = 2048
      const samples = new Float32Array(analyser.fftSize)

      peer.addEventListener('track', (event) => {
        const remoteTrack = event.track
        const [eventStream] = event.streams
        const stream = eventStream ?? new MediaStream(remoteTrack ? [remoteTrack] : [])
        const [track] = stream.getAudioTracks()
        console.log(JSON.stringify({
          event: 'rtc.remote-track',
          kind: track ? track.kind : 'unknown',
          readyState: track ? track.readyState : 'unknown',
          muted: track ? track.muted : 'unknown',
          streamCount: event.streams.length,
          connectionState: peer.connectionState,
        }))
        try {
          context.createMediaStreamSource(stream).connect(analyser)
          analyser.connect(context.destination)
        } catch {
          // Audio graph unavailable; stats remain the fallback signal.
        }
        try {
          const audioEl = new Audio()
          audioEl.autoplay = true
          audioEl.srcObject = stream
          void audioEl.play().catch(() => {})
        } catch {
          // Playback sink unavailable; analyser remains the primary signal.
        }
      })
      const inspectStats = async () => {
        try {
          const reports = await peer.getStats()
          let inboundAudioBytes = 0
          let audioLevel = 0
          for (const report of reports.values()) {
            if (report.type === 'inbound-rtp' && (report.kind === 'audio' || report.mediaType === 'audio')) {
              if (typeof report.bytesReceived === 'number') {
                inboundAudioBytes += report.bytesReceived
              }
              if (typeof report.audioLevel === 'number') {
                audioLevel = report.audioLevel
              }
            }
          }
          console.log(JSON.stringify({
            event: 'rtc.media-stats',
            inboundAudioBytes,
            audioLevel,
            frameCount,
            connectionState: peer.connectionState,
          }))
        } catch {
          // Stats unavailable; analyser remains the primary signal.
        }
      }
      statsTimer = setInterval(() => {
        void inspectStats()
      }, 1000)
      const inspectAudio = () => {
        analyser.getFloatTimeDomainData(samples)
        const rms = Math.sqrt(samples.reduce((sum, sample) => sum + sample * sample, 0) / samples.length)
        frameCount += 1
        if (endOfSpeechAt !== undefined && rms > 0.001) {
          audibleFrames += 1
          if (audibleFrames >= 2) {
            clearInterval(statsTimer)
            clearInterval(audioTimer)
            cancelAnimationFrame(rafId)
            firstAudibleReply(performance.now() - endOfSpeechAt)
            return
          }
        }
      }
      audioTimer = setInterval(inspectAudio, 100)
      peer.addEventListener('connectionstatechange', () => {
        console.log(JSON.stringify({ event: 'rtc.connection-state', connectionState: peer.connectionState }))
      })
      peer.addEventListener('iceconnectionstatechange', () => {
        console.log(JSON.stringify({ event: 'rtc.ice-connection-state', iceConnectionState: peer.iceConnectionState }))
      })
      dataChannel.addEventListener('open', () => {
        console.log(JSON.stringify({ event: 'rtc.data-channel-open' }))
      })
      dataChannel.addEventListener('close', () => {
        console.log(JSON.stringify({ event: 'rtc.data-channel-close' }))
      })
      dataChannel.addEventListener('message', (message) => {
        try {
          const payload = JSON.parse(message.data)
          if (payload.type === 'error') {
            channelErrors.push(JSON.stringify(payload))
          }
        } catch (error) {
          if (error instanceof SyntaxError) {
            return
          }
          channelErrors.push(String(error))
        }
      })

      let sourceStarted = false
      let voicedTimeout = 0
      try {
        const offer = await peer.createOffer()
        await peer.setLocalDescription(offer)
        if (peer.iceGatheringState !== 'complete') {
          await new Promise((resolve, reject) => {
            const timeout = setTimeout(() => {
              peer.removeEventListener('icegatheringstatechange', onGatheringState)
              peer.removeEventListener('connectionstatechange', onConnectionState)
              reject(new Error('ICE gathering timed out'))
            }, 30000)
            const onGatheringState = () => {
              if (peer.iceGatheringState === 'complete') {
                clearTimeout(timeout)
                peer.removeEventListener('icegatheringstatechange', onGatheringState)
                peer.removeEventListener('connectionstatechange', onConnectionState)
                resolve()
              }
            }
            const onConnectionState = () => {
              if (peer.connectionState === 'failed') {
                clearTimeout(timeout)
                peer.removeEventListener('icegatheringstatechange', onGatheringState)
                peer.removeEventListener('connectionstatechange', onConnectionState)
                reject(new Error('WebRTC ICE negotiation failed'))
              }
            }
            peer.addEventListener('icegatheringstatechange', onGatheringState)
            peer.addEventListener('connectionstatechange', onConnectionState)
          })
        }

        const form = new FormData()
        form.set('sdp', peer.localDescription.sdp)
        const traceId = crypto.randomUUID()
        const callResponse = await fetch(`${url.replace(/\/+$/, '')}${callPath}`, {
          method: 'POST',
          headers: {
            Authorization: `Bearer ${secret.value}`,
            'X-Voice-Trace-Id': traceId,
          },
          body: form,
          cache: 'no-store',
          signal: AbortSignal.timeout(45000),
        })
        if (!callResponse.ok) {
          throw new Error(`realtime call returned ${callResponse.status}`)
        }
        const answerSdp = await callResponse.text()
        if (!answerSdp) {
          throw new Error(`realtime call returned empty answer traceId=${traceId}`)
        }
        await peer.setRemoteDescription({ type: 'answer', sdp: answerSdp })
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
        sourceStarted = true
        setTimeout(() => {
          if (endOfSpeechAt === undefined) {
            endOfSpeechAt = performance.now()
          }
        }, source.buffer.duration * 1000 + 500)

        voicedTimeout = setTimeout(() => rejectReply(new Error(`No audible reply before timeout traceId=${traceId} connectionState=${peer.connectionState} frames=${frameCount}`)), 120000)
        const latencyMs = await reply
        clearTimeout(voicedTimeout)
        await new Promise((resolveTail) => setTimeout(resolveTail, 8000))
        if (channelErrors.length > 0) {
          throw new Error(`Voice turn reported errors traceId=${traceId}: ${channelErrors.join('; ')}`)
        }
        return { latencyMs }
      } finally {
        clearTimeout(voicedTimeout)
        clearInterval(statsTimer)
        clearInterval(audioTimer)
        cancelAnimationFrame(rafId)
        if (sourceStarted) {
          try {
            source.stop()
          } catch {
            // Source already stopped; peer and context cleanup continues.
          }
        }
        peer.close()
        await context.close()
      }
      }, {
        url: __ENV.SUBJECT_UNDER_TEST_URL,
        secretPath: budget.secret_path,
        callPath: budget.path,
        token: __ENV.VOICE_WORKER_AUTH_TOKEN,
        wavBase64: fixture,
      })
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error)
      check(false, {
        'WebRTC returns first audible reply': (value) => value === true,
      })
      throw new Error(`WebRTC performance iteration did not produce first audible reply: ${detail}`, { cause: error })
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
