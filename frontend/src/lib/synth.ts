/**
 * Natural score playback engine.
 *
 * Primary path: SoundFont 2 sampled instruments (bundled GeneralUser GS, or a
 * user-selected SF2) rendered by `spessasynth_core` inside a dedicated
 * AudioWorklet (`public/worklets/score-playback-worklet.js`) with our own
 * clearable event queue and lookahead Web Audio scheduler. Humanization,
 * chord rolls, melody projection, slur legato, sustain pedal and stage panning
 * come from `planPerformance` (`./performance`).
 *
 * If AudioWorklet or the SoundFont cannot be loaded, playback falls back to a
 * warm multi-partial harmonic synthesizer with procedural room reverb (still
 * clearly reported as fallback, never silent).
 */

import {
  DEFAULT_PERFORMANCE_SETTINGS,
  planPerformance,
  type PerformanceMeasureInfo,
  type PerformanceSettings,
  type PerformancePlan,
  type PlannedEvent,
} from './performance'
import { ASSET_BASE } from './runtime'
import { getActiveSoundfontBuffer, transferableCopy } from './soundfont'
import type { Timeline } from '../types'

export interface SynthNote {
  id?: string
  pitch: number
  onset: number
  offset: number
  velocity?: number
  volume?: number
  family?: string
  program?: number
  pan?: number
  part?: string
  partIndex?: number
  instrument?: string
  qOn?: number
  qOff?: number
  beatStrength?: number
  articulations?: string[]
  slurFromPrev?: boolean
  slurToNext?: boolean
  muted?: boolean
}

export interface SynthPlaybackSettings extends PerformanceSettings {
  /** Master output volume 0..1.5 (default 0.85). */
  masterVolume: number
}

export const DEFAULT_SYNTH_SETTINGS: SynthPlaybackSettings = {
  ...DEFAULT_PERFORMANCE_SETTINGS,
  masterVolume: 0.85,
}

const SETTINGS_STORAGE_KEY = 'scorescribe.playback.settings.v1'
let currentSynthSettings: SynthPlaybackSettings | null = null

export function getCurrentSynthSettings(): SynthPlaybackSettings {
  if (!currentSynthSettings) currentSynthSettings = loadSavedSynthSettings()
  return { ...currentSynthSettings }
}

export function loadSavedSynthSettings(): SynthPlaybackSettings {
  try {
    const raw = localStorage.getItem(SETTINGS_STORAGE_KEY)
    if (!raw) return { ...DEFAULT_SYNTH_SETTINGS }
    const parsed = JSON.parse(raw) as Partial<SynthPlaybackSettings>
    return sanitizeSynthSettings({ ...DEFAULT_SYNTH_SETTINGS, ...parsed })
  } catch {
    return { ...DEFAULT_SYNTH_SETTINGS }
  }
}

export function saveSynthSettings(settings: SynthPlaybackSettings): void {
  try {
    localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(settings))
  } catch {
    // Storage disabled/private mode: session-only settings are fine.
  }
}

export function sanitizeSynthSettings(s: SynthPlaybackSettings): SynthPlaybackSettings {
  const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))
  return {
    humanize: clamp(Number.isFinite(s.humanize) ? s.humanize : 0.55, 0, 1),
    reverb: clamp(Number.isFinite(s.reverb) ? s.reverb : 0.3, 0, 1),
    chorus: clamp(Number.isFinite(s.chorus) ? s.chorus : 0.12, 0, 1),
    pedal: s.pedal === 'off' ? 'off' : 'auto',
    stagePan: Boolean(s.stagePan),
    melodyLead: Boolean(s.melodyLead),
    chordRoll: Boolean(s.chordRoll),
    seed: Number.isFinite(s.seed) ? s.seed : DEFAULT_PERFORMANCE_SETTINGS.seed,
    masterVolume: clamp(Number.isFinite(s.masterVolume) ? s.masterVolume : 0.85, 0, 1.5),
  }
}

/** Convert the engine timeline (snake_case) into full playback notes without dropping timbre/phrasing fields. */
export function timelineToSynthNotes(timeline: Timeline): SynthNote[] {
  return timeline.notes
    .filter((n) => !n.muted)
    .map((n) => ({
      id: n.id,
      pitch: n.pitch,
      onset: n.onset_sec,
      offset: n.offset_sec,
      velocity: n.velocity,
      volume: n.volume,
      family: n.family,
      program: n.program,
      pan: n.pan,
      part: n.part,
      partIndex: n.part_index,
      instrument: n.instrument,
      qOn: n.q_on,
      qOff: n.q_off,
      beatStrength: n.beat_strength,
      articulations: n.articulations,
      slurFromPrev: n.slur_from_prev,
      slurToNext: n.slur_to_next,
    }))
}

export type SynthEngineStatus =
  | { mode: 'idle'; label: string }
  | { mode: 'loading'; label: string; progress: number }
  | { mode: 'ready'; label: string; soundfontName: string; presets?: number }
  | { mode: 'fallback'; label: string; reason: string }

export interface ActiveSpan {
  pitch: number
  channel: number
  startScore: number
  endScore: number
  velocity: number
}

function computeActiveSpans(plan: PerformancePlan): ActiveSpan[] {
  const open = new Map<string, { start: number; velocity: number }>()
  const spans: ActiveSpan[] = []
  for (const ev of plan.events) {
    if (ev.kind === 'noteOn') {
      const key = `${ev.channel}:${ev.a}`
      // Close any previous still-open span on same key (defensive).
      const prev = open.get(key)
      if (prev) {
        spans.push({ pitch: ev.a, channel: ev.channel, startScore: prev.start, endScore: ev.time, velocity: prev.velocity })
      }
      open.set(key, { start: ev.time, velocity: ev.b })
    } else if (ev.kind === 'noteOff') {
      const key = `${ev.channel}:${ev.a}`
      const prev = open.get(key)
      if (prev) {
        spans.push({ pitch: ev.a, channel: ev.channel, startScore: prev.start, endScore: ev.time, velocity: prev.velocity })
        open.delete(key)
      }
    }
  }
  for (const [key, prev] of open) {
    const [ch, p] = key.split(':').map(Number)
    spans.push({ pitch: p, channel: ch, startScore: prev.start, endScore: prev.start + 1, velocity: prev.velocity })
  }
  return spans
}

interface FallbackVoice {
  oscs: OscillatorNode[]
  gain: GainNode
  endAt: number
}

const WORKLET_URL = `${ASSET_BASE}worklets/score-playback-worklet.js`
const LOOKAHEAD_SEC = 0.36
const SCHEDULER_INTERVAL_MS = 35

export class SynthPlayer {
  private ctx: AudioContext | null = null
  private master: GainNode | null = null
  private compressor: DynamicsCompressorNode | null = null
  private workletNode: AudioWorkletNode | null = null
  private fallbackReverb: ConvolverNode | null = null
  private fallbackDry: GainNode | null = null

  private initPromise: Promise<boolean> | null = null
  private workletReady = false
  private bankPresets = 0
  private soundfontLabel = ''
  private disposed = false

  private events: SynthNote[] = []
  private duration = 0
  private measures: PerformanceMeasureInfo[] = []
  private settings: SynthPlaybackSettings = loadSavedSynthSettings()
  private plan: PerformancePlan | null = null
  private activeSpans: ActiveSpan[] = []

  private position = 0
  private startOffset = 0
  private startCtxTime = 0
  private rate = 1
  private active = false
  private pendingPlay = false
  private generation = 0
  private timer: number | null = null
  private nextEventIdx = 0
  private status: SynthEngineStatus = { mode: 'idle', label: 'Natural sound' }
  private lastPitchesKey = ''

  onStatusChange?: (status: SynthEngineStatus) => void
  onActivePitches?: (pitches: number[]) => void

  constructor(settings?: Partial<SynthPlaybackSettings>) {
    if (settings) this.settings = sanitizeSynthSettings({ ...this.settings, ...settings })
    currentSynthSettings = { ...this.settings }
  }

  private emitStatus(next: SynthEngineStatus): void {
    this.status = next
    this.onStatusChange?.(next)
  }

  getStatus(): SynthEngineStatus {
    return this.status
  }

  setEvents(events: SynthNote[], duration: number, measures?: PerformanceMeasureInfo[]): void {
    this.events = (events || []).filter((e) => !e.muted)
    this.duration = Math.max(duration || 0, ...this.events.map((e) => e.offset), 0.5)
    if (measures) this.measures = measures
    this.rebuildPlan()
  }

  setMeasures(measures: PerformanceMeasureInfo[]): void {
    this.measures = measures || []
    this.rebuildPlan()
  }

  getSettings(): SynthPlaybackSettings {
    return { ...this.settings }
  }

  setSettings(partial: Partial<SynthPlaybackSettings>): void {
    const prev = this.settings
    const next = sanitizeSynthSettings({ ...prev, ...partial })
    this.settings = next
    currentSynthSettings = { ...next }
    saveSynthSettings(next)

    // Live effects / master volume changes never interrupt playback.
    if (this.master && this.ctx) {
      this.master.gain.setTargetAtTime(next.masterVolume * 0.9, this.ctx.currentTime, 0.03)
    }
    if (this.workletNode && (prev.reverb !== next.reverb || prev.chorus !== next.chorus)) {
      this.workletNode.port.postMessage({ type: 'params', reverbGain: next.reverb, chorusGain: next.chorus })
    }

    const structuralChanged =
      prev.humanize !== next.humanize ||
      prev.pedal !== next.pedal ||
      prev.stagePan !== next.stagePan ||
      prev.melodyLead !== next.melodyLead ||
      prev.chordRoll !== next.chordRoll ||
      prev.seed !== next.seed
    if (structuralChanged) {
      const wasActive = this.active || this.pendingPlay
      const t = wasActive ? this.getTime() : this.position
      this.rebuildPlan()
      if (wasActive) {
        this.haltVoices('hard')
        this.position = t
        this.pendingPlay = false
        this.startPlaybackAt(t)
      }
    }
  }

  private rebuildPlan(): void {
    this.plan = planPerformance(this.events, this.settings, this.measures, this.duration)
    this.activeSpans = computeActiveSpans(this.plan)
    if (this.workletNode) {
      this.workletNode.port.postMessage({
        type: 'params',
        reverbGain: this.plan.reverbGain,
        chorusGain: this.plan.chorusGain,
      })
    }
  }

  private ensureContext(): AudioContext {
    if (!this.ctx) {
      const Ctor =
        window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
      this.ctx = new Ctor({ latencyHint: 'interactive' })
      this.compressor = this.ctx.createDynamicsCompressor()
      this.compressor.threshold.value = -11
      this.compressor.knee.value = 14
      this.compressor.ratio.value = 3.5
      this.compressor.attack.value = 0.005
      this.compressor.release.value = 0.18
      this.master = this.ctx.createGain()
      this.master.gain.value = this.settings.masterVolume * 0.9
      this.compressor.connect(this.master)
      this.master.connect(this.ctx.destination)

      // Warm procedural room for harmonic fallback path.
      this.fallbackReverb = this.ctx.createConvolver()
      this.fallbackReverb.buffer = buildImpulseResponse(this.ctx, 1.7, 2.6)
      const wet = this.ctx.createGain()
      wet.gain.value = 0.22
      this.fallbackDry = this.ctx.createGain()
      this.fallbackDry.gain.value = 0.85
      this.fallbackDry.connect(this.compressor)
      this.fallbackReverb.connect(wet)
      wet.connect(this.compressor)
    }
    return this.ctx
  }

  /** Preload worklet module + soundfont without starting audio playback. */
  preload(): Promise<boolean> {
    if (this.disposed) return Promise.resolve(false)
    if (this.initPromise) return this.initPromise
    this.initPromise = this.initialize().catch(() => false)
    return this.initPromise
  }

  private async initialize(): Promise<boolean> {
    const ctx = this.ensureContext()
    try {
      this.emitStatus({ mode: 'loading', label: 'Loading natural instruments…', progress: 0.05 })
      if (!ctx.audioWorklet) throw new Error('AudioWorklet is not supported in this browser context')
      await ctx.audioWorklet.addModule(WORKLET_URL)
      if (this.disposed) return false

      const node = new AudioWorkletNode(ctx, 'score-scribe-sf2', {
        numberOfInputs: 0,
        numberOfOutputs: 1,
        outputChannelCount: [2],
      })
      this.workletNode = node
      node.connect(this.compressor as DynamicsCompressorNode)

      const bankPromise = new Promise<{ presets: number }>((resolve, reject) => {
        const timeout = window.setTimeout(() => reject(new Error('Timed out loading SoundFont samples')), 30000)
        const prevHandler = node.port.onmessage
        node.port.onmessage = (ev: MessageEvent) => {
          const data = ev.data as { type?: string; presets?: number; message?: string }
          if (data?.type === 'bankLoaded') {
            window.clearTimeout(timeout)
            resolve({ presets: data.presets || 0 })
          } else if (data?.type === 'error' && !this.workletReady) {
            window.clearTimeout(timeout)
            reject(new Error(data.message || 'SoundFont synthesis error'))
          }
          // Chain general handler for active pitch / activity messages.
          this.handleWorkletMessage(ev.data)
          if (prevHandler) void prevHandler
        }
        // Replace with single clean handler below.
        node.port.onmessage = (ev: MessageEvent) => {
          const data = ev.data as { type?: string; presets?: number; message?: string }
          if (data?.type === 'bankLoaded') {
            window.clearTimeout(timeout)
            resolve({ presets: data.presets || 0 })
            // Restore steady-state handler.
            node.port.onmessage = (steadyEv: MessageEvent) => this.handleWorkletMessage(steadyEv.data)
          } else if (data?.type === 'error' && !this.workletReady) {
            window.clearTimeout(timeout)
            reject(new Error(data.message || 'SoundFont synthesis error'))
          } else {
            this.handleWorkletMessage(ev.data)
          }
        }
      })

      const sf = await getActiveSoundfontBuffer()
      this.soundfontLabel = sf.name
      this.emitStatus({ mode: 'loading', label: `Preparing ${sf.name}…`, progress: 0.75 })
      const copy = transferableCopy(sf.buffer)
      node.port.postMessage({ type: 'loadBank', buffer: copy }, [copy])
      const loaded = await bankPromise
      this.bankPresets = loaded.presets
      this.workletReady = true
      if (this.plan) {
        node.port.postMessage({
          type: 'params',
          reverbGain: this.plan.reverbGain,
          chorusGain: this.plan.chorusGain,
        })
      }
      this.emitStatus({
        mode: 'ready',
        label: `Natural sound · ${sf.name}`,
        soundfontName: sf.name,
        presets: loaded.presets,
      })
      return true
    } catch (err) {
      const reason = err instanceof Error ? err.message : String(err)
      this.workletReady = false
      try {
        this.workletNode?.disconnect()
      } catch {
        // ignore
      }
      this.workletNode = null
      this.emitStatus({
        mode: 'fallback',
        label: 'Harmonic preview (SoundFont unavailable)',
        reason,
      })
      return false
    }
  }

  /** Re-initialize with the currently selected (possibly custom) SoundFont. */
  async reloadSoundfont(): Promise<void> {
    const wasActive = this.active
    const resumeAt = this.getTime()
    this.generation++
    this.stopTimer()
    this.haltVoices('hard')
    this.active = false
    this.pendingPlay = false
    try {
      this.workletNode?.disconnect()
    } catch {
      // ignore
    }
    this.workletNode = null
    this.workletReady = false
    this.initPromise = null
    await this.preload()
    if (wasActive && !this.disposed) this.startPlaybackAt(resumeAt)
  }

  private handleWorkletMessage(data: unknown): void {
    const msg = data as { type?: string; pitches?: number[] } | null
    if (!msg || typeof msg !== 'object') return
    if (msg.type === 'activePitches' && Array.isArray(msg.pitches)) {
      const key = msg.pitches.join(',')
      if (key !== this.lastPitchesKey) {
        this.lastPitchesKey = key
        this.onActivePitches?.(msg.pitches)
      }
    }
  }

  isPlaying(): boolean {
    return this.active || this.pendingPlay
  }

  getTime(): number {
    if (!this.active || !this.ctx) return this.position
    const raw = this.startOffset + (this.ctx.currentTime - this.startCtxTime) * this.rate
    return Math.max(0, Math.min(this.duration, raw))
  }

  getRate(): number {
    return this.rate
  }

  /** Change practice speed (0.5x-1.25x) without changing pitch (sample pitch stays fixed). */
  setRate(rate: number): void {
    const next = Math.max(0.5, Math.min(1.25, rate))
    if (Math.abs(next - this.rate) < 1e-6) return
    const t = this.getTime()
    const wasActive = this.active || this.pendingPlay
    this.haltVoices('hard')
    this.active = false
    this.pendingPlay = false
    this.rate = next
    this.position = Math.max(0, Math.min(this.duration, t))
    if (wasActive) this.startPlaybackAt(this.position)
  }

  play(from?: number): void {
    if (from !== undefined) this.position = Math.max(0, Math.min(this.duration, from))
    if (this.position >= this.duration - 0.02) this.position = 0
    this.startPlaybackAt(this.position)
  }

  private startPlaybackAt(startScore: number): void {
    const gen = ++this.generation
    this.haltVoices('hard')
    this.stopTimer()
    this.position = Math.max(0, Math.min(this.duration, startScore))
    this.pendingPlay = true

    void (async () => {
      const ready = await this.preload()
      if (this.disposed || gen !== this.generation || !this.pendingPlay) return
      const ctx = this.ensureContext()
      try {
        await ctx.resume()
      } catch {
        // If resume is blocked, still set state; user gesture will resume context.
      }
      if (this.disposed || gen !== this.generation || !this.pendingPlay) return

      this.startOffset = this.position
      this.startCtxTime = ctx.currentTime + 0.06
      this.active = true
      this.pendingPlay = false

      if (ready && this.workletNode && this.plan) {
        this.workletNode.port.postMessage({ type: 'setupChannels', setup: this.plan.setup })
        // Resume sustained notes that were already ringing at the seek position
        // (their noteOff events come from the regular planner lookahead stream).
        const resumeOns = this.resumeSustainedNoteOns(ctx.currentTime)
        if (resumeOns.length > 0) {
          this.workletNode.port.postMessage({ type: 'schedule', events: resumeOns })
        }

        // Skip planner events before the start offset and schedule first lookahead window now.
        const evs = this.plan.events
        let idx = 0
        while (idx < evs.length && evs[idx].time < this.startOffset - 0.003) idx++
        this.nextEventIdx = idx
        this.schedulerTick()
      } else {
        this.startFallbackPlayback()
      }

      this.timer = window.setInterval(() => this.schedulerTick(), SCHEDULER_INTERVAL_MS)
    })()
  }

  private resumeSustainedNoteOns(nowCtx: number): PlannedEvent[] {
    const out: PlannedEvent[] = []
    let seq = 900_000
    for (const span of this.activeSpans) {
      if (span.startScore < this.startOffset - 0.02 && span.endScore > this.startOffset + 0.08) {
        out.push({
          time: nowCtx + 0.01,
          order: 3,
          seq: seq++,
          kind: 'noteOn',
          channel: span.channel,
          a: span.pitch,
          b: Math.max(20, Math.round(span.velocity * 0.85)),
        })
      }
    }
    return out
  }

  private schedulerTick(): void {
    if (!this.active || !this.ctx) return
    const now = this.ctx.currentTime
    if (!this.workletReady || !this.workletNode || !this.plan) {
      this.tickFallback(now)
      return
    }
    const evs = this.plan.events
    const horizon = now + LOOKAHEAD_SEC
    const batch: PlannedEvent[] = []
    while (this.nextEventIdx < evs.length) {
      const ev = evs[this.nextEventIdx]
      const wallTime = this.startCtxTime + (ev.time - this.startOffset) / this.rate
      if (wallTime > horizon) break
      this.nextEventIdx++
      if (wallTime < now - 0.06) continue // too stale after OS sleep/hiccup: skip noteOn
      if (ev.kind === 'noteOn' && wallTime < now - 0.03) continue
      batch.push({ ...ev, time: Math.max(now + 0.002, wallTime) })
    }
    if (batch.length > 0) {
      this.workletNode.port.postMessage({ type: 'schedule', events: batch })
    }
  }

  pause(): void {
    const wasActive = this.active || this.pendingPlay
    if (this.active) this.position = this.getTime()
    this.generation++
    this.pendingPlay = false
    this.active = false
    this.stopTimer()
    if (wasActive) this.haltVoices('release')
    this.notifySilentPitches()
  }

  seek(t: number): void {
    const clamped = Math.max(0, Math.min(this.duration, t))
    const wasActive = this.active || this.pendingPlay
    this.generation++
    this.haltVoices('hard')
    this.stopTimer()
    this.active = false
    this.pendingPlay = false
    this.position = clamped
    this.notifySilentPitches()
    if (wasActive) this.startPlaybackAt(clamped)
  }

  private haltVoices(mode: 'release' | 'hard'): void {
    if (this.workletNode) {
      try {
        this.workletNode.port.postMessage({ type: 'clear', mode })
      } catch {
        // ignore detached port
      }
    }
    if (mode === 'release') {
      // Let short fallback releases finish naturally.
      for (const v of this.fallbackVoices) {
        if (this.ctx && v.endAt > this.ctx.currentTime) {
          const t = this.ctx.currentTime
          try {
            v.gain.gain.cancelScheduledValues(t)
            v.gain.gain.setTargetAtTime(0.0001, t, 0.05)
            for (const osc of v.oscs) osc.stop(t + 0.35)
          } catch {
            // already stopped
          }
        }
      }
      this.fallbackVoices = []
    } else {
      this.clearFallbackVoices(true)
    }
  }

  private stopTimer(): void {
    if (this.timer != null) {
      window.clearInterval(this.timer)
      this.timer = null
    }
  }

  private notifySilentPitches(): void {
    this.lastPitchesKey = ''
    this.onActivePitches?.([])
  }

  dispose(): void {
    this.disposed = true
    this.generation++
    this.stopTimer()
    this.active = false
    this.pendingPlay = false
    this.clearFallbackVoices(true)
    if (this.workletNode) {
      try {
        this.workletNode.port.postMessage({ type: 'panic' })
        this.workletNode.disconnect()
        this.workletNode.port.onmessage = null
      } catch {
        // ignore
      }
      this.workletNode = null
    }
    if (this.ctx) {
      void this.ctx.close().catch(() => undefined)
      this.ctx = null
    }
    this.workletReady = false
  }

  // -------------------------------------------------------------------------
  // Harmonic fallback (only used if AudioWorklet or SF2 fails to load)
  // -------------------------------------------------------------------------

  private fallbackVoices: FallbackVoice[] = []
  private fallbackCursor = 0

  private startFallbackPlayback(): void {
    this.fallbackCursor = 0
    this.tickFallback(this.ctx!.currentTime)
  }

  private tickFallback(now: number): void {
    if (!this.ctx || !this.plan) return
    // Clean finished fallback voices.
    this.fallbackVoices = this.fallbackVoices.filter((v) => v.endAt > now)
    const horizonWall = now + 0.18
    const evs = this.plan.events
    while (this.fallbackCursor < evs.length) {
      const ev = evs[this.fallbackCursor]
      const wall = this.startCtxTime + (ev.time - this.startOffset) / this.rate
      if (wall > horizonWall) break
      this.fallbackCursor++
      if (ev.kind !== 'noteOn') continue
      if (wall < now - 0.03) continue
      this.spawnFallbackNote(ev.a, ev.b, Math.max(now, wall), this.noteDurationAt(ev))
    }
  }

  private noteDurationAt(ev: PlannedEvent): number {
    // Approximate duration from original notes for fallback mode.
    const match = this.events.find((e) => Math.abs(e.onset - ev.time) < 0.08 && Math.round(e.pitch) === ev.a)
    const durScore = match ? Math.max(0.08, match.offset - match.onset) : 0.4
    return Math.min(4, durScore / this.rate)
  }

  private spawnFallbackNote(pitch: number, velocity: number, when: number, dur: number): void {
    if (!this.ctx || !this.fallbackDry || !this.fallbackReverb) return
    const ctx = this.ctx
    const freq = 440 * Math.pow(2, (pitch - 69) / 12)
    const gain = ctx.createGain()
    const vel = Math.max(1, Math.min(127, velocity)) / 127
    const peak = 0.11 * vel
    gain.gain.setValueAtTime(0.0001, when)
    gain.gain.linearRampToValueAtTime(peak, when + 0.012)
    gain.gain.exponentialRampToValueAtTime(Math.max(0.0005, peak * 0.35), when + Math.max(0.06, dur * 0.8))
    gain.gain.exponentialRampToValueAtTime(0.0001, when + dur + 0.12)

    const oscs: OscillatorNode[] = []
    for (const [ratio, amp, detune] of [
      [1, 1, 0],
      [2, 0.28, 3],
      [3, 0.12, -3],
    ] as const) {
      const osc = ctx.createOscillator()
      const g = ctx.createGain()
      osc.type = 'sine'
      osc.frequency.value = freq * ratio
      osc.detune.value = detune
      g.gain.value = amp
      osc.connect(g)
      g.connect(gain)
      osc.start(when)
      osc.stop(when + dur + 0.2)
      oscs.push(osc)
    }
    gain.connect(this.fallbackDry)
    gain.connect(this.fallbackReverb)
    this.fallbackVoices.push({ oscs, gain, endAt: when + dur + 0.25 })
  }

  private clearFallbackVoices(immediate: boolean): void {
    const now = this.ctx?.currentTime ?? 0
    for (const v of this.fallbackVoices) {
      try {
        v.gain.gain.cancelScheduledValues(now)
        v.gain.gain.setTargetAtTime(0.0001, now, immediate ? 0.008 : 0.03)
        for (const osc of v.oscs) osc.stop(now + (immediate ? 0.04 : 0.12))
      } catch {
        // ignore
      }
    }
    this.fallbackVoices = []
  }
}

/**
 * Short mono/stereo decaying noise impulse for procedural fallback reverb.
 * Deterministic LCG noise avoids Math.random so tests are reproducible.
 */
function buildImpulseResponse(ctx: AudioContext, seconds: number, decay: number): AudioBuffer {
  const len = Math.max(1, Math.floor(ctx.sampleRate * seconds))
  const buf = ctx.createBuffer(2, len, ctx.sampleRate)
  let seed = 1234567
  const nextRand = () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0
    return (seed / 4294967296) * 2 - 1
  }
  for (let ch = 0; ch < 2; ch++) {
    const data = buf.getChannelData(ch)
    for (let i = 0; i < len; i++) {
      const env = Math.pow(1 - i / len, decay)
      data[i] = nextRand() * env * 0.35
    }
  }
  return buf
}

// ---------------------------------------------------------------------------
// Shared audition previewer ("Test sound" button for parts & instruments)
// ---------------------------------------------------------------------------

class PartAuditioner {
  private ctx: AudioContext | null = null
  private node: AudioWorkletNode | null = null
  private master: GainNode | null = null
  private readyPromise: Promise<boolean> | null = null
  private bankKey = ''

  private ensure(): Promise<boolean> {
    if (this.readyPromise) return this.readyPromise
    this.readyPromise = (async () => {
      try {
        const Ctor =
          window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
        this.ctx = new Ctor({ latencyHint: 'interactive' })
        await this.ctx.resume()
        await this.ctx.audioWorklet.addModule(WORKLET_URL)
        this.node = new AudioWorkletNode(this.ctx, 'score-scribe-sf2', {
          numberOfInputs: 0,
          numberOfOutputs: 1,
          outputChannelCount: [2],
        })
        this.master = this.ctx.createGain()
        this.master.gain.value = 0.85
        this.node.connect(this.master)
        this.master.connect(this.ctx.destination)
        await this.loadBankIntoNode()
        return true
      } catch {
        return false
      }
    })()
    return this.readyPromise
  }

  private async loadBankIntoNode(): Promise<void> {
    if (!this.ctx || !this.node) return
    const sf = await getActiveSoundfontBuffer()
    const key = `${sf.name}:${sf.buffer.byteLength}:${sf.custom}`
    if (this.bankKey === key) return
    this.bankKey = key
    const node = this.node
    const done = new Promise<void>((resolve, reject) => {
      const timer = window.setTimeout(() => reject(new Error('SoundFont load timed out')), 20000)
      node.port.onmessage = (ev: MessageEvent) => {
        if (ev.data?.type === 'bankLoaded') {
          window.clearTimeout(timer)
          resolve()
        }
      }
    })
    const copy = transferableCopy(sf.buffer)
    node.port.postMessage({ type: 'loadBank', buffer: copy }, [copy])
    await done
    node.port.onmessage = null
  }

  async play(notes: SynthNote[], settingsPartial?: Partial<SynthPlaybackSettings>): Promise<boolean> {
    const ok = await this.ensure()
    if (!ok || !this.ctx || !this.node) return false
    await this.ctx.resume()
    await this.loadBankIntoNode()
    const settings = sanitizeSynthSettings({ ...DEFAULT_SYNTH_SETTINGS, ...settingsPartial })
    const plan = planPerformance(notes, settings, undefined, 3)
    const now = this.ctx.currentTime
    this.node.port.postMessage({ type: 'clear', mode: 'hard' })
    this.node.port.postMessage({ type: 'setupChannels', setup: plan.setup })
    this.node.port.postMessage({
      type: 'params',
      reverbGain: plan.reverbGain,
      chorusGain: plan.chorusGain,
    })
    const scheduled = plan.events.map((ev) => ({
      ...ev,
      time: now + 0.04 + ev.time,
    }))
    this.node.port.postMessage({ type: 'schedule', events: scheduled })
    return true
  }

  stop(): void {
    if (this.node) {
      try {
        this.node.port.postMessage({ type: 'clear', mode: 'hard' })
      } catch {
        // ignore
      }
    }
  }

  dispose(): void {
    this.stop()
    try {
      this.node?.disconnect()
    } catch {
      // ignore
    }
    if (this.ctx) void this.ctx.close().catch(() => undefined)
    this.ctx = null
    this.node = null
    this.readyPromise = null
  }
}

const sharedAuditioner = new PartAuditioner()

/** Play a short instrument preview phrase (or custom notes) with natural SoundFont samples. */
export function auditionNotes(notes: SynthNote[], settings?: Partial<SynthPlaybackSettings>): Promise<boolean> {
  return sharedAuditioner.play(notes, settings)
}

export function stopAudition(): void {
  sharedAuditioner.stop()
}
