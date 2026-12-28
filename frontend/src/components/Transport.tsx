import { useEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { mediaUrl } from '../api'
import { buildBeats, countInPlan, type BeatClick } from '../lib/metronome'
import {
  SynthPlayer,
  loadSavedSynthSettings,
  type SynthEngineStatus,
  type SynthNote,
  type SynthPlaybackSettings,
} from '../lib/synth'
import {
  getSoundfontState,
  setCustomSoundfont,
  subscribeSoundfont,
  useDefaultSoundfont,
  type SoundfontState,
} from '../lib/soundfont'
import type { MeasureInfo, NoteEvent, TimelineMeasure } from '../types'
import Icon from './Icon'

export interface SeekRequest {
  time: number
  nonce: number
}

export interface RateRequest {
  value: number
  nonce: number
}

export interface LoopRange {
  start: number
  end: number
  label: string
}

interface Props {
  jobId: string
  filename: string
  mediaType?: string | null
  events: NoteEvent[]
  measures: MeasureInfo[]
  bpm: number
  fallbackDuration: number
  loopRange?: LoopRange | null
  loopEnabled: boolean
  allowOriginal?: boolean
  /** When present, the synth plays the engine timeline (written score) instead of raw events. */
  scoreNotes?: SynthNote[] | null
  scoreDuration?: number | null
  /** Played timeline measures (with repeats/fermatas) for beat-duration-aware phrasing. */
  timelineMeasures?: TimelineMeasure[] | null
  onLoopEnabled: (value: boolean) => void
  seekRequest: SeekRequest | null
  /** External practice controls can request a reduced playback rate. */
  rateRequest?: RateRequest | null
  onTime: (time: number) => void
}

function clock(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) sec = 0
  const m = Math.floor(sec / 60)
  const s = Math.floor(sec - m * 60)
  return `${m}:${String(s).padStart(2, '0')}`
}

function applyMediaRate(el: HTMLMediaElement, value: number) {
  el.defaultPlaybackRate = value
  el.playbackRate = value
  const legacy = el as HTMLMediaElement & {
    webkitPreservesPitch?: boolean
    mozPreservesPitch?: boolean
    preservesPitch?: boolean
  }
  legacy.preservesPitch = true
  legacy.webkitPreservesPitch = true
  legacy.mozPreservesPitch = true
}

export default function Transport(props: Props) {
  const { jobId, filename, mediaType, events, measures, bpm, fallbackDuration, loopEnabled } = props
  const allowOriginal = props.allowOriginal !== false
  const loopRange = props.loopRange ?? null
  const [sourceMode, setSourceMode] = useState<'original' | 'synth'>(allowOriginal ? 'original' : 'synth')
  const [playing, setPlaying] = useState(false)
  const [mediaDuration, setMediaDuration] = useState(0)
  const [displayTime, setDisplayTime] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [rate, setRate] = useState(1)
  const [metronome, setMetronome] = useState(false)
  const [countIn, setCountIn] = useState(false)
  const [countingIn, setCountingIn] = useState(false)
  const [soundOpen, setSoundOpen] = useState(false)
  const [soundSettings, setSoundSettings] = useState<SynthPlaybackSettings>(() => loadSavedSynthSettings())
  const [engineStatus, setEngineStatus] = useState<SynthEngineStatus>({ mode: 'idle', label: 'Natural sound' })
  const [sfState, setSfState] = useState<SoundfontState>(() => getSoundfontState())
  const [sfMessage, setSfMessage] = useState<string | null>(null)
  const sfFileInputRef = useRef<HTMLInputElement | null>(null)

  const mediaRef = useRef<HTMLMediaElement | null>(null)
  const synthRef = useRef<SynthPlayer | null>(null)
  const loopRef = useRef({ enabled: false, start: 0, end: 0 })
  const sourceModeRef = useRef<'original' | 'synth'>(allowOriginal ? 'original' : 'synth')
  const playingRef = useRef(false)
  const durationRef = useRef(1)
  const onTimeRef = useRef(props.onTime)
  const rateRef = useRef(1)
  const metronomeRef = useRef(false)
  const countInRef = useRef(false)
  const countingInRef = useRef(false)
  const countInTimerRef = useRef<number | null>(null)
  const clickCtxRef = useRef<AudioContext | null>(null)
  const clickNodesRef = useRef<OscillatorNode[]>([])
  const nextBeatRef = useRef(0)
  const lastTickRef = useRef(0)

  const scoreNotes = props.scoreNotes ?? null
  const scoreDuration = props.scoreDuration ?? null
  const usesScoreTimeline = scoreNotes != null && scoreDuration != null

  // The synth (and therefore the whole transport when there is no original
  // recording) runs on the score timeline, which already unrolls repeats and
  // applies tempo changes, dynamics, articulations and part mute/volume.
  const eventTail = usesScoreTimeline ? 0 : events.reduce((max, e) => Math.max(max, e.offset), 0)
  const synthDuration = Math.max(
    0.5,
    usesScoreTimeline ? (scoreDuration as number) : fallbackDuration,
    eventTail,
  )
  const duration = sourceMode === 'original' && mediaDuration > 0 ? mediaDuration : synthDuration

  onTimeRef.current = props.onTime
  durationRef.current = duration
  playingRef.current = playing
  sourceModeRef.current = sourceMode
  rateRef.current = rate
  metronomeRef.current = metronome
  countInRef.current = countIn

  const isVideo = Boolean(mediaType && mediaType.startsWith('video/')) || /\.(mp4|mov|mkv|webm)$/i.test(filename || '')
  const beats = useMemo(
    () => buildBeats(measures, bpm, Math.max(0.5, fallbackDuration, synthDuration)),
    [measures, bpm, fallbackDuration, synthDuration],
  )
  const beatsRef = useRef<BeatClick[]>([])
  beatsRef.current = beats

  const ensureClickContext = (): AudioContext => {
    if (!clickCtxRef.current) {
      const Ctor = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
      clickCtxRef.current = new Ctor()
    }
    const ctx = clickCtxRef.current
    if (ctx.state === 'suspended') void ctx.resume()
    return ctx
  }

  const clickAt = (when: number, accent: boolean) => {
    try {
      const ctx = ensureClickContext()
      const osc = ctx.createOscillator()
      const gain = ctx.createGain()
      osc.type = 'square'
      osc.frequency.value = accent ? 1250 : 820
      gain.gain.setValueAtTime(0.0001, when)
      gain.gain.exponentialRampToValueAtTime(accent ? 0.42 : 0.26, when + 0.004)
      gain.gain.exponentialRampToValueAtTime(0.0001, when + 0.055)
      osc.connect(gain)
      gain.connect(ctx.destination)
      osc.start(when)
      osc.stop(when + 0.065)
      clickNodesRef.current.push(osc)
      osc.onended = () => {
        clickNodesRef.current = clickNodesRef.current.filter((node) => node !== osc)
        try {
          osc.disconnect()
          gain.disconnect()
        } catch {
          // already disconnected
        }
      }
    } catch {
      // Audio click is optional; never block playback if WebAudio fails.
    }
  }

  const stopClicks = () => {
    for (const osc of clickNodesRef.current) {
      try {
        osc.stop()
      } catch {
        // already stopped
      }
    }
    clickNodesRef.current = []
  }

  const findNextBeat = (t: number): number => {
    const list = beatsRef.current
    let i = 0
    while (i < list.length && list[i].time < t - 0.05) i++
    return i
  }

  useEffect(() => {
    const player = new SynthPlayer(loadSavedSynthSettings())
    player.onStatusChange = (s) => setEngineStatus(s)
    synthRef.current = player
    return () => {
      player.dispose()
      if (countInTimerRef.current != null) window.clearTimeout(countInTimerRef.current)
      stopClicks()
      if (clickCtxRef.current) {
        void clickCtxRef.current.close().catch(() => undefined)
        clickCtxRef.current = null
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Keep the original recording at its natural pitch while changing practice speed.
  useEffect(() => {
    const el = mediaRef.current
    if (el) applyMediaRate(el, rate)
    synthRef.current?.setRate(rate)
  }, [rate])

  useEffect(() => {
    if (!allowOriginal && sourceMode !== 'synth') setSourceMode('synth')
  }, [allowOriginal, sourceMode])

  // Preload natural sampled instruments as soon as score playback is active so
  // pressing Play starts immediately with no first-note delay.
  useEffect(() => {
    if (sourceMode === 'synth') {
      void synthRef.current?.preload()
    }
  }, [sourceMode, jobId])

  useEffect(() => subscribeSoundfont((s) => setSfState(s)), [])

  const updateSoundSettings = (patch: Partial<SynthPlaybackSettings>) => {
    setSoundSettings((prev) => ({ ...prev, ...patch }))
    synthRef.current?.setSettings(patch)
  }

  const onPickCustomSf2 = async (file: File | undefined) => {
    if (!file) return
    setSfMessage(`Reading ${file.name}…`)
    try {
      const buf = await file.arrayBuffer()
      setCustomSoundfont(file.name.replace(/\.sf2$/i, ''), buf)
      await synthRef.current?.reloadSoundfont()
      setSfMessage(`Using custom SoundFont: ${file.name}`)
    } catch (err) {
      setSfMessage(err instanceof Error ? err.message : 'Could not load that SoundFont file.')
    } finally {
      if (sfFileInputRef.current) sfFileInputRef.current.value = ''
    }
  }

  const onResetDefaultSf2 = async () => {
    useDefaultSoundfont()
    await synthRef.current?.reloadSoundfont()
    setSfMessage('Switched back to bundled GeneralUser GS.')
  }

  // A shorter score (or one with repeats removed) must not leave the playhead past the end.
  useEffect(() => {
    if (displayTime > duration + 0.05) {
      setDisplayTime(duration)
      if (sourceModeRef.current === 'synth') synthRef.current?.seek(duration)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [duration])

  useEffect(() => {
    loopRef.current = {
      enabled: Boolean(loopEnabled && loopRange && loopRange.end > loopRange.start),
      start: loopRange ? loopRange.start : 0,
      end: loopRange ? loopRange.end : 0,
    }
  }, [loopEnabled, loopRange])

  useEffect(() => {
    if (!playing) return
    const iv = window.setInterval(() => {
      if (countingInRef.current) return
      let t: number
      if (sourceModeRef.current === 'original') {
        t = mediaRef.current?.currentTime ?? 0
      } else {
        t = synthRef.current?.getTime() ?? 0
      }
      const lp = loopRef.current
      if (lp.enabled && lp.end > lp.start && t >= lp.end - 0.03) {
        if (sourceModeRef.current === 'original' && mediaRef.current) {
          mediaRef.current.currentTime = lp.start
          if (mediaRef.current.paused) {
            void mediaRef.current.play().catch(() => undefined)
          }
        } else {
          synthRef.current?.seek(lp.start)
        }
        t = lp.start
      }
      if (sourceModeRef.current === 'synth' && t >= durationRef.current - 0.03) {
        synthRef.current?.pause()
        stopClicks()
        setPlaying(false)
        setDisplayTime(durationRef.current)
        onTimeRef.current(durationRef.current)
        return
      }
      // Metronome follows the actual playback position, so it stays aligned
      // at 0.5x-1.0x speed, after seeking and while looping.
      if (metronomeRef.current) {
        const list = beatsRef.current
        if (t < lastTickRef.current - 0.12) nextBeatRef.current = findNextBeat(t)
        while (nextBeatRef.current < list.length && list[nextBeatRef.current].time < t - 0.12) {
          nextBeatRef.current += 1
        }
        const next = list[nextBeatRef.current]
        if (next && t >= next.time - 0.015 && t <= next.time + 0.2) {
          const ctx = ensureClickContext()
          clickAt(ctx.currentTime + 0.006, next.accent)
          nextBeatRef.current += 1
        }
      }
      lastTickRef.current = t
      setDisplayTime(t)
      onTimeRef.current(t)
    }, 40)
    return () => window.clearInterval(iv)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playing])

  const getTime = (): number => {
    if (sourceMode === 'original') return mediaRef.current?.currentTime ?? displayTime
    return synthRef.current?.getTime() ?? displayTime
  }

  const seekInternal = (raw: number) => {
    const clamped = Math.max(0, Math.min(durationRef.current, raw))
    if (sourceMode === 'original') {
      if (mediaRef.current) mediaRef.current.currentTime = clamped
    } else {
      synthRef.current?.seek(clamped)
    }
    setDisplayTime(clamped)
    nextBeatRef.current = findNextBeat(clamped)
    lastTickRef.current = clamped
    props.onTime(clamped)
  }

  useEffect(() => {
    if (props.seekRequest) seekInternal(props.seekRequest.time)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.seekRequest?.nonce])

  useEffect(() => {
    if (props.rateRequest) setRate(Math.max(0.5, Math.min(1, props.rateRequest.value)))
  }, [props.rateRequest?.nonce])

  const startPlayback = (startAt: number) => {
    if (sourceModeRef.current === 'original') {
      const el = mediaRef.current
      if (!el) return
      applyMediaRate(el, rateRef.current)
      try {
        el.currentTime = startAt
      } catch {
        // ignore seek errors on unloaded metadata
      }
      nextBeatRef.current = findNextBeat(startAt)
      lastTickRef.current = startAt
      el.play()
        .then(() => setPlaying(true))
        .catch((err: Error) => {
          setError(`Could not play the recording: ${err.message}`)
          setPlaying(false)
        })
    } else {
      const player = synthRef.current
      if (!player) return
      const list: SynthNote[] = usesScoreTimeline
        ? (scoreNotes as SynthNote[])
        : events.map((e) => ({
            id: e.id != null ? String(e.id) : undefined,
            pitch: e.pitch,
            onset: e.onset,
            offset: e.offset,
            velocity: e.velocity ?? undefined,
            family: 'keys',
            program: 0,
          }))
      const total = usesScoreTimeline ? Math.max(0.5, scoreDuration as number) : synthDuration
      const perfMeasures = props.timelineMeasures ?? measures
      player.setEvents(list, total, perfMeasures)
      player.setRate(rateRef.current)
      nextBeatRef.current = findNextBeat(startAt)
      lastTickRef.current = startAt
      player.play(startAt)
      setPlaying(true)
    }
  }

  const beginCountIn = (startAt: number) => {
    const ctx = ensureClickContext()
    const plan = countInPlan(measures, bpm, rateRef.current)
    countingInRef.current = true
    setCountingIn(true)
    setPlaying(true)
    setDisplayTime(0)
    props.onTime(0)
    const base = ctx.currentTime + 0.08
    plan.clicks.forEach((time, i) => clickAt(base + time, i === 0))
    if (countInTimerRef.current != null) window.clearTimeout(countInTimerRef.current)
    countInTimerRef.current = window.setTimeout(() => {
      countInTimerRef.current = null
      if (!countingInRef.current) return
      countingInRef.current = false
      setCountingIn(false)
      startPlayback(startAt)
    }, (plan.duration + 0.08) * 1000)
  }

  const play = () => {
    setError(null)
    const atEnd = displayTime >= duration - 0.03
    const atStart = displayTime < 0.05 || atEnd
    const startAt = atEnd ? 0 : displayTime
    if (atStart && countInRef.current) {
      beginCountIn(startAt)
      return
    }
    startPlayback(startAt)
  }

  const pause = () => {
    if (countInTimerRef.current != null) {
      window.clearTimeout(countInTimerRef.current)
      countInTimerRef.current = null
    }
    const wasCounting = countingInRef.current
    countingInRef.current = false
    setCountingIn(false)
    stopClicks()
    if (sourceMode === 'original') mediaRef.current?.pause()
    else synthRef.current?.pause()
    setPlaying(false)
    if (wasCounting) {
      setDisplayTime(0)
      props.onTime(0)
      return
    }
    const t = getTime()
    setDisplayTime(t)
    props.onTime(t)
  }

  // Explicit Stop (PDF §2 "Specify seek, pause, stop, ties, repeats"): pause
  // releases synth voices and metronome clicks, then the playhead returns to 0.
  const stop = () => {
    if (countInTimerRef.current != null) {
      window.clearTimeout(countInTimerRef.current)
      countInTimerRef.current = null
    }
    countingInRef.current = false
    setCountingIn(false)
    pause()
    if (sourceMode === 'original' && mediaRef.current) mediaRef.current.currentTime = 0
    else synthRef.current?.seek(0)
    nextBeatRef.current = findNextBeat(0)
    lastTickRef.current = 0
    setDisplayTime(0)
    props.onTime(0)
  }

  const togglePlay = () => {
    if (playing) pause()
    else play()
  }

  const switchMode = (mode: 'original' | 'synth') => {
    if (mode === sourceMode || (mode === 'original' && !allowOriginal)) return
    const t = displayTime
    if (countInTimerRef.current != null) {
      window.clearTimeout(countInTimerRef.current)
      countInTimerRef.current = null
    }
    if (countingInRef.current) {
      countingInRef.current = false
      setCountingIn(false)
      stopClicks()
    }
    if (playing) {
      if (sourceMode === 'original') mediaRef.current?.pause()
      else synthRef.current?.pause()
      setPlaying(false)
    }
    if (mode === 'synth') {
      void synthRef.current?.preload()
      synthRef.current?.setRate(rateRef.current)
      synthRef.current?.seek(Math.min(t, synthDuration))
    } else if (mediaRef.current) {
      applyMediaRate(mediaRef.current, rateRef.current)
      try {
        const max = Number.isFinite(mediaRef.current.duration) ? mediaRef.current.duration : t
        mediaRef.current.currentTime = Math.min(t, max)
      } catch {
        // ignore
      }
    }
    setSourceMode(mode)
  }

  const onLoadedMetadata = () => {
    const el = mediaRef.current
    if (el && Number.isFinite(el.duration) && el.duration > 0) {
      setMediaDuration(el.duration)
      applyMediaRate(el, rateRef.current)
    }
  }

  const onEnded = () => {
    const lp = loopRef.current
    if (lp.enabled && lp.end > lp.start) {
      seekInternal(lp.start)
      void mediaRef.current?.play().catch(() => undefined)
      return
    }
    stopClicks()
    setPlaying(false)
    const t = mediaRef.current?.currentTime ?? duration
    setDisplayTime(t)
    props.onTime(t)
  }

  const pct = Math.max(0, Math.min(100, (displayTime / Math.max(0.1, duration)) * 100))
  // Sampled score playback is available in every build, including Anna.
  const playUnavailable = false

  return (
    <div className="transport">
      <div className="transport-row">
        <button
          type="button"
          className="transport-play"
          onPointerDown={() => {
            if (sourceModeRef.current === 'synth') void synthRef.current?.preload()
          }}
          onClick={togglePlay}
          aria-label={playing ? 'Pause' : 'Play'}
          disabled={playUnavailable}
          title={playUnavailable ? 'Playback is unavailable for this score.' : undefined}
        >
          <Icon name={playing ? 'pause' : 'play'} size={20} />
          <span>{playing ? 'Pause' : 'Play'}</span>
        </button>
        <button
          type="button"
          className="transport-stop"
          onClick={stop}
          aria-label="Stop and return to start"
          title={playUnavailable ? undefined : 'Stop and return to start'}
          disabled={playUnavailable}
        >
          <Icon name="stop" size={18} />
          <span>Stop</span>
        </button>
        <span className="transport-time" aria-live="off">
          {clock(displayTime)} <span>/ {clock(duration)}</span>
        </span>
        <input
          type="range"
          className="seek"
          aria-label="Seek through recording"
          min={0}
          max={Math.max(0.1, duration)}
          step={0.05}
          value={Math.min(displayTime, duration)}
          style={{ '--seek-pct': `${pct}%` } as CSSProperties}
          onChange={(e) => seekInternal(Number(e.target.value))}
        />
        <button
          type="button"
          className={`transport-toggle${loopEnabled && loopRange ? ' is-on' : ''}`}
          aria-pressed={loopEnabled && Boolean(loopRange)}
          disabled={!loopRange}
          title={loopRange ? `Loop ${loopRange.label}` : 'Choose a measure on the sheet to loop it'}
          onClick={() => props.onLoopEnabled(!loopEnabled)}
        >
          <Icon name="loop" size={20} />
          <span>{loopRange ? `Loop ${loopRange.label}` : 'Loop'}</span>
        </button>
        <div className="transport-source" role="group" aria-label="Playback source">
          {allowOriginal && (
            <button
              type="button"
              className={sourceMode === 'original' ? 'is-on' : ''}
              aria-pressed={sourceMode === 'original'}
              aria-label="Original recording"
              title="Original recording"
              onClick={() => switchMode('original')}
            >
              Original
            </button>
          )}
          <button
            type="button"
            className={sourceMode === 'synth' ? 'is-on' : ''}
            aria-pressed={sourceMode === 'synth'}
            aria-label="Natural score playback"
            title="Play the score with sampled instruments (SoundFont) and human phrasing"
            onClick={() => switchMode('synth')}
          >
            Natural score
          </button>
        </div>
      </div>

      <div className="transport-practice" role="group" aria-label="Practice tools">
        <label className="transport-rate">
          <span>Speed</span>
          <input
            type="range"
            min={0.5}
            max={1}
            step={0.05}
            value={rate}
            aria-label="Practice playback speed without changing pitch"
            onChange={(e) => setRate(Number(e.target.value))}
          />
          <output aria-live="off">{rate.toFixed(2)}×</output>
        </label>
        <button
          type="button"
          className={`transport-toggle${metronome ? ' is-on' : ''}`}
          aria-pressed={metronome}
          title="Click on every beat of the score; accent the downbeat"
          onClick={() => setMetronome((v) => !v)}
        >
          Metronome
        </button>
        <button
          type="button"
          className={`transport-toggle${countIn ? ' is-on' : ''}`}
          aria-pressed={countIn}
          title="Play one measure of clicks before starting from the beginning"
          onClick={() => setCountIn((v) => !v)}
        >
          Count-in
        </button>
        {countingIn && <span className="transport-count-in" role="status">Count-in…</span>}
        <button
          type="button"
          className={`transport-toggle${soundOpen ? ' is-on' : ''}`}
          aria-pressed={soundOpen}
          aria-expanded={soundOpen}
          title="Natural instrument sound, human phrasing, reverb and sustain pedal settings"
          onClick={() => setSoundOpen((v) => !v)}
        >
          Sound
        </button>
      </div>

      {sourceMode === 'synth' && soundOpen && (
        <div className="transport-sound-panel" role="group" aria-label="Natural playback sound settings">
          <div className="transport-sound-grid">
            <label className="transport-sound-field">
              <span>Human phrasing</span>
              <input
                type="range"
                min={0}
                max={1}
                step={0.05}
                value={soundSettings.humanize}
                aria-label="Human phrasing amount"
                onChange={(e) => updateSoundSettings({ humanize: Number(e.target.value) })}
              />
              <output>{Math.round(soundSettings.humanize * 100)}%</output>
            </label>
            <label className="transport-sound-field">
              <span>Reverb</span>
              <input
                type="range"
                min={0}
                max={1}
                step={0.05}
                value={soundSettings.reverb}
                aria-label="Reverb amount"
                onChange={(e) => updateSoundSettings({ reverb: Number(e.target.value) })}
              />
              <output>{Math.round(soundSettings.reverb * 100)}%</output>
            </label>
            <label className="transport-sound-field">
              <span>Volume</span>
              <input
                type="range"
                min={0}
                max={1.5}
                step={0.05}
                value={soundSettings.masterVolume}
                aria-label="Natural playback volume"
                onChange={(e) => updateSoundSettings({ masterVolume: Number(e.target.value) })}
              />
              <output>{Math.round(soundSettings.masterVolume * 100)}%</output>
            </label>
            <div className="transport-sound-toggles">
              <button
                type="button"
                className={`transport-toggle${soundSettings.pedal === 'auto' ? ' is-on' : ''}`}
                aria-pressed={soundSettings.pedal === 'auto'}
                title="Legato sustain pedal on piano parts (automatically releases on harmony changes)"
                onClick={() => updateSoundSettings({ pedal: soundSettings.pedal === 'auto' ? 'off' : 'auto' })}
              >
                Pedal {soundSettings.pedal === 'auto' ? 'Auto' : 'Off'}
              </button>
              <button
                type="button"
                className={`transport-toggle${soundSettings.stagePan ? ' is-on' : ''}`}
                aria-pressed={soundSettings.stagePan}
                title="Place instruments across the stereo stage (respects explicit part pan)"
                onClick={() => updateSoundSettings({ stagePan: !soundSettings.stagePan })}
              >
                Stage pan
              </button>
              <button
                type="button"
                className={`transport-toggle${soundSettings.melodyLead ? ' is-on' : ''}`}
                aria-pressed={soundSettings.melodyLead}
                title="Project the melody voice above accompaniment"
                onClick={() => updateSoundSettings({ melodyLead: !soundSettings.melodyLead })}
              >
                Melody lead
              </button>
            </div>
          </div>
          <div className="transport-soundfont-row">
            <span className="transport-sf-name">
              SoundFont: <strong>{sfState.name}</strong>
              {sfState.custom ? ' (custom)' : ''}
            </span>
            <input
              ref={sfFileInputRef}
              type="file"
              accept=".sf2"
              style={{ display: 'none' }}
              aria-label="Load custom SF2 SoundFont file"
              onChange={(e) => void onPickCustomSf2(e.target.files?.[0])}
            />
            <button
              type="button"
              className="transport-link-btn"
              onClick={() => sfFileInputRef.current?.click()}
              title="Load your own .sf2 SoundFont file (session only, never uploaded)"
            >
              Custom SoundFont…
            </button>
            {sfState.custom && (
              <button type="button" className="transport-link-btn" onClick={() => void onResetDefaultSf2()}>
                Use GeneralUser GS
              </button>
            )}
          </div>
          {sfMessage && <p className="transport-sf-msg">{sfMessage}</p>}
        </div>
      )}

      {sourceMode === 'synth' && (
        <div className="transport-note transport-note-status">
          <span className={`transport-sound-badge is-${engineStatus.mode}`} role="status">
            <span className="transport-sound-dot" aria-hidden="true" />
            {engineStatus.label}
          </span>
          {engineStatus.mode === 'loading' && (
            <span className="transport-sf-progress">{Math.round(engineStatus.progress * 100)}%</span>
          )}
          {engineStatus.mode === 'fallback' && (
            <span className="transport-sf-reason" title={engineStatus.reason}>
              Using fallback synth — SoundFont samples could not be loaded.
            </span>
          )}
        </div>
      )}
      {sourceMode === 'synth' && (
        <p className="transport-note">
          {usesScoreTimeline
            ? allowOriginal
              ? 'Plays the written score with sampled instruments, dynamics, articulations and sustain pedal (not the recording). Export WAV from the Export drawer.'
              : 'Plays the written score with sampled instruments, dynamics, articulations and sustain pedal. Export WAV from the Export drawer.'
            : allowOriginal
              ? 'Plays detected notes with sampled instruments, not the recording.'
              : 'Imported score: plays the imported notes with sampled instruments.'}
        </p>
      )}
      {error && (
        <p className="transport-error" role="alert">
          {error}
        </p>
      )}
      {allowOriginal && (
        <div className={sourceMode === 'synth' ? 'media-hidden' : isVideo ? 'source-video-wrap' : 'media-hidden'}>
          {isVideo ? (
            <video
              ref={(el) => {
                mediaRef.current = el
              }}
              className="source-video"
              src={mediaUrl(jobId)}
              playsInline
              preload="metadata"
              onLoadedMetadata={onLoadedMetadata}
              onEnded={onEnded}
            />
          ) : (
            <audio
              ref={(el) => {
                mediaRef.current = el
              }}
              src={mediaUrl(jobId)}
              preload="metadata"
              onLoadedMetadata={onLoadedMetadata}
              onEnded={onEnded}
            />
          )}
        </div>
      )}
    </div>
  )
}
