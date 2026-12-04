import { afterEach, describe, expect, it, vi } from "vitest"
import { playRemoteAudio } from "../chat/realtime/fastRtcAdapter"

afterEach(() => vi.unstubAllGlobals())

describe("remote audio playback", () => {
  it("attaches the received stream and starts playback", async () => {
    vi.stubGlobal("MediaStream", class {})
    const stream = new MediaStream()
    const audio: Pick<
      HTMLAudioElement,
      "srcObject" | "play" | "paused" | "muted" | "volume" | "readyState"
    > = {
      srcObject: null,
      play: vi.fn().mockResolvedValue(undefined),
      paused: false,
      muted: false,
      volume: 1,
      readyState: 4,
    }
    const onPlaybackError = vi.fn()

    await playRemoteAudio(audio, stream, "playback-test", onPlaybackError)

    expect(audio.srcObject).toBe(stream)
    expect(audio.play).toHaveBeenCalledOnce()
    expect(onPlaybackError).not.toHaveBeenCalled()
  })

  it("surfaces playback rejection to the realtime adapter", async () => {
    vi.stubGlobal("MediaStream", class {})
    const stream = new MediaStream()
    const failure = new Error("autoplay blocked")
    const audio: Pick<
      HTMLAudioElement,
      "srcObject" | "play" | "paused" | "muted" | "volume" | "readyState"
    > = {
      srcObject: null,
      play: vi.fn().mockRejectedValue(failure),
      paused: true,
      muted: false,
      volume: 1,
      readyState: 0,
    }
    const onPlaybackError = vi.fn()

    await playRemoteAudio(audio, stream, "playback-test", onPlaybackError)

    expect(onPlaybackError).toHaveBeenCalledWith(failure)
  })
})
