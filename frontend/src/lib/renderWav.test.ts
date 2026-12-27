import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { encodeWav16Stereo, renderScoreWav } from './renderWav'
import type { SynthNote } from './synth'

function sf2ArrayBuffer(): ArrayBuffer {
  const p = fileURLToPath(new URL('../../public/soundfonts/GeneralUser-GS.sf2', import.meta.url))
  const buf = readFileSync(p)
  return buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength) as ArrayBuffer
}

describe('encodeWav16Stereo', () => {
  it('writes a valid 16-bit stereo PCM RIFF header and samples', () => {
    const left = new Float32Array([0, -1, 1, 0.5])
    const right = new Float32Array([0, 1, -1, -0.5])
    const ab = encodeWav16Stereo(left, right, 44100)
    const view = new DataView(ab)
    expect(ab.byteLength).toBe(44 + 4 * 4)
    expect(view.getUint32(24, true)).toBe(44100)
    expect(view.getUint16(22, true)).toBe(2)
    expect(view.getUint16(34, true)).toBe(16)
    expect(view.getInt16(44 + 4, true)).toBe(-32768)
    expect(view.getInt16(44 + 8, true)).toBe(32767)
  })
})

describe('renderScoreWav (real GeneralUser GS synthesis in Node)', () => {
  it('renders non-silent, normalized, stereo piano + strings audio with tail', async () => {
    const notes: SynthNote[] = [
      { id: 'c1', pitch: 48, onset: 0, offset: 1.0, program: 0, family: 'keys', instrument: 'piano', part: 'p1', partIndex: 0, velocity: 90 },
      { id: 'c2', pitch: 60, onset: 0, offset: 1.0, program: 0, family: 'keys', instrument: 'piano', part: 'p1', partIndex: 0, velocity: 80 },
      { id: 'c3', pitch: 64, onset: 0, offset: 1.0, program: 0, family: 'keys', instrument: 'piano', part: 'p1', partIndex: 0, velocity: 84 },
      { id: 's1', pitch: 67, onset: 0.1, offset: 1.4, program: 40, family: 'strings', instrument: 'violin', part: 'p2', partIndex: 1, velocity: 85 },
    ]
    const progresses: number[] = []
    const res = await renderScoreWav({
      notes,
      durationSec: 1.5,
      tailSeconds: 0.6,
      sampleRate: 44100,
      soundfontBuffer: sf2ArrayBuffer(),
      onProgress: (f) => progresses.push(f),
    })
    expect(res).not.toBeNull()
    const r = res!
    expect(r.byteLength).toBe(r.blob.size)
    const ab = await r.blob.arrayBuffer()
    const view = new DataView(ab)
    expect(view.getUint32(24, true)).toBe(44100)
    expect(r.durationSec).toBeGreaterThan(2.0)

    let peak = 0
    let sumSq = 0
    let frames = 0
    for (let off = 44; off < ab.byteLength; off += 4) {
      const l = view.getInt16(off, true)
      const rr = view.getInt16(off + 2, true)
      peak = Math.max(peak, Math.abs(l), Math.abs(rr))
      sumSq += (l * l + rr * rr) / (32768 * 32768)
      frames++
    }
    const rms = Math.sqrt(sumSq / frames)
    expect(peak).toBeGreaterThan(20000)
    expect(peak).toBeLessThanOrEqual(Math.ceil(32767 * 0.89) + 2)
    expect(rms).toBeGreaterThan(0.02)
    expect(progresses[progresses.length - 1]).toBe(1)
  }, 30000)

  it('supports cancellation via signal', async () => {
    const notes: SynthNote[] = [
      { pitch: 60, onset: 0, offset: 10, program: 0, family: 'keys', part: 'p1', partIndex: 0 },
    ]
    const signal = { cancelled: false }
    const res = await renderScoreWav({
      notes,
      durationSec: 10,
      tailSeconds: 2,
      sampleRate: 22050,
      soundfontBuffer: sf2ArrayBuffer(),
      signal,
      onProgress: (f) => {
        if (f > 0.1) signal.cancelled = true
      },
    })
    expect(res).toBeNull()
  }, 30000)
})
