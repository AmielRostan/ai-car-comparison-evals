import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => ({
  plugins: [react()],
  server: {
    // Set BACKEND_URL if the backend is not on its default port.
    proxy: { '/api': loadEnv(mode, '.', 'BACKEND_').BACKEND_URL ?? 'http://127.0.0.1:8000' },
  },
}))
