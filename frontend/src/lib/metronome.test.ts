import { expect, it } from 'vitest'
import { buildBeats, countInPlan } from './metronome'

const seven = {
  number: 1, start_q: 0, length_q: 3.5, meter: '7/8', is_pickup: false,
  start_sec: 1, end_sec: 2.75, pulse_times: [1, 1.5, 2],
}

it('retains uneven pulses during practice and half-speed count-in', () => {
  expect(buildBeats([seven], 120, 3).map(b => b.time)).toEqual([1, 1.5, 2])
  expect(countInPlan([seven], 120, .5)).toEqual({ clicks: [0, 1, 2], duration: 3.5 })
})

it('does not compress a full bar into a pickup or accent it as a downbeat', () => {
  const pickup = { ...seven, is_pickup: true, start_sec: 0, end_sec: 1, length_q: 2, pulse_times: [.25] }
  expect(buildBeats([pickup, seven], 120, 3).slice(0, 2)).toEqual([
    { time: .25, accent: false }, { time: 1, accent: true },
  ])
  expect(countInPlan([pickup, seven], 120, 1).duration).toEqual(1.75)
})
