/** Pure helpers for the editable score document ("Studio").
 * Nothing here talks to the network: operations are built as plain objects
 * and sent to /score/ops, which stays the single source of truth. */

import type { ScoreDoc, ScoreMeasure, ScoreNote, ScoreOp, ScorePart, ScoreVoice } from '../types'

export interface NoteLocation {
  part: ScorePart
  partIndex: number
  measure: ScoreMeasure
  measureIndex: number
  voice: ScoreVoice
  staffIndex: number
  voiceNumber: number
  staffLabel: string
  note: ScoreNote
  /** Onset inside the measure, in quarter notes. */
  beat: number
  /** Onset from the start of the score, in quarter notes. */
  absBeat: number
  measureStartBeat: number
  /** True when this note shares its slot with other notes (a chord). */
  inChord: boolean
}

export interface VoiceSlot {
  note: ScoreNote
  members: ScoreNote[]
  measureIndex: number
  staffIndex: number
  voiceNumber: number
  onsetQ: number
  durQ: number
  absBeat: number
  absEnd: number
  rest: boolean
}

export interface HitNote {
  id: string
  measureIndex: number
  partId: string
  staffIndex: number
  staffLabel: string
  offsetQ: number
  pitch: number | null
  rest: boolean
  source: string
}

export const DURATION_KEYS: { digit: string; quarters: number; name: string; short: string }[] = [
  { digit: '7', quarters: 4, name: 'Whole', short: 'whole' },
  { digit: '6', quarters: 2, name: 'Half', short: 'half' },
  { digit: '5', quarters: 1, name: 'Quarter', short: 'quarter' },
  { digit: '4', quarters: 0.5, name: 'Eighth', short: '8th' },
  { digit: '3', quarters: 0.25, name: '16th', short: '16th' },
  { digit: '2', quarters: 0.125, name: '32nd', short: '32nd' },
  { digit: '1', quarters: 0.0625, name: '64th', short: '64th' },
]

/** Durations offered in the inspector for the selected note or rest. */
export const INSPECTOR_DURATIONS: { quarters: number; label: string }[] = [
  { quarters: 6, label: 'Dotted whole' },
  { quarters: 4, label: 'Whole' },
  { quarters: 3, label: 'Dotted half' },
  { quarters: 2, label: 'Half' },
  { quarters: 1.5, label: 'Dotted quarter' },
  { quarters: 1, label: 'Quarter' },
  { quarters: 0.75, label: 'Dotted 8th' },
  { quarters: 0.5, label: 'Eighth' },
  { quarters: 0.375, label: 'Dotted 16th' },
  { quarters: 0.25, label: '16th' },
  { quarters: 0.125, label: '32nd' },
  { quarters: 0.0625, label: '64th' },
]

const DURATION_NAMES: Record<string, string> = {
  '6': 'dotted whole',
  '4': 'whole',
  '3': 'dotted half',
  '2': 'half',
  '1.5': 'dotted quarter',
  '1': 'quarter',
  '0.75': 'dotted eighth',
  '0.5': 'eighth',
  '0.375': 'dotted 16th',
  '0.25': '16th',
  '0.1875': 'dotted 32nd',
  '0.125': '32nd',
  '0.09375': 'dotted 64th',
  '0.0625': '64th',
  '1.333333': 'half triplet',
  '0.666667': 'quarter triplet',
  '0.333333': 'eighth triplet',
  '0.166667': '16th triplet',
  '0.083333': '32nd triplet',
}

export function durationLabel(durQ: number): string {
  const key = String(Math.round(durQ * 1e6) / 1e6)
  if (DURATION_NAMES[key]) return DURATION_NAMES[key]
  const rounded = String(Math.round(durQ * 1000) / 1000)
  if (DURATION_NAMES[rounded]) return DURATION_NAMES[rounded]
  return `${Math.round(durQ * 1000) / 1000} beats`
}

export function formatBeat(q: number): string {
  const rounded = Math.round(q * 1000) / 1000
  return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(2).replace(/0+$/, '').replace(/\.$/, '')
}

const LETTER_BASE: Record<string, number> = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 }

/** Parse a spelled pitch such as "F#4", "Bb3", "C4" into a MIDI number. */
export function spelledToMidi(spelled: string): number | null {
  const match = /^([A-Ga-g])(#{1,2}|x|b{1,2}|-{1,2})?(-?\d+)$/.exec(spelled.trim())
  if (!match) return null
  const letter = match[1].toUpperCase()
  const suffix = match[2] ?? ''
  const octave = Number(match[3])
  let alter = 0
  if (suffix === '#') alter = 1
  else if (suffix === '##' || suffix === 'x') alter = 2
  else if (suffix === 'b' || suffix === '-') alter = -1
  else if (suffix === 'bb' || suffix === '--') alter = -2
  return (octave + 1) * 12 + LETTER_BASE[letter] + alter
}

export type InputAccidental = 'natural' | 'sharp' | 'flat'

/** Pick the octave of `letter` closest to `refPitch`, applying an accidental. */
export function letterToPitch(
  letter: string,
  refPitch: number | null,
  accidental: InputAccidental,
): { pitch: number; spelled: string } {
  const upper = letter.toUpperCase()
  const base = LETTER_BASE[upper]
  const alter = accidental === 'sharp' ? 1 : accidental === 'flat' ? -1 : 0
  const suffix = accidental === 'sharp' ? '#' : accidental === 'flat' ? 'b' : ''
  if (refPitch == null) {
    const octave = 4
    return { pitch: (octave + 1) * 12 + base + alter, spelled: `${upper}${suffix}${octave}` }
  }
  let bestOctave = 4
  let bestDist = Infinity
  for (let octave = 1; octave <= 7; octave++) {
    const midi = (octave + 1) * 12 + base + alter
    if (midi < 0 || midi > 127) continue
    const dist = Math.abs(midi - refPitch)
    if (dist < bestDist) {
      bestDist = dist
      bestOctave = octave
    }
  }
  return { pitch: (bestOctave + 1) * 12 + base + alter, spelled: `${upper}${suffix}${bestOctave}` }
}

export function isPitched(note: ScoreNote): boolean {
  return !note.rest && typeof note.pitch === 'number'
}

export function noteLabel(note: ScoreNote): string {
  if (note.rest) return 'Rest'
  return note.spelled || `MIDI ${note.pitch}`
}

export function measureStarts(part: ScorePart): number[] {
  const starts: number[] = []
  let cursor = 0
  for (const measure of part.measures) {
    starts.push(cursor)
    cursor += measure.length_q
  }
  return starts
}

export function staffLabel(part: ScorePart, staffIndex: number): string {
  return part.staves[staffIndex]?.id || `S${staffIndex + 1}`
}

export function findNote(doc: ScoreDoc, noteId: string | null | undefined): NoteLocation | null {
  if (!noteId) return null
  for (let pIdx = 0; pIdx < doc.parts.length; pIdx++) {
    const part = doc.parts[pIdx]
    const starts = measureStarts(part)
    for (let mIdx = 0; mIdx < part.measures.length; mIdx++) {
      const measure = part.measures[mIdx]
      for (const voice of measure.voices) {
        const index = voice.notes.findIndex((n) => n.id === noteId)
        if (index < 0) continue
        const note = voice.notes[index]
        const siblings = voice.notes.filter(
          (n) =>
            !n.rest &&
            Math.abs(n.onset_q - note.onset_q) <= 1e-4 &&
            Math.abs(n.dur_q - note.dur_q) <= 1e-4,
        )
        return {
          part,
          partIndex: pIdx,
          measure,
          measureIndex: mIdx,
          voice,
          staffIndex: voice.staff,
          voiceNumber: voice.voice,
          staffLabel: staffLabel(part, voice.staff),
          note,
          beat: note.onset_q,
          absBeat: starts[mIdx] + note.onset_q,
          measureStartBeat: starts[mIdx],
          inChord: siblings.length > 1,
        }
      }
    }
  }
  return null
}

/** All tiled events of one voice lane across the whole part, in score order. */
export function voiceSlots(part: ScorePart, staffIndex: number, voiceNumber: number): VoiceSlot[] {
  const starts = measureStarts(part)
  const slots: VoiceSlot[] = []
  part.measures.forEach((measure, mIdx) => {
    for (const voice of measure.voices) {
      if (voice.staff !== staffIndex || voice.voice !== voiceNumber) continue
      const groups = new Map<string, ScoreNote[]>()
      for (const note of voice.notes) {
        const key = `${Math.round(note.onset_q * 1e4)}|${Math.round(note.dur_q * 1e4)}`
        const list = groups.get(key)
        if (list) list.push(note)
        else groups.set(key, [note])
      }
      for (const members of groups.values()) {
        const head = members[0]
        slots.push({
          note: head,
          members,
          measureIndex: mIdx,
          staffIndex,
          voiceNumber,
          onsetQ: head.onset_q,
          durQ: head.dur_q,
          absBeat: starts[mIdx] + head.onset_q,
          absEnd: starts[mIdx] + head.onset_q + head.dur_q,
          rest: Boolean(head.rest),
        })
      }
    }
  })
  slots.sort((a, b) => a.absBeat - b.absBeat)
  return slots
}

/** Notes of the same pitch in the same voice lane, in score order (for ties). */
export function tieLane(doc: ScoreDoc, loc: NoteLocation): NoteLocation[] {
  if (!isPitched(loc.note)) return []
  const starts = measureStarts(loc.part)
  const lane: NoteLocation[] = []
  loc.part.measures.forEach((measure, mIdx) => {
    for (const voice of measure.voices) {
      if (voice.staff !== loc.staffIndex || voice.voice !== loc.voiceNumber) continue
      for (const note of voice.notes) {
        if (note.rest || note.pitch !== loc.note.pitch) continue
        const siblings = voice.notes.filter(
          (n) => !n.rest && Math.abs(n.onset_q - note.onset_q) <= 1e-4 && Math.abs(n.dur_q - note.dur_q) <= 1e-4,
        )
        lane.push({
          part: loc.part,
          partIndex: loc.partIndex,
          measure,
          measureIndex: mIdx,
          voice,
          staffIndex: voice.staff,
          voiceNumber: voice.voice,
          staffLabel: staffLabel(loc.part, voice.staff),
          note,
          beat: note.onset_q,
          absBeat: starts[mIdx] + note.onset_q,
          measureStartBeat: starts[mIdx],
          inChord: siblings.length > 1,
        })
      }
    }
  })
  lane.sort((a, b) => a.absBeat - b.absBeat)
  return lane
}

/** Ops that tie or untie the selected note with its neighbour, keeping both
 * sides of the tie consistent (the engine then re-links the lane). */
export function toggleTieOps(doc: ScoreDoc, loc: NoteLocation): ScoreOp[] {
  if (!isPitched(loc.note)) return []
  const lane = tieLane(doc, loc)
  const index = lane.findIndex((item) => item.note.id === loc.note.id)
  if (index < 0) return []
  const prev =
    index > 0 && Math.abs(lane[index - 1].absBeat + lane[index - 1].note.dur_q - loc.absBeat) <= 1e-3
      ? lane[index - 1]
      : null
  const next = index < lane.length - 1 && Math.abs(lane[index + 1].absBeat - (loc.absBeat + loc.note.dur_q)) <= 1e-3 ? lane[index + 1] : null
  const tie = loc.note.tie ?? null
  const ops: ScoreOp[] = []
  if (tie == null) {
    ops.push({ op: 'set_note', note_id: loc.note.id, patch: { tie: 'start' } })
    if (next) ops.push({ op: 'set_note', note_id: next.note.id, patch: { tie: 'stop' } })
    return ops
  }
  ops.push({ op: 'set_note', note_id: loc.note.id, patch: { tie: null } })
  if (tie === 'start' || tie === 'continue') {
    if (next) ops.push({ op: 'set_note', note_id: next.note.id, patch: { tie: null } })
  }
  if (tie === 'stop' || tie === 'continue') {
    if (prev) ops.push({ op: 'set_note', note_id: prev.note.id, patch: { tie: null } })
  }
  return ops
}

/** The event (note or rest) that starts at `absBeat` in a voice lane. */
export function slotAt(doc: ScoreDoc, part: ScorePart, staffIndex: number, voiceNumber: number, absBeat: number): VoiceSlot | null {
  const slots = voiceSlots(part, staffIndex, voiceNumber)
  for (const slot of slots) {
    if (Math.abs(slot.absBeat - absBeat) <= 1e-3) return slot
  }
  return null
}

/** The slot right after `absBeat` in the same voice lane (next measure included). */
export function slotAfter(doc: ScoreDoc, part: ScorePart, staffIndex: number, voiceNumber: number, absBeat: number): VoiceSlot | null {
  const slots = voiceSlots(part, staffIndex, voiceNumber)
  for (const slot of slots) {
    if (slot.absBeat > absBeat + 1e-3) return slot
  }
  return null
}

/** The pitched note that follows `loc` in the same part (for slurs). */
export function nextPitchedNote(doc: ScoreDoc, loc: NoteLocation): NoteLocation | null {
  const slots = voiceSlots(loc.part, loc.staffIndex, loc.voiceNumber)
  const start = loc.absBeat + loc.note.dur_q
  for (const slot of slots) {
    if (slot.absBeat < start - 1e-3) continue
    if (slot.rest) return null
    const first = slot.members[0]
    return findNote(doc, first.id)
  }
  return null
}

/** Flatten the document into clickable events for the sheet renderer. */
export function buildHitNotes(doc: ScoreDoc): HitNote[] {
  const hits: HitNote[] = []
  doc.parts.forEach((part) => {
    part.measures.forEach((measure, mIdx) => {
      for (const voice of measure.voices) {
        for (const note of voice.notes) {
          hits.push({
            id: note.id,
            measureIndex: mIdx,
            partId: part.id,
            staffIndex: voice.staff,
            staffLabel: staffLabel(part, voice.staff),
            offsetQ: note.onset_q,
            pitch: note.rest ? null : (note.pitch ?? null),
            rest: Boolean(note.rest),
            source: note.source || 'user',
          })
        }
      }
    })
  })
  return hits
}

/** Flattened staff order matching OSMD's MeasureList staff index across parts. */
export function staffOrder(doc: ScoreDoc): { partId: string; staffIndex: number; label: string }[] {
  const out: { partId: string; staffIndex: number; label: string }[] = []
  for (const part of doc.parts) {
    part.staves.forEach((staff, sIdx) => {
      out.push({ partId: part.id, staffIndex: sIdx, label: staff.id || `S${sIdx + 1}` })
    })
  }
  return out
}

export function countWrittenNotes(doc: ScoreDoc): number {
  let count = 0
  for (const part of doc.parts) {
    for (const measure of part.measures) {
      for (const voice of measure.voices) {
        for (const note of voice.notes) {
          if (!note.rest) count += 1
        }
      }
    }
  }
  return count
}

export function countMeasures(doc: ScoreDoc): number {
  return doc.parts[0]?.measures.length ?? 0
}

export const ARTICULATION_LABELS: Record<string, string> = {
  staccato: 'Staccato',
  accent: 'Accent',
  tenuto: 'Tenuto',
  marcato: 'Marcato',
  fermata: 'Fermata',
}

export const CLEF_LABELS: Record<string, string> = {
  treble: 'Treble (G)',
  'treble-8vb': 'Treble 8vb',
  bass: 'Bass (F)',
  alto: 'Alto (C)',
  tenor: 'Tenor (C)',
  percussion: 'Percussion',
}

export const ACCIDENTAL_BUTTONS: { value: string | null; label: string; title: string }[] = [
  { value: 'flat', label: '♭', title: 'Flat' },
  { value: 'natural', label: '♮', title: 'Natural' },
  { value: 'sharp', label: '♯', title: 'Sharp' },
  { value: 'double-flat', label: '𝄫', title: 'Double flat' },
  { value: 'double-sharp', label: '𝄪', title: 'Double sharp' },
  { value: null, label: '×', title: 'Remove accidental sign (keep spelling)' },
]
