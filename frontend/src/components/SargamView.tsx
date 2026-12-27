import { Fragment, useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { fetchSargam } from '../api'
import type { MeasureInfo, SargamCell, SargamDoc, SargamOptions, SargamRow } from '../types'

interface Props {
  jobId: string
  revision: number
  measures: MeasureInfo[]
  activeMeasure: number
  selectedMeasure: number | null
  onSelectMeasure: (index: number) => void
  sa: string
  thaat: string
  onSaChange: (value: string) => void
  onThaatChange: (value: string) => void
  options: SargamOptions | null
}

const FALLBACK_TONICS = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B'].map((name, pc) => ({
  pc,
  name,
}))

const FALLBACK_THAATS = [
  { id: 'bilawal', name: 'Bilawal', pattern: 'Sa Re Ga Ma Pa Dha Ni', chromatic: false },
  { id: 'kalyan', name: 'Kalyan', pattern: 'Sa Re Ga Ma^ Pa Dha Ni', chromatic: false },
  { id: 'khamaj', name: 'Khamaj', pattern: 'Sa Re Ga Ma Pa Dha ni', chromatic: false },
  { id: 'bhairav', name: 'Bhairav', pattern: 'Sa re Ga Ma Pa dha Ni', chromatic: false },
  { id: 'poorvi', name: 'Poorvi', pattern: 'Sa re Ga Ma^ Pa dha Ni', chromatic: false },
  { id: 'marwa', name: 'Marwa', pattern: 'Sa re Ga Ma^ Pa Dha Ni', chromatic: false },
  { id: 'kafi', name: 'Kafi', pattern: 'Sa Re ga Ma Pa Dha ni', chromatic: false },
  { id: 'asavari', name: 'Asavari', pattern: 'Sa Re ga Ma Pa dha ni', chromatic: false },
  { id: 'bhairavi', name: 'Bhairavi', pattern: 'Sa re ga Ma Pa dha ni', chromatic: false },
  { id: 'todi', name: 'Todi', pattern: 'Sa re ga Ma^ Pa dha Ni', chromatic: false },
  { id: 'chromatic', name: 'All 12 notes', pattern: 'Sa re Re ga Ga Ma Ma^ Pa dha Dha ni Ni', chromatic: true },
]

// Fades stop at levels that keep 11 px beat labels and terracotta notes ≥4.5:1 on paper.
const PREV_OPACITY = 0.9
const NEXT_OPACITY = 0.95

function dots(count: number): string {
  return count > 0 ? '•'.repeat(Math.min(count, 2)) : ''
}

function CellView({ cell }: { cell: SargamCell }) {
  const hasOutside = cell.swaras.some((sw) => sw.outside_scale)
  const aria = hasOutside ? `${cell.aria}, outside selected scale` : cell.aria
  return (
    <span className="sargam-cell" aria-label={aria} role="group">
      <span className="sargam-swaras" aria-hidden="true">
        {cell.continuation ? (
          <span className="sargam-continuation">–</span>
        ) : (
          cell.swaras.map((sw, i) => (
            <Fragment key={`${sw.midi}-${sw.register}-${i}`}>
              {i > 0 && <span className="sargam-slash">/</span>}
              <span className={`sargam-swara${sw.outside_scale ? ' is-outside' : ''}`}>
                <span className="octave-dots above">{dots(sw.register)}</span>
                <span className={`swara-name variant-${sw.variant}`}>{sw.swara}</span>
                <span className="octave-dots below">{dots(-sw.register)}</span>
              </span>
            </Fragment>
          ))
        )}
      </span>
      <span className="sargam-beat" aria-hidden="true">
        {cell.beat_label}
      </span>
    </span>
  )
}

function RowView({ row }: { row: SargamRow }) {
  if (row.cells.length === 0) return null
  return (
    <span className="sargam-row">
      {row.label && <span className="sargam-row-label">{row.label}</span>}
      {row.cells.map((cell, i) => (
        <CellView key={`${cell.offset_q}-${cell.q_len}-${cell.tie ?? 'n'}-${i}`} cell={cell} />
      ))}
    </span>
  )
}

export default function SargamView(props: Props) {
  const { jobId, revision, measures, activeMeasure, selectedMeasure, onSelectMeasure, sa, thaat, options } = props
  const viewportRef = useRef<HTMLDivElement | null>(null)
  const [doc, setDoc] = useState<SargamDoc | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [nonce, setNonce] = useState(0)
  const [perLine, setPerLine] = useState(2)

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setError(null)
    fetchSargam(jobId, { sa, thaat }, controller.signal)
      .then((next) => {
        setDoc(next)
        setLoading(false)
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return
        setDoc(null)
        setError(err instanceof Error ? err.message : String(err))
        setLoading(false)
      })
    return () => controller.abort()
  }, [jobId, revision, sa, thaat, nonce])

  useEffect(() => {
    const el = viewportRef.current
    if (!el) return
    const update = (width: number) => {
      if (width > 0) setPerLine(width >= 620 ? 2 : 1)
    }
    update(el.getBoundingClientRect().width)
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver((entries) => update(entries[0].contentRect.width))
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  const docMeasures = useMemo(() => {
    const map = new Map<number, SargamDoc['measures'][number]>()
    for (const m of doc?.measures ?? []) map.set(m.number, m)
    return map
  }, [doc])

  const lines = useMemo(() => {
    const chunks: number[][] = []
    for (let i = 0; i < measures.length; i += perLine) {
      chunks.push(measures.slice(i, i + perLine).map((_, j) => i + j))
    }
    return chunks
  }, [measures, perLine])

  const activeIndex = activeMeasure >= 0 && activeMeasure < measures.length ? activeMeasure : 0
  const activeLine = useMemo(() => {
    const found = lines.findIndex((line) => line.includes(activeIndex))
    return found >= 0 ? found : 0
  }, [lines, activeIndex])

  const windowStart = Math.max(0, Math.min(activeLine - 1, lines.length - 3))

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
    if (measures.length < 1) return
    event.preventDefault()
    const base = activeMeasure ?? selectedMeasure ?? 0
    const next = Math.max(0, Math.min(measures.length - 1, base + (event.key === 'ArrowRight' ? 1 : -1)))
    onSelectMeasure(next)
  }

  const tonics = options?.tonics?.length ? options.tonics : FALLBACK_TONICS
  const thaats = options?.thaats?.length ? options.thaats : FALLBACK_THAATS
  const scaleThaats = thaats.filter((t) => !t.chromatic)

  return (
    <section className="sargam-panel" aria-label="Sargam notation" aria-busy={loading}>
      <div className="sargam-controls">
        <label className="sargam-field">
          <span>Sa</span>
          <select value={sa} onChange={(e) => props.onSaChange(e.target.value)} aria-label="Sa tonic pitch class">
            <option value="auto">Auto{doc ? ` · ${doc.sa.name}` : ''}</option>
            {tonics.map((t) => (
              <option key={t.name} value={t.name}>
                {t.name}
              </option>
            ))}
          </select>
        </label>
        <label className="sargam-field">
          <span>Scale</span>
          <select
            value={thaat}
            onChange={(e) => props.onThaatChange(e.target.value)}
            aria-label="Scale template (thaat)"
          >
            <option value="auto">Auto{doc ? ` · ${doc.thaat.name}` : ''}</option>
            {scaleThaats.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
            <option value="chromatic">All 12 notes</option>
          </select>
        </label>
        {doc && (
          <span className="sargam-context">
            Sa = {doc.sa.name} ({doc.sa.label}){doc.sa.source === 'manual' ? '' : ' estimated'}
            {doc.sa.source !== 'manual' && doc.sa.confidence != null
              ? ` · confidence ${Math.round(doc.sa.confidence * 100)}%`
              : ''}{' '}
            · {doc.thaat.name}
            {doc.thaat.auto ? ' (estimated)' : ''} · {doc.thaat.pattern}
          </span>
        )}
      </div>

      <p className="sargam-legend">
        Underline = komal · Overline = tivra Ma · Dots = octave (below Mandra, above Tar) · Terracotta + dotted box =
        outside scale
      </p>

      {doc && doc.warnings.length > 0 && (
        <p className="paper-note paper-note-warn sargam-warning" role="status">
          {doc.warnings.join(' ')}
        </p>
      )}

      {error && (
        <div className="paper-alert" role="alert">
          <strong>Sargam notation could not be built.</strong>
          <p>{error}</p>
          <p className="paper-alert-actions">
            <button type="button" className="link-btn" onClick={() => setNonce((n) => n + 1)}>
              Try again
            </button>
          </p>
        </div>
      )}

      <div
        ref={viewportRef}
        className="sargam-viewport"
        style={{ height: `calc(var(--sargam-slot) * ${Math.min(3, Math.max(1, lines.length))})` }}
        tabIndex={0}
        role="group"
        aria-label="Sargam sheet. Up to three lines are shown: previous, playing, next. Click a measure, or press Left and Right arrow keys, to choose a measure."
        onKeyDown={onKeyDown}
      >
        {doc && lines.length > 0 && (
          <div
            className="sargam-track"
            style={{ transform: `translateY(calc(var(--sargam-slot) * ${-windowStart}))` }}
          >
            {lines.map((line, lineIdx) => {
              let opacity = 0.9
              if (lineIdx < activeLine) opacity = PREV_OPACITY
              else if (lineIdx === activeLine) opacity = 1
              else if (lineIdx === activeLine + 1) opacity = NEXT_OPACITY
              return (
                <div
                  key={lineIdx}
                  className="sargam-line"
                  style={{ gridTemplateColumns: `repeat(${perLine}, minmax(0, 1fr))`, opacity }}
                >
                  {line.map((measureIdx) => {
                    const meta = measures[measureIdx]
                    const info = docMeasures.get(meta.number)
                    const isActive = measureIdx === activeIndex
                    const isSelected = selectedMeasure === measureIdx
                    const measureLabel = `Measure ${meta.number}${meta.is_pickup ? ', pickup' : ''}`
                    return (
                      <button
                        key={meta.number}
                        type="button"
                        className={`sargam-measure${isActive ? ' is-active' : ''}${isSelected ? ' is-selected' : ''}`}
                        onClick={() => onSelectMeasure(measureIdx)}
                        aria-label={`${measureLabel}, ${info && info.rows.length ? 'Sargam notes' : 'no notes'}. Click to seek and loop.`}
                        aria-current={isActive ? 'true' : undefined}
                      >
                        <span className="sargam-m-head">
                          m. {meta.number}
                          {meta.is_pickup ? ' · pickup' : ''}
                        </span>
                        {info && info.rows.length > 0 ? (
                          info.rows.map((row) => <RowView key={`${row.staff}-${row.voice}`} row={row} />)
                        ) : (
                          <span className="sargam-empty">No notes</span>
                        )}
                      </button>
                    )
                  })}
                </div>
              )
            })}
          </div>
        )}
        {!doc && (
          <div className="sargam-placeholder">
            {loading ? 'Writing Sargam sheet…' : 'No Sargam sheet is available.'}
          </div>
        )}
      </div>

      <p className="visually-hidden" aria-live="off">
        {doc && lines.length
          ? `Rolling Sargam window, lines ${windowStart + 1} to ${Math.min(lines.length, windowStart + 3)} of ${lines.length}. Playing line ${activeLine + 1}.`
          : ''}
      </p>
    </section>
  )
}
