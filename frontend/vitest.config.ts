import path from 'node:path'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    clearMocks: true,
    // jsdom files each create an environment, and the reading integration file also
    // spawns a real backend. Vitest's high-core default oversubscribes local CPUs and
    // exhausts async query budgets; file isolation stays enabled with bounded concurrency.
    maxWorkers: 2,
  },
})
