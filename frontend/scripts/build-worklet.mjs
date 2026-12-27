/**
 * Bundles the custom SoundFont AudioWorklet (TypeScript + spessasynth_core) into
 * a self-contained classic script in public/worklets/.
 *
 * Runs automatically before `vite build` (see package.json "build" script) and
 * can also be executed directly: `node scripts/build-worklet.mjs`.
 */
import { build } from 'rolldown'
import { mkdirSync, statSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const root = resolve(here, '..')
const input = resolve(root, 'worklet/score-playback-worklet.ts')
const outDir = resolve(root, 'public/worklets')
const outfile = resolve(outDir, 'score-playback-worklet.js')

mkdirSync(outDir, { recursive: true })

const t0 = Date.now()
await build({
  input,
  platform: 'browser',
  logLevel: 'warn',
  output: {
    file: outfile,
    format: 'iife',
    name: 'MusicNotationExtractorPlaybackWorklet',
    minify: true,
  },
})

const bytes = statSync(outfile).size
console.log(`[worklet] Built ${outfile} (${(bytes / 1024).toFixed(1)} KiB) in ${Date.now() - t0} ms`)
