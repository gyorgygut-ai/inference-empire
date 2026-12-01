import { defineConfig } from 'vitest/config'

export default defineConfig({
  test: {
    environment: 'node',
    include: ['apps/workers/webrtc/tests/**/*.test.ts'],
    exclude: ['apps/workers/webrtc/tests/turn-connection.test.ts'],
    fileParallelism: false,
    testTimeout: 60000,
  },
})
