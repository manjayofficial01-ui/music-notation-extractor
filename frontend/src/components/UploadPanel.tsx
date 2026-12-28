import { useRef, useState } from 'react'
import { formatBytes } from '../lib/pitch'
import { IS_ANNA, IS_WEB_SERVERLESS } from '../lib/runtime'
import { WEB_MAX_AUDIO_SECONDS, WEB_MAX_SOURCE_BYTES, WEB_MAX_UPLOAD_BYTES } from '../lib/webAudioPrepare'
import { downloadPianoModel } from '../api'
import type { Health } from '../types'
import Icon from './Icon'

export interface UploadHints {
  refineOffsets: boolean
  /** Detection engine name; omitted for the default. */
  backend?: string
  key?: string
  timeSignature?: string
}

interface Props {
  health: Health | null
  busy: boolean
  /** Optional status text while a recording is being converted or analysed. */
  busyLabel?: string
  onUpload: (file: File, mode: string, hints: UploadHints) => Promise<void>
  onImport: (file: File) => Promise<void>
  /** Re-read server status after a model download changes which engines are available. */
  onHealthRefresh?: () => void
}

const DEFAULT_EXTENSIONS = ['wav', 'mp3', 'flac', 'm4a', 'ogg', 'mp4', 'mov', 'mkv', 'webm']
const HINT_ORDER = ['wav', 'mp3', 'flac', 'm4a', 'ogg']

const AUTO_FAST_DURATION_SEC = 90

function formatDuration(sec: number): string {
  const s = Math.max(0, Math.round(sec))
  const m = Math.floor(s / 60)
  const r = s % 60
  return m > 0 ? `${m}m ${r}s` : `${r}s`
}

/** High-resolution piano takes ~0.5–1.4 s per second of audio on CPU (depending on load/thermals). */
function estimateHiResMinutes(sec: number): string {
  const lo = Math.max(10, Math.round(sec * 0.55))
  const hi = Math.max(lo + 5, Math.round(sec * 1.4))
  if (hi < 90) return `~${lo}–${hi}s`
  return `~${Math.max(1, Math.round(lo / 60))}–${Math.max(2, Math.round(hi / 60))} min`
}

function probeMediaDuration(file: File): Promise<number | null> {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file)
    const el = document.createElement(file.type.startsWith('video/') ? 'video' : 'audio')
    const done = (dur: number | null) => {
      el.removeAttribute('src')
      el.load()
      URL.revokeObjectURL(url)
      resolve(dur && Number.isFinite(dur) && dur > 0 ? dur : null)
    }
    const timer = window.setTimeout(() => done(null), 4000)
    el.preload = 'metadata'
    el.onloadedmetadata = () => {
      window.clearTimeout(timer)
      done(el.duration)
    }
    el.onerror = () => {
      window.clearTimeout(timer)
      done(null)
    }
    el.src = url
  })
}

export default function UploadPanel(props: Props) {
  const { health, busy, busyLabel } = props
  const [file, setFile] = useState<File | null>(null)
  const [fileDurationSec, setFileDurationSec] = useState<number | null>(null)
  const [mode, setMode] = useState('solo_piano')
  const [keyHint, setKeyHint] = useState('')
  const [meterHint, setMeterHint] = useState('')
  const [refineOffsets, setRefineOffsets] = useState(true)
  const swiftAvailable = health?.backends?.swift_f0?.available !== false
  // The high-resolution piano model reports itself only when its checkpoint is installed.
  const hiResPiano = health?.backends?.bytedance_piano?.available === true
  const [pianoEngine, setPianoEngine] = useState('bytedance_piano')
  const [engineUserPicked, setEngineUserPicked] = useState(false)
  const [autoSwitchedFast, setAutoSwitchedFast] = useState(false)
  const [downloadingModel, setDownloadingModel] = useState(false)
  const pianoModelMissing = health?.backends?.bytedance_piano?.available === false && !IS_WEB_SERVERLESS

  const downloadModel = async () => {
    setDownloadingModel(true)
    setError(null)
    try {
      await downloadPianoModel()
      props.onHealthRefresh?.()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setDownloadingModel(false)
    }
  }
  const [error, setError] = useState<string | null>(null)
  const [dragging, setDragging] = useState(false)
  const inputRef = useRef<HTMLInputElement | null>(null)

  const extensions = health?.supported_extensions ?? DEFAULT_EXTENSIONS
  const maxMb = health?.max_upload_mb ?? 500
  const hintExtensions = HINT_ORDER.filter((ext) => extensions.includes(ext))
  // Hosted: larger files are converted in the browser before upload, so only the
  // source-file ceiling applies here; the desktop app takes files up to 500 MB.
  const maxSourceBytes = IS_WEB_SERVERLESS ? Math.max(WEB_MAX_SOURCE_BYTES, maxMb * 1024 * 1024) : maxMb * 1024 * 1024
  const hasVideoInput = extensions.some((e) => ['mp4', 'mov', 'mkv', 'webm'].includes(e))

  const pick = (next: File | null) => {
    if (!next) return
    const ext = (next.name.split('.').pop() ?? '').toLowerCase()
    if (!extensions.includes(ext)) {
      setError(`Unsupported file type ".${ext}".`)
      return
    }
    if (next.size === 0) {
      setError('That file is empty.')
      return
    }
    if (next.size > maxSourceBytes) {
      setError(
        IS_WEB_SERVERLESS
          ? `"${next.name}" is too large to convert in this browser. Trim the clip or use the desktop app for files up to 500 MB.`
          : `That file is larger than ${maxMb} MB.`,
      )
      return
    }
    setError(null)
    setFile(next)
    setFileDurationSec(null)
    setAutoSwitchedFast(false)
    void probeMediaDuration(next).then((dur) => {
      setFileDurationSec(dur)
      if (dur && !engineUserPicked && hiResPiano) {
        if (dur > AUTO_FAST_DURATION_SEC) {
          setPianoEngine('basic_pitch')
          setAutoSwitchedFast(true)
        } else {
          setPianoEngine('bytedance_piano')
          setAutoSwitchedFast(false)
        }
      }
    })
  }

  const submit = async () => {
    if (!file || busy) return
    setError(null)
    const effectivePianoEngine = hiResPiano ? pianoEngine : 'basic_pitch'
    try {
      await props.onUpload(file, mode, {
        refineOffsets: mode === 'solo_piano' && refineOffsets && effectivePianoEngine === 'basic_pitch',
        backend: mode === 'solo_piano' && hiResPiano ? pianoEngine : undefined,
        key: keyHint || undefined,
        timeSignature: meterHint || undefined,
      })
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }

  const importFile = async (next: File | null) => {
    if (!next || busy) return
    setError(null)
    try {
      await props.onImport(next)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }

  return (
    <section className="sheet-paper upload-paper" aria-label="Import a recording">
      <div
        className={`dropzone${dragging ? ' is-dragging' : ''}`}
        onDragOver={(e) => {
          e.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault()
          setDragging(false)
          pick(e.dataTransfer.files?.[0] ?? null)
        }}
        onClick={() => inputRef.current?.click()}
        role="button"
        tabIndex={0}
        aria-label={IS_WEB_SERVERLESS && !hasVideoInput ? 'Choose an audio file' : 'Choose an audio or video file'}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault()
            inputRef.current?.click()
          }
        }}
      >
        <input
          ref={inputRef}
          type="file"
          className="visually-hidden"
          accept={extensions.map((e) => `.${e}`).join(',')}
          onChange={(e) => pick(e.target.files?.[0] ?? null)}
        />
        {file ? (
          <>
            <span className="dropzone-icon" aria-hidden="true">
              <Icon name="notes" size={24} />
            </span>
            <strong>{file.name}</strong>
            <span className="dropzone-sub">{formatBytes(file.size)} · click to change</span>
          </>
        ) : (
          <>
            <span className="dropzone-icon" aria-hidden="true">
              <Icon name="upload" size={24} />
            </span>
            <strong>Drop a piano or melody recording here</strong>
            <span className="dropzone-sub">
              {IS_WEB_SERVERLESS && !hasVideoInput ? 'or click to choose a WAV, MP3, FLAC or OGG audio file' : 'or click to choose an audio or video file'}
            </span>
          </>
        )}
      </div>

      <div className="upload-options">
        <label className="field upload-mode">
          <span>Recording</span>
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="solo_piano">Solo piano</option>
            <option value="indian_melody" disabled={!swiftAvailable}>
              Indian melody (Sa Re Ga Ma){swiftAvailable ? ' — experimental' : ' — unavailable'}
            </option>
            <option value="other_unvalidated">Other — experimental</option>
          </select>
        </label>
        <button type="button" className="btn btn-primary upload-submit" onClick={() => void submit()} disabled={!file || busy}>
          {busy ? busyLabel || 'Analyzing…' : 'Analyze recording'}
        </button>
      </div>

      <div className="upload-hints" aria-label="Optional musical hints">
        <label className="field upload-mode">
          <span>Key hint (optional)</span>
          <select value={keyHint} onChange={(e) => setKeyHint(e.target.value)} aria-label="Key hint applied before analysis">
            <option value="">Auto-detect</option>
            {(health?.supported_keys ?? []).map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </label>
        <label className="field upload-mode">
          <span>Meter hint (optional)</span>
          <select value={meterHint} onChange={(e) => setMeterHint(e.target.value)} aria-label="Meter hint applied before analysis">
            <option value="">Auto-detect</option>
            {(health?.supported_meters ?? ['2/4', '3/4', '4/4', '6/8']).map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        </label>
      </div>
      {mode === 'solo_piano' && pianoModelMissing && (
        <div className="paper-note">
          <p>
            A high-resolution piano engine is available for more accurate notes on real recordings. It is a one-time
            172 MB download from this app&apos;s model mirror; it is stored on this device and checked before use.
          </p>
          <button type="button" className="btn btn-primary" onClick={() => void downloadModel()} disabled={busy || downloadingModel}>
            {downloadingModel ? 'Downloading piano model…' : 'Download high-resolution piano model'}
          </button>
        </div>
      )}
      {mode === 'solo_piano' && hiResPiano && (
        <div className="upload-engine">
          <label className="field upload-mode">
            <span>Piano detection engine</span>
            <select
              value={pianoEngine}
              onChange={(e) => {
                setEngineUserPicked(true)
                setAutoSwitchedFast(false)
                setPianoEngine(e.target.value)
              }}
              aria-label="Piano detection engine"
            >
              <option value="bytedance_piano">High-resolution piano (best accuracy, ~20× slower on CPU)</option>
              <option value="basic_pitch">Lightweight — Basic Pitch (fast on CPU)</option>
            </select>
          </label>
          <p className="upload-hint">
            {pianoEngine === 'bytedance_piano'
              ? fileDurationSec
                ? `Detects notes, velocity and sustain pedal. Estimated CPU time for ${formatDuration(fileDurationSec)}: ${estimateHiResMinutes(fileDurationSec)}.`
                : 'Detects notes, velocity and sustain pedal; takes roughly 20× longer than Basic Pitch on CPU (about 1 min per 38 s clip).'
              : autoSwitchedFast && fileDurationSec
                ? `Auto-selected fast Basic Pitch because this recording is ${formatDuration(fileDurationSec)} (High-resolution piano takes ${estimateHiResMinutes(fileDurationSec)} on CPU). Switch above if you want higher piano accuracy.`
                : 'Fast lightweight engine; enable note-ending refinement below if needed.'}
          </p>
        </div>
      )}
      {mode === 'solo_piano' && (!hiResPiano || pianoEngine === 'basic_pitch') && (
        <label className="upload-hint">
          <input type="checkbox" checked={refineOffsets} onChange={(e) => setRefineOffsets(e.target.checked)} />
          {' '}Refine note endings from piano decay (experimental)
        </label>
      )}
      {(keyHint || meterHint) && (
        <p className="paper-note">
          Your key and meter hints are applied before analysis, so the sheet uses them instead of a guess. You can still
          change them later in Score settings.
        </p>
      )}

      {mode === 'indian_melody' && (
        <p className="paper-note paper-note-warn">
          Monophonic melody tracker (SwiftF0): use one voice or instrument at a time. It opens a Sa Re Ga Ma sheet. Sa
          and scale are estimated, raga is not identified, and real Indian recordings are not yet validated.
        </p>
      )}
      {mode === 'other_unvalidated' && (
        <p className="paper-note paper-note-warn">
          Experimental path. Mixed songs and other instruments give a rough solo-piano reading, not a full arrangement.
        </p>
      )}

      <div className="upload-import">
        <label className="field upload-mode">
          <span>Or import a score file (MIDI / MusicXML)</span>
          <input
            type="file"
            accept=".mid,.midi,.musicxml,.xml,.mxl"
            disabled={busy}
            aria-label="Import a MIDI or MusicXML score file"
            onChange={(e) => {
              const next = e.target.files?.[0] ?? null
              void importFile(next)
              e.target.value = ''
            }}
          />
        </label>
        <p className="upload-hint">
          MIDI and MusicXML open directly as a sheet you can edit and export. Playback is synthesized from the imported
          notes.
        </p>
      </div>
      {error && (
        <p className="paper-note paper-note-error" role="alert">
          {error}
        </p>
      )}
      {IS_WEB_SERVERLESS ? (
        <>
          {IS_ANNA ? (
            <p className="upload-hint">
              {hintExtensions.map((e) => e.toUpperCase()).join(', ')}
              {hasVideoInput ? ' or video' : ''} · no upload size limit — recordings of any length up to the 10-minute
              analysis window are sent at full quality through Anna storage (never re-encoded) and decoded on the server
              with the same engine as the desktop app. Your scores are saved to your Anna library.
            </p>
          ) : (
            <p className="upload-hint">
              {hintExtensions.map((e) => e.toUpperCase()).join(', ')}
              {hasVideoInput ? ' or video' : ''} · clips up to {Math.round(WEB_MAX_AUDIO_SECONDS / 60)} minutes. Files over{' '}
              {(WEB_MAX_UPLOAD_BYTES / 1048576).toFixed(0)} MB are converted to mono in this browser before upload (hosted upload limit);
              everything else is decoded on the server with the same engine as the desktop app. Recordings are sent to the{' '}
              serverless backend only to transcribe them; your scores and recordings stay in this browser.
            </p>
          )}
          {IS_ANNA ? (
            <p className="upload-hint">
              Need stem separation or hour-long, fully offline analysis? Use the desktop app (GitHub: manjayofficial01-ui/music-notation-extractor).
            </p>
          ) : (
            <p className="upload-hint">
              Need stem separation, longer or offline recordings?{' '}
              <a
                href="https://github.com/manjayofficial01-ui/music-notation-extractor/releases/latest"
                target="_blank"
                rel="noopener noreferrer"
              >
                Download the desktop app
              </a>
              .
            </p>
          )}
        </>
      ) : (
        <p className="upload-hint">
          {hintExtensions.map((e) => e.toUpperCase()).join(', ')} or video · up to {maxMb} MB. Nothing leaves this computer.
        </p>
      )}
    </section>
  )
}
