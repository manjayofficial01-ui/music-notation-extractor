/**
 * Musical performance planner for score playback and WAV export.
 *
 * Turns engine timeline notes (already carrying tempo maps, ties, repeats,
 * fermata holds, dynamics and articulation durations in score seconds) into a
 * deterministic stream of MIDI-style synthesis events with:
 *  - metric accent shaping (downbeats vs. offbeats),
 *  - chord roll / arpeggiation with melody-top placement,
 *  - melody voice leading (top voice projection, gentler inner voices),
 *  - legato slur overlap and softer slur continuations,
 *  - micro-timing and velocity nuance from a position-independent seeded hash
 *    (seeking to bar N produces the exact same performance as playing to it),
 *  - syncopated legato sustain pedaling (CC64) for piano-family parts that lifts
 *    just before harmony changes and re-presses after the attack, and releases
 *    for phrase/rest breaths, plus a final release,
 *  - orchestral stage panning defaults that respect explicit part pan settings,
 *  - collision-free same-pitch note off/on ordering on each MIDI channel.
 *
 * All event times are in **score seconds**; `SynthPlayer` maps score seconds to
 * AudioContext time using the practice rate so changing speed never changes
 * pitch or re-seeds the humanization.
 */

export interface PerformanceNoteInput {
  id?: string
  pitch: number
  onset: number
  offset: number
  velocity?: number
  volume?: number
  program?: number
  family?: string
  instrument?: string
  part?: string
  partIndex?: number
  pan?: number
  qOn?: number
  qOff?: number
  beatStrength?: number
  articulations?: string[]
  slurFromPrev?: boolean
  slurToNext?: boolean
}

export interface PerformanceMeasureInfo {
  start_sec: number
  end_sec: number
  length_q?: number
  meter?: string
}

export interface PerformanceSettings {
  /** 0 = strict mechanical timing/velocities, 1 = expressive human nuance. */
  humanize: number
  /** 0..1 hall reverb return level. */
  reverb: number
  /** 0..1 gentle ensemble chorus level. */
  chorus: number
  /** 'auto' = legato sustain pedal on piano-family parts; 'off' = no pedal. */
  pedal: 'auto' | 'off'
  /** Use orchestral seating pan defaults when a part's pan is 0 (center). */
  stagePan: boolean
  /** Bring out the top note of chords and soften inner accompaniment. */
  melodyLead: boolean
  /** Spread chord tones slightly (rolled chords) instead of phase-locking. */
  chordRoll: boolean
  seed: number
}

export const DEFAULT_PERFORMANCE_SETTINGS: PerformanceSettings = {
  humanize: 0.55,
  reverb: 0.3,
  chorus: 0.12,
  pedal: 'auto',
  stagePan: true,
  melodyLead: true,
  chordRoll: true,
  seed: 20261223,
}

export interface ChannelSetup {
  channel: number
  /** Omit / undefined on the GM drum channel (9). */
  program?: number
  /** CC7 channel volume 0..127. */
  volume: number
  /** CC10 pan 0..127. */
  pan: number
  /** CC91 reverb send 0..127. */
  reverbSend: number
  /** CC93 chorus send 0..127. */
  chorusSend: number
  /** CC11 expression 0..127. */
  expression: number
}

export type PlannedEventKind = 'noteOn' | 'noteOff' | 'cc' | 'program'

export interface PlannedEvent {
  /** Score-time seconds (>= 0). */
  time: number
  /** Stable ordering tie-break: setup/cc -> noteOff -> noteOn. */
  order: number
  seq: number
  kind: PlannedEventKind
  channel: number
  /** Pitch (noteOn/noteOff), CC number (cc), or program number (program). */
  a: number
  /** Velocity (noteOn) or CC value (cc); 0 otherwise. */
  b: number
  noteId?: string
  pitch?: number
}

export interface PerformancePlan {
  events: PlannedEvent[]
  setup: ChannelSetup[]
  programByChannel: Record<number, number>
  reverbGain: number
  chorusGain: number
  /** Score-time end including final pedal lift (does not include reverb tail). */
  endScoreSec: number
  /** Audible sound count (noteOn events) for diagnostics/tests. */
  noteCount: number
}

export const MELODIC_CHANNELS = [0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 14, 15]
export const DRUM_CHANNEL = 9

const FAMILY_PROGRAM: Record<string, number> = {
  keys: 0,
  piano: 0,
  organ: 19,
  guitar: 24,
  bass: 32,
  strings: 40,
  voice: 52,
  brass: 56,
  woodwind: 73,
  pluck: 46,
  percussion: 0,
}

const clamp = (v: number, lo: number, hi: number): number => Math.max(lo, Math.min(hi, v))

export function mulberry32(seed: number): () => number {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

export function hashString(str: string): number {
  let h = 2166136261 >>> 0
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i)
    h = Math.imul(h, 16777619) >>> 0
  }
  return h >>> 0
}

function programForFamily(family?: string): number {
  if (!family) return 0
  return FAMILY_PROGRAM[family] ?? 0
}

function isPercussion(n: { family?: string; program?: number }, ch?: number): boolean {
  if (n.family === 'percussion') return true
  return ch === DRUM_CHANNEL
}

/** Acoustic and electric pianos (GM 0-5) have dampers; harpsichord (6), clavinet (7) and organs do not. */
export function supportsSustainPedal(program: number, instrument?: string): boolean {
  if (instrument === 'organ' || instrument === 'harpsichord') return false
  return program >= 0 && program <= 5
}

function stagePanFor(n: PerformanceNoteInput, partOrdinal: number): number {
  const inst = (n.instrument || '').toLowerCase()
  const prog = n.program ?? programForFamily(n.family)
  const fam = n.family || ''
  let pan: number
  if (inst === 'violin') pan = -0.42
  else if (inst === 'viola') pan = -0.18
  else if (inst === 'cello') pan = 0.2
  else if (inst === 'contrabass') pan = 0.34
  else if (fam === 'strings') pan = prog === 48 || prog === 49 ? -0.26 : -0.3
  else if (inst === 'flute') pan = -0.1
  else if (inst === 'oboe') pan = -0.03
  else if (inst === 'clarinet') pan = 0.06
  else if (inst === 'bassoon') pan = 0.15
  else if (inst === 'sax') pan = 0.22
  else if (fam === 'woodwind') pan = -0.08
  else if (inst === 'trumpet') pan = 0.3
  else if (inst === 'trombone') pan = 0.38
  else if (inst === 'horn') pan = -0.32
  else if (fam === 'brass') pan = 0.32
  else if (fam === 'bass') pan = 0.14
  else if (inst === 'harp' || fam === 'pluck') pan = -0.3
  else if (fam === 'guitar') pan = -0.2
  else if (fam === 'voice') pan = 0
  else if (fam === 'percussion') pan = 0.18
  else if (fam === 'organ') pan = 0.04
  else pan = -0.08
  // Small deterministic spread between parts of the same section so two flutes
  // do not sit in an identical point in space.
  const spread = ((partOrdinal % 3) - 1) * 0.045
  return clamp(pan + spread, -0.65, 0.65)
}

function reverbSendForFamily(family?: string): number {
  switch (family) {
    case 'strings':
    case 'voice':
      return 88
    case 'woodwind':
    case 'brass':
      return 78
    case 'bass':
      return 46
    case 'percussion':
      return 58
    case 'organ':
      return 76
    default:
      return 70
  }
}

function chorusSendForFamily(family?: string): number {
  if (family === 'strings' || family === 'voice') return 28
  return 10
}

function normalizeSettings(partial?: Partial<PerformanceSettings>): PerformanceSettings {
  const s = { ...DEFAULT_PERFORMANCE_SETTINGS, ...(partial || {}) }
  return {
    humanize: clamp(Number.isFinite(s.humanize) ? s.humanize : 0.55, 0, 1),
    reverb: clamp(Number.isFinite(s.reverb) ? s.reverb : 0.3, 0, 1),
    chorus: clamp(Number.isFinite(s.chorus) ? s.chorus : 0.12, 0, 1),
    pedal: s.pedal === 'off' ? 'off' : 'auto',
    stagePan: Boolean(s.stagePan),
    melodyLead: Boolean(s.melodyLead),
    chordRoll: Boolean(s.chordRoll),
    seed: Number.isFinite(s.seed) ? s.seed : DEFAULT_PERFORMANCE_SETTINGS.seed,
  }
}

interface ShapedNote {
  note: PerformanceNoteInput
  channel: number
  program: number
  tOn: number
  tOff: number
  rawOnset: number
  velocity: number
  tempoFactor: number
  secPerQ: number
  beatStrength: number
  rollOffset: number
}

interface PartGroup {
  key: string
  partIndex: number
  ordinal: number
  notes: PerformanceNoteInput[]
  program: number
  family: string
  instrument?: string
  volume: number
  pan: number
  hasExplicitPan: boolean
  channel: number
  isDrum: boolean
}

export function planPerformance(
  inputNotes: PerformanceNoteInput[],
  settingsPartial?: Partial<PerformanceSettings>,
  measures?: PerformanceMeasureInfo[],
  fallbackDuration = 0,
): PerformancePlan {
  const settings = normalizeSettings(settingsPartial)
  const humanize = settings.humanize

  const sortedMeasures = (measures || [])
    .filter((m) => Number.isFinite(m.start_sec) && Number.isFinite(m.end_sec) && m.end_sec > m.start_sec)
    .slice()
    .sort((a, b) => a.start_sec - b.start_sec)

  const secPerQuarterAt = (t: number): number => {
    let found: PerformanceMeasureInfo | undefined
    for (const m of sortedMeasures) {
      if (m.start_sec <= t + 1e-4) found = m
      else break
    }
    if (found && found.length_q && found.length_q > 0) {
      return clamp((found.end_sec - found.start_sec) / found.length_q, 0.12, 3.0)
    }
    return 0.5
  }

  // 1. Clean input and group by part.
  const valid = inputNotes.filter(
    (n) =>
      Number.isFinite(n.pitch) &&
      n.pitch >= 0 &&
      n.pitch <= 127 &&
      Number.isFinite(n.onset) &&
      Number.isFinite(n.offset) &&
      n.offset > n.onset,
  )
  const partMap = new Map<string, PerformanceNoteInput[]>()
  const partIndexMap = new Map<string, number>()
  for (let idx = 0; idx < valid.length; idx++) {
    const n = valid[idx]
    const key = n.part ?? String(n.partIndex ?? 0)
    if (!partMap.has(key)) {
      partMap.set(key, [])
      partIndexMap.set(key, n.partIndex ?? idx)
    }
    partMap.get(key)!.push(n)
  }

  const groups: PartGroup[] = []
  let melodicIdx = 0
  const orderedKeys = Array.from(partMap.keys()).sort((a, b) => {
    const ia = partIndexMap.get(a) ?? 0
    const ib = partIndexMap.get(b) ?? 0
    return ia !== ib ? ia - ib : a.localeCompare(b)
  })
  for (let ord = 0; ord < orderedKeys.length; ord++) {
    const key = orderedKeys[ord]
    const list = partMap.get(key)!.slice().sort((a, b) => a.onset - b.onset || a.pitch - b.pitch)
    const first = list[0]
    const family = first.family || 'keys'
    const isDrum = family === 'percussion'
    const program = isDrum ? 0 : clamp(Math.round(first.program ?? programForFamily(family)), 0, 127)
    let channel: number
    if (isDrum) {
      channel = DRUM_CHANNEL
    } else {
      channel = MELODIC_CHANNELS[melodicIdx % MELODIC_CHANNELS.length]
      melodicIdx += 1
    }
    const pan = Number.isFinite(first.pan) ? Number(first.pan) : 0
    const volumes = list.map((n) => (Number.isFinite(n.volume) ? Number(n.volume) : 0.85))
    const volume = volumes.reduce((a, b) => a + b, 0) / Math.max(1, volumes.length)
    groups.push({
      key,
      partIndex: partIndexMap.get(key) ?? ord,
      ordinal: ord,
      notes: list,
      program,
      family: first.instrument === 'percussion' ? 'percussion' : family,
      instrument: first.instrument,
      volume,
      pan,
      hasExplicitPan: Math.abs(pan) > 0.005,
      channel,
      isDrum: isDrum || channel === DRUM_CHANNEL,
    })
  }

  // Handle channel sharing if there are more melodic parts than GM channels:
  // track per-part program overrides inline so shared channels never stick on the wrong timbre.
  const channelProgramSets = new Map<number, Set<number>>()
  for (const g of groups) {
    if (!channelProgramSets.has(g.channel)) channelProgramSets.set(g.channel, new Set())
    if (!g.isDrum) channelProgramSets.get(g.channel)!.add(g.program)
  }

  // 2. Shape notes per part.
  const shapedAll: ShapedNote[] = []
  for (const g of groups) {
    const secQ0 = secPerQuarterAt(g.notes[0]?.onset ?? 0)
    const tempoFactor0 = clamp(secQ0 / 0.5, 0.35, 2.5)

    // Base offsets and seeded random values per note.
    const shaped: ShapedNote[] = g.notes.map((n, idx) => {
      const secQ = secPerQuarterAt(n.onset)
      const tempoFactor = clamp(secQ / 0.5, 0.35, 2.5)
      const seedKey = `${g.key}|${n.pitch}|${(n.qOn ?? n.onset).toFixed(4)}|${n.id ?? idx}`
      const rng = mulberry32((hashString(seedKey) ^ settings.seed) >>> 0)
      const r1 = rng() * 2 - 1
      const r2 = rng() * 2 - 1
      const jitter = r1 * 0.009 * humanize * tempoFactor
      const tOn = Math.max(0, n.onset + jitter)
      const tOff = Math.max(tOn + 0.04, n.offset)
      const baseVel = clamp(n.velocity ?? 80, 1, 127)
      return {
        note: n,
        channel: g.channel,
        program: g.program,
        tOn,
        tOff,
        rawOnset: n.onset,
        velocity: baseVel,
        tempoFactor,
        secPerQ: secQ,
        beatStrength: Number.isFinite(n.beatStrength) ? clamp(Number(n.beatStrength), 0, 1) : 0.62,
        rollOffset: r2 * 0.0025 * humanize * tempoFactor,
      }
    })

    // Cluster simultaneous attacks (within ~25 ms of written onset).
    const clusters: ShapedNote[][] = []
    for (const s of shaped) {
      const cur = clusters[clusters.length - 1]
      if (cur && s.rawOnset - cur[0].rawOnset <= 0.025 * s.tempoFactor) cur.push(s)
      else clusters.push([s])
    }

    for (const cluster of clusters) {
      cluster.sort((a, b) => a.note.pitch - b.note.pitch)
      const k = cluster.length
      const localTempoFactor = cluster[0].tempoFactor

      // Metric accent (structural, stays partially present even at low humanize).
      const accentScale = 0.5 + 0.5 * humanize
      for (const s of cluster) {
        s.velocity += Math.round((s.beatStrength - 0.62) * 16 * accentScale)
        if (s.note.slurFromPrev) s.velocity -= Math.round(2 + humanize * 2)
      }

      if (k >= 2) {
        const top = cluster[k - 1]
        const bottom = cluster[0]
        if (settings.melodyLead) {
          top.velocity += Math.round(7 * (0.45 + 0.55 * humanize))
          for (let i = 0; i < k - 1; i++) {
            cluster[i].velocity -= Math.round(3 * (0.4 + 0.6 * humanize))
          }
          if (k >= 3) bottom.velocity += Math.round(2 * humanize)
        }

        // Chord roll: lower notes slightly before the melody note, top near the beat.
        if (settings.chordRoll) {
          const rollScale = 0.3 + 0.7 * humanize
          const span =
            Math.min(0.045, 0.01 + 0.022 * humanize) * localTempoFactor * rollScale * (k === 2 ? 0.45 : 1)
          const anchor = cluster.reduce((acc, s) => Math.min(acc, s.note.onset), Infinity)
          for (let i = 0; i < k; i++) {
            const fromBottom = i
            const delayFromTop = span * ((k - 1 - fromBottom) / Math.max(1, k - 1))
            const target = anchor - delayFromTop + sAnticipation(humanize, localTempoFactor) + cluster[i].rollOffset
            cluster[i].tOn = Math.max(0, target)
          }
        }
      }

      // Micro velocity nuance (deterministic per note).
      for (const s of cluster) {
        const rng = mulberry32(hashString(`${s.note.pitch}|${s.tOn.toFixed(4)}|v|${settings.seed}`))
        s.velocity += Math.round((rng() * 2 - 1) * 3.2 * humanize)
        s.velocity = Math.round(clamp(s.velocity, 1, 127))
      }
    }

    // Slur legato overlap toward the next note in the same part.
    const rawByOnset = g.notes
    for (let i = 0; i < shaped.length; i++) {
      const s = shaped[i]
      if (!s.note.slurToNext) continue
      let nextRaw: PerformanceNoteInput | undefined
      for (let j = i + 1; j < rawByOnset.length; j++) {
        if (rawByOnset[j].onset > s.rawOnset + 1e-4) {
          nextRaw = rawByOnset[j]
          break
        }
      }
      if (nextRaw) {
        const legatoEnd = nextRaw.onset + 0.03 * s.tempoFactor
        s.tOff = Math.max(s.tOff, Math.min(legatoEnd, s.tOff + 0.45 * s.tempoFactor))
      }
    }

    shapedAll.push(...shaped)
  }

  // 3. Same-channel, same-pitch collision resolution: release before re-attack.
  const byKey = new Map<string, ShapedNote[]>()
  for (const s of shapedAll) {
    const key = `${s.channel}:${Math.round(s.note.pitch)}`
    if (!byKey.has(key)) byKey.set(key, [])
    byKey.get(key)!.push(s)
  }
  for (const list of byKey.values()) {
    list.sort((a, b) => a.tOn - b.tOn || a.tOff - b.tOff)
    for (let i = 1; i < list.length; i++) {
      const prev = list[i - 1]
      const cur = list[i]
      if (prev.tOff > cur.tOn - 0.008) {
        prev.tOff = Math.max(prev.tOn + 0.025, cur.tOn - 0.014)
      }
    }
  }

  // 4. Sustain pedal (CC64) per eligible channel using syncopated legato logic.
  const pedalEvents: { time: number; channel: number; value: number }[] = []
  if (settings.pedal === 'auto') {
    const pedalChannels = new Set<number>()
    for (const g of groups) {
      if (!g.isDrum && supportsSustainPedal(g.program, g.instrument)) pedalChannels.add(g.channel)
    }
    for (const ch of pedalChannels) {
      const chNotes = shapedAll.filter((s) => s.channel === ch).sort((a, b) => a.tOn - b.tOn)
      if (!chNotes.length) continue
      const eventsForCh = computePedalCurve(chNotes, secPerQuarterAt)
      pedalEvents.push(...eventsForCh)
    }
  }

  // 5. Emit setup descriptors and sorted planned events.
  const setup: ChannelSetup[] = []
  const programByChannel: Record<number, number> = {}
  const seenSetupChannels = new Set<number>()
  for (const g of groups) {
    if (seenSetupChannels.has(g.channel)) continue
    seenSetupChannels.add(g.channel)
    const panNorm = g.hasExplicitPan
      ? clamp(g.pan, -1, 1)
      : settings.stagePan
        ? stagePanFor(g.notes[0], g.ordinal)
        : 0
    const cc10 = clamp(Math.round((panNorm + 1) * 63.5), 0, 127)
    const cc7 = clamp(Math.round(clamp(g.volume, 0, 2) * 100), 0, 127)
    setup.push({
      channel: g.channel,
      program: g.isDrum ? undefined : g.program,
      volume: cc7,
      pan: cc10,
      reverbSend: reverbSendForFamily(g.family),
      chorusSend: chorusSendForFamily(g.family),
      expression: 100,
    })
    if (!g.isDrum) programByChannel[g.channel] = g.program
  }

  let seq = 0
  const events: PlannedEvent[] = []
  const pushEvent = (
    time: number,
    order: number,
    kind: PlannedEventKind,
    channel: number,
    a: number,
    b: number,
    extra?: { noteId?: string; pitch?: number },
  ) => {
    events.push({ time: Math.max(0, time), order, seq: seq++, kind, channel, a, b, ...extra })
  }

  let noteCount = 0
  let maxNoteOff = 0
  for (const s of shapedAll) {
    const pitch = clamp(Math.round(s.note.pitch), 0, 127)
    const on = Math.max(0, s.tOn)
    const off = Math.max(on + 0.02, s.tOff)
    // If a channel is shared by multiple parts with different programs, switch before noteOn.
    if (!isPercussion(s.note, s.channel) && (channelProgramSets.get(s.channel)?.size ?? 0) > 1) {
      pushEvent(Math.max(0, on - 0.004), 0, 'program', s.channel, s.program, 0)
    }
    pushEvent(on, 3, 'noteOn', s.channel, pitch, Math.round(clamp(s.velocity, 1, 127)), {
      noteId: s.note.id,
      pitch,
    })
    pushEvent(off, 2, 'noteOff', s.channel, pitch, 0, {
      noteId: s.note.id,
      pitch,
    })
    noteCount += 1
    if (off > maxNoteOff) maxNoteOff = off
  }

  for (const pe of pedalEvents) {
    pushEvent(pe.time, 1, 'cc', pe.channel, 64, pe.value)
  }

  events.sort((a, b) => (a.time !== b.time ? a.time - b.time : a.order !== b.order ? a.order - b.order : a.seq - b.seq))

  const endScoreSec = Math.max(
    fallbackDuration,
    maxNoteOff,
    ...pedalEvents.map((p) => p.time),
    0.1,
  )

  return {
    events,
    setup,
    programByChannel,
    reverbGain: settings.reverb,
    chorusGain: settings.chorus,
    endScoreSec,
    noteCount,
  }
}

function sAnticipation(humanize: number, tempoFactor: number): number {
  return -0.003 * humanize * tempoFactor
}

/**
 * Syncopated legato pedal curve for a single channel.
 * Lifts ~15 ms before a harmony change / phrase breath and presses again
 * ~24 ms after the new attack, so old chord tones never smear into new harmony
 * while melodic line and rolled chords stay connected.
 */
function computePedalCurve(
  chNotes: ShapedNote[],
  secPerQuarterAt: (t: number) => number,
): { time: number; channel: number; value: number }[] {
  const channel = chNotes[0].channel
  const out: { time: number; channel: number; value: number }[] = []
  const tempoFactor = chNotes[0].tempoFactor

  // Group shaped notes into attack clusters for harmony analysis.
  const clusters: { anchor: number; rawOnset: number; pcs: Set<number>; maxKeyOff: number; count: number; strong: boolean }[] = []
  for (const s of chNotes) {
    const cur = clusters[clusters.length - 1]
    if (cur && s.tOn - cur.anchor <= 0.05 * s.tempoFactor) {
      cur.pcs.add(Math.round(s.note.pitch) % 12)
      cur.maxKeyOff = Math.max(cur.maxKeyOff, s.tOff)
      cur.count += 1
      cur.anchor = Math.min(cur.anchor, s.tOn)
      cur.strong = cur.strong || s.beatStrength >= 0.95
    } else {
      clusters.push({
        anchor: s.tOn,
        rawOnset: s.rawOnset,
        pcs: new Set([Math.round(s.note.pitch) % 12]),
        maxKeyOff: s.tOff,
        count: 1,
        strong: s.beatStrength >= 0.95,
      })
    }
  }

  let down = false
  const pressAt = (t: number) => {
    const time = Math.max(0, t)
    if (!down) {
      out.push({ time, channel, value: 100 })
      down = true
    } else {
      // Already down: only re-express if the last scheduled event wasn't a press at same time.
      const last = out[out.length - 1]
      if (!last || Math.abs(last.time - time) > 1e-4) {
        out.push({ time, channel, value: 100 })
      }
    }
  }
  const liftAt = (t: number) => {
    const time = Math.max(0, t)
    if (down) {
      out.push({ time, channel, value: 0 })
      down = false
    }
  }

  // Initial pedal press slightly before the first chord.
  pressAt(clusters[0].anchor - 0.012)

  let segmentPcs = new Set(clusters[0].pcs)
  let segmentStart = clusters[0].anchor
  let lastPedalChange = clusters[0].anchor
  let prevClusterMaxOff = clusters[0].maxKeyOff

  for (let i = 1; i < clusters.length; i++) {
    const c = clusters[i]
    const secQ = secPerQuarterAt(c.rawOnset)
    const tempoF = clamp(secQ / 0.5, 0.35, 2.5)
    const newPitchClasses = Array.from(c.pcs).some((pc) => !segmentPcs.has(pc))
    const breathGap = c.anchor - prevClusterMaxOff > 0.14 * tempoF
    const longWindow = c.anchor - segmentStart >= 3.5 * secQ
    const barDownbeat = c.strong && c.anchor - lastPedalChange >= 1.2 * secQ

    let reason = false
    if (breathGap) reason = true
    else if (newPitchClasses && (c.count >= 2 || c.anchor - lastPedalChange >= 0.72 * secQ)) reason = true
    else if ((longWindow || barDownbeat) && c.anchor - lastPedalChange >= 1.0 * secQ) reason = true

    if (reason) {
      // Lift just before the earliest attack of the new cluster; press right after it lands.
      liftAt(c.anchor - 0.015 * tempoF)
      pressAt(c.anchor + Math.max(0.022, 0.026 * tempoF))
      lastPedalChange = c.anchor
      segmentStart = c.anchor
      segmentPcs = new Set(c.pcs)
    } else {
      for (const pc of c.pcs) segmentPcs.add(pc)
    }
    prevClusterMaxOff = Math.max(prevClusterMaxOff, c.maxKeyOff)
  }

  // Final release after the last note's key release (reverb still blooms naturally).
  const lastOff = Math.max(prevClusterMaxOff, chNotes[chNotes.length - 1].tOff)
  liftAt(lastOff + 0.07 * tempoFactor)

  // Sort and merge redundant events (never lift and re-press < 25 ms apart).
  out.sort((a, b) => a.time - b.time)
  const clean: { time: number; channel: number; value: number }[] = []
  for (const ev of out) {
    const last = clean[clean.length - 1]
    if (last && ev.value === last.value) {
      // Skip duplicate state change (e.g. double press).
      continue
    }
    if (last && last.value === 0 && ev.value === 100 && ev.time - last.time < 0.025) {
      // Lift was so brief it would cause a click: drop both.
      clean.pop()
      continue
    }
    clean.push(ev)
  }
  return clean
}
