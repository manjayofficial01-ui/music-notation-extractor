/**
 * Thin SoundFont 2 synthesis wrapper around `SpessaSynthProcessor`.
 *
 * Shared verbatim between:
 *  - the real-time AudioWorklet processor (live score playback), and
 *  - the offline pure-JS PCM renderer (WAV audio export).
 *
 * Using direct `noteOn` / `noteOff` / `controllerChange` / `programChange`
 * methods (never the library's internal `{ time }` message queue) guarantees
 * that clearing our external queue plus calling `stopAll` / `panic` stops
 * exactly the intended notes with zero ghost events.
 */

import { SoundBankLoader, SpessaSynthProcessor, type BasicSoundBank, type MIDIController } from 'spessasynth_core'
import type { ChannelSetup, PlannedEvent } from './performance'

export const MAX_QUANTUM = 128

export function parseSoundBankBuffer(buffer: ArrayBuffer): BasicSoundBank {
  // SoundBankLoader reads via DataView/Uint8Array without mutating the buffer.
  return SoundBankLoader.fromArrayBuffer(buffer)
}

export class Sf2Engine {
  readonly processor: SpessaSynthProcessor
  readonly sampleRate: number
  private bankLoaded = false

  constructor(sampleRate: number) {
    this.sampleRate = sampleRate
    this.processor = new SpessaSynthProcessor(sampleRate, {
      maxBufferSize: MAX_QUANTUM,
      effectsEnabled: true,
      // Batch note events ourselves; avoids per-note event allocation overhead.
      eventsEnabled: false,
      decodedSampleBudget: 512 * 1024 * 1024,
    })
    // Keep effects musical and airy by default; GeneralUser GS relies on SF2 modulators.
    this.processor.setSystemParameter('reverbGain', 0.32)
    this.processor.setSystemParameter('chorusGain', 0.12)
    this.processor.setSystemParameter('gain', 1.0)
    this.processor.setSystemParameter('voiceCap', 180)
  }

  get isBankLoaded(): boolean {
    return this.bankLoaded
  }

  loadBankFromBuffer(buffer: ArrayBuffer): { presets: number; ms: number } {
    // Use Date.now() rather than performance.now(): `performance` is not defined
    // in Chromium's AudioWorkletGlobalScope.
    const t0 = Date.now()
    const bank = parseSoundBankBuffer(buffer)
    this.processor.soundBankManager.addSoundBank(bank, 'main', 0, true)
    this.bankLoaded = true
    return { presets: bank.presets.length, ms: Math.round(Date.now() - t0) }
  }

  setEffects(reverbGain: number, chorusGain: number): void {
    const r = Math.max(0, Math.min(2, Number.isFinite(reverbGain) ? reverbGain : 0.32))
    const c = Math.max(0, Math.min(2, Number.isFinite(chorusGain) ? chorusGain : 0.12))
    this.processor.setSystemParameter('reverbGain', r)
    this.processor.setSystemParameter('chorusGain', c)
  }

  applySetup(setup: ChannelSetup[]): void {
    for (const s of setup) {
      const ch = s.channel
      if (s.program !== undefined && ch !== 9) {
        this.processor.programChange(ch, s.program & 0x7f)
      }
      this.cc(ch, 7, s.volume)
      this.cc(ch, 10, s.pan)
      this.cc(ch, 91, s.reverbSend)
      this.cc(ch, 93, s.chorusSend)
      this.cc(ch, 11, s.expression)
    }
  }

  execute(ev: PlannedEvent): void {
    switch (ev.kind) {
      case 'noteOn':
        this.processor.noteOn(ev.channel, ev.a, Math.max(1, Math.min(127, ev.b)))
        break
      case 'noteOff':
        this.processor.noteOff(ev.channel, ev.a)
        break
      case 'cc':
        this.cc(ev.channel, ev.a, ev.b)
        break
      case 'program':
        if (ev.channel !== 9) this.processor.programChange(ev.channel, ev.a & 0x7f)
        break
    }
  }

  /** Graceful release: pedal up + stopAll(false) so natural release envelopes ring out. */
  releaseAll(): void {
    for (let ch = 0; ch < 16; ch++) {
      this.cc(ch, 64, 0)
    }
    this.processor.stopAll(false)
  }

  /** Immediate voice kill (used after short anti-click fade-out). */
  panic(): void {
    for (let ch = 0; ch < 16; ch++) {
      this.cc(ch, 64, 0)
      this.cc(ch, 123, 0) // all notes off
      this.cc(ch, 120, 0) // all sound off
    }
    this.processor.stopAll(true)
  }

  /** Render `sampleCount` (<= 128) stereo samples, adding into pre-zeroed buffers. */
  render(left: Float32Array, right: Float32Array, startIndex = 0, sampleCount = 128): void {
    left.fill(0, startIndex, startIndex + sampleCount)
    right.fill(0, startIndex, startIndex + sampleCount)
    this.processor.process(left, right, startIndex, sampleCount)
  }

  private cc(channel: number, controller: number, value: number): void {
    this.processor.controllerChange(
      channel,
      Math.max(0, Math.min(127, Math.round(controller))) as MIDIController,
      Math.max(0, Math.min(127, Math.round(value))),
    )
  }
}
