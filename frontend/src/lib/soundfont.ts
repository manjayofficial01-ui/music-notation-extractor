/**
 * SoundFont asset manager.
 *
 * - Fetches the bundled GeneralUser GS soundfont from `/soundfonts/GeneralUser-GS.sf2`
 *   with byte-level progress reporting (so the 32 MB first load is transparent).
 *   In the Anna bundle the 32 MB file is split into small `.partN` chunks to stay
 *   under the per-file bundle cap, then reassembled in memory before parsing.
 * - Caches the ArrayBuffer once per session and shares it between live players,
 *   audition previews and offline WAV export (each worklet gets a copied slice
 *   transferred via postMessage so the shared cache is never detached).
 * - Supports optional user-supplied SF2 soundfonts for the current session
 *   (useful if a user prefers another instrument library, or wants full provenance
 *   control over samples for commercial releases).
 */

import { ASSET_BASE, DEFAULT_SOUNDFONT_CHUNKS } from './runtime'

export const DEFAULT_SOUNDFONT_URL = `${ASSET_BASE}soundfonts/GeneralUser-GS.sf2`
export const DEFAULT_SOUNDFONT_NAME = 'GeneralUser GS'

export function defaultSoundfontUrls(): string[] {
  return DEFAULT_SOUNDFONT_CHUNKS > 0
    ? Array.from({ length: DEFAULT_SOUNDFONT_CHUNKS }, (_, i) => `${ASSET_BASE}soundfonts/GeneralUser-GS.sf2.part${i}`)
    : [DEFAULT_SOUNDFONT_URL]
}

export interface SoundfontState {
  status: 'idle' | 'loading' | 'ready' | 'error'
  /** 0..1 download/load progress. */
  progress: number
  name: string
  custom: boolean
  bytes: number
  presets?: number
  error?: string
}

type Listener = (state: SoundfontState) => void

let customBank: { name: string; buffer: ArrayBuffer } | null = null
let defaultBufferPromise: Promise<ArrayBuffer> | null = null
let state: SoundfontState = {
  status: 'idle',
  progress: 0,
  name: DEFAULT_SOUNDFONT_NAME,
  custom: false,
  bytes: 0,
}
const listeners = new Set<Listener>()

function emit(next: Partial<SoundfontState>): void {
  state = { ...state, ...next }
  for (const l of listeners) {
    try {
      l(state)
    } catch {
      // Listener errors must never break audio loading.
    }
  }
}

export function getSoundfontState(): SoundfontState {
  return state
}

export function subscribeSoundfont(listener: Listener): () => void {
  listeners.add(listener)
  listener(state)
  return () => {
    listeners.delete(listener)
  }
}

export function hasCustomSoundfont(): boolean {
  return customBank !== null
}

function fetchBufferWithProgress(url: string): Promise<ArrayBuffer> {
  return fetch(url, { cache: 'force-cache' }).then(async (resp) => {
    if (!resp.ok) throw new Error(`Could not load SoundFont (${resp.status} ${resp.statusText})`)
    const total = Number(resp.headers.get('Content-Length') || 0)
    if (!resp.body) {
      const buf = await resp.arrayBuffer()
      emit({ progress: 1, bytes: buf.byteLength })
      return buf
    }
    const reader = resp.body.getReader()
    const chunks: Uint8Array[] = []
    let received = 0
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      if (value) {
        chunks.push(value)
        received += value.byteLength
        emit({ progress: total > 0 ? Math.min(0.95, received / total) : 0.5, bytes: received })
      }
    }
    const out = new Uint8Array(received)
    let offset = 0
    for (const c of chunks) {
      out.set(c, offset)
      offset += c.byteLength
    }
    emit({ progress: 1, bytes: received })
    return out.buffer
  })
}

async function fetchChunkedSoundfont(urls: string[]): Promise<ArrayBuffer> {
  const parts: Uint8Array[] = []
  let received = 0
  for (let i = 0; i < urls.length; i++) {
    const resp = await fetch(urls[i], { cache: 'force-cache' })
    if (!resp.ok) throw new Error(`Could not load SoundFont part ${i + 1}/${urls.length} (${resp.status} ${resp.statusText})`)
    const part = new Uint8Array(await resp.arrayBuffer())
    parts.push(part)
    received += part.byteLength
    emit({ progress: Math.min(0.95, (i + 1) / urls.length), bytes: received })
  }
  const out = new Uint8Array(received)
  let offset = 0
  for (const part of parts) {
    out.set(part, offset)
    offset += part.byteLength
  }
  emit({ progress: 1, bytes: received })
  return out.buffer
}

export function ensureDefaultSoundfont(): Promise<ArrayBuffer> {
  if (!defaultBufferPromise) {
    const urls = defaultSoundfontUrls()
    defaultBufferPromise = (urls.length === 1
      ? fetchBufferWithProgress(urls[0])
      : fetchChunkedSoundfont(urls)
    ).catch((err: Error) => {
      defaultBufferPromise = null
      throw err
    })
  }
  return defaultBufferPromise
}

export interface ActiveSoundfont {
  name: string
  buffer: ArrayBuffer
  custom: boolean
}

export async function getActiveSoundfontBuffer(): Promise<ActiveSoundfont> {
  if (customBank) {
    emit({ status: 'ready', name: customBank.name, custom: true, bytes: customBank.buffer.byteLength, progress: 1, error: undefined })
    return { name: customBank.name, buffer: customBank.buffer, custom: true }
  }
  emit({ status: 'loading', name: DEFAULT_SOUNDFONT_NAME, custom: false, error: undefined })
  try {
    const buffer = await ensureDefaultSoundfont()
    if (!customBank) {
      emit({ status: 'ready', name: DEFAULT_SOUNDFONT_NAME, custom: false, bytes: buffer.byteLength, progress: 1, error: undefined })
    }
    return { name: DEFAULT_SOUNDFONT_NAME, buffer, custom: false }
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err)
    emit({ status: 'error', error: message })
    throw err
  }
}

export function setCustomSoundfont(name: string, buffer: ArrayBuffer): void {
  if (!buffer || buffer.byteLength < 64) {
    throw new Error('That file does not look like a valid SoundFont (.sf2) file.')
  }
  customBank = { name, buffer }
  emit({ status: 'ready', name, custom: true, bytes: buffer.byteLength, progress: 1, error: undefined })
}

export function useDefaultSoundfont(): void {
  customBank = null
  if (defaultBufferPromise) {
    emit({ status: 'ready', name: DEFAULT_SOUNDFONT_NAME, custom: false, progress: 1, error: undefined })
  } else {
    emit({ status: 'idle', name: DEFAULT_SOUNDFONT_NAME, custom: false, progress: 0, error: undefined })
  }
}

/** Copy a cached ArrayBuffer into a fresh transferable ArrayBuffer. */
export function transferableCopy(buffer: ArrayBuffer): ArrayBuffer {
  return buffer.slice(0)
}
