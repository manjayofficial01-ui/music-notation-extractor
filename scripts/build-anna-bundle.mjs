#!/usr/bin/env node
/**
 * Stage 2 of the Anna bundle build: `anna-dist/` (Vite `--mode anna` output)
 * → `anna-app/bundle/` (the curated Anna OS bundle).
 *
 * Never edit the bundle by hand. This script:
 *   - copies the built SPA as-is (relative asset URLs, `base: './'`);
 *   - keeps the AudioWorklet and the GeneralUser GS SoundFont needed by the
 *     "Natural score" playback button, splitting the 32 MB SF2 into four
 *     <= 10 MB `.partN` chunks (reassembled in `src/lib/soundfont.ts`) so every
 *     file stays under the conservative 10 MB per-file bundle cap;
 *   - drops the offline WAV-render chunk (the Anna bundle exports through
 *     Anna chat artifacts instead of browser downloads);
 *   - audits the Anna bundle quotas (≤ 50 MB total, ≤ 2,000 files,
 *     ≤ 10 MB per file) and safe path names, and prints the numbers asserted
 *     in the review gates.
 *
 * Usage: node scripts/build-anna-bundle.mjs
 */
import { cpSync, existsSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const src = join(repoRoot, 'anna-dist')
const dest = join(repoRoot, 'anna-app', 'bundle')
const publicDir = join(repoRoot, 'frontend', 'public')

const MAX_TOTAL = 50 * 1024 * 1024
const MAX_FILE = 10 * 1024 * 1024
const MAX_FILES = 2000
const SAFE_NAME = /^[\w][\w.\-/ ]*$/
const SF2_CHUNKS = 4 // must match DEFAULT_SOUNDFONT_CHUNKS in frontend/src/lib/runtime.ts

// The offline WAV-render chunk belongs to browser-download WAV export, which
// the Anna bundle does not use (exports are delivered as Anna file cards).
const DROP_ASSET_RE = /assets\/renderWav-[\w-]+\.js$/

function listFiles(dir, base = '') {
  const out = []
  for (const name of readdirSync(dir)) {
    const rel = base ? `${base}/${name}` : name
    const abs = join(dir, name)
    if (statSync(abs).isDirectory()) out.push(...listFiles(abs, rel))
    else out.push(rel)
  }
  return out
}

function totalSize(files, dir) {
  return files.reduce((sum, rel) => sum + statSync(join(dir, rel)).size, 0)
}

if (!existsSync(join(src, 'index.html'))) {
  console.error(`build-anna-bundle: ${src}/index.html missing — run \`npm run build -- --mode anna\` in frontend/ first.`)
  process.exit(1)
}

rmSync(dest, { recursive: true, force: true })
mkdirSync(dest, { recursive: true })
cpSync(src, dest, { recursive: true })

const dropped = []
const UNSPLIT_SF2 = 'soundfonts/GeneralUser-GS.sf2'
for (const rel of listFiles(dest)) {
  if (DROP_ASSET_RE.test(rel) || rel === UNSPLIT_SF2) {
    rmSync(join(dest, rel), { force: true })
    dropped.push(rel)
  }
}

// Copy the AudioWorklet and split the SoundFont into equal-sized chunks.
const workletRel = 'worklets/score-playback-worklet.js'
const workletSrc = join(publicDir, workletRel)
if (!existsSync(workletSrc)) {
  console.error(`build-anna-bundle: ${workletSrc} missing — run \`npm run build:worklet\` in frontend/ first.`)
  process.exit(1)
}
mkdirSync(join(dest, 'worklets'), { recursive: true })
cpSync(workletSrc, join(dest, workletRel))

const sf2Src = join(publicDir, 'soundfonts', 'GeneralUser-GS.sf2')
if (!existsSync(sf2Src)) {
  console.error(`build-anna-bundle: ${sf2Src} missing — bundled Natural score playback requires it.`)
  process.exit(1)
}
mkdirSync(join(dest, 'soundfonts'), { recursive: true })
const sf2 = readFileSync(sf2Src)
const chunkSize = Math.ceil(sf2.length / SF2_CHUNKS)
if (chunkSize > MAX_FILE) {
  console.error(`build-anna-bundle: SF2 chunk size ${chunkSize} > ${MAX_FILE} per-file limit; increase SF2_CHUNKS.`)
  process.exit(1)
}
for (let i = 0; i < SF2_CHUNKS; i++) {
  const part = sf2.subarray(i * chunkSize, Math.min(sf2.length, (i + 1) * chunkSize))
  writeFileSync(join(dest, 'soundfonts', `GeneralUser-GS.sf2.part${i}`), part)
}
for (const extra of ['LICENSE-GeneralUser-GS.txt', 'README.txt']) {
  const p = join(publicDir, 'soundfonts', extra)
  if (existsSync(p)) cpSync(p, join(dest, 'soundfonts', extra))
}

const files = listFiles(dest)
const bytes = totalSize(files, dest)
const oversized = files.filter((rel) => statSync(join(dest, rel)).size > MAX_FILE)
const unsafe = files.filter((rel) => !SAFE_NAME.test(rel) || rel.includes('..'))

console.log(`build-anna-bundle: ${files.length} files, ${(bytes / 1024 / 1024).toFixed(2)} MB (limit ${(MAX_TOTAL / 1024 / 1024) | 0} MB)`)
console.log(`build-anna-bundle: dropped ${dropped.length} file(s): ${dropped.join(', ') || 'none'}`)
console.log(`build-anna-bundle: SoundFont split into ${SF2_CHUNKS} chunks (${(chunkSize / 1024 / 1024).toFixed(2)} MB each)`)
for (const rel of dropped) console.log(`  dropped ${rel}`)

if (bytes > MAX_TOTAL) {
  console.error(`build-anna-bundle: FAIL total size ${(bytes / 1024 / 1024).toFixed(2)} MB > 50 MB`)
  process.exit(1)
}
if (files.length > MAX_FILES) {
  console.error(`build-anna-bundle: FAIL file count ${files.length} > ${MAX_FILES}`)
  process.exit(1)
}
if (oversized.length) {
  console.error(`build-anna-bundle: FAIL files over 10 MB: ${oversized.join(', ')}`)
  process.exit(1)
}
if (unsafe.length) {
  console.error(`build-anna-bundle: FAIL unsafe bundle paths: ${unsafe.join(', ')}`)
  process.exit(1)
}
if (!existsSync(join(dest, workletRel))) {
  console.error('build-anna-bundle: FAIL the AudioWorklet module is missing from the bundle')
  process.exit(1)
}
for (let i = 0; i < SF2_CHUNKS; i++) {
  if (!existsSync(join(dest, 'soundfonts', `GeneralUser-GS.sf2.part${i}`))) {
    console.error(`build-anna-bundle: FAIL SoundFont chunk ${i} is missing`)
    process.exit(1)
  }
}
if (!listFiles(dest, 'assets').some((f) => f.endsWith('.wasm'))) {
  console.error('build-anna-bundle: FAIL the upload-conversion WASM module is missing from the bundle')
  process.exit(1)
}
console.log('build-anna-bundle: PASS (quotas, paths, worklet, SoundFont chunks, conversion WASM present)')
