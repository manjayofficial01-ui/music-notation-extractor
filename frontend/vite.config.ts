import { readFileSync } from 'node:fs'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const pkg = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8')) as { version: string }

export default defineConfig(({ mode }) => ({
  plugins: [react()],
  define: {
    __APP_VERSION__: JSON.stringify(pkg.version),
  },
  // Anna bundle: relative base (served from /anna-apps/{slug}/{version}/).
  ...(mode === 'anna' ? { base: './' } : {}),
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
    // Anna build outputs to root anna-dist/, which scripts/build-anna-bundle.mjs
    // curates into the Anna OS bundle.
    outDir: mode === 'web' ? '../dist' : mode === 'anna' ? '../anna-dist' : 'dist',
    emptyOutDir: true,
    sourcemap: false,
  },
}))
