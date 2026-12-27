/**
 * Client-side natural audio (WAV) export.
 *
 * Renders the exact same SoundFont synthesis (`Sf2Engine` + `planPerformance`)
 * used in live score playback directly in pure TypeScript, faster than real
 * time, with **sample-accurate** event placement and natural reverb/pedal tail.
 * No native audio binary, FFmpeg process or server round-trip is required, and
 * the UI thread stays responsive thanks to chunked yielding and progress callbacks.
 */

import { Sf2Engine, MAX_QUANTUM } from './sf2Engine'
import { planPerformance, type PerformanceMeasureInfo } from './performance'
import { getActiveSoundfontBuffer } from './soundfont'
import type { SynthNote, SynthPlaybackSettings } from './synth'
import { DEFAULT_SYNTH_SETTINGS, sanitizeSynthSettings } from './synth'

export interface WavRenderOptions {
  notes: SynthNote[]
  durationSec: number
  measures?: PerformanceMeasureInfo[]
  settings?: Partial<SynthPlaybackSettings>
  sampleRate?: number
  /** Extra reverb/sustain ring-out tail appended after the last note release. */
  tailSeconds?: number
  /** Optional pre-loaded SF2 ArrayBuffer (defaults to active soundfont manager). */
  soundfontBuffer?: ArrayBuffer
  onProgress?: (fraction: number) => void
  signal?: { cancelled: boolean }
}

export interface WavRenderResult {
  blob: Blob
  byteLength: number
  durationSec: number
  sampleRate: number
  peakBeforeNormalize: number
}

function yieldToEventLoop(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0))
}

export async function renderScoreWav(options: WavRenderOptions): Promise<WavRenderResult | null> {
  const sampleRate = Math.round(options.sampleRate || 44100)
  const tailSec = Math.max(0.3, options.tailSeconds ?? 2.2)
  const settings = sanitizeSynthSettings({ ...DEFAULT_SYNTH_SETTINGS, ...(options.settings || {}) })

  options.onProgress?.(0.01)
  let sfBuffer = options.soundfontBuffer
  if (!sfBuffer) {
    const sf = await getActiveSoundfontBuffer()
    sfBuffer = sf.buffer
  }
  if (options.signal?.cancelled) return null

  const engine = new Sf2Engine(sampleRate)
  engine.loadBankFromBuffer(sfBuffer)
  if (options.signal?.cancelled) return null

  const plan = planPerformance(options.notes, settings, options.measures, options.durationSec)
  engine.setEffects(plan.reverbGain, plan.chorusGain)
  engine.applySetup(plan.setup)

  // Drop inline setup at time 0 already handled by applySetup? Keep program/CC events
  // as part of the ordered stream; applySetup covers CC7/10/91/93/11 and program.
  const evs = plan.events
  const eventSamples = new Float64Array(evs.length)
  for (let i = 0; i < evs.length; i++) eventSamples[i] = Math.round(evs[i].time * sampleRate)

  const totalSeconds = Math.max(options.durationSec || 0, plan.endScoreSec) + tailSec
  const totalSamples = Math.max(1, Math.ceil(totalSeconds * sampleRate))
  const left = new Float32Array(totalSamples)
  const right = new Float32Array(totalSamples)

  let pos = 0
  let nextIdx = 0
  let peak = 0
  // Render ~0.35 seconds of audio per macro-block before yielding to the browser.
  const macroSamples = Math.max(2048, Math.round(sampleRate * 0.35))

  while (pos < totalSamples) {
    if (options.signal?.cancelled) return null
    const blockEnd = Math.min(totalSamples, pos + macroSamples)
    while (pos < blockEnd) {
      // Execute every event scheduled at or before the current sample cursor.
      while (nextIdx < evs.length && eventSamples[nextIdx] <= pos) {
        engine.execute(evs[nextIdx])
        nextIdx++
      }
      let chunk = Math.min(MAX_QUANTUM, blockEnd - pos)
      if (nextIdx < evs.length) {
        const nextSample = Math.max(pos, Math.round(eventSamples[nextIdx]))
        if (nextSample > pos) chunk = Math.min(chunk, nextSample - pos)
        else chunk = Math.min(chunk, 16) // avoid zero-progress loops
      }
      // Sub-render into temporary quantum buffers and copy into output slices.
      const lBuf = scratchL
      const rBuf = scratchR
      if (chunk === MAX_QUANTUM) {
        engine.render(left, right, pos, chunk)
      } else {
        engine.render(lBuf, rBuf, 0, chunk)
        left.set(lBuf.subarray(0, chunk), pos)
        right.set(rBuf.subarray(0, chunk), pos)
      }
      pos += chunk
    }
    // Also flush any events at the exact boundary of the block.
    while (nextIdx < evs.length && eventSamples[nextIdx] <= pos) {
      engine.execute(evs[nextIdx])
      nextIdx++
    }
    options.onProgress?.(Math.min(0.92, (pos / totalSamples) * 0.92))
    await yieldToEventLoop()
  }

  // Gentle 5 ms fade-in and 350 ms fade-out at file end; peak normalize to -1 dBFS.
  const masterGain = settings.masterVolume * 0.9
  for (let i = 0; i < totalSamples; i++) {
    const l = left[i] * masterGain
    const r = right[i] * masterGain
    left[i] = l
    right[i] = r
    const a = Math.abs(l)
    const b = Math.abs(r)
    if (a > peak) peak = a
    if (b > peak) peak = b
  }

  const fadeInSamples = Math.min(totalSamples, Math.round(0.005 * sampleRate))
  const fadeOutSamples = Math.min(totalSamples, Math.round(0.35 * sampleRate))
  for (let i = 0; i < fadeInSamples; i++) {
    const f = i / fadeInSamples
    left[i] *= f
    right[i] *= f
  }
  for (let i = 0; i < fadeOutSamples; i++) {
    const idx = totalSamples - 1 - i
    const f = i / fadeOutSamples
    left[idx] *= f
    right[idx] *= f
  }

  const targetPeak = 0.89
  const scale = peak > 1e-6 ? targetPeak / peak : 1
  for (let i = 0; i < totalSamples; i++) {
    left[i] *= scale
    right[i] *= scale
  }

  options.onProgress?.(0.96)
  await yieldToEventLoop()
  if (options.signal?.cancelled) return null

  const wav = encodeWav16Stereo(left, right, sampleRate)
  options.onProgress?.(1)
  return {
    blob: new Blob([wav], { type: 'audio/wav' }),
    byteLength: wav.byteLength,
    durationSec: totalSamples / sampleRate,
    sampleRate,
    peakBeforeNormalize: peak,
  }
}

const scratchL = new Float32Array(MAX_QUANTUM)
const scratchR = new Float32Array(MAX_QUANTUM)

export function encodeWav16Stereo(left: Float32Array, right: Float32Array, sampleRate: number): ArrayBuffer {
  const frames = left.length
  const bytesPerSample = 2
  const channels = 2
  const blockAlign = channels * bytesPerSample
  const dataSize = frames * blockAlign
  const buffer = new ArrayBuffer(44 + dataSize)
  const view = new DataView(buffer)

  const writeAscii = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i++) view.setUint8(offset + i, text.charCodeAt(i))
  }

  writeAscii(0, 'RIFF')
  view.setUint32(4, 36 + dataSize, true)
  writeAscii(8, 'WAVE')
  writeAscii(12, 'fmt ')
  view.setUint32(16, 16, true) // PCM chunk size
  view.setUint16(20, 1, true) // PCM format tag
  view.setUint16(22, channels, true)
  view.setUint32(24, sampleRate, true)
  view.setUint32(28, sampleRate * blockAlign, true)
  view.setUint16(32, blockAlign, true)
  view.setUint16(34, 16, true)
  writeAscii(36, 'data')
  view.setUint32(40, dataSize, true)

  let offset = 44
  for (let i = 0; i < frames; i++) {
    const l = Math.max(-1, Math.min(1, left[i]))
    const r = Math.max(-1, Math.min(1, right[i]))
    view.setInt16(offset, l < 0 ? Math.round(l * 32768) : Math.round(l * 32767), true)
    view.setInt16(offset + 2, r < 0 ? Math.round(r * 32768) : Math.round(r * 32767), true)
    offset += 4
  }
  return buffer
}

export function scoreAudioFilename(title: string | undefined | null, customName?: string): string {
  const base = (title || customName || 'music-notation-extractor')
    .replace(/[<>:"/\\|?*\x00-\x1f]/g, '_')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 80)
  return `${base || 'music-notation-extractor'}-natural.wav`
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 30000)
}
