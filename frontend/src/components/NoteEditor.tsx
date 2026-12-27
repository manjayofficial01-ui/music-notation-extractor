import { useMemo, useState } from 'react'
import { formatTime, pitchName, spellPitch } from '../lib/pitch'
import type { MeasureInfo, NoteEvent, RemovedEvent, ScoreMap, WrittenNote } from '../types'
import Icon from './Icon'

interface Props {
  events: NoteEvent[]
  scoreMap: ScoreMap
  measures: MeasureInfo[]
  selectedEventId: string | null
  currentTime: number
  busy: boolean
  dirty: boolean
  undoCount: number
  onSelect: (id: string | null) => void
  onChange: (next: NoteEvent[], pushHistory?: boolean) => void
  onUndo: () => void
  onDiscard: () => void
  onApply: () => void
  onSeek: (time: number) => void
}

interface WrittenInfo {
  spelled: string
  measures: number[]
  staff: string
}

export default function NoteEditor(props: Props) {
  const { events, scoreMap, selectedEventId, currentTime, busy, dirty, undoCount } = props
  const [newPitch, setNewPitch] = useState(60)

  const byEvent = useMemo(() => {
    const map = new Map<string, WrittenInfo>()
    for (const w of scoreMap.written_notes as WrittenNote[]) {
      if (!w.source_event_id) continue
      const existing = map.get(w.source_event_id)
      if (existing) {
        if (!existing.measures.includes(w.measure)) existing.measures.push(w.measure)
      } else {
        map.set(w.source_event_id, { spelled: w.spelled, measures: [w.measure], staff: w.staff })
      }
    }
    return map
  }, [scoreMap])

  const sorted = useMemo(
    () => [...events].sort((a, b) => a.onset - b.onset || a.pitch - b.pitch),
    [events],
  )

  const selected = events.find((e) => e.id === selectedEventId) ?? null
  const keyForSpelling = scoreMap.key
  const parserConfidence = scoreMap.settings.min_confidence
  const reviewList = useMemo(
    () =>
      sorted
        .filter((e) => !e.edited && e.confidence != null && e.confidence < 0.5)
        .sort((a, b) => (a.confidence ?? 0) - (b.confidence ?? 0))
        .slice(0, 8),
    [sorted],
  )

  const removedByReason = useMemo(() => {
    const counts: Record<string, number> = {}
    for (const r of scoreMap.removed_events as RemovedEvent[]) {
      counts[r.reason] = (counts[r.reason] ?? 0) + 1
    }
    return counts
  }, [scoreMap])

  const updateSelected = (patch: Partial<NoteEvent>) => {
    if (!selected) return
    const next = events.map((e) => {
      if (e.id !== selected.id) return e
      const merged: NoteEvent = {
        ...e,
        ...patch,
        edited: true,
        source: e.source === 'user_edit' ? 'user_edit' : e.source,
        source_event_ids: e.source_event_ids && e.source_event_ids.length ? e.source_event_ids : [e.id],
      }
      if (merged.offset <= merged.onset + 0.02) merged.offset = Number((merged.onset + 0.02).toFixed(3))
      return merged
    })
    props.onChange(next)
  }

  const setPitch = (value: number) => {
    const clamped = Math.max(0, Math.min(127, Math.round(value)))
    if (Number.isFinite(clamped)) updateSelected({ pitch: clamped })
  }

  const setOnset = (value: number) => {
    if (!selected || !Number.isFinite(value)) return
    const onset = Math.max(0, Number(value.toFixed(3)))
    const dur = Math.max(0.02, selected.offset - selected.onset)
    updateSelected({ onset, offset: Number((onset + dur).toFixed(3)) })
  }

  const setDuration = (value: number) => {
    if (!selected || !Number.isFinite(value)) return
    const dur = Math.max(0.02, Number(value.toFixed(3)))
    updateSelected({ offset: Number((selected.onset + dur).toFixed(3)) })
  }

  const addNote = () => {
    const onset = Math.max(0, Math.round(currentTime * 20) / 20)
    const stamp = Date.now().toString(36)
    let n = 0
    let id = `ev-u-${stamp}`
    while (events.some((e) => e.id === id)) {
      n += 1
      id = `ev-u-${stamp}-${n}`
    }
    const note: NoteEvent = {
      id,
      pitch: Math.max(0, Math.min(127, Math.round(newPitch))),
      onset,
      offset: Number((onset + 0.5).toFixed(3)),
      velocity: null,
      confidence: null,
      confidence_kind: null,
      instrument: 'piano',
      source: 'user_edit',
      edited: true,
      source_event_ids: [],
      pitch_bend: null,
      hand: null,
    }
    props.onChange([...events, note])
    props.onSelect(id)
  }

  const deleteSelected = () => {
    if (!selected) return
    props.onChange(events.filter((e) => e.id !== selected.id))
    props.onSelect(null)
  }

  const selectRow = (id: string, onset: number) => {
    props.onSelect(id)
    props.onSeek(onset)
  }

  const selectedInfo = selected ? byEvent.get(selected.id) : undefined
  const previewPitch = Number.isFinite(newPitch) ? Math.max(0, Math.min(127, Math.round(newPitch))) : 60

  return (
    <div className="editor">
      <div className="editor-actions">
        <button type="button" className="btn btn-primary" onClick={props.onApply} disabled={busy || (!dirty && undoCount === 0)}>
          {busy ? 'Rebuilding…' : 'Apply changes'}
        </button>
        <button type="button" className="btn" onClick={props.onUndo} disabled={undoCount === 0 || busy}>
          Undo
        </button>
        <button type="button" className="btn" onClick={props.onDiscard} disabled={!dirty || busy}>
          Discard
        </button>
        {dirty && <span className="pill pill-warn">Unsaved</span>}
      </div>

      {selected ? (
        <div className="note-card" aria-label="Selected note">
          <div className="note-card-head">
            <div className="note-card-title">
              <span className="note-card-kicker">Selected note</span>
              <strong>{spellPitch(selected.pitch, keyForSpelling)}</strong>
              {selected.edited && <span className="tag">edited</span>}
            </div>
            <button
              type="button"
              className="icon-btn on-paper danger"
              onClick={deleteSelected}
              disabled={busy}
              aria-label="Delete note"
              title="Delete note"
            >
              <Icon name="trash" size={20} />
            </button>
          </div>
          <div className="note-grid">
            <label className="field note-pitch-field">
              <span>Pitch</span>
              <div className="stepper">
                <button
                  type="button"
                  className="btn btn-small"
                  onClick={() => setPitch(selected.pitch - 1)}
                  aria-label="Lower pitch by one semitone"
                >
                  −
                </button>
                <input
                  type="number"
                  min={0}
                  max={127}
                  step={1}
                  value={selected.pitch}
                  aria-label="Pitch in MIDI notes"
                  onChange={(e) => setPitch(Number(e.target.value))}
                />
                <button
                  type="button"
                  className="btn btn-small"
                  onClick={() => setPitch(selected.pitch + 1)}
                  aria-label="Raise pitch by one semitone"
                >
                  +
                </button>
              </div>
              <small>
                {pitchName(selected.pitch)} · MIDI {selected.pitch}
              </small>
            </label>
            <label className="field">
              <span>Start (s)</span>
              <input
                type="number"
                min={0}
                step={0.01}
                value={Number(selected.onset.toFixed(3))}
                onChange={(e) => setOnset(Number(e.target.value))}
              />
            </label>
            <label className="field">
              <span>Length (s)</span>
              <input
                type="number"
                min={0.02}
                step={0.05}
                value={Number((selected.offset - selected.onset).toFixed(3))}
                onChange={(e) => setDuration(Number(e.target.value))}
              />
            </label>
            <label className="field">
              <span>Staff</span>
              <select
                value={selected.hand ?? ''}
                aria-label="Staff assignment override"
                onChange={(e) => updateSelected({ hand: (e.target.value || null) as 'RH' | 'LH' | null })}
              >
                <option value="">Auto{selectedInfo ? ` · ${selectedInfo.staff}` : ''}</option>
                <option value="RH">Right hand (treble)</option>
                <option value="LH">Left hand (bass)</option>
              </select>
            </label>
          </div>
          <div className="note-card-foot">
            <span>
              {formatTime(selected.onset)}–{formatTime(selected.offset)}
            </span>
            {selectedInfo && <span>Measure {selectedInfo.measures.join(', ')}</span>}
            {selected.confidence != null && <span>Model score {selected.confidence.toFixed(2)}</span>}
            <button type="button" className="link-btn" onClick={() => props.onSeek(selected.onset)}>
              Play from here
            </button>
          </div>
        </div>
      ) : (
        <p className="drawer-hint">Choose a note below to edit it. Changes rebuild the sheet only.</p>
      )}

      <div className="add-note">
        <label className="field field-compact">
          <span>New note pitch</span>
          <input
            type="number"
            min={0}
            max={127}
            value={newPitch}
            aria-label="New note pitch in MIDI notes"
            onChange={(e) => setNewPitch(Number(e.target.value))}
          />
        </label>
        <span className="pitch-preview">{pitchName(previewPitch)}</span>
        <button type="button" className="btn" onClick={addNote} disabled={busy}>
          Add at {formatTime(currentTime)}
        </button>
      </div>

      {reviewList.length > 0 && (
        <details className="review-box">
          <summary>Low-confidence notes ({reviewList.length})</summary>
          <ul className="review-list">
            {reviewList.map((e) => (
              <li key={e.id}>
                <span className="num">{formatTime(e.onset)}</span>
                <span>{spellPitch(e.pitch, keyForSpelling)}</span>
                <span className="muted">score {e.confidence != null ? e.confidence.toFixed(2) : '—'}</span>
                {byEvent.get(e.id) && <span className="muted">m. {byEvent.get(e.id)!.measures.join(', ')}</span>}
                <button type="button" className="link-btn" onClick={() => selectRow(e.id, e.onset)}>
                  Edit
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}

      <div className="events-table-wrap">
        <table className="events-table">
          <thead>
            <tr>
              <th>Time</th>
              <th>Note</th>
              <th>Len</th>
              <th>Score</th>
              <th>M</th>
            </tr>
          </thead>
          <tbody>
            {sorted.length === 0 && (
              <tr>
                <td colSpan={5} className="muted">
                  No note events.
                </td>
              </tr>
            )}
            {sorted.map((e) => {
              const info = byEvent.get(e.id)
              const low = !e.edited && e.confidence != null && e.confidence < 0.5
              const cls = [e.id === selectedEventId ? 'selected' : '', e.edited ? 'edited' : '', low ? 'low' : '']
                .filter(Boolean)
                .join(' ')
              return (
                <tr
                  key={e.id}
                  className={cls}
                  tabIndex={0}
                  onClick={() => selectRow(e.id, e.onset)}
                  onKeyDown={(ev) => {
                    if (ev.key === 'Enter' || ev.key === ' ') {
                      ev.preventDefault()
                      selectRow(e.id, e.onset)
                    }
                  }}
                >
                  <td className="num">{formatTime(e.onset)}</td>
                  <td>
                    <strong>{spellPitch(e.pitch, keyForSpelling)}</strong>
                    {e.edited && <span className="tag">edited</span>}
                  </td>
                  <td className="num">{(e.offset - e.onset).toFixed(2)}s</td>
                  <td className="num">{e.confidence != null ? e.confidence.toFixed(2) : '—'}</td>
                  <td className="num">{info ? info.measures.join(', ') : '—'}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      {scoreMap.removed_events.length > 0 && (
        <p className="drawer-hint">
          Cleaning hid {scoreMap.removed_events.length} event{scoreMap.removed_events.length === 1 ? '' : 's'} from the sheet:
          {Object.entries(removedByReason)
            .map(([reason, count]) => ` ${reason.replace(/_/g, ' ')} ×${count}`)
            .join(' ·')}
          . They are still in the list above. Current threshold: model score ≥ {parserConfidence.toFixed(2)}.
        </p>
      )}
    </div>
  )
}
