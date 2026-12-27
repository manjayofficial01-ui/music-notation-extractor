import { useMemo, useState } from 'react'
import type { ScoreDoc, TheoryFinding, TheoryReport, TheorySeverity } from '../types'

interface Props {
  doc: ScoreDoc
  report: TheoryReport | null
  busy: boolean
  lastFixCount: number | null
  lastFixPersisted: boolean
  onRecheck: () => void
  onAutofix: () => void
  onSelectMeasure: (index: number) => void
  onSelectNote: (id: string | null) => void
}

function SeverityBadge({ severity }: { severity: TheorySeverity }) {
  const label = severity === 'error' ? 'Error' : severity === 'warning' ? 'Warning' : 'Advisory'
  return <span className={`theory-sev theory-sev-${severity}`}>{label}</span>
}

function formatCheckedTime(iso: string | undefined): string {
  if (!iso) return ''
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return iso
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
  } catch {
    return iso
  }
}

export default function TheoryTab(props: Props) {
  const { report, busy } = props
  const [severityFilter, setSeverityFilter] = useState<'all' | TheorySeverity>('all')
  const [categoryFilter, setCategoryFilter] = useState<string>('all')
  const [openIdx, setOpenIdx] = useState<number | null>(null)
  const [showCleanInfo, setShowCleanInfo] = useState(false)

  const noteIds = useMemo(() => {
    const ids = new Set<string>()
    for (const p of props.doc.parts) {
      for (const m of p.measures) {
        for (const v of m.voices) {
          for (const n of v.notes) {
            if (!n.rest) ids.add(n.id)
          }
        }
      }
    }
    return ids
  }, [props.doc])

  const filtered = useMemo(() => {
    const all = report?.findings ?? []
    return all.filter((f) => {
      if (severityFilter !== 'all' && f.severity !== severityFilter) return false
      if (categoryFilter !== 'all' && f.category !== categoryFilter) return false
      return true
    })
  }, [report, severityFilter, categoryFilter])

  const jumpToFinding = (f: TheoryFinding) => {
    if (f.measure != null && f.measure >= 1) {
      props.onSelectMeasure(f.measure - 1)
    }
    if (f.note_id && noteIds.has(f.note_id)) {
      props.onSelectNote(f.note_id)
    }
  }

  const partCount = props.doc.parts.length
  const measureCount = props.doc.parts[0]?.measures.length ?? 0

  return (
    <div className="theory-tab">
      <section className="studio-section">
        <h3>Music theory re-check</h3>
        <p className="studio-hint">
          Audits this score against music theory and notation rules: enharmonic spelling, keys, meters, beat grouping, ties vs slurs,
          accidentals, transposition and harmony. Rules follow Gould, Read, Kostka–Payne and the W3C MusicXML 4.0 specification.
        </p>
        <div className="studio-btn-row">
          <button type="button" className="studio-btn is-on" disabled={busy} onClick={props.onRecheck}>
            {busy ? 'Checking…' : 'Re-check now'}
          </button>
          <button
            type="button"
            className="studio-btn"
            disabled={busy}
            title="Apply only deterministic, music-theory-safe repairs. Advisory or subjective items are never changed."
            onClick={props.onAutofix}
          >
            Auto-fix safe issues{report && report.counts.fixable > 0 ? ` (${report.counts.fixable})` : ''}
          </button>
        </div>
        <p className="studio-hint">
          Auto-fix splits notes that cross metric beats into tied values, respells pitches to match MIDI in the bar's key, syncs key
          signatures and concert keys across transposing parts, repairs tie chains and removes broken slur links. Advisory items
          (such as parallel fifths or courtesy accidentals) are reported but never rewritten. Undo works as usual.
        </p>

        {!report && !busy && (
          <p className="studio-hint">Click <strong>Re-check now</strong> to run a full theory audit on the current score.</p>
        )}
        {busy && <p className="studio-hint" role="status">Running theory rules over the score…</p>}

        {report && (
          <>
            <div className={`theory-status ${report.clean ? 'is-clean' : report.passed ? 'is-passed' : 'is-failed'}`} role="status">
              <strong>
                {report.clean
                  ? 'Fully compliant — no theory findings'
                  : report.passed
                    ? `Passed (no errors) — ${report.counts.warning} warning${report.counts.warning === 1 ? '' : 's'}, ${report.counts.info} advisory item${report.counts.info === 1 ? '' : 's'}`
                    : `Needs attention — ${report.counts.error} rule error${report.counts.error === 1 ? '' : 's'} found`}
              </strong>
              <span className="studio-hint">
                Checked {formatCheckedTime(report.checked_utc)} · {report.parts_checked} part{report.parts_checked === 1 ? '' : 's'}, {report.measures_checked} bars, {report.notes_checked} notes
              </span>
            </div>

            <div className="theory-summary-cards" aria-label="Theory findings by severity">
              <button
                type="button"
                className={`theory-card theory-card-error${severityFilter === 'error' ? ' is-on' : ''}`}
                onClick={() => setSeverityFilter(severityFilter === 'error' ? 'all' : 'error')}
              >
                <span className="theory-card-num">{report.counts.error}</span>
                <span className="theory-card-label">Errors</span>
              </button>
              <button
                type="button"
                className={`theory-card theory-card-warning${severityFilter === 'warning' ? ' is-on' : ''}`}
                onClick={() => setSeverityFilter(severityFilter === 'warning' ? 'all' : 'warning')}
              >
                <span className="theory-card-num">{report.counts.warning}</span>
                <span className="theory-card-label">Warnings</span>
              </button>
              <button
                type="button"
                className={`theory-card theory-card-info${severityFilter === 'info' ? ' is-on' : ''}`}
                onClick={() => setSeverityFilter(severityFilter === 'info' ? 'all' : 'info')}
              >
                <span className="theory-card-num">{report.counts.info}</span>
                <span className="theory-card-label">Advisories</span>
              </button>
              <button
                type="button"
                className={`theory-card theory-card-fixable${severityFilter !== 'all' || categoryFilter !== 'all' ? ' is-active-filter' : ''}`}
                title="Show only issues that auto-fix can repair"
                onClick={() => {
                  setSeverityFilter('all')
                  setCategoryFilter('all')
                }}
              >
                <span className="theory-card-num">{report.counts.fixable}</span>
                <span className="theory-card-label">Auto-fixable</span>
              </button>
            </div>

            {props.lastFixCount !== null && (
              <p className="studio-feedback" role="status">
                {props.lastFixCount > 0
                  ? `Auto-fix applied ${props.lastFixCount} repair group${props.lastFixCount === 1 ? '' : 's'}${props.lastFixPersisted ? ' and updated the score' : ''}.`
                  : 'Auto-fix ran: no further safe changes were needed.'}
              </p>
            )}

            <div className="theory-filters">
              <label className="studio-label" htmlFor="theory-category-filter">Category</label>
              <select
                id="theory-category-filter"
                className="studio-select"
                value={categoryFilter}
                onChange={(e) => setCategoryFilter(e.target.value)}
              >
                <option value="all">All categories ({report.counts.total})</option>
                {Object.entries(report.by_category).map(([cat, info]) => (
                  <option key={cat} value={cat}>
                    {info.label} ({info.total})
                  </option>
                ))}
              </select>
              {(severityFilter !== 'all' || categoryFilter !== 'all') && (
                <button
                  type="button"
                  className="studio-btn"
                  onClick={() => {
                    setSeverityFilter('all')
                    setCategoryFilter('all')
                  }}
                >
                  Clear filters
                </button>
              )}
            </div>

            {filtered.length === 0 ? (
              <p className="studio-hint">
                {report.counts.total === 0
                  ? `All ${partCount}-part, ${measureCount}-bar score checks passed cleanly.`
                  : 'No findings match the selected filter.'}
              </p>
            ) : (
              <ul className="theory-findings" aria-label="Theory findings">
                {filtered.map((f, idx) => {
                  const open = openIdx === idx
                  const canJump = (f.measure != null && f.measure >= 1) || (f.note_id != null && noteIds.has(f.note_id))
                  return (
                    <li key={`${f.code}-${idx}-${f.measure}-${f.note_id}`} className={`theory-finding theory-finding-${f.severity}`}>
                      <button type="button" className="theory-finding-main" onClick={() => setOpenIdx(open ? null : idx)} aria-expanded={open}>
                        <div className="theory-finding-top">
                          <SeverityBadge severity={f.severity} />
                          <span className="theory-finding-title">{f.title}</span>
                          {f.fixable && <span className="theory-fixable-pill">auto-fix</span>}
                        </div>
                        <p className="theory-finding-msg">{f.message}</p>
                        <span className="theory-finding-meta">
                          {f.part ? `Part ${f.part}` : 'Score-wide'}
                          {f.measure != null ? ` · m.${f.measure}` : ''}
                          {f.beat != null ? ` · beat ${f.beat}` : ''}
                          {canJump ? ' · click to inspect' : ''}
                        </span>
                      </button>
                      {open && (
                        <div className="theory-finding-detail">
                          <p><strong>Principle:</strong> {f.principle}</p>
                          <p className="studio-hint"><strong>Reference:</strong> {f.reference}</p>
                          <p className="studio-hint"><code>{f.code}</code> · category: {report.categories[f.category] ?? f.category}</p>
                          {canJump && (
                            <button type="button" className="studio-btn" onClick={() => jumpToFinding(f)}>
                              {f.measure != null ? `Go to m.${f.measure}` : 'Go to bar'}
                            </button>
                          )}
                        </div>
                      )}
                    </li>
                  )
                })}
              </ul>
            )}

            <button type="button" className="theory-info-toggle" onClick={() => setShowCleanInfo((v) => !v)}>
              {showCleanInfo ? 'Hide rules scope' : 'What rules are checked?'}
            </button>
            {showCleanInfo && (
              <ul className="studio-answer-list">
                <li>All 30 standard key signatures (15 major + 15 minor, −7 to +7 fifths) and meter/time-signature consistency.</li>
                <li>Exact MIDI ↔ written pitch spelling (step, alter, octave) so playback never sounds a different note than the staff.</li>
                <li>Bar lengths, anacrusis (pickup) flags, voice tiling, barline and concert-key alignment across transposing parts.</li>
                <li>Metric grouping: half-bar boundaries in simple meters, compound-meter beat groups, syncopation ties and rest grouping.</li>
                <li>Ties connect identical written pitches (no enharmonic respelling across a sustain tie); slurs connect real pitched notes in order.</li>
                <li>Chord symbols with slash bass, dynamics, tempo (20–400 BPM), and advisory parallel-fifth/octave detection.</li>
              </ul>
            )}
          </>
        )}
      </section>
    </div>
  )
}
