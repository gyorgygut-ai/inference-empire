import { afterEach, expect, it, vi } from "vitest"
import { RealtimeClient } from "@tanstack/ai-client"
import type { RealtimeAdapter } from "@tanstack/ai"

afterEach(() => {
  vi.useRealTimers()
})

it("does not refresh one-time worker tokens after connection setup fails", async () => {
  vi.useFakeTimers()
  let tokenRequests = 0
  const adapter = {
    provider: "worker-voice",
    connect: async () => {
      throw new Error("Offer setup failed")
    },
  } satisfies RealtimeAdapter
  const client = new RealtimeClient({
    adapter,
    autoCapture: false,
    autoRefreshToken: false,
    getToken: async () => {
      tokenRequests += 1
      return {
        provider: "worker-voice",
        token: "one-time-token",
        expiresAt: Date.now() + 60_000,
        config: { providerOptions: {} },
      }
    },
  })

  await expect(client.connect()).rejects.toThrow("Offer setup failed")
  await vi.advanceTimersByTimeAsync(60_000)

  expect(tokenRequests).toBe(1)
  await client.disconnect()
})
