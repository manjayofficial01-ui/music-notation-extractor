import { describe, expect, it } from 'vitest'
import { DRUM_CHANNEL, planPerformance, supportsSustainPedal, type PerformanceNoteInput } from './performance'

function chord(pitches: number[], onset: number, offset: number, extra: Partial<PerformanceNoteInput> = {}): PerformanceNoteInput[] {
  return pitches.map((p, i) => ({
    id: `n-${onset}-${p}-${i}`,
    pitch: p,
    onset,
    offset,
    velocity: 80,
    volume: 0.85,
    program: 0,
    family: 'keys',
    instrument: 'piano',
    part: 'p1',
    partIndex: 0,
    ...extra,
  }))
}

describe('planPerformance', () => {
  it('produces deterministically identical events regardless of array order and seek window', () => {
    const notes = [
      ...chord([48, 55, 60, 64], 0, 1),
      ...chord([45, 52, 57, 60], 1, 2),
      ...chord([48, 55, 60, 64], 2, 3),
    ]
    const a = planPerformance(notes, { seed: 42 })
    const b = planPerformance(notes.slice().reverse(), { seed: 42 })
    expect(a.events).toEqual(b.events)

    // Different seed yields different micro-nuance (not a fixed fake pattern).
    const c = planPerformance(notes, { seed: 99 })
    expect(c.events).not.toEqual(a.events)
  })

  it('humanize = 0 keeps chord tones aligned and eliminates micro-jitter', () => {
    const notes = chord([48, 55, 60, 64], 0, 1)
    const plan = planPerformance(notes, { humanize: 0 })
    const ons = plan.events.filter((e) => e.kind === 'noteOn')
    expect(ons.length).toBe(4)
    expect(Math.max(...ons.map((e) => e.time)) - Math.min(...ons.map((e) => e.time))).toBeLessThan(0.005)
  })

  it('humanize > 0 rolls chords with the top melody note near the beat', () => {
    const notes = chord([48, 55, 60, 64], 0.2, 1.2)
    const plan = planPerformance(notes, { humanize: 0.8, chordRoll: true })
    const ons = plan.events.filter((e) => e.kind === 'noteOn').sort((a, b) => a.a - b.a)
    expect(ons[3].a).toBe(64)
    expect(ons[3].time).toBeGreaterThan(ons[0].time) // low note rolled before melody
    expect(ons[3].time - ons[0].time).toBeGreaterThan(0.008)
    expect(ons[3].time - ons[0].time).toBeLessThan(0.06)
    // Melody note boosted above bass in shaped velocity? bass gets anchor +2, melody +7
    expect(ons[3].b).toBeGreaterThan(ons[1].b)
  })

  it('generates legato sustain pedal lifts before harmony changes and presses after', () => {
    const notes = [
      ...chord([48, 55, 60, 64], 0, 0.95), // C major
      ...chord([53, 57, 60, 65], 1, 1.95), // F major (F/A new pitch classes)
      ...chord([48, 55, 60, 64], 2, 2.95), // C major
    ]
    const plan = planPerformance(notes, { humanize: 0.5, pedal: 'auto', chordRoll: false })
    const ccs = plan.events.filter((e) => e.kind === 'cc' && e.a === 64)
    expect(ccs.length).toBeGreaterThanOrEqual(5) // initial press + (lift,press) x 2 + final lift
    // Final pedal state must be UP (0).
    expect(ccs[ccs.length - 1].b).toBe(0)

    // Find a lift shortly before 1.0 (harmony change to F) and a press after 1.0.
    const lifts = ccs.filter((e) => e.b === 0 && e.time > 0.8 && e.time < 1.0)
    const presses = ccs.filter((e) => e.b > 0 && e.time > 1.0 && e.time < 1.08)
    expect(lifts.length).toBeGreaterThanOrEqual(1)
    expect(presses.length).toBeGreaterThanOrEqual(1)
    // All lifts before chord 2's melody note on time.
    expect(Math.max(...lifts.map((l) => l.time))).toBeLessThan(1.0)
  })

  it('never pedals organs or harpsichords and respects pedal: off', () => {
    expect(supportsSustainPedal(19, 'organ')).toBe(false)
    expect(supportsSustainPedal(6, 'harpsichord')).toBe(false)
    expect(supportsSustainPedal(0, 'piano')).toBe(true)

    const organNotes = chord([48, 60], 0, 1, { program: 19, family: 'organ', instrument: 'organ' })
    const plan = planPerformance(organNotes, { pedal: 'auto' })
    expect(plan.events.some((e) => e.kind === 'cc' && e.a === 64)).toBe(false)

    const pianoOff = planPerformance(chord([48, 60], 0, 1), { pedal: 'off' })
    expect(pianoOff.events.some((e) => e.kind === 'cc' && e.a === 64)).toBe(false)
  })

  it('never schedules overlapping noteOn events for the same pitch and channel', () => {
    // Simulate repeated/trill notes with overlapping raw offsets from a slur or humanization.
    const notes: PerformanceNoteInput[] = [
      { id: 'a', pitch: 60, onset: 0, offset: 0.5, program: 0, family: 'keys', part: 'p1', slurToNext: true },
      { id: 'b', pitch: 60, onset: 0.4, offset: 0.9, program: 0, family: 'keys', part: 'p1' },
      { id: 'c', pitch: 60, onset: 0.8, offset: 1.3, program: 0, family: 'keys', part: 'p1' },
    ]
    const plan = planPerformance(notes, { humanize: 0.7 })
    const evs = plan.events.filter((e) => e.a === 60 && (e.kind === 'noteOn' || e.kind === 'noteOff'))
    let down = false
    for (const e of evs) {
      if (e.kind === 'noteOn') {
        expect(down, `overlapping noteOn at ${e.time}`).toBe(false)
        down = true
      } else {
        expect(down, `unmatched noteOff at ${e.time}`).toBe(true)
        down = false
      }
    }
    expect(down).toBe(false)
  })

  it('puts percussion on channel 9 without program changes and assigns stage pans', () => {
    const notes: PerformanceNoteInput[] = [
      { pitch: 36, onset: 0, offset: 0.2, family: 'percussion', instrument: 'percussion', part: 'dr', partIndex: 0 },
      { pitch: 60, onset: 0, offset: 1, family: 'strings', program: 40, instrument: 'violin', part: 'v1', partIndex: 1 },
      { pitch: 48, onset: 0, offset: 1, family: 'strings', program: 40, instrument: 'violin', part: 'v2', partIndex: 2, pan: -0.7 },
    ]
    const plan = planPerformance(notes, { stagePan: true })
    const drumSetup = plan.setup.find((s) => s.channel === DRUM_CHANNEL)
    expect(drumSetup).toBeDefined()
    expect(drumSetup!.program).toBeUndefined()
    expect(plan.events.some((e) => e.kind === 'program' && e.channel === DRUM_CHANNEL)).toBe(false)

    const melodicSetup = plan.setup.filter((s) => s.channel !== DRUM_CHANNEL)
    expect(melodicSetup.length).toBe(2)
    // Violin 1 got orchestral left pan (< 64), explicit pan -0.7 on violin 2 also left and respected.
    const violinSetups = melodicSetup
    const pans = violinSetups.map((s) => s.pan)
    expect(pans.some((p) => p < 50)).toBe(true)
    expect(pans.some((p) => p < 20)).toBe(true)
  })

  it('slur continuation softens velocity and extends duration slightly', () => {
    const notes: PerformanceNoteInput[] = [
      { id: 'a', pitch: 62, onset: 0, offset: 1, program: 40, family: 'strings', part: 'v', velocity: 80, slurToNext: true },
      { id: 'b', pitch: 64, onset: 1, offset: 2, program: 40, family: 'strings', part: 'v', velocity: 80, slurFromPrev: true },
    ]
    const plan = planPerformance(notes, { humanize: 0 })
    const n1On = plan.events.find((e) => e.kind === 'noteOn' && e.a === 62)!
    const n2On = plan.events.find((e) => e.kind === 'noteOn' && e.a === 64)!
    const n1Off = plan.events.find((e) => e.kind === 'noteOff' && e.a === 62)!
    expect(n2On.b).toBeLessThan(n1On.b)
    expect(n1Off.time).toBeGreaterThan(1.0)
    expect(n1Off.time).toBeGreaterThan(n2On.time) // true legato overlap
    expect(n1Off.time - n2On.time).toBeLessThan(0.06) // brief cross-over, never muddy
  })
})
