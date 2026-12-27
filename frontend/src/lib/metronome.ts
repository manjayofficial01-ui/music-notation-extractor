import type { MeasureInfo } from '../types'

export interface BeatClick {
  time: number
  accent: boolean
}

// Newly generated timelines carry exact tempo- and fermata-aware pulses.
// Older saved scores have just a meter and measure duration.
function pulses(m: MeasureInfo) {
  if (m.pulse_times) return m.pulse_times
  const [n, d] = m.meter.split('/').map(Number)
  const unit = 4 / d
  const step = d === 8 && n % 3 === 0 || d === 4 && n >= 6 && n % 3 === 0 ? 3 : 1
  const starts = m.meter === '5/8' ? [0, 2] : m.meter === '7/8' ? [0, 2, 4] :
    Array.from({ length: Math.min(64, n / step) }, (_, i) => i * step)
  const padding = m.is_pickup ? n * unit - m.length_q : 0
  return starts.map(i => i * unit - padding).filter(q => q >= 0 && q < m.length_q)
    .map(q => m.start_sec + (m.end_sec - m.start_sec) * q / m.length_q)
}

export function buildBeats(measures: MeasureInfo[], bpm: number, duration: number): BeatClick[] {
  if (measures.length) {
    return measures.flatMap(m => pulses(m).map((time, i) => ({ time, accent: !m.is_pickup && i === 0 })))
  }
  const step = 60 / (bpm > 0 ? bpm : 120)
  const length = Math.min(4000, Math.max(1, Math.ceil(duration / step)))
  return Array.from({ length }, (_, i) => ({ time: i * step, accent: i % 4 === 0 }))
}

export function countInPlan(measures: MeasureInfo[], bpm: number, rate: number) {
  const bar = measures.find(m => !m.is_pickup && m.end_sec > m.start_sec)
  if (bar) {
    return {
      clicks: pulses(bar).map(time => (time - bar.start_sec) / rate),
      duration: (bar.end_sec - bar.start_sec) / rate,
    }
  }
  const step = 60 / (bpm > 0 ? bpm : 120) / rate
  return { clicks: [0, step, 2 * step, 3 * step], duration: 4 * step }
}
