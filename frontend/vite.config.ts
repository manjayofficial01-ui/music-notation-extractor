import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => ({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
    },
  },
  preview: {
    host: '127.0.0.1',
    port: 4173,
  },
  build: {
    // Web serverless build outputs to root dist/, which is bundled into the
    // Python serverless function and served by FastAPI (app.py) with SPA fallback.
    outDir: mode === 'web' ? '../dist' : 'dist',
    emptyOutDir: true,
    sourcemap: false,
  },
}))
