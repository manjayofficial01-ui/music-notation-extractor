/**
 * music-notation-extractor SoundFont playback AudioWorklet processor.
 *
 * Owns its own sorted event queue and executes MIDI events directly on
 * `SpessaSynthProcessor`. Unlike generic wrappers that push `{ time }` messages
 * into the synth's internal queue (which `stopAll` never flushes), clearing this
 * queue on pause/stop/seek/loop/rate-change is **atomic**: no ghost notes can
 * fire after transport commands. A short linear fade-out protects hard stops
 * from clicks while `pause` lets sampled releases and reverb tails ring out.
 */

import { Sf2Engine } from '../src/lib/sf2Engine'
import type { ChannelSetup, PlannedEvent } from '../src/lib/performance'

declare const sampleRate: number
declare const currentTime: number
declare class AudioWorkletProcessor {
  readonly port: MessagePort
  constructor()
  process(inputs: Float32Array[][], outputs: Float32Array[][], parameters: Record<string, Float32Array>): boolean
}
declare function registerProcessor(name: string, ctor: new () => AudioWorkletProcessor): void

interface QueuedItem {
  time: number
  order: number
  seq: number
  ev: PlannedEvent
}

type IncomingMessage =
  | { type: 'loadBank'; buffer: ArrayBuffer }
  | { type: 'schedule'; events: PlannedEvent[] }
  | { type: 'setupChannels'; setup: ChannelSetup[] }
  | { type: 'clear'; mode: 'release' | 'hard' }
  | { type: 'params'; reverbGain?: number; chorusGain?: number }
  | { type: 'panic' }

const QUANTUM_SEC = 128 / sampleRate

class ScorePlaybackProcessor extends AudioWorkletProcessor {
  private engine: Sf2Engine
  private queue: QueuedItem[] = []
  private head = 0
  private dirtySort = false
  private enqueueSeq = 0

  private gainCurrent = 1
  private gainTarget = 1
  private hardStopAfterFade = false

  private reverbGain = 0.3
  private chorusGain = 0.12

  private activePitchRef = new Map<string, { pitch: number; noteId?: string }>()
  private activePitchesDirty = false

  constructor() {
    super()
    this.engine = new Sf2Engine(sampleRate)
    this.port.onmessage = (event: MessageEvent<IncomingMessage>) => {
      try {
        this.handleMessage(event.data)
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err)
        this.port.postMessage({ type: 'error', message })
      }
    }
  }

  private handleMessage(msg: IncomingMessage): void {
    switch (msg.type) {
      case 'loadBank': {
        this.queue = []
        this.head = 0
        this.engine.panic()
        this.activePitchRef.clear()
        this.activePitchesDirty = true
        const info = this.engine.loadBankFromBuffer(msg.buffer)
        this.engine.setEffects(this.reverbGain, this.chorusGain)
        this.port.postMessage({ type: 'bankLoaded', presets: info.presets, ms: info.ms })
        break
      }
      case 'schedule': {
        if (!msg.events || msg.events.length === 0) return
        for (const ev of msg.events) {
          this.queue.push({ time: ev.time, order: ev.order, seq: this.enqueueSeq++, ev })
        }
        this.dirtySort = true
        if (this.gainTarget < 1) {
          this.gainTarget = 1
          this.hardStopAfterFade = false
        }
        break
      }
      case 'setupChannels': {
        if (this.gainTarget < 1 && !this.hardStopAfterFade) {
          this.gainTarget = 1
        }
        this.engine.applySetup(msg.setup || [])
        break
      }
      case 'clear': {
        // Atomically drop every future event first.
        this.queue = []
        this.head = 0
        this.dirtySort = false
        if (msg.mode === 'release') {
          this.hardStopAfterFade = false
          this.gainTarget = 1
          this.gainCurrent = 1
          this.engine.releaseAll()
          // Pedal/notes are releasing; clear UI highlight immediately.
          this.activePitchRef.clear()
          this.activePitchesDirty = true
        } else {
          // 14 ms fade-out then panic -> no click, no bleed into new seek position.
          this.gainTarget = 0
          this.hardStopAfterFade = true
          this.activePitchRef.clear()
          this.activePitchesDirty = true
        }
        break
      }
      case 'params': {
        if (typeof msg.reverbGain === 'number') this.reverbGain = msg.reverbGain
        if (typeof msg.chorusGain === 'number') this.chorusGain = msg.chorusGain
        this.engine.setEffects(this.reverbGain, this.chorusGain)
        break
      }
      case 'panic': {
        this.queue = []
        this.head = 0
        this.gainCurrent = 1
        this.gainTarget = 1
        this.hardStopAfterFade = false
        this.engine.panic()
        this.activePitchRef.clear()
        this.activePitchesDirty = true
        break
      }
    }
  }

  private drainDue(now: number): void {
    if (this.head >= this.queue.length) {
      if (this.head > 0) {
        this.queue = []
        this.head = 0
      }
      return
    }
    if (this.dirtySort) {
      const remaining = this.queue.slice(this.head)
      remaining.sort((a, b) => (a.time !== b.time ? a.time - b.time : a.order !== b.order ? a.order - b.order : a.seq - b.seq))
      this.queue = remaining
      this.head = 0
      this.dirtySort = false
    }
    // Events whose timestamp falls inside this quantum (<= now + one quantum) are
    // triggered at the quantum boundary (2.6 ms grid at 48 kHz), never early by more
    // than a couple of milliseconds.
    const horizon = now + QUANTUM_SEC * 0.5
    let i = this.head
    const notifications: { kind: 'on' | 'off'; pitch: number; noteId?: string; channel: number }[] = []
    while (i < this.queue.length && this.queue[i].time <= horizon) {
      const item = this.queue[i]
      // Skip events that belong to a future re-start (never drop only because faded out).
      this.engine.execute(item.ev)
      if (item.ev.kind === 'noteOn') {
        const id = `${item.ev.channel}:${item.ev.a}`
        this.activePitchRef.set(id, { pitch: item.ev.a, noteId: item.ev.noteId })
        this.activePitchesDirty = true
        notifications.push({ kind: 'on', pitch: item.ev.a, noteId: item.ev.noteId, channel: item.ev.channel })
      } else if (item.ev.kind === 'noteOff') {
        const id = `${item.ev.channel}:${item.ev.a}`
        this.activePitchRef.delete(id)
        this.activePitchesDirty = true
        notifications.push({ kind: 'off', pitch: item.ev.a, noteId: item.ev.noteId, channel: item.ev.channel })
      }
      i++
    }
    this.head = i
    if (this.head > 2048 && this.head >= this.queue.length / 2) {
      this.queue = this.queue.slice(this.head)
      this.head = 0
    }
    if (notifications.length > 0) {
      this.port.postMessage({ type: 'noteActivity', events: notifications })
    }
  }

  process(_inputs: Float32Array[][], outputs: Float32Array[][]): boolean {
    const out = outputs[0]
    if (!out || out.length === 0) return true
    const left = out[0]
    const right = out[1] || out[0]
    const len = left.length
    const now = currentTime

    this.drainDue(now)

    // Fast path when fully faded in.
    if (this.gainCurrent === 1 && this.gainTarget === 1) {
      this.engine.render(left, right, 0, Math.min(128, len))
      if (len > 128) {
        // Defensive: AudioWorklet normally renders in 128-sample quanta.
        const tail = new Float32Array(len)
        const tailR = new Float32Array(len)
        this.engine.render(tail, tailR, 0, len)
        for (let i = 0; i < len; i++) {
          left[i] += tail[i]
          right[i] += tailR[i]
        }
      }
      if (this.activePitchesDirty) {
        this.activePitchesDirty = false
        this.port.postMessage({ type: 'activePitches', pitches: this.currentPitches() })
      }
      return true
    }

    // Fading: render into temp buffers so we never read un-zeroed output memory.
    const lBuf = new Float32Array(len)
    const rBuf = new Float32Array(len)
    this.engine.render(lBuf, rBuf, 0, Math.min(128, len))
    const fadeSamples = Math.max(1, 0.014 * sampleRate)
    const step = 1 / fadeSamples
    for (let i = 0; i < len; i++) {
      if (this.gainCurrent < this.gainTarget) {
        this.gainCurrent = Math.min(this.gainTarget, this.gainCurrent + step)
      } else if (this.gainCurrent > this.gainTarget) {
        this.gainCurrent = Math.max(this.gainTarget, this.gainCurrent - step)
      }
      left[i] = lBuf[i] * this.gainCurrent
      right[i] = rBuf[i] * this.gainCurrent
    }

    if (this.hardStopAfterFade && this.gainCurrent <= 0.00001) {
      this.engine.panic()
      this.hardStopAfterFade = false
    }
    if (this.activePitchesDirty) {
      this.activePitchesDirty = false
      this.port.postMessage({ type: 'activePitches', pitches: this.currentPitches() })
    }
    return true
  }

  private currentPitches(): number[] {
    const set = new Set<number>()
    for (const v of this.activePitchRef.values()) set.add(v.pitch)
    return Array.from(set).sort((a, b) => a - b)
  }
}

registerProcessor('score-scribe-sf2', ScorePlaybackProcessor)
