import { useEffect, useRef, useState, type MouseEvent } from 'react'
import { artifactUrl, sargamTextUrl } from '../api'
import { downloadWebArtifact } from '../webApi'
import { IS_ANNA, IS_WEB_SERVERLESS } from '../lib/runtime'
import { getCurrentSynthSettings, timelineToSynthNotes } from '../lib/synth'
import type { Job, Timeline } from '../types'
import Icon from './Icon'

interface Props {
  job: Job
  sa: string
  thaat: string
  timeline?: Timeline | null
  scoreTitle?: string
}

const DOWNLOADS: { kind: string; label: string; note: string }[] = [
  { kind: 'musicxml', label: 'MusicXML', note: 'Editable notation for notation apps' },
  { kind: 'pdf', label: 'PDF', note: 'Print-ready sheet' },
  { kind: 'score_midi', label: 'Score MIDI', note: 'Quantized score timing' },
  { kind: 'performance_midi', label: 'Performance MIDI', note: 'Detected performance timing' },
]

const DIAGNOSTICS: { kind: string; label: string }[] = [
  { kind: 'score_doc', label: 'Score document JSON' },
  { kind: 'note_events', label: 'Note events JSON' },
  { kind: 'score_map', label: 'Score map JSON' },
  { kind: 'beat_grid', label: 'Beat grid JSON' },
  { kind: 'timing_csv', label: 'Timing CSV' },
  { kind: 'report', label: 'Report JSON' },
]

export default function ExportBar({ job, sa, thaat, timeline, scoreTitle }: Props) {
  const exportsMap = job.report?.exports ?? {}
  const artifacts = job.artifacts ?? {}

  const [wavBusy, setWavBusy] = useState(false)
  const [wavProgress, setWavProgress] = useState(0)
  const [wavStatus, setWavStatus] = useState<string | null>(null)
  const [wavError, setWavError] = useState<string | null>(null)
  const [downloadBusy, setDownloadBusy] = useState<string | null>(null)
  const [downloadError, setDownloadError] = useState<string | null>(null)
  const cancelRef = useRef<{ cancelled: boolean } | null>(null)

  const handleFileClick = async (kind: string, e: MouseEvent<HTMLAnchorElement>) => {
    if (!IS_WEB_SERVERLESS) return
    e.preventDefault()
    if (downloadBusy) return
    setDownloadBusy(kind)
    setDownloadError(null)
    try {
      await downloadWebArtifact(job.id, kind, { sa, thaat })
    } catch (err) {
      setDownloadError(err instanceof Error ? err.message : String(err))
    } finally {
      setDownloadBusy(null)
    }
  }

  useEffect(() => {
    return () => {
      if (cancelRef.current) cancelRef.current.cancelled = true
    }
  }, [])

  const isAvailable = (kind: string): boolean => {
    if (kind === 'musicxml') return exportsMap.musicxml?.ok !== false
    if (kind === 'pdf') return exportsMap.pdf?.ok === true && Boolean(artifacts.pdf)
    if (kind === 'score_midi') return exportsMap.score_midi?.ok === true && Boolean(artifacts.score_midi)
    if (kind === 'performance_midi') return exportsMap.performance_midi?.ok === true && Boolean(artifacts.performance_midi)
    return true
  }

  const hasPlayableNotes = Boolean(timeline && timeline.notes.some((n) => !n.muted))

  const startWavExport = async () => {
    if (!timeline || wavBusy) return
    const notes = timelineToSynthNotes(timeline)
    if (!notes.length) {
      setWavError('There are no unmuted notes to render into audio.')
      return
    }
    const signal = { cancelled: false }
    cancelRef.current = signal
    setWavBusy(true)
    setWavProgress(0)
    setWavError(null)
    setWavStatus('Preparing sampled instruments…')
    try {
      // Lazy-load the offline synthesis engine (~700 kB) only when WAV export is used.
      const { renderScoreWav, scoreAudioFilename, triggerBlobDownload } = await import('../lib/renderWav')
      const res = await renderScoreWav({
        notes,
        durationSec: timeline.duration_sec,
        measures: timeline.measures,
        settings: getCurrentSynthSettings(),
        onProgress: (f) => {
          setWavProgress(f)
          if (f > 0.02) setWavStatus(`Rendering natural audio… ${Math.round(f * 100)}%`)
        },
        signal,
      })
      if (!res || signal.cancelled) {
        setWavStatus('WAV export cancelled.')
        return
      }
      const name = scoreAudioFilename(scoreTitle || job.title, job.filename.replace(/\.[^.]+$/, ''))
      triggerBlobDownload(res.blob, name)
      setWavStatus(`Saved ${name} (${res.durationSec.toFixed(1)} s, ${(res.byteLength / 1048576).toFixed(1)} MB stereo WAV)`)
    } catch (err) {
      setWavError(err instanceof Error ? err.message : 'Audio rendering failed.')
      setWavStatus(null)
    } finally {
      setWavBusy(false)
      cancelRef.current = null
    }
  }

  const cancelWavExport = () => {
    if (cancelRef.current) cancelRef.current.cancelled = true
    setWavStatus('Cancelling WAV export…')
  }

  return (
    <div className="export-list">
      <div className="export-group">
        {DOWNLOADS.map(({ kind, label, note }) => {
          const ok = isAvailable(kind)
          if (!ok) {
            const err = exportsMap[kind]?.error
            return (
              <span key={kind} className="export-row is-disabled" title={err ? `Unavailable: ${err}` : 'Unavailable'}>
                <span className="export-row-main">
                  <strong>{label}</strong>
                  <small>Unavailable{err ? `: ${err}` : ''}</small>
                </span>
              </span>
            )
          }
          return (
            <a
              key={kind}
              className="export-row"
              href={artifactUrl(job.id, kind)}
              download
              onClick={(e) => void handleFileClick(kind, e)}
            >
              <span className="export-row-main">
                <strong>{downloadBusy === kind ? `${label} — preparing…` : label}</strong>
                <small>{note}</small>
              </span>
              <Icon name="download" size={20} />
            </a>
          )
        })}

        {/* Natural audio (WAV) is a browser download; the Anna bundle delivers
            exports as file cards in the conversation instead. */}
        {!IS_ANNA && (
        <div className="export-row export-wav-card">
          <span className="export-row-main">
            <strong>Natural audio (WAV)</strong>
            <small>
              {hasPlayableNotes
                ? 'Stereo 16-bit audio with sampled instruments, sustain pedal and human phrasing (renders offline)'
                : 'Load a score with unmuted notes to render audio'}
            </small>
          </span>
          <div className="export-wav-actions">
            {!wavBusy ? (
              <button
                type="button"
                className="export-wav-btn"
                disabled={!hasPlayableNotes}
                onClick={() => void startWavExport()}
                title="Render score audio with the same natural instruments and settings used in playback"
              >
                <Icon name="download" size={18} />
                <span>Render</span>
              </button>
            ) : (
              <button type="button" className="export-wav-btn is-cancel" onClick={cancelWavExport}>
                Cancel
              </button>
            )}
          </div>
          {wavBusy && (
            <div className="export-progress" role="progressbar" aria-valuenow={Math.round(wavProgress * 100)} aria-valuemin={0} aria-valuemax={100}>
              <div style={{ width: `${Math.max(2, Math.round(wavProgress * 100))}%` }} />
            </div>
          )}
          {(wavStatus || wavError) && (
            <p className={`export-wav-status${wavError ? ' is-error' : ''}`} role={wavError ? 'alert' : 'status'}>
              {wavError || wavStatus}
            </p>
          )}
        </div>
        )}
      </div>

      {IS_ANNA && (
        <p className="export-wav-status" role="status">
          Exports are delivered as file cards in your Anna conversation.
        </p>
      )}

      {downloadError && (
        <p className="export-wav-status is-error" role="alert">
          {downloadError}
        </p>
      )}

      <div className="export-group">
        <a
          className="export-row"
          href={sargamTextUrl(job.id, { sa, thaat })}
          download
          onClick={(e) => void handleFileClick('sargam_txt', e)}
        >
          <span className="export-row-main">
            <strong>
              {downloadBusy === 'sargam_txt' ? 'Sargam notes (TXT) — preparing…' : 'Sargam notes (TXT)'}
            </strong>
            <small>Sa Re Ga Ma sheet using the current Sa and scale choices</small>
          </span>
          <Icon name="download" size={20} />
        </a>
      </div>

      <details className="export-diagnostics">
        <summary>Diagnostics</summary>
        <div className="export-links">
          {DIAGNOSTICS.map(({ kind, label }) => (
            <a
              key={kind}
              className="link-btn"
              href={artifactUrl(job.id, kind)}
              download
              onClick={(e) => void handleFileClick(kind, e)}
            >
              {label}
            </a>
          ))}
        </div>
      </details>
    </div>
  )
}
