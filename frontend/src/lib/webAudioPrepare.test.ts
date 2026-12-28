import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nativeSampleRate } from './audioContainerInfo'

// The real libvorbis module, read from disk instead of fetched from a URL.
vi.mock('./oggWasm', async () => {
  const { readFileSync } = await import('node:fs')
  const { fileURLToPath } = await import('node:url')
  const buf = readFileSync(fileURLToPath(new URL('../../node_modules/wasm-media-encoders/wasm/ogg.wasm', import.meta.url)))
  return { loadOggWasm: async () => buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength) }
})

import {
  FALLBACK_DECODE_RATE,
  WEB_MAX_AUDIO_SECONDS,
  WEB_MAX_UPLOAD_BYTES,
  type DecodedAudio,
  downmixMono,
  encodeOgg,
  floatToPcm16,
  prepareAudioForWebUpload,
  resolveUpload,
  stripExtension,
  wavBlob,
} from './webAudioPrepare'

// ---- helpers ---------------------------------------------------------------------

/** 16-bit PCM WAV bytes: the shape the converter writes, and the easiest input to build. */
function pcmWav(sampleRate: number, channels: Float32Array[]): Uint8Array<ArrayBuffer> {
  const frames = channels[0].length
  const bytes = new Uint8Array(44 + frames * channels.length * 2)
  const view = new DataView(bytes.buffer)
  const text = (offset: number, value: string) => {
    for (let i = 0; i < value.length; i++) view.setUint8(offset + i, value.charCodeAt(i))
  }
  text(0, 'RIFF')
  view.setUint32(4, bytes.length - 8, true)
  text(8, 'WAVE')
  text(12, 'fmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true)
  view.setUint16(22, channels.length, true)
  view.setUint32(24, sampleRate, true)
  view.setUint32(28, sampleRate * channels.length * 2, true)
  view.setUint16(32, channels.length * 2, true)
  view.setUint16(34, 16, true)
  text(36, 'data')
  view.setUint32(40, frames * channels.length * 2, true)
  const pcm = channels.map(floatToPcm16)
  let offset = 44
  for (let i = 0; i < frames; i++) {
    for (let c = 0; c < channels.length; c++) {
      view.setInt16(offset, pcm[c][i], true)
      offset += 2
    }
  }
  return bytes
}

function decoded(sampleRate: number, channels: Float32Array[]): DecodedAudio {
  return {
    length: channels[0].length,
    duration: channels[0].length / sampleRate,
    sampleRate,
    numberOfChannels: channels.length,
    getChannelData: (c: number) => channels[c],
  }
}

/** Stands in for the browser's decoder: reads the PCM and reports it at the context rate. */
function decodePcmWav(buffer: ArrayBuffer, contextRate: number): DecodedAudio {
  const view = new DataView(buffer)
  const tag = (offset: number) => String.fromCharCode(...new Uint8Array(buffer, offset, 4))
  if (tag(8) !== 'WAVE') throw new Error('not a WAV') // the RIFF tag may be deliberately broken
  const channels = view.getUint16(22, true)
  const sampleRate = view.getUint32(24, true)
  const frames = view.getUint32(40, true) / (2 * channels)
  const data = Array.from({ length: channels }, (_, c) => {
    const out = new Float32Array(frames)
    for (let i = 0; i < frames; i++) out[i] = view.getInt16(44 + (i * channels + c) * 2, true) / 32768
    return out
  })
  if (sampleRate === contextRate) return decoded(sampleRate, data)
  // A real browser resamples to the context rate; nearest-neighbour is enough here.
  const ratio = contextRate / sampleRate
  const resampled = data.map((ch) => {
    const out = new Float32Array(Math.ceil(ch.length * ratio))
    for (let i = 0; i < out.length; i++) out[i] = ch[Math.min(ch.length - 1, Math.floor(i / ratio))]
    return out
  })
  return decoded(contextRate, resampled)
}

const contextRates: number[] = []

class FakeOfflineAudioContext {
  constructor(_channels: number, _length: number, readonly sampleRate: number) {
    contextRates.push(sampleRate)
  }
  decodeAudioData(buffer: ArrayBuffer): Promise<DecodedAudio> {
    return Promise.resolve(decodePcmWav(buffer, this.sampleRate))
  }
}

const sine = (seconds: number, sampleRate: number, gain = 0.5): Float32Array => {
  const out = new Float32Array(Math.round(seconds * sampleRate))
  for (let i = 0; i < out.length; i++) out[i] = gain * Math.sin((2 * Math.PI * 440 * i) / sampleRate)
  return out
}

const blobBytes = async (blob: Blob): Promise<Uint8Array<ArrayBuffer>> => new Uint8Array(await blob.arrayBuffer())

const lastOggGranule = (ogg: Uint8Array): number => {
  let lastPage = -1
  for (let i = 0; i <= ogg.length - 4; i++) {
    if (ogg[i] === 0x4f && ogg[i + 1] === 0x67 && ogg[i + 2] === 0x67 && ogg[i + 3] === 0x53) lastPage = i
  }
  return Number(new DataView(ogg.buffer, ogg.byteOffset).getBigUint64(lastPage + 6, true))
}

describe('pure helpers', () => {
  it('stripExtension removes only the last suffix', () => {
    expect(stripExtension('take.two.wav')).toBe('take.two')
    expect(stripExtension('wav')).toBe('wav')
    expect(stripExtension('a/b/c.MP3')).toBe('a/b/c')
  })

  it('downmixMono averages channels, like FFmpeg -ac 1 for stereo', () => {
    const at48000 = (channels: Float32Array[]) => decoded(48000, channels)
    expect(Array.from(downmixMono(at48000([new Float32Array([0.25, -0.5, 1])])))).toEqual([0.25, -0.5, 1])
    const left = new Float32Array([0.5, 0.2, -1])
    const right = new Float32Array([0.1, -0.4, 1])
    expect(Array.from(downmixMono(at48000([left, right])), (v) => +v.toFixed(6))).toEqual([0.3, -0.1, 0])
    const third = new Float32Array([1, 1, 0.6])
    expect(Array.from(downmixMono(at48000([left, right, third])), (v) => +v.toFixed(6))).toEqual([0.533333, 0.266667, 0.2])
  })

  it('floatToPcm16 rounds and clips to the 16-bit range', () => {
    expect(Array.from(floatToPcm16(new Float32Array([0, 1, -1, 0.5, 1.5, -1.5, 1 / 32768])))).toEqual([
      0, 32767, -32768, 16384, 32767, -32768, 1,
    ])
  })

  it('wavBlob writes a mono 16-bit PCM header followed by the samples', async () => {
    const bytes = await blobBytes(wavBlob(new Int16Array([0, -32768, 32767]), 48000))
    const view = new DataView(bytes.buffer)
    expect(String.fromCharCode(...bytes.slice(0, 4))).toBe('RIFF')
    expect(String.fromCharCode(...bytes.slice(8, 12))).toBe('WAVE')
    expect(view.getUint32(4, true)).toBe(36 + 6)
    expect(view.getUint16(20, true)).toBe(1)
    expect(view.getUint16(22, true)).toBe(1)
    expect(view.getUint32(24, true)).toBe(48000)
    expect(view.getUint32(28, true)).toBe(96000)
    expect(view.getUint16(34, true)).toBe(16)
    expect(view.getUint32(40, true)).toBe(6)
    expect(Array.from(new Int16Array(bytes.buffer, 44, 3))).toEqual([0, -32768, 32767])
    // What the converter writes is itself readable by the header parser.
    expect(nativeSampleRate(bytes)).toBe(48000)
  })
})

describe('encodeOgg (real libvorbis wasm)', () => {
  it('produces an Ogg Vorbis stream carrying the configured rate and channel count', async () => {
    const ogg = await encodeOgg(sine(2, 44100), 44100, 3)
    expect(String.fromCharCode(...ogg.slice(0, 4))).toBe('OggS')
    // The identification packet follows the first page header and its segment table.
    const packet = 27 + ogg[26]
    expect(ogg[packet]).toBe(1)
    expect(String.fromCharCode(...ogg.slice(packet + 1, packet + 7))).toBe('vorbis')
    expect(ogg[packet + 11]).toBe(1)
    expect(nativeSampleRate(ogg)).toBe(44100)
    expect(ogg.length).toBeGreaterThan(1000)
    expect(ogg.length).toBeLessThan(44100 * 2 * 2 * 0.25)
  })

  it('keeps every sample across 65536-sample blocks', async () => {
    // 3 seconds at 44.1 kHz spans two blocks; the final page's granule position
    // is the number of samples libvorbis encoded in total.
    expect(lastOggGranule(await encodeOgg(sine(3, 44100), 44100, 1))).toBe(3 * 44100)
  })
})

describe('hosted upload preparation (fake decodeAudioData)', () => {
  beforeEach(() => {
    contextRates.length = 0
    vi.stubGlobal('OfflineAudioContext', FakeOfflineAudioContext)
  })
  afterEach(() => vi.unstubAllGlobals())

  it('uploads a file that fits untouched, without decoding it', async () => {
    const file = new File([pcmWav(44100, [sine(1, 44100)])], 'short.wav')
    expect(await resolveUpload(file)).toEqual({ blob: file, filename: 'short.wav', mode: 'original' })
    expect(contextRates).toEqual([])
  })

  it('opens the decoding context at the native rate and sends a lossless mono WAV when it fits', async () => {
    const left = sine(24, 48000, 0.8)
    const right = sine(24, 48000, 0.2)
    const file = new File([pcmWav(48000, [left, right])], 'duet 48k.WAV')
    expect(file.size).toBeGreaterThan(WEB_MAX_UPLOAD_BYTES)
    const result = await prepareAudioForWebUpload(file)
    expect(contextRates).toEqual([48000])
    expect(result).toMatchObject({ mode: 'wav', filename: 'duet 48k.wav' })
    expect(result.blob.size).toBeLessThan(WEB_MAX_UPLOAD_BYTES)
    const bytes = await blobBytes(result.blob)
    expect(nativeSampleRate(bytes)).toBe(48000)
    const mono = decodePcmWav(bytes.buffer, 48000)
    expect(mono.numberOfChannels).toBe(1)
    expect(mono.length).toBe(24 * 48000)
    for (const i of [0, 1, 1000, 200000, mono.length - 1]) {
      expect(mono.getChannelData(0)[i]).toBeCloseTo((left[i] + right[i]) / 2, 4)
    }
  })

  it('falls back to Ogg Vorbis at the native rate when the lossless WAV would not fit', async () => {
    const file = new File([pcmWav(44100, [sine(51, 44100)])], 'long take.wav')
    expect(file.size).toBeGreaterThan(WEB_MAX_UPLOAD_BYTES)
    const result = await prepareAudioForWebUpload(file)
    expect(contextRates).toEqual([44100])
    expect(result).toMatchObject({ mode: 'ogg', filename: 'long take.ogg' })
    expect(result.blob.size).toBeLessThan(WEB_MAX_UPLOAD_BYTES)
    const ogg = await blobBytes(result.blob)
    expect(nativeSampleRate(ogg)).toBe(44100)
    expect(lastOggGranule(ogg)).toBe(51 * 44100)
  })

  it('decodes at the fallback rate when the container header is unrecognised', async () => {
    const bytes = pcmWav(32000, [new Float32Array(51 * 32000)]) // silence: no stray MP3 sync to find
    bytes.set([0x13, 0x37, 0x00, 0x00], 0)
    expect(nativeSampleRate(bytes)).toBeNull()
    const result = await prepareAudioForWebUpload(new File([bytes], 'mystery.wav'))
    expect(contextRates).toEqual([FALLBACK_DECODE_RATE])
    expect(result.mode).toBe('ogg')
  })

  it('rejects clips longer than the hosted limit and audio that is too short', async () => {
    await expect(
      prepareAudioForWebUpload(new File([pcmWav(8000, [sine(WEB_MAX_AUDIO_SECONDS + 5, 8000)])], 'long.wav')),
    ).rejects.toThrow(/minutes long/)
    await expect(prepareAudioForWebUpload(new File([pcmWav(8000, [sine(0.1, 8000)])], 'tiny.wav'))).rejects.toThrow(
      /shorter than 0.25 seconds/,
    )
  })

  it('rejects sources too large to decode before reading the audio', async () => {
    const huge = {
      name: 'album.wav',
      size: 201 * 1024 * 1024,
      arrayBuffer: async () => {
        throw new Error('must not read')
      },
    } as unknown as File
    await expect(prepareAudioForWebUpload(huge)).rejects.toThrow(/too large to convert/)
    expect(contextRates).toEqual([])
  })
})
