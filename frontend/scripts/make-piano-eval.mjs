// A second synthetic source: the same sampled piano used by ScoreScribe playback.
// Run from frontend/: node scripts/make-piano-eval.mjs <empty output folder>
import { createServer } from 'vite'
import { readFileSync, writeFileSync, mkdirSync, readdirSync } from 'node:fs'
import { join } from 'node:path'

const dir = process.argv[2]
if (!dir) throw new Error('Supply an output folder for the generated WAVs and reference notes.')
mkdirSync(dir, { recursive: true })
if (readdirSync(dir).length) throw new Error('Use an empty output folder.')
const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', configFile: false })
try {
  const { renderScoreWav } = await server.ssrLoadModule('/src/lib/renderWav.ts')
  const bank = readFileSync('public/soundfonts/GeneralUser-GS.sf2')
  const patterns = {
    jumps: [60,67,76,72,55,57,64,65,69,71,77,67,76,72,60,48],
    triads: [[50,54,57],[52,55,59],[54,57,61],[55,59,62],[57,61,64],[59,62,66],[57,61,64],[50,54,57]],
    repeated: [60,60,60,60,65,65,65,65,64,64,64,64,60,60,60,60],
  }
  for (const [name, pitches] of Object.entries(patterns)) {
    const notes = pitches.flatMap((chord, i) => [chord].flat().map(pitch => ({
      pitch, onset: .5 + i * .5, offset: .5 + i * .5 + [.18,.35,.28,.43][i % 4],
      program: 0, velocity: 90, part: 'p', family: 'keys', instrument: 'piano', partIndex: 0,
    })))
    const res = await renderScoreWav({
      notes, durationSec: 1 + pitches.length * .5, sampleRate: 44100,
      soundfontBuffer: bank.buffer.slice(bank.byteOffset, bank.byteOffset + bank.byteLength),
      settings: { pedal: 'off', reverb: 0, chorus: 0, humanize: 0, chordRoll: false, melodyLead: false },
    })
    writeFileSync(join(dir, name + '.wav'), Buffer.from(await res.blob.arrayBuffer()))
    writeFileSync(join(dir, name + '.truth.json'), JSON.stringify({ notes, duration_sec: res.durationSec }))
  }
} finally {
  await server.close()
}
