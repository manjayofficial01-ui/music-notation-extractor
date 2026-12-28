/**
 * Prepares an audio file for the hosted (Vercel) upload when it would not fit the
 * platform's 4.5 MB request-body cap.
 *
 * Vercel's Hobby plan rejects request bodies over 4.5 MB, while the desktop app
 * accepts files up to 500 MB. Files that fit are uploaded untouched — the server
 * decodes them with the same FFmpeg as the desktop pipeline, so results are
 * identical. Larger files are converted here first:
 *
 *   1. decode with the browser's Web Audio API (M4A, MP4, MOV, WebM, WAV, …),
 *   2. downmix to mono with the plain average FFmpeg's `-ac 1` uses for stereo,
 *   3. send a lossless 16-bit WAV when it fits, otherwise an Ogg Vorbis stream.
 *
 * The signal is never resampled here: the resampler defines the exact samples the
 * model sees, so the server keeps running the desktop's FFmpeg resample. That
 * requires opening the decoding context at the file's native sample rate, which
 * `decodeAudioData` otherwise silently converts from (see
 * `audioContainerInfo.ts`). Only files that would otherwise be rejected go
 * through this path.
 */

import { nativeSampleRate } from './audioContainerInfo'
import { loadOggWasm } from './oggWasm'

/** Client-side guard: matches MAX_WEB_UPLOAD_BYTES (4.2 MiB) under Vercel's 4.5 MB cap. */
export const WEB_MAX_UPLOAD_BYTES = Math.floor(4.2 * 1024 * 1024)
/** Same clip-length limit as the hosted API (MAX_WEB_AUDIO_SECONDS). */
export const WEB_MAX_AUDIO_SECONDS = 180
/** Largest source file the browser will try to decode for conversion. */
export const WEB_MAX_SOURCE_BYTES = 200 * 1024 * 1024
/** Headroom for the multipart envelope around the file. */
const MULTIPART_HEADROOM = 64 * 1024
/** Decoding context rate when the container header does not reveal the native one. */
export const FALLBACK_DECODE_RATE = 48000
/** Vorbis quality settings, tried from the best downwards until the stream fits. */
const OGG_QUALITIES = [6, 5, 4, 3, 2, 1, 0]

export interface PreparedAudio {
  blob: Blob
  filename: string
  mode: 'wav' | 'ogg' | 'original'
}

/** The part of `AudioBuffer` the conversion needs, so the helpers are testable outside a browser. */
export interface DecodedAudio {
  length: number
  duration: number
  sampleRate: number
  numberOfChannels: number
  getChannelData(channel: number): Float32Array
}

export function stripExtension(name: string): string {
  return name.replace(/\.[^.]+$/, '')
}

/**
 * Resolve what gets POSTed for a recording: the original file when it fits the
 * hosted limit, otherwise a browser-converted mono WAV / Ogg Vorbis upload.
 * The original file is always kept in the browser for playback.
 */
export async function resolveUpload(
  file: File,
  onProgress?: (message: string) => void,
): Promise<PreparedAudio> {
  if (file.size <= WEB_MAX_UPLOAD_BYTES) {
    return { blob: file, filename: file.name, mode: 'original' }
  }
  return prepareAudioForWebUpload(file, onProgress)
}

export function downmixMono(buffer: DecodedAudio): Float32Array {
  const n = buffer.length
  const mono = new Float32Array(n)
  if (buffer.numberOfChannels === 1) {
    mono.set(buffer.getChannelData(0))
    return mono
  }
  const channels: Float32Array[] = []
  for (let c = 0; c < buffer.numberOfChannels; c++) channels.push(buffer.getChannelData(c))
  // Stereo -> mono is a plain average in FFmpeg (measured against
  // `extract_audio`), the same as librosa's — not the 1/√2 of the cinema
  // downmix formula. Surround layouts, rare for recordings, are averaged too,
  // which only approximates FFmpeg's matrix for them.
  const scale = 1 / channels.length
  for (let i = 0; i < n; i++) {
    let sum = 0
    for (const ch of channels) sum += ch[i]
    mono[i] = sum * scale
  }
  return mono
}

export function floatToPcm16(samples: Float32Array): Int16Array {
  const out = new Int16Array(samples.length)
  for (let i = 0; i < samples.length; i++) {
    const v = Math.round(samples[i] * 32768)
    out[i] = v > 32767 ? 32767 : v < -32768 ? -32768 : v
  }
  return out
}

export function wavBlob(pcm: Int16Array, sampleRate: number): Blob {
  const header = new ArrayBuffer(44)
  const view = new DataView(header)
  const writeStr = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i++) view.setUint8(offset + i, text.charCodeAt(i))
  }
  const byteRate = sampleRate * 2
  const dataLen = pcm.length * 2
  writeStr(0, 'RIFF')
  view.setUint32(4, 36 + dataLen, true)
  writeStr(8, 'WAVE')
  writeStr(12, 'fmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true) // PCM
  view.setUint16(22, 1, true) // mono
  view.setUint32(24, sampleRate, true)
  view.setUint32(28, byteRate, true)
  view.setUint16(32, 2, true) // block align
  view.setUint16(34, 16, true) // bits per sample
  writeStr(36, 'data')
  view.setUint32(40, dataLen, true)
  return new Blob([header, pcm.buffer as ArrayBuffer], { type: 'audio/wav' })
}

async function decode(file: File): Promise<DecodedAudio> {
  const bytes = new Uint8Array(await file.arrayBuffer())
  const native = nativeSampleRate(bytes)
  let ctx: OfflineAudioContext
  try {
    // Must run at the file's own rate: decodeAudioData converts to the context rate.
    ctx = new OfflineAudioContext(1, 1, native ?? FALLBACK_DECODE_RATE)
  } catch {
    // The rate is outside what this browser accepts for a context.
    ctx = new OfflineAudioContext(1, 1, FALLBACK_DECODE_RATE)
  }
  try {
    return await ctx.decodeAudioData(bytes.buffer as ArrayBuffer)
  } catch {
    throw new Error(
      `This browser could not decode "${file.name}". Convert it to WAV, MP3 or M4A first, or use the desktop app.`,
    )
  }
}

export async function encodeOgg(mono: Float32Array, sampleRate: number, quality: number): Promise<Uint8Array> {
  const [{ createEncoder }, wasm] = await Promise.all([import('wasm-media-encoders'), loadOggWasm()])
  const encoder = await createEncoder('audio/ogg', wasm)
  encoder.configure({ channels: 1, sampleRate, vbrQuality: quality })
  const chunks: Uint8Array[] = []
  const block = 65536
  for (let start = 0; start < mono.length; start += block) {
    // The encoder owns its output buffer; copy every chunk before the next call.
    chunks.push(encoder.encode([mono.subarray(start, start + block)]).slice())
  }
  chunks.push(encoder.finalize().slice())
  const total = chunks.reduce((n, c) => n + c.length, 0)
  const out = new Uint8Array(total)
  let offset = 0
  for (const c of chunks) {
    out.set(c, offset)
    offset += c.length
  }
  return out
}

/**
 * Convert a file that does not fit the hosted upload limit into a mono WAV or Ogg Vorbis upload.
 */
export async function prepareAudioForWebUpload(
  file: File,
  onProgress?: (message: string) => void,
): Promise<PreparedAudio> {
  if (file.size > WEB_MAX_SOURCE_BYTES) {
    throw new Error(
      `"${file.name}" is too large to convert in the browser (${(file.size / 1048576).toFixed(0)} MB). ` +
        'Trim the clip or use the desktop app for files up to 500 MB.',
    )
  }
  onProgress?.('Decoding audio…')
  const buffer = await decode(file)
  const sampleRate = buffer.sampleRate
  const duration = buffer.duration
  if (duration > WEB_MAX_AUDIO_SECONDS + 1) {
    throw new Error(
      `"${file.name}" is ${Math.round(duration / 60)} minutes long; the hosted web version analyzes clips up to ` +
        `${WEB_MAX_AUDIO_SECONDS / 60} minutes. Trim a passage or use the desktop app.`,
    )
  }
  if (duration < 0.25) {
    throw new Error('Audio is shorter than 0.25 seconds — please upload a longer musical passage.')
  }
  onProgress?.('Converting for upload…')
  const mono = downmixMono(buffer)
  for (let i = 0; i < mono.length; i++) {
    if (mono[i] > 1) mono[i] = 1
    else if (mono[i] < -1) mono[i] = -1
  }
  const base = stripExtension(file.name) || 'recording'
  const budget = WEB_MAX_UPLOAD_BYTES - MULTIPART_HEADROOM

  // Lossless: a mono 16-bit WAV at the native rate (what FFmpeg would write for -ac 1).
  if (mono.length * 2 + 44 <= budget) {
    const pcm = floatToPcm16(mono)
    return { blob: wavBlob(pcm, sampleRate), filename: `${base}.wav`, mode: 'wav' }
  }

  // Lossy: Ogg Vorbis at the native rate, lowering quality until it fits.
  for (const quality of OGG_QUALITIES) {
    const ogg = await encodeOgg(mono, sampleRate, quality)
    if (ogg.length <= budget) {
      return { blob: new Blob([ogg.buffer as ArrayBuffer], { type: 'audio/ogg' }), filename: `${base}.ogg`, mode: 'ogg' }
    }
  }
  throw new Error(
    `"${file.name}" could not be compressed below the hosted upload limit. Trim the clip or use the desktop app.`,
  )
}
