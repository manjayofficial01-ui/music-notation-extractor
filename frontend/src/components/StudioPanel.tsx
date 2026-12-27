import { useEffect, useState, type ReactNode } from 'react'
import type {
  EngravingPreset,
  EngravingStyle,
  InstrumentInfo,
  PreflightReport,
  ScoreDoc,
  ScoreOp,
  ScoreSaveResponse,
  ScoreWarning,
  TheoryReport,
} from '../types'
import {
  ACCIDENTAL_BUTTONS,
  ARTICULATION_LABELS,
  CLEF_LABELS,
  DURATION_KEYS,
  INSPECTOR_DURATIONS,
  type InputAccidental,
  type NoteLocation,
  countMeasures,
  countWrittenNotes,
  durationLabel,
  formatBeat,
  isPitched,
  nextPitchedNote,
  toggleTieOps,
} from '../lib/score'
import { auditionNotes, type SynthNote } from '../lib/synth'
import Icon from './Icon'
import TheoryTab from './TheoryTab'

export type StudioTab = 'note' | 'marks' | 'measure' | 'parts' | 'score' | 'engrave' | 'practice' | 'theory'

interface Props {
  doc: ScoreDoc
  selection: NoteLocation | null
  selectedMeasure: number
  instruments: InstrumentInfo[]
  keys: string[]
  meters: string[]
  dynamics: string[]
  articulations: string[]
  clefs: string[]
  busy: boolean
  canUndo: boolean
  canRedo: boolean
  noteInput: boolean
  inputDur: number
  inputDot: boolean
  inputAcc: InputAccidental
  tab: StudioTab
  onTab: (tab: StudioTab) => void
  onToggleNoteInput: () => void
  onSetInputDur: (dur: number) => void
  onSetInputDot: (dot: boolean) => void
  onSetInputAcc: (acc: InputAccidental) => void
  onRun: (ops: ScoreOp[], after?: (res: ScoreSaveResponse) => void) => void
  onUndo: () => void
  onRedo: () => void
  onClose: () => void
  onSelectMeasure: (index: number) => void
  onSelectNote: (id: string | null) => void
  scoreWarnings: ScoreWarning[]
  engravingPresets: EngravingPreset[]
  preflight: PreflightReport | null
  challenge: string
  shortcutsEnabled: boolean
  onToggleShortcuts: () => void
  onPracticeRate: (rate: number) => void
  onStartLoop: (measureIndex: number) => void
  theoryReport: TheoryReport | null
  theoryBusy: boolean
  theoryLastFixCount: number | null
  theoryLastFixPersisted: boolean
  onTheoryRecheck: () => void
  onTheoryAutofix: () => void
  inert?: boolean
}

const TABS: { id: StudioTab; label: string }[] = [
  { id: 'note', label: 'Note' },
  { id: 'marks', label: 'Marks' },
  { id: 'measure', label: 'Measure' },
  { id: 'parts', label: 'Parts' },
  { id: 'score', label: 'Score' },
  { id: 'theory', label: 'Theory' },
  { id: 'engrave', label: 'Engrave' },
  { id: 'practice', label: 'Practice' },
]

const ACC_LABEL: Record<InputAccidental, string> = { natural: '♮ Natural', sharp: '♯ Sharp', flat: '♭ Flat' }
const ACC_ORDER: InputAccidental[] = ['natural', 'sharp', 'flat']
const PART_VOLUME_MAX = 2

function Section(props: { title: string; hint?: string; children: ReactNode }) {
  return (
    <section className="studio-section">
      <h3>{props.title}</h3>
      {props.hint && <p className="studio-hint">{props.hint}</p>}
      {props.children}
    </section>
  )
}

interface CommitInputProps {
  value: string
  onCommit: (next: string) => void
  placeholder?: string
  ariaLabel: string
  disabled?: boolean
  type?: 'text' | 'number'
  min?: number
  max?: number
  step?: number
}

/** Text/number field that only sends an operation when the value actually changed. */
function CommitInput({ value, onCommit, placeholder, ariaLabel, disabled, type = 'text', min, max, step }: CommitInputProps) {
  const [draft, setDraft] = useState(value)
  useEffect(() => {
    setDraft(value)
  }, [value])
  const commit = () => {
    if (draft !== value) onCommit(draft)
  }
  return (
    <input
      className="studio-field"
      type={type}
      value={draft}
      placeholder={placeholder}
      aria-label={ariaLabel}
      disabled={disabled}
      min={min}
      max={max}
      step={step}
      onChange={(event) => setDraft(event.target.value)}
      onBlur={commit}
      onKeyDown={(event) => {
        if (event.key === 'Enter') {
          event.preventDefault()
          event.currentTarget.blur()
        } else if (event.key === 'Escape') {
          setDraft(value)
          event.stopPropagation()
        }
      }}
    />
  )
}

export default function StudioPanel(props: Props) {
  const { doc, selection, busy } = props
  const measures = doc.parts[0]?.measures ?? []
  const fallbackMeasureIndex = Math.max(0, Math.min(props.selectedMeasure, measures.length - 1))
  const measureIndex = selection ? selection.measureIndex : fallbackMeasureIndex
  const part = selection ? selection.part : doc.parts[0]
  const measure = part.measures[measureIndex] ?? part.measures[0]
  const beat = selection ? selection.beat : 0
  const staffIndex = selection ? selection.staffIndex : 0

  const statusText = selection
    ? `${selection.note.rest ? 'Rest' : selection.note.spelled} · m.${selection.measure.number} · beat ${formatBeat(selection.beat)} · ${durationLabel(selection.note.dur_q)}`
    : 'Nothing selected — click a note or rest on the sheet.'

  return (
    <aside className="studio-panel" aria-label="Score studio" aria-busy={busy} inert={props.inert ? true : undefined}>
      <header className="studio-head">
        <div>
          <h2>Studio</h2>
          <p>Edit the written score directly. Every change updates the sheet, playback and exports.</p>
        </div>
        <div className="studio-head-actions">
          <button type="button" className="studio-icon-btn" onClick={props.onUndo} disabled={!props.canUndo || busy} aria-label="Undo score change" title="Undo">
            ↶
          </button>
          <button type="button" className="studio-icon-btn" onClick={props.onRedo} disabled={!props.canRedo || busy} aria-label="Redo score change" title="Redo">
            ↷
          </button>
          <button type="button" className="studio-icon-btn" onClick={props.onClose} aria-label="Close studio" title="Close studio">
            <Icon name="close" size={18} />
          </button>
        </div>
      </header>

      <div className="studio-input" role="group" aria-label="Note input">
        <div className="studio-input-row">
          <button
            type="button"
            className={`studio-btn studio-input-toggle${props.noteInput ? ' is-on' : ''}`}
            aria-pressed={props.noteInput}
            onClick={props.onToggleNoteInput}
            title="Turn note input on or off (N)"
          >
            {props.noteInput ? 'Note input on' : 'Note input off'}
            <kbd>N</kbd>
          </button>
          <span className="studio-status" aria-live="polite">
            {statusText}
          </span>
        </div>

        <div className="studio-durations" role="group" aria-label="Length for new notes">
          {DURATION_KEYS.map((key) => {
            const active = Math.abs(props.inputDur - key.quarters) < 1e-4
            return (
              <button
                key={key.digit}
                type="button"
                className={`studio-chip${active ? ' is-on' : ''}`}
                aria-pressed={active}
                onClick={() => props.onSetInputDur(key.quarters)}
                title={`${key.name} (${key.digit})`}
              >
                {key.short}
                <kbd>{key.digit}</kbd>
              </button>
            )
          })}
          <button
            type="button"
            className={`studio-chip${props.inputDot ? ' is-on' : ''}`}
            aria-pressed={props.inputDot}
            onClick={() => props.onSetInputDot(!props.inputDot)}
            title="Dotted length (.)"
          >
            dotted
            <kbd>.</kbd>
          </button>
        </div>

        <div className="studio-accidentals" role="group" aria-label="Accidental for new notes">
          {ACC_ORDER.map((acc) => (
            <button
              key={acc}
              type="button"
              className={`studio-chip${props.inputAcc === acc ? ' is-on' : ''}`}
              aria-pressed={props.inputAcc === acc}
              onClick={() => props.onSetInputAcc(acc)}
            >
              {ACC_LABEL[acc]}
            </button>
          ))}
        </div>

        <p className="studio-hint">
          {props.noteInput
            ? 'Click a note or rest, then press A–G to write there. Shift+A–G adds a chord note, R repeats the last note, 0 turns the selection into a rest, T ties, ↑/↓ shift pitch (Shift = octave), ←/→ move, Backspace deletes, Esc leaves note input.'
            : 'Press N (or turn on note input) to write notes from the keyboard. Click any note or rest to inspect it.'}
        </p>
      </div>

      <nav className="studio-tabs" role="tablist" aria-label="Studio sections">
        {TABS.map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={props.tab === tab.id}
            className={props.tab === tab.id ? 'is-on' : ''}
            onClick={() => props.onTab(tab.id)}
          >
            {tab.label}
          </button>
        ))}
      </nav>

      <div className="studio-body" role="tabpanel">
        {props.tab === 'note' && <NoteTab {...props} selection={selection} />}
        {props.tab === 'marks' && (
          <MarksTab
            {...props}
            part={part}
            measure={measure}
            measureIndex={measureIndex}
            beat={beat}
            staffIndex={staffIndex}
          />
        )}
        {props.tab === 'measure' && <MeasureTab {...props} measureIndex={measureIndex} />}
        {props.tab === 'parts' && <PartsTab {...props} />}
        {props.tab === 'score' && <ScoreTab {...props} />}
        {props.tab === 'theory' && (
          <TheoryTab
            doc={props.doc}
            report={props.theoryReport}
            busy={props.theoryBusy || props.busy}
            lastFixCount={props.theoryLastFixCount}
            lastFixPersisted={props.theoryLastFixPersisted}
            onRecheck={props.onTheoryRecheck}
            onAutofix={props.onTheoryAutofix}
            onSelectMeasure={props.onSelectMeasure}
            onSelectNote={props.onSelectNote}
          />
        )}
        {props.tab === 'engrave' && <EngraveTab {...props} />}
        {props.tab === 'practice' && <PracticeTab {...props} />}
      </div>
    </aside>
  )
}

/* ------------------------------------------------------------------ */
/* Note tab                                                            */
/* ------------------------------------------------------------------ */

function NoteTab(props: Props & { selection: NoteLocation | null }) {
  const { doc, selection, busy } = props
  if (!selection) {
    return (
      <Section title="No event selected" hint="Click a notehead or a rest on the sheet. In note input mode, click where the new note should go and type its letter.">
        {!props.noteInput && (
          <button type="button" className="studio-btn is-on" onClick={props.onToggleNoteInput}>
            Turn on note input
          </button>
        )}
      </Section>
    )
  }

  const { note, part, measure, measureIndex, staffIndex, voiceNumber, beat } = selection
  const durButtons = INSPECTOR_DURATIONS

  if (note.rest) {
    return (
      <>
        <Section title={`Rest · measure ${measure.number}`} hint={`${part.name} · staff ${staffIndex + 1} · voice ${voiceNumber} · beat ${formatBeat(selection.beat)}`}>
          <div className="studio-btn-grid">
            {durButtons.map((option) => {
              const active = Math.abs(note.dur_q - option.quarters) < 1e-4
              return (
                <button
                  key={option.label}
                  type="button"
                  className={`studio-btn${active ? ' is-on' : ''}`}
                  aria-pressed={active}
                  disabled={busy}
                  onClick={() => props.onRun([{ op: 'set_duration', note_id: note.id, dur_q: option.quarters }])}
                >
                  {option.label}
                </button>
              )
            })}
          </div>
        </Section>
        <Section title="Write here" hint="A new note replaces this rest; whatever is left of the rest stays as rests.">
          <button type="button" className="studio-btn is-on" onClick={props.onToggleNoteInput}>
            {props.noteInput ? 'Note input is on — press A–G' : 'Turn on note input'}
          </button>
        </Section>
      </>
    )
  }

  const pitch = note.pitch ?? 60
  const arts = note.articulations ?? []
  const tieOps = toggleTieOps(doc, selection)
  const nextForSlur = nextPitchedNote(doc, selection)
  const slursHere = doc.slurs.filter((s) => s.part === part.id && (s.from === note.id || s.to === note.id))
  const slurExists = nextForSlur
    ? doc.slurs.some((s) => s.part === part.id && s.from === note.id && s.to === nextForSlur.note.id)
    : false
  const shiftPitch = (delta: number) => {
    const next = Math.max(0, Math.min(127, pitch + delta))
    if (next === pitch) return
    props.onRun([{ op: 'set_pitch', note_id: note.id, pitch: next }])
  }

  return (
    <>
      <Section
        title={note.spelled || `MIDI ${pitch}`}
        hint={`MIDI ${pitch} · m.${measure.number} · beat ${formatBeat(selection.beat)} · ${durationLabel(note.dur_q)} · ${part.name}${selection.inChord ? ' · in chord' : ''}`}
      >
        <div className="studio-badges">
          <span className={`studio-badge source-${note.source || 'user'}`}>
            {note.source === 'detected' ? 'Detected' : note.source === 'template' ? 'Template' : 'Written'}
          </span>
          {note.edited && <span className="studio-badge">Edited</span>}
          {note.tie && <span className="studio-badge">Tie: {note.tie}</span>}
          {note.source_event_id && <span className="studio-badge">Traceable</span>}
        </div>

        <div className="studio-sub">
          <span className="studio-label">Pitch</span>
          <div className="studio-btn-row">
            <button type="button" className="studio-btn" disabled={busy || pitch <= 0} onClick={() => shiftPitch(-12)} title="Down an octave">
              − 8ve
            </button>
            <button type="button" className="studio-btn" disabled={busy || pitch <= 0} onClick={() => shiftPitch(-1)} title="Down a semitone (↓)">
              − 1
            </button>
            <button type="button" className="studio-btn" disabled={busy || pitch >= 127} onClick={() => shiftPitch(1)} title="Up a semitone (↑)">
              + 1
            </button>
            <button type="button" className="studio-btn" disabled={busy || pitch >= 127} onClick={() => shiftPitch(12)} title="Up an octave">
              + 8ve
            </button>
          </div>
        </div>

        <div className="studio-sub">
          <span className="studio-label">Accidental</span>
          <div className="studio-btn-row">
            {ACCIDENTAL_BUTTONS.map((item) => (
              <button
                key={item.title}
                type="button"
                className={`studio-btn studio-acc${note.accidental === item.value ? ' is-on' : ''}`}
                title={item.title}
                aria-label={item.title}
                disabled={busy}
                onClick={() => props.onRun([{ op: 'set_accidental', note_id: note.id, accidental: item.value }])}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>
      </Section>

      <Section title="Length">
        <div className="studio-btn-grid">
          {durButtons.map((option) => {
            const active = Math.abs(note.dur_q - option.quarters) < 1e-4
            return (
              <button
                key={option.label}
                type="button"
                className={`studio-btn${active ? ' is-on' : ''}`}
                aria-pressed={active}
                disabled={busy}
                onClick={() => props.onRun([{ op: 'set_duration', note_id: note.id, dur_q: option.quarters }])}
              >
                {option.label}
              </button>
            )
          })}
        </div>
      </Section>

      <Section title="Tie, slurs &amp; articulations">
        <div className="studio-sub">
          <span className="studio-label">Tie</span>
          <div className="studio-btn-row">
            <button
              type="button"
              className={`studio-btn${note.tie ? ' is-on' : ''}`}
              disabled={busy || tieOps.length === 0}
              title="Tie or untie with the neighbouring note of the same pitch (T)"
              onClick={() => props.onRun(tieOps)}
            >
              {note.tie ? `Tie: ${note.tie} — click to untie` : 'Tie to next note'}
            </button>
          </div>
        </div>

        <div className="studio-sub">
          <span className="studio-label">Slur</span>
          <div className="studio-btn-row">
            <button
              type="button"
              className="studio-btn"
              disabled={busy || !nextForSlur || slurExists}
              title={nextForSlur ? 'Slur from this note to the next note in the same voice' : 'No following note in this voice'}
              onClick={() =>
                nextForSlur &&
                props.onRun([{ op: 'add_slur', part: part.id, from: note.id, to: nextForSlur.note.id }])
              }
            >
              Slur to next note
            </button>
          </div>
          {slursHere.length > 0 && (
            <ul className="studio-list">
              {slursHere.map((slur) => (
                <li key={slur.id}>
                  <span>
                    Slur {slur.from === note.id ? 'to' : 'from'} {slur.from === note.id ? slur.to : slur.from}
                  </span>
                  <button
                    type="button"
                    className="studio-mini-btn"
                    disabled={busy}
                    onClick={() => props.onRun([{ op: 'remove_slur', id: slur.id }])}
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="studio-sub">
          <span className="studio-label">Articulations</span>
          <div className="studio-btn-row">
            {props.articulations.map((art) => {
              const active = arts.includes(art)
              return (
                <button
                  key={art}
                  type="button"
                  className={`studio-btn${active ? ' is-on' : ''}`}
                  aria-pressed={active}
                  disabled={busy}
                  onClick={() => props.onRun([{ op: 'toggle_articulation', note_id: note.id, articulation: art }])}
                >
                  {ARTICULATION_LABELS[art] ?? art}
                </button>
              )
            })}
          </div>
        </div>
      </Section>

      <Section title="Lyric">
        <CommitInput
          key={note.id}
          value={note.lyric ?? ''}
          ariaLabel="Lyric syllable for the selected note"
          placeholder="Syllable under this note"
          disabled={busy}
          onCommit={(value) => props.onRun([{ op: 'set_note', note_id: note.id, patch: { lyric: value } }])}
        />
      </Section>

      <Section title="Remove">
        <button
          type="button"
          className="studio-btn studio-btn-danger"
          disabled={busy}
          onClick={() => {
            props.onRun([{ op: 'delete_note', note_id: note.id }], (res) => {
              const next = res.score_doc.parts
                .find((p) => p.id === part.id)
                ?.measures[measureIndex]?.voices.find((v) => v.staff === staffIndex && v.voice === voiceNumber)
                ?.notes.find((n) => Math.abs(n.onset_q - beat) <= 1e-3)
              props.onSelectNote(next ? next.id : null)
            })
          }}
        >
          Delete note (turns it into a rest)
        </button>
      </Section>
    </>
  )
}

/* ------------------------------------------------------------------ */
/* Marks tab                                                           */
/* ------------------------------------------------------------------ */

interface MarksProps extends Props {
  part: ScoreDoc['parts'][number]
  measure: ScoreDoc['parts'][number]['measures'][number]
  measureIndex: number
  beat: number
  staffIndex: number
}

function MarksTab(props: MarksProps) {
  const { doc, part, measure, measureIndex, beat, staffIndex, busy } = props
  const [directionText, setDirectionText] = useState('')
  const [directionStyle, setDirectionStyle] = useState<'words' | 'rehearsal'>('words')
  const [chordText, setChordText] = useState('')
  const [tempoText, setTempoText] = useState(String(doc.tempo))

  useEffect(() => {
    setDirectionText('')
    setChordText('')
    setDirectionStyle('words')
  }, [measureIndex, part.id])

  useEffect(() => {
    setTempoText(String(doc.tempo))
  }, [doc.tempo])

  const measureNumber = measure.number
  const atBeat = Math.round(beat * 1000) / 1000
  const tempoChangeHere = measure.tempo_changes.find((c) => Math.abs(c.beat - beat) <= 1e-3)
  const chordHere = measure.chords.find((c) => Math.abs(c.beat - beat) <= 1e-3)
  const dynamicHere = measure.dynamics.find((d) => Math.abs(d.beat - beat) <= 1e-3 && d.staff === staffIndex)

  const addDynamic = (mark: string) =>
    props.onRun([{ op: 'add_dynamic', part: part.id, measure: measureNumber, beat: atBeat, mark, staff: staffIndex }])

  const addDirection = () => {
    const text = directionText.trim()
    if (!text) return
    props.onRun([{ op: 'add_direction', part: part.id, measure: measureNumber, beat: atBeat, text, style: directionStyle, staff: staffIndex }], () => setDirectionText(''))
  }

  const setChord = () => {
    props.onRun([{ op: 'set_chord_symbol', part: part.id, measure: measureNumber, beat: atBeat, symbol: chordText.trim() }], () => setChordText(''))
  }

  const setTempo = (wholeScore: boolean) => {
    const bpm = Number.parseFloat(tempoText)
    if (!Number.isFinite(bpm)) return
    props.onRun(
      wholeScore
        ? [{ op: 'set_tempo', bpm }]
        : [{ op: 'set_tempo', bpm, measure: measureNumber, beat: atBeat }],
    )
  }

  const toggleRepeatStart = () =>
    props.onRun([
      {
        op: 'set_repeat',
        measure: measureNumber,
        repeat_start: !measure.repeat_start,
        repeat_end: measure.repeat_end ?? 0,
      },
    ])

  const setRepeatEnd = (count: number) =>
    props.onRun([
      {
        op: 'set_repeat',
        measure: measureNumber,
        repeat_start: Boolean(measure.repeat_start),
        repeat_end: count,
      },
    ])

  return (
    <>
      <Section
        title={`Marks at measure ${measureNumber}, beat ${formatBeat(beat)}`}
        hint={`${part.name} · staff ${staffIndex + 1}. Select a note to place marks on its beat; otherwise marks go on beat 1 of the selected measure.`}
      >
        <div className="studio-sub">
          <span className="studio-label">Dynamic</span>
          <div className="studio-btn-row">
            {props.dynamics.map((mark) => (
              <button
                key={mark}
                type="button"
                className={`studio-btn studio-dyn${dynamicHere?.mark === mark ? ' is-on' : ''}`}
                disabled={busy}
                onClick={() => addDynamic(mark)}
                title={`${mark} at beat ${formatBeat(beat)}`}
              >
                {mark}
              </button>
            ))}
          </div>
          {dynamicHere && (
            <p className="studio-hint">
              Current: {dynamicHere.mark} at beat {formatBeat(dynamicHere.beat)}{' '}
              <button
                type="button"
                className="studio-mini-btn"
                disabled={busy}
                onClick={() => props.onRun([{ op: 'remove_mark', id: dynamicHere.id }])}
              >
                Remove
              </button>
            </p>
          )}
        </div>

        <div className="studio-sub">
          <span className="studio-label">Direction</span>
          <div className="studio-btn-row">
            <input
              className="studio-field"
              type="text"
              value={directionText}
              placeholder="e.g. Allegro, dolce, Verse 1"
              aria-label="Direction text"
              disabled={busy}
              onChange={(event) => setDirectionText(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') {
                  event.preventDefault()
                  addDirection()
                }
              }}
            />
            <select
              className="studio-select"
              value={directionStyle}
              aria-label="Direction style"
              disabled={busy}
              onChange={(event) => setDirectionStyle(event.target.value === 'rehearsal' ? 'rehearsal' : 'words')}
            >
              <option value="words">Words</option>
              <option value="rehearsal">Rehearsal mark</option>
            </select>
            <button type="button" className="studio-btn" disabled={busy || !directionText.trim()} onClick={addDirection}>
              Add
            </button>
          </div>
        </div>

        <div className="studio-sub">
          <span className="studio-label">Chord symbol</span>
          <div className="studio-btn-row">
            <input
              className="studio-field"
              type="text"
              value={chordText}
              placeholder="C, Am7, F#m7b5, Bb, G7, Dsus4"
              aria-label="Chord symbol"
              disabled={busy}
              onChange={(event) => setChordText(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') {
                  event.preventDefault()
                  setChord()
                }
              }}
            />
            <button type="button" className="studio-btn" disabled={busy} onClick={setChord}>
              {chordText.trim() ? 'Set' : 'Remove here'}
            </button>
          </div>
          {chordHere && <p className="studio-hint">Current: {chordHere.symbol} at beat {formatBeat(chordHere.beat)}</p>}
        </div>

        <div className="studio-sub">
          <span className="studio-label">Tempo</span>
          <div className="studio-btn-row">
            <input
              className="studio-field studio-field-narrow"
              type="number"
              min={20}
              max={400}
              step={1}
              value={tempoText}
              aria-label="Tempo in BPM"
              disabled={busy}
              onChange={(event) => setTempoText(event.target.value)}
            />
            <span className="studio-unit">BPM</span>
            <button type="button" className="studio-btn" disabled={busy} onClick={() => setTempo(false)} title="Insert a tempo change at this beat">
              Set at this beat
            </button>
            <button type="button" className="studio-btn" disabled={busy} onClick={() => setTempo(true)} title="Set the opening tempo of the whole score">
              Whole score
            </button>
          </div>
          {tempoChangeHere && (
            <p className="studio-hint">
              Change here: {tempoChangeHere.bpm} BPM{' '}
              <button
                type="button"
                className="studio-mini-btn"
                disabled={busy}
                onClick={() => props.onRun([{ op: 'remove_tempo', measure: measureNumber, beat: tempoChangeHere.beat }])}
              >
                Remove
              </button>
            </p>
          )}
        </div>

        <div className="studio-sub">
          <span className="studio-label">Repeat</span>
          <div className="studio-btn-row">
            <button
              type="button"
              className={`studio-btn${measure.repeat_start ? ' is-on' : ''}`}
              aria-pressed={Boolean(measure.repeat_start)}
              disabled={busy}
              onClick={toggleRepeatStart}
            >
              {measure.repeat_start ? 'Repeat start ✓' : 'Repeat start'}
            </button>
            <label className="studio-inline-field">
              <span>Play count</span>
              <select
                className="studio-select"
                value={measure.repeat_end ?? 0}
                aria-label="Repeat play count for this measure"
                disabled={busy}
                onChange={(event) => setRepeatEnd(Number(event.target.value))}
              >
                <option value={0}>No repeat</option>
                <option value={2}>Play twice</option>
                <option value={3}>Play 3×</option>
                <option value={4}>Play 4×</option>
              </select>
            </label>
          </div>
          <p className="studio-hint">A repeat start marks where playback jumps back; the play count on the closing measure sets how many times the section is played.</p>
        </div>
      </Section>

      <Section title={`All marks in measure ${measureNumber}`}>
        {measure.chords.length + measure.dynamics.length + measure.directions.length + measure.tempo_changes.length === 0 ? (
          <p className="studio-hint">No chord symbols, dynamics, directions or tempo changes in this measure yet.</p>
        ) : (
          <ul className="studio-list">
            {measure.tempo_changes.map((change) => (
              <li key={`tempo-${change.beat}`}>
                <span>
                  ♩ = {change.bpm} <em>beat {formatBeat(change.beat)}</em>
                </span>
                <button
                  type="button"
                  className="studio-mini-btn"
                  disabled={busy}
                  onClick={() => props.onRun([{ op: 'remove_tempo', measure: measureNumber, beat: change.beat }])}
                >
                  Remove
                </button>
              </li>
            ))}
            {measure.dynamics.map((mark) => (
              <li key={mark.id}>
                <span>
                  {mark.mark} <em>beat {formatBeat(mark.beat)} · staff {mark.staff + 1}</em>
                </span>
                <button type="button" className="studio-mini-btn" disabled={busy} onClick={() => props.onRun([{ op: 'remove_mark', id: mark.id }])}>
                  Remove
                </button>
              </li>
            ))}
            {measure.chords.map((chord) => (
              <li key={chord.id}>
                <span>
                  {chord.symbol} <em>beat {formatBeat(chord.beat)}</em>
                </span>
                <button type="button" className="studio-mini-btn" disabled={busy} onClick={() => props.onRun([{ op: 'remove_mark', id: chord.id }])}>
                  Remove
                </button>
              </li>
            ))}
            {measure.directions.map((direction) => (
              <li key={direction.id}>
                <span>
                  {direction.style === 'rehearsal' ? `[${direction.text}]` : direction.text}{' '}
                  <em>beat {formatBeat(direction.beat)}</em>
                </span>
                <button type="button" className="studio-mini-btn" disabled={busy} onClick={() => props.onRun([{ op: 'remove_mark', id: direction.id }])}>
                  Remove
                </button>
              </li>
            ))}
          </ul>
        )}
      </Section>
    </>
  )
}

/* ------------------------------------------------------------------ */
/* Measure tab                                                         */
/* ------------------------------------------------------------------ */

function MeasureTab(props: Props & { measureIndex: number }) {
  const { doc, measureIndex, busy } = props
  const measures = doc.parts[0]?.measures ?? []
  const measure = measures[Math.max(0, Math.min(measureIndex, measures.length - 1))]
  const measureNumber = measure?.number ?? 1
  const [keyChoice, setKeyChoice] = useState(measure?.key ?? doc.key)
  const [meterChoice, setMeterChoice] = useState(measure?.meter ?? doc.time_signature)
  const [semitones, setSemitones] = useState('0')

  useEffect(() => {
    setKeyChoice(measure?.key ?? doc.key)
    setMeterChoice(measure?.meter ?? doc.time_signature)
  }, [measure?.key, measure?.meter, doc.key, doc.time_signature, measureIndex])

  const transpose = (value: number) => {
    if (!Number.isFinite(value) || Math.round(value) === 0) return
    const n = Math.max(-24, Math.min(24, Math.round(value)))
    props.onRun([{ op: 'transpose', semitones: n }])
  }

  return (
    <>
      <Section title={`Measure ${measureNumber} of ${measures.length}`} hint="Changes apply from this measure onward, to every part.">
        <div className="studio-sub">
          <span className="studio-label">Key from measure {measureNumber}</span>
          <div className="studio-btn-row">
            <select className="studio-select" value={keyChoice} aria-label="Key signature from this measure" disabled={busy} onChange={(event) => setKeyChoice(event.target.value)}>
              {!props.keys.includes(keyChoice) && <option value={keyChoice}>{keyChoice}</option>}
              {props.keys.map((key) => (
                <option key={key} value={key}>
                  {key}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="studio-btn"
              disabled={busy || keyChoice === measure?.key}
              onClick={() => props.onRun([{ op: 'set_key', key: keyChoice, measure: measureNumber }])}
            >
              Apply key
            </button>
          </div>
        </div>

        <div className="studio-sub">
          <span className="studio-label">Time signature from measure {measureNumber}</span>
          <div className="studio-btn-row">
            <select className="studio-select" value={meterChoice} aria-label="Time signature from this measure" disabled={busy} onChange={(event) => setMeterChoice(event.target.value)}>
              {!props.meters.includes(meterChoice) && <option value={meterChoice}>{meterChoice}</option>}
              {props.meters.map((meter) => (
                <option key={meter} value={meter}>
                  {meter}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="studio-btn"
              disabled={busy || meterChoice === measure?.meter}
              onClick={() => props.onRun([{ op: 'set_time_signature', meter: meterChoice, measure: measureNumber }])}
            >
              Apply meter
            </button>
          </div>
          <p className="studio-hint">Longer bars gain rests; shorter bars split notes into tied values so every measure still adds up.</p>
        </div>

        <div className="studio-sub">
          <span className="studio-label">Add or remove bars</span>
          <div className="studio-btn-row">
            <button type="button" className="studio-btn" disabled={busy} onClick={() => props.onRun([{ op: 'add_measures', count: 1, after: measureNumber }])}>
              +1 after
            </button>
            <button type="button" className="studio-btn" disabled={busy} onClick={() => props.onRun([{ op: 'add_measures', count: 4, after: measureNumber }])}>
              +4 after
            </button>
            <button
              type="button"
              className="studio-btn studio-btn-danger"
              disabled={busy || measures.length <= 1}
              onClick={() => props.onRun([{ op: 'delete_measure', measure: measureNumber }])}
            >
              Delete measure
            </button>
          </div>
        </div>
      </Section>

      <Section title="Transpose" hint="Moves every part by semitones (or octaves) and transposes key signatures, chord symbols and pitch spellings together. Use the Theory tab to re-check concert-key alignment across transposing parts.">
        <div className="studio-btn-row">
          <button type="button" className="studio-btn" disabled={busy} onClick={() => transpose(-12)}>
            − 8ve
          </button>
          <button type="button" className="studio-btn" disabled={busy} onClick={() => transpose(-1)}>
            − 1
          </button>
          <button type="button" className="studio-btn" disabled={busy} onClick={() => transpose(1)}>
            + 1
          </button>
          <button type="button" className="studio-btn" disabled={busy} onClick={() => transpose(12)}>
            + 8ve
          </button>
        </div>
        <div className="studio-btn-row">
          <input
            className="studio-field studio-field-narrow"
            type="number"
            min={-24}
            max={24}
            step={1}
            value={semitones}
            aria-label="Semitones to transpose"
            disabled={busy}
            onChange={(event) => setSemitones(event.target.value)}
          />
          <span className="studio-unit">semitones</span>
          <button type="button" className="studio-btn" disabled={busy} onClick={() => transpose(Number(semitones))}>
            Transpose score
          </button>
        </div>
      </Section>

      <Section title="Selected measure">
        <dl className="studio-facts">
          <div>
            <dt>Measure</dt>
            <dd>
              {measureNumber} {measure?.pickup ? '(pickup)' : ''}
            </dd>
          </div>
          <div>
            <dt>Meter</dt>
            <dd>{measure?.meter}</dd>
          </div>
          <div>
            <dt>Length</dt>
            <dd>{measure?.length_q} quarter notes</dd>
          </div>
          <div>
            <dt>Key</dt>
            <dd>{measure?.key}</dd>
          </div>
          <div>
            <dt>Repeat</dt>
            <dd>
              {measure?.repeat_start ? 'starts here' : '—'}
              {measure?.repeat_end ? ` · played ${measure.repeat_end}×` : ''}
            </dd>
          </div>
        </dl>
        <p className="studio-hint">Click any measure on the sheet to choose it for edits and looping.</p>
      </Section>
    </>
  )
}

/* ------------------------------------------------------------------ */
/* Parts tab                                                           */
/* ------------------------------------------------------------------ */

function PartEditor(props: {
  doc: ScoreDoc
  part: ScoreDoc['parts'][number]
  instruments: InstrumentInfo[]
  clefs: string[]
  busy: boolean
  canRemove: boolean
  onRun: (ops: ScoreOp[]) => void
}) {
  const { part, busy } = props
  const [name, setName] = useState(part.name)
  const [volume, setVolume] = useState(part.volume)
  const [pan, setPan] = useState(part.pan)
  const [auditioning, setAuditioning] = useState(false)
  useEffect(() => {
    setName(part.name)
    setVolume(part.volume)
    setPan(part.pan)
  }, [part.id, part.name, part.volume, part.pan])

  const commitVolume = () => {
    if (Math.abs(volume - part.volume) > 1e-6) {
      props.onRun([{ op: 'set_part', part: part.id, patch: { volume: Math.round(volume * 1000) / 1000 } }])
    }
  }

  const commitPan = () => {
    if (Math.abs(pan - part.pan) > 1e-6) {
      props.onRun([{ op: 'set_part', part: part.id, patch: { pan: Math.round(pan * 100) / 100 } }])
    }
  }

  const buildAuditionNotes = (instrumentId: string): SynthNote[] => {
    const info = props.instruments.find((inst) => inst.id === instrumentId)
    const program = info?.program ?? part.program
    const family = info?.family ?? (instrumentId === 'percussion' ? 'percussion' : 'keys')
    const vol = part.volume
    const partPan = part.pan
    if (family === 'percussion') {
      return [36, 38, 42, 36, 38].map((pitch, i) => ({
        pitch,
        onset: i * 0.24,
        offset: i * 0.24 + 0.16,
        velocity: i === 0 ? 104 : 86,
        program: 0,
        family,
        instrument: instrumentId,
        volume: vol,
        pan: partPan,
        part: part.id,
      }))
    }
    // Pull up to 6 real pitches from this part's score; fall back to a friendly chord motif.
    const realPitches: { pitch: number; beat: number }[] = []
    for (const m of part.measures.slice(0, 2)) {
      for (const v of m.voices) {
        for (const n of v.notes) {
          if (!n.rest && typeof n.pitch === 'number') {
            realPitches.push({ pitch: n.pitch + (part.transpose || 0), beat: realPitches.length * 0.5 })
          }
        }
      }
      if (realPitches.length >= 6) break
    }
    if (realPitches.length >= 3) {
      return realPitches.slice(0, 6).map((item, i) => ({
        pitch: Math.max(21, Math.min(108, item.pitch)),
        onset: i * 0.28,
        offset: i * 0.28 + 0.42,
        velocity: 84,
        program,
        family,
        instrument: instrumentId,
        volume: vol,
        pan: partPan,
        part: part.id,
      }))
    }
    // Sustained triad bloom + short melodic tail so articulation and body of the sample are audible.
    const base = Math.max(40, Math.min(67, family === 'bass' ? 45 : 60))
    return [
      { pitch: base - 12, onset: 0, offset: 1.35, velocity: 76 },
      { pitch: base, onset: 0.01, offset: 1.35, velocity: 82 },
      { pitch: base + 4, onset: 0.02, offset: 1.35, velocity: 84 },
      { pitch: base + 7, onset: 0.03, offset: 1.35, velocity: 88 },
      { pitch: base + 12, onset: 0.75, offset: 1.7, velocity: 92 },
    ].map((n) => ({
      ...n,
      program,
      family,
      instrument: instrumentId,
      volume: vol,
      pan: partPan,
      part: part.id,
    }))
  }

  const triggerAudition = (instrumentId: string, withPedal: boolean) => {
    setAuditioning(true)
    void auditionNotes(buildAuditionNotes(instrumentId), { pedal: withPedal ? 'auto' : 'off' }).finally(() => {
      window.setTimeout(() => setAuditioning(false), 400)
    })
  }

  const panLabel = Math.abs(pan) < 0.01 ? 'Auto stage' : pan < 0 ? `L ${Math.round(-pan * 100)}%` : `R ${Math.round(pan * 100)}%`

  return (
    <div className="studio-part">
      <div className="studio-part-head">
        <strong>{part.name}</strong>
        <label className="studio-check">
          <input
            type="checkbox"
            checked={part.muted}
            disabled={busy}
            onChange={(event) => props.onRun([{ op: 'set_part', part: part.id, patch: { muted: event.target.checked } }])}
          />
          <span>Muted</span>
        </label>
      </div>

      <label className="studio-inline-field">
        <span>Name</span>
        <CommitInput
          value={name}
          ariaLabel={`Name of ${part.name}`}
          disabled={busy}
          onCommit={(value) => {
            const trimmed = value.trim()
            if (!trimmed) {
              setName(part.name)
              return
            }
            props.onRun([{ op: 'set_part', part: part.id, patch: { name: trimmed } }])
          }}
        />
      </label>

      <label className="studio-inline-field">
        <span>Instrument</span>
        <select
          className="studio-select"
          value={part.instrument}
          aria-label={`Instrument of ${part.name}`}
          disabled={busy}
          onChange={(event) => {
            const nextInst = event.target.value
            props.onRun([{ op: 'set_part', part: part.id, patch: { instrument: nextInst } }])
            triggerAudition(nextInst, nextInst === 'piano' || nextInst === 'electric_piano')
          }}
        >
          {!props.instruments.some((inst) => inst.id === part.instrument) && (
            <option value={part.instrument}>{part.instrument}</option>
          )}
          {props.instruments.map((inst) => (
            <option key={inst.id} value={inst.id}>
              {inst.name}
            </option>
          ))}
        </select>
        <p className="studio-hint">Switching instrument re-spells written pitches (and transposition) so sounding pitches stay the same.</p>
      </label>

      <label className="studio-inline-field">
        <span>Volume</span>
        <input
          type="range"
          min={0}
          max={PART_VOLUME_MAX}
          step={0.05}
          value={volume}
          aria-label={`Playback volume of ${part.name}`}
          disabled={busy}
          onChange={(event) => setVolume(Number(event.target.value))}
          onPointerUp={commitVolume}
          onKeyUp={commitVolume}
          onBlur={commitVolume}
        />
        <output>{volume.toFixed(2)}</output>
      </label>

      <label className="studio-inline-field">
        <span>Pan</span>
        <input
          type="range"
          min={-1}
          max={1}
          step={0.05}
          value={pan}
          aria-label={`Stereo pan of ${part.name}`}
          title="Left/right position on stage; 0 (center) uses automatic orchestral placement"
          onChange={(event) => setPan(Number(event.target.value))}
          onPointerUp={commitPan}
          onKeyUp={commitPan}
          onBlur={commitPan}
        />
        <output>{panLabel}</output>
      </label>

      <div className="studio-btn-row studio-audition-row">
        <button
          type="button"
          className="studio-btn"
          onClick={() => triggerAudition(part.instrument, part.instrument === 'piano' || part.instrument === 'electric_piano')}
          disabled={auditioning}
          title={`Hear a short ${part.instrument.replace(/_/g, ' ')} phrase with the current instrument, volume and pan`}
        >
          {auditioning ? 'Playing…' : 'Test sound'}
        </button>
        <button
          type="button"
          className="studio-btn"
          onClick={() => setPan(0)}
          disabled={busy || Math.abs(part.pan) < 0.005}
          title="Reset to automatic orchestral stage position"
        >
          Auto pan
        </button>
      </div>

      <div className="studio-sub">
        <span className="studio-label">Clefs</span>
        {part.staves.map((staff, sIdx) => (
          <label key={staff.id} className="studio-inline-field">
            <span>{staff.name || staff.id || `Staff ${sIdx + 1}`}</span>
            <select
              className="studio-select"
              value={staff.clef}
              aria-label={`Clef for staff ${sIdx + 1} of ${part.name}`}
              disabled={busy}
              onChange={(event) => props.onRun([{ op: 'set_staff_clef', part: part.id, staff: sIdx, clef: event.target.value }])}
            >
              {!props.clefs.includes(staff.clef) && <option value={staff.clef}>{staff.clef}</option>}
              {props.clefs.map((clef) => (
                <option key={clef} value={clef}>
                  {CLEF_LABELS[clef] ?? clef}
                </option>
              ))}
            </select>
          </label>
        ))}
      </div>

      <button
        type="button"
        className="studio-btn studio-btn-danger"
        disabled={busy || !props.canRemove}
        title={props.canRemove ? 'Remove this part and its notes' : 'A score needs at least one part'}
        onClick={() => props.onRun([{ op: 'remove_part', part: part.id }])}
      >
        Remove part
      </button>
    </div>
  )
}

function PartsTab(props: Props) {
  const { doc, busy } = props
  const [newInstrument, setNewInstrument] = useState('violin')
  const totalStaves = doc.parts.reduce((sum, part) => sum + part.staves.length, 0)

  return (
    <>
      <Section title={`Parts (${doc.parts.length})`} hint="Each part has its own sampled instrument sound, volume, pan, mute switch and clefs. Muted parts stay in the score and MIDI exports (silent via channel volume 0) and are silent in playback.">
        <div className="studio-parts">
          {doc.parts.map((part) => (
            <PartEditor
              key={part.id}
              doc={doc}
              part={part}
              instruments={props.instruments}
              clefs={props.clefs}
              busy={busy}
              canRemove={doc.parts.length > 1}
              onRun={props.onRun}
            />
          ))}
        </div>
      </Section>

      <Section title="Add a part" hint={`The new part copies the bar structure (${countMeasures(doc)} empty measures) and is added after the last part.`}>
        <div className="studio-btn-row">
          <select
            className="studio-select"
            value={newInstrument}
            aria-label="Instrument for the new part"
            disabled={busy}
            onChange={(event) => setNewInstrument(event.target.value)}
          >
            {props.instruments.map((inst) => (
              <option key={inst.id} value={inst.id}>
                {inst.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="studio-btn is-on"
            disabled={busy}
            onClick={() => props.onRun([{ op: 'add_part', instrument: newInstrument }])}
          >
            Add part
          </button>
        </div>
        <p className="studio-hint">
          {doc.parts.length} part{doc.parts.length === 1 ? '' : 's'} · {totalStaves} staff{totalStaves === 1 ? '' : 's'} · {countWrittenNotes(doc)} written notes
        </p>
      </Section>
    </>
  )
}

/* ------------------------------------------------------------------ */
/* Score tab                                                           */
/* ------------------------------------------------------------------ */

function ScoreTab(props: Props) {
  const { doc, busy } = props
  const [title, setTitle] = useState(doc.title)
  const [subtitle, setSubtitle] = useState(doc.subtitle)
  const [composer, setComposer] = useState(doc.composer)
  const [lyricist, setLyricist] = useState(doc.lyricist)

  useEffect(() => {
    setTitle(doc.title)
    setSubtitle(doc.subtitle)
    setComposer(doc.composer)
    setLyricist(doc.lyricist)
  }, [doc.title, doc.subtitle, doc.composer, doc.lyricist])

  const dirty = title !== doc.title || subtitle !== doc.subtitle || composer !== doc.composer || lyricist !== doc.lyricist
  const save = () =>
    props.onRun([{ op: 'set_metadata', title, subtitle, composer, lyricist }])

  const sourceKind = doc.source?.kind
  const sourceText =
    sourceKind === 'template'
      ? `Template${doc.source?.template_id ? ` · ${doc.source.template_id}` : ''}`
      : sourceKind === 'import'
        ? 'Imported score file'
        : sourceKind === 'detected'
          ? 'Detected from audio'
          : 'Blank score'

  return (
    <>
      <Section title="Sheet details" hint="Shown on the sheet header and written into MusicXML, PDF and MIDI exports.">
        <label className="studio-inline-field">
          <span>Title</span>
          <input className="studio-field" type="text" value={title} disabled={busy} aria-label="Score title" onChange={(event) => setTitle(event.target.value)} />
        </label>
        <label className="studio-inline-field">
          <span>Subtitle</span>
          <input className="studio-field" type="text" value={subtitle} disabled={busy} aria-label="Score subtitle" onChange={(event) => setSubtitle(event.target.value)} />
        </label>
        <label className="studio-inline-field">
          <span>Composer</span>
          <input className="studio-field" type="text" value={composer} disabled={busy} aria-label="Composer" onChange={(event) => setComposer(event.target.value)} />
        </label>
        <label className="studio-inline-field">
          <span>Lyricist</span>
          <input className="studio-field" type="text" value={lyricist} disabled={busy} aria-label="Lyricist" onChange={(event) => setLyricist(event.target.value)} />
        </label>
        <button type="button" className="studio-btn is-on" disabled={busy || !dirty} onClick={save}>
          Save details
        </button>
      </Section>

      <Section title="Score facts">
        <dl className="studio-facts">
          <div>
            <dt>Source</dt>
            <dd>{sourceText}</dd>
          </div>
          <div>
            <dt>Tempo</dt>
            <dd>{doc.tempo} BPM</dd>
          </div>
          <div>
            <dt>Key</dt>
            <dd>{doc.key}</dd>
          </div>
          <div>
            <dt>Meter</dt>
            <dd>{doc.time_signature}</dd>
          </div>
          <div>
            <dt>Size</dt>
            <dd>
              {countMeasures(doc)} measures · {doc.parts.length} part{doc.parts.length === 1 ? '' : 's'} · {countWrittenNotes(doc)} written notes
            </dd>
          </div>
          <div>
            <dt>Schema</dt>
            <dd>score_doc v{doc.schema_version}</dd>
          </div>
        </dl>
      </Section>
    </>
  )
}

/* ------------------------------------------------------------------ */
/* Engrave tab — page template and publication preflight                */
/* ------------------------------------------------------------------ */

const FALLBACK_STYLE: EngravingStyle = {
  schema_version: '1.0.0',
  preset: 'publication',
  page_size: 'A4',
  orientation: 'portrait',
  margin_top: 15,
  margin_bottom: 15,
  margin_left: 15,
  margin_right: 15,
  staff_height_mm: 7,
  staff_distance: 12,
  system_distance: 20,
  measures_per_system: 4,
  first_system_measures: 4,
  justify_last_system: true,
  show_title: true,
  show_subtitle: true,
  show_composer: true,
  show_lyricist: false,
  show_part_names: true,
  show_part_abbreviations: true,
  show_measure_numbers: true,
  show_metronome_marks: true,
}

function EngraveTab(props: Props) {
  const style = props.doc.engraving_style ?? FALLBACK_STYLE
  const preflight = props.preflight
  const set = (patch: Partial<EngravingStyle>) => props.onRun([{ op: 'set_engraving_style', style: patch }])

  const numberField = (
    key: 'margin_top' | 'margin_bottom' | 'margin_left' | 'margin_right' |
      'staff_height_mm' | 'staff_distance' | 'system_distance' |
      'measures_per_system' | 'first_system_measures',
    label: string,
    min: number,
    max: number,
    step = 1,
  ) => (
    <label className="studio-inline-field">
      <span>{label}</span>
      <CommitInput
        value={String(style[key])}
        type="number"
        min={min}
        max={max}
        step={step}
        disabled={props.busy}
        ariaLabel={label}
        onCommit={(raw) => {
          const next = Number(raw)
          if (Number.isFinite(next)) set({ [key]: next } as Partial<EngravingStyle>)
        }}
      />
    </label>
  )

  const toggle = (key: keyof EngravingStyle, label: string) => (
    <label className="studio-check">
      <input
        type="checkbox"
        checked={Boolean(style[key])}
        disabled={props.busy}
        onChange={(event) => set({ [key]: event.target.checked } as Partial<EngravingStyle>)}
      />
      <span>{label}</span>
    </label>
  )

  return (
    <>
      <Section
        title="Page template"
        hint="Stored in the score and applied to the engraved proof, MusicXML and PDF. Notes and playback are untouched."
      >
        <label className="studio-inline-field">
          <span>Preset</span>
          <select
            className="studio-field"
            value={style.preset}
            disabled={props.busy}
            aria-label="Engraving preset"
            onChange={(event) => set({ preset: event.target.value })}
          >
            {(props.engravingPresets.length
              ? props.engravingPresets.map((preset) => preset.id)
              : ['publication', 'manuscript', 'practice', 'lead_sheet']
            ).map((id) => (
              <option key={id} value={id}>{id.replace(/_/g, ' ')}</option>
            ))}
          </select>
        </label>
        <label className="studio-inline-field">
          <span>Paper</span>
          <select
            className="studio-field"
            value={style.page_size}
            disabled={props.busy}
            aria-label="Page size"
            onChange={(event) => set({ page_size: event.target.value })}
          >
            <option value="A4">A4</option>
            <option value="Letter">Letter</option>
          </select>
        </label>
        <label className="studio-inline-field">
          <span>Orientation</span>
          <select
            className="studio-field"
            value={style.orientation}
            disabled={props.busy}
            aria-label="Page orientation"
            onChange={(event) => set({ orientation: event.target.value })}
          >
            <option value="portrait">Portrait</option>
            <option value="landscape">Landscape</option>
          </select>
        </label>
      </Section>

      <Section title="Staff and systems" hint="Values are in millimetres for paper and staff height; spacing uses engraving units.">
        {numberField('measures_per_system', 'Bars per system', 1, 8)}
        {numberField('first_system_measures', 'Bars on first system', 1, 8)}
        {numberField('staff_height_mm', 'Staff height (mm)', 5, 12, 0.5)}
        {numberField('staff_distance', 'Space between staves', 4, 24)}
        {numberField('system_distance', 'Space between systems', 8, 60)}
      </Section>

      <Section title="Margins (mm)">
        {numberField('margin_top', 'Top', 5, 45)}
        {numberField('margin_bottom', 'Bottom', 5, 45)}
        {numberField('margin_left', 'Left', 5, 45)}
        {numberField('margin_right', 'Right', 5, 45)}
      </Section>

      <Section title="Printed elements">
        <div className="studio-check-grid">
          {toggle('show_title', 'Title')}
          {toggle('show_subtitle', 'Subtitle')}
          {toggle('show_composer', 'Composer')}
          {toggle('show_lyricist', 'Lyricist')}
          {toggle('show_part_names', 'Part names')}
          {toggle('show_part_abbreviations', 'Part short names')}
          {toggle('show_measure_numbers', 'Measure numbers')}
          {toggle('show_metronome_marks', 'Tempo marks')}
          {toggle('justify_last_system', 'Stretch last system')}
        </div>
      </Section>

      <Section title="Publication preflight" hint="Advisory checks; artistic choices such as an intentional enharmonic spelling are never overwritten.">
        {!preflight ? (
          <p className="studio-hint">Preflight is not available for this score yet.</p>
        ) : preflight.findings.length === 0 ? (
          <p className="preflight-ready">No issues found. Ready to print.</p>
        ) : (
          <ul className="studio-preflight">
            {preflight.findings.map((finding, index) => (
              <li key={`${finding.code}-${index}`} className={`is-${finding.severity}`}>
                <span aria-hidden="true">{finding.severity === 'error' ? '!' : finding.severity === 'warning' ? '△' : 'i'}</span>{' '}
                {finding.measure ? `m. ${finding.measure} · ` : ''}{finding.message}
              </li>
            ))}
          </ul>
        )}
      </Section>
    </>
  )
}

/* ------------------------------------------------------------------ */
/* Practice tab — retrieval, precise feedback, loop at reduced rate     */
/* ------------------------------------------------------------------ */

interface DrillTarget {
  measureIndex: number
  beat: number
  durQ: number
  label: string
}

function pitchedNotes(measureLines: { voices: { notes: { rest?: boolean; onset_q: number; dur_q: number; pitch?: number | null; spelled?: string | null }[] }[] }) {
  const out: { onset_q: number; dur_q: number; pitch: number; spelled: string }[] = []
  for (const voice of measureLines.voices) {
    for (const note of voice.notes) {
      if (note.rest || typeof note.pitch !== 'number') continue
      out.push({
        onset_q: note.onset_q,
        dur_q: note.dur_q,
        pitch: note.pitch,
        spelled: note.spelled || `MIDI ${note.pitch}`,
      })
    }
  }
  return out.sort((a, b) => a.onset_q - b.onset_q || a.pitch - b.pitch)
}

function PracticeTab(props: Props) {
  const measureCount = props.doc.parts[0]?.measures.length ?? 0
  const measureIndex = Math.max(0, Math.min(props.selectedMeasure, Math.max(0, measureCount - 1)))
  const measure = props.doc.parts[0]?.measures[measureIndex]
  const notes = measure ? pitchedNotes(measure) : []
  const [drill, setDrill] = useState<DrillTarget | null>(null)
  const [revealed, setRevealed] = useState(false)
  const [feedback, setFeedback] = useState<string | null>(null)

  const newDrill = () => {
    if (notes.length === 0) return
    // Prefer an off-downbeat note so "find the wrong beat" is meaningful.
    const target = notes.find((n) => n.onset_q > 0) ?? notes[0]
    setDrill({
      measureIndex,
      beat: target.onset_q,
      durQ: target.dur_q,
      label: target.spelled,
    })
    setRevealed(false)
    setFeedback(null)
  }

  const check = () => {
    const sel = props.selection
    if (!drill) {
      setFeedback('Start a drill first, then click the note you think is the answer.')
      return
    }
    if (!sel) {
      setFeedback('Nothing selected — click a notehead on the sheet, then check again.')
      return
    }
    if (sel.measureIndex !== drill.measureIndex) {
      setFeedback(`Wrong measure: you picked m.${sel.measure.number}. The drill is on m.${measureIndex + 1}.`)
      return
    }
    if (Math.abs(sel.beat - drill.beat) > 1e-4) {
      setFeedback(`Wrong beat: you picked beat ${formatBeat(sel.beat)}; look for beat ${formatBeat(drill.beat)} in m.${measureIndex + 1}.`)
      return
    }
    if (Math.abs(sel.note.dur_q - drill.durQ) > 1e-4) {
      setFeedback(`Right beat, wrong duration: ${durationLabel(sel.note.dur_q)} instead of ${durationLabel(drill.durQ)}.`)
      return
    }
    setFeedback(`Correct — beat ${formatBeat(drill.beat)}, ${durationLabel(drill.durQ)}, ${drill.label}. Now try the same drill in an unfamiliar measure.`)
  }

  const loopSlowly = () => {
    props.onPracticeRate(0.75)
    props.onStartLoop(measureIndex)
  }

  return (
    <>
      <Section title="Retrieve" hint={props.challenge || 'Show a worked measure, hide the answer, then find the note on the sheet without using the mouse.'}>
        <p className="studio-hint">
          Drill measure: <strong>m.{measureIndex + 1}</strong> · {notes.length} pitched note{notes.length === 1 ? '' : 's'}. Choose a measure on the sheet, then start the drill.
        </p>
        <div className="studio-btn-row">
          <button type="button" className="studio-btn is-on" onClick={newDrill} disabled={notes.length === 0}>
            {drill ? 'New drill' : 'Start drill'}
          </button>
          <button type="button" className="studio-btn" onClick={check} disabled={!drill}>
            Check my selection
          </button>
          <button type="button" className="studio-btn" onClick={() => setRevealed((v) => !v)} disabled={notes.length === 0}>
            {revealed ? 'Hide answer' : 'Reveal answer'}
          </button>
        </div>
        {drill && (
          <p className="studio-hint">
            Find the note on <strong>beat {formatBeat(drill.beat)}</strong> of m.{drill.measureIndex + 1} with a <strong>{durationLabel(drill.durQ)}</strong> duration, then click it and check.
          </p>
        )}
        {feedback && <p className="studio-feedback" role="status">{feedback}</p>}
        {revealed && (
          <ul className="studio-answer-list">
            {notes.map((n, i) => (
              <li key={`${n.onset_q}-${n.pitch}-${i}`}>
                beat {formatBeat(n.onset_q)} · {n.spelled} · {durationLabel(n.dur_q)}
              </li>
            ))}
          </ul>
        )}
        <p className="studio-hint">
          Suggested review (not scheduled): retry this drill tomorrow, again a few days later, then on an unfamiliar score after about a week.
        </p>
      </Section>

      <Section title="Listen and correct" hint="Audio-visual coupling: loop one measure at a slower speed without transposing the pitch.">
        <div className="studio-btn-row">
          <button type="button" className="studio-btn is-on" onClick={loopSlowly} disabled={measureCount === 0}>
            Loop m.{measureIndex + 1} at 0.75×
          </button>
          <button type="button" className="studio-btn" onClick={() => props.onPracticeRate(1)}>
            Reset speed
          </button>
        </div>
        <p className="studio-hint">The sheet highlights the playing line; the speed slider keeps the original pitch. Listen before revealing the answer.</p>
      </Section>

      <Section title="Import and exchange warnings" hint="Unsupported elements are reported by measure instead of being dropped silently.">
        {props.scoreWarnings.length === 0 ? (
          <p className="studio-hint">No warnings for this score.</p>
        ) : (
          <ul className="studio-warning-list">
            {props.scoreWarnings.map((warning, i) => (
              <li key={`${warning.kind}-${i}-${warning.message}`}>
                {warning.measure != null && <span className="studio-warning-measure">m.{warning.measure}</span>}
                <span>{warning.message}</span>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="Keyboard shortcuts" hint="Single-character shortcuts can be disabled (WCAG 2.2 AA 2.1.4). When off, use the Studio controls instead.">
        <button
          type="button"
          className={`studio-btn${props.shortcutsEnabled ? ' is-on' : ''}`}
          aria-pressed={props.shortcutsEnabled}
          onClick={props.onToggleShortcuts}
        >
          {props.shortcutsEnabled ? 'Shortcuts on' : 'Shortcuts off'}
        </button>
      </Section>
    </>
  )
}
