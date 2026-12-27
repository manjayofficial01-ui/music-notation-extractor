const SHARP_NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']

export function pitchName(midi: number): string {
  const pc = ((Math.round(midi) % 12) + 12) % 12
  const octave = Math.floor(Math.round(midi) / 12) - 1
  return `${SHARP_NAMES[pc]}${octave}`
}

const MAJOR_SIGNATURES: Record<string, number> = {
  'C major': 0, 'Db major': -5, 'D major': 2, 'Eb major': -3, 'E major': 4, 'F major': -1,
  'F# major': 6, 'G major': 1, 'Ab major': -4, 'A major': 3, 'Bb major': -2, 'B major': 5,
}

const FLAT_SPELLING: Record<number, string> = { 1: 'Db', 3: 'Eb', 6: 'Gb', 8: 'Ab', 10: 'Bb' }
const SHARP_SPELLING: Record<number, string> = { 1: 'C#', 3: 'D#', 6: 'F#', 8: 'G#', 10: 'A#' }

/** Display-only pitch spelling for the event list; the engine owns score spelling. */
export function spellPitch(midi: number, keyName: string | null | undefined): string {
  if (!keyName) return pitchName(midi)
  const sig = MAJOR_SIGNATURES[keyName] ?? 0
  const pc = ((Math.round(midi) % 12) + 12) % 12
  const octave = Math.floor(Math.round(midi) / 12) - 1
  const base = SHARP_NAMES[pc]
  if (!base.includes('#')) return `${base}${octave}`
  if (sig < 0 && FLAT_SPELLING[pc]) return `${FLAT_SPELLING[pc]}${octave}`
  if (sig > 0 && SHARP_SPELLING[pc]) return `${SHARP_SPELLING[pc]}${octave}`
  return `${base}${octave}`
}

export function formatTime(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) sec = 0
  const m = Math.floor(sec / 60)
  const s = sec - m * 60
  return `${m}:${s.toFixed(1).padStart(4, '0')}`
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}
