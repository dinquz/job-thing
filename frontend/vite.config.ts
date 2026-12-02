import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// The backend serves its routes under /api/v1, so the dev server forwards
// /api unchanged. (An earlier rewrite stripped the /api prefix, which turned
// /api/v1/health into /v1/health and returned 404.)
const proxy = {
  '/api': {
    target: 'http://127.0.0.1:8000',
    changeOrigin: true,
    ws: true,
  },
}

export default defineConfig({
  plugins: [react()],
  base: './',
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy,
  },
  preview: {
    host: '127.0.0.1',
    port: 4173,
    proxy,
  },
})
