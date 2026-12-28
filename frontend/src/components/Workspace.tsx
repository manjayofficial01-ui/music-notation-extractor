import { useEffect, useMemo, useRef, useState, type MouseEvent } from 'react'
import { APP_ICON_SRC, APP_VERSION } from '../lib/runtime'
import { putScore, reengrave, scoreOps, theoryCheck } from '../api'
import { timelineToSynthNotes, type SynthNote } from '../lib/synth'
import {
  type InputAccidental,
  type NoteLocation,
  buildHitNotes,
  countWrittenNotes,
  durationLabel,
  findNote,
  formatBeat,
  isPitched,
  letterToPitch,
  slotAfter,
  slotAt,
  staffOrder,
  toggleTieOps,
  voiceSlots,
} from '../lib/score'
import type {
  Health,
  Job,
  PreflightReport,
  MeasureInfo,
  NoteEvent,
  NoteEventsDoc,
  ScoreDoc,
  ScoreMap,
  ScoreOp,
  ScoreSaveResponse,
  ScoreSettings,
  ScoreWarning,
  TemplatesResponse,
  TheoryReport,
  Timeline,
} from '../types'
import EngravedSheet from './EngravedSheet'
import ExportBar from './ExportBar'
import Icon from './Icon'
import NoteEditor from './NoteEditor'
import SargamView from './SargamView'
import ScoreViewer from './ScoreViewer'
import SettingsPanel from './SettingsPanel'
import StudioPanel, { type StudioTab } from './StudioPanel'
import Transport, { type LoopRange, type RateRequest, type SeekRequest } from './Transport'

interface Props {
  job: Job
  health: Health | null
  eventsDoc: NoteEventsDoc | null
  scoreMap: ScoreMap | null
  scoreXml: string
  scoreDoc: ScoreDoc | null
  timeline: Timeline | null
  scoreWarnings: ScoreWarning[]
  preflight: PreflightReport | null
  theory?: TheoryReport | null
  templates: TemplatesResponse | null
  onBack: () => void
  onReengraved: (job: Job, scoreMap: ScoreMap) => void
  onScoreUpdated: (res: ScoreSaveResponse) => void
}

type Drawer = 'notes' | 'settings' | 'export' | 'details' | null

const DRAWER_TITLE: Record<Exclude<Drawer, null>, string> = {
  notes: 'Detected notes',
  settings: 'Score settings',
  export: 'Export',
  details: 'Details',
}

const DURATION_BY_DIGIT: Record<string, number> = {
  '1': 0.0625,
  '2': 0.125,
  '3': 0.25,
  '4': 0.5,
  '5': 1,
  '6': 2,
  '7': 4,
}

export default function Workspace(props: Props) {
  const { job, health, eventsDoc, scoreMap, scoreXml, timeline } = props
  const serverEvents = useMemo(() => eventsDoc?.events ?? [], [eventsDoc])
  const measures = useMemo(() => scoreMap?.measures ?? [], [scoreMap])

  const [draftEvents, setDraftEvents] = useState<NoteEvent[]>(serverEvents)
  const [undoStack, setUndoStack] = useState<NoteEvent[][]>([])
  const [dirty, setDirty] = useState(false)
  const [selectedEventId, setSelectedEventId] = useState<string | null>(null)
  const [settings, setSettings] = useState<ScoreSettings>(job.settings)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [drawer, setDrawer] = useState<Drawer>(null)
  const [notationView, setNotationView] = useState<'staff' | 'sargam' | 'engraved'>(
    job.config?.mode === 'indian_melody' ? 'sargam' : 'staff',
  )
  const [sargamSa, setSargamSa] = useState('auto')
  const [sargamThaat, setSargamThaat] = useState('auto')
  const [selectedMeasure, setSelectedMeasure] = useState<number | null>(null)
  const [loopEnabled, setLoopEnabled] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [seekRequest, setSeekRequest] = useState<SeekRequest | null>(null)
  const [rateRequest, setRateRequest] = useState<RateRequest | null>(null)
  const [shortcutsEnabled, setShortcutsEnabled] = useState(() => {
    try {
      return window.localStorage.getItem('scorescribe.studio.shortcuts') !== 'off'
    } catch {
      return true
    }
  })

  // ---- Studio: editable score document ----
  const [doc, setDoc] = useState<ScoreDoc | null>(props.scoreDoc)
  const [studioOpen, setStudioOpen] = useState(false)
  const [studioTab, setStudioTab] = useState<StudioTab>('note')
  const [selectedNoteId, setSelectedNoteId] = useState<string | null>(null)
  const [noteInput, setNoteInput] = useState(false)
  const [inputDur, setInputDur] = useState(1)
  const [inputDot, setInputDot] = useState(false)
  const [inputAcc, setInputAcc] = useState<InputAccidental>('natural')
  const [undoDocs, setUndoDocs] = useState<ScoreDoc[]>([])
  const [redoDocs, setRedoDocs] = useState<ScoreDoc[]>([])
  const [opBusy, setOpBusy] = useState(false)
  const opBusyRef = useRef(false)
  const [theoryReport, setTheoryReport] = useState<TheoryReport | null>(props.theory ?? null)
  const [theoryBusy, setTheoryBusy] = useState(false)
  const [theoryLastFixCount, setTheoryLastFixCount] = useState<number | null>(null)
  const [theoryLastFixPersisted, setTheoryLastFixPersisted] = useState(false)

  useEffect(() => {
    setTheoryReport(props.theory ?? null)
  }, [props.theory])
  const lastInputRef = useRef<{ pitch: number; spelled: string; dur_q: number } | null>(null)
  const keyHandlerRef = useRef<(event: KeyboardEvent) => void>(() => undefined)

  const lastServerRef = useRef<NoteEventsDoc | null>(null)
  const drawerOpenerRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    if (lastServerRef.current === eventsDoc) return
    lastServerRef.current = eventsDoc
    setDraftEvents(eventsDoc?.events ?? [])
    setUndoStack([])
    setDirty(false)
    setSelectedEventId(null)
  }, [eventsDoc])

  useEffect(() => {
    setSettings(job.settings)
  }, [job.settings])

  // Follow the server's score document (initial load, reengrave, reloads).
  useEffect(() => {
    setDoc(props.scoreDoc)
  }, [props.scoreDoc])

  // Drop a selection that no longer exists after the document changed.
  useEffect(() => {
    if (selectedNoteId && doc && !findNote(doc, selectedNoteId)) setSelectedNoteId(null)
  }, [doc, selectedNoteId])

  useEffect(() => {
    setSelectedMeasure(null)
    setLoopEnabled(false)
    setCurrentTime(0)
    setDrawer(null)
    setActionError(null)
    setDraftEvents([])
    setUndoStack([])
    setDirty(false)
    setNotationView(job.config?.mode === 'indian_melody' ? 'sargam' : 'staff')
    setSargamSa('auto')
    setSargamThaat('auto')
    setStudioOpen(false)
    setStudioTab('note')
    setSelectedNoteId(null)
    setNoteInput(false)
    setUndoDocs([])
    setRedoDocs([])
    lastInputRef.current = null
  }, [job.id])

  useEffect(() => {
    if (!drawer) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setDrawer(null)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [drawer])

  // Return focus to the control that opened the panel.
  useEffect(() => {
    if (drawer) return
    const opener = drawerOpenerRef.current
    drawerOpenerRef.current = null
    if (opener && document.contains(opener)) opener.focus()
  }, [drawer])

  const toggleDrawer = (name: Exclude<Drawer, null>, event: MouseEvent<HTMLButtonElement>) => {
    if (drawer === name) {
      setDrawer(null)
      return
    }
    drawerOpenerRef.current = event.currentTarget
    setDrawer(name)
  }

  // ---- Playback follows the score timeline when it is available ----
  const playMeasures = useMemo<MeasureInfo[]>(() => {
    if (timeline && timeline.measures.length > 0) {
      return timeline.measures.map((m) => ({
        number: m.number,
        start_q: m.start_q,
        length_q: m.length_q,
        meter: m.meter,
        is_pickup: m.pickup,
        pulse_times: m.pulse_times,
        start_sec: m.start_sec,
        end_sec: m.end_sec,
      }))
    }
    return measures
  }, [timeline, measures])

  const activeMeasure = useMemo(() => {
    if (timeline && timeline.measures.length > 0) {
      let index = timeline.measures[0].index
      for (const m of timeline.measures) {
        if (currentTime >= m.start_sec - 0.01) index = m.index
        else break
      }
      return index
    }
    if (measures.length === 0) return 0
    let index = 0
    for (let i = 0; i < measures.length; i++) {
      if (currentTime >= measures[i].start_sec - 0.01) index = i
      else break
    }
    return index
  }, [timeline, measures, currentTime])

  const loopRange = useMemo<LoopRange | null>(() => {
    if (selectedMeasure == null) return null
    const linear = measures[selectedMeasure]
    if (!linear) return null
    const played = timeline?.measures.find((m) => m.index === selectedMeasure && m.pass === 0)
    if (played) return { start: played.start_sec, end: played.end_sec, label: `m.${played.number}` }
    return { start: linear.start_sec, end: linear.end_sec, label: `m.${linear.number}` }
  }, [selectedMeasure, measures, timeline])

  const scoreNotes = useMemo<SynthNote[] | null>(() => {
    if (!timeline) return null
    return timelineToSynthNotes(timeline)
  }, [timeline])

  const seekTo = (time: number) => setSeekRequest({ time, nonce: Date.now() + Math.random() })

  const seekToMeasureIndex = (index: number) => {
    const played = timeline?.measures.find((m) => m.index === index && m.pass === 0)
    const m = played ?? playMeasures[index]
    if (m) seekTo(m.start_sec)
  }

  const handleSelectMeasure = (index: number) => {
    setSelectedMeasure(index)
    seekToMeasureIndex(index)
  }

  const practiceRate = (value: number) => setRateRequest({ value, nonce: Date.now() + Math.random() })

  const startLoop = (index: number) => {
    setSelectedMeasure(index)
    seekToMeasureIndex(index)
    setLoopEnabled(true)
  }

  const toggleShortcuts = () => {
    setShortcutsEnabled((value) => {
      const next = !value
      try {
        window.localStorage.setItem('scorescribe.studio.shortcuts', next ? 'on' : 'off')
      } catch {
        // Storage is optional; the in-memory toggle still applies.
      }
      if (!next) setNoteInput(false)
      return next
    })
  }

  const seekToNote = (noteId: string) => {
    if (timeline) {
      const played = timeline.notes.find((n) => n.note_ids.includes(noteId))
      if (played) {
        seekTo(played.onset_sec)
        return
      }
    }
    const loc = doc ? findNote(doc, noteId) : null
    if (loc) {
      const m = measures[loc.measureIndex]
      if (m) seekTo(m.start_sec)
    }
  }

  const handleSelectScoreNote = (noteId: string, event?: { shiftKey?: boolean }) => {
    setSelectedNoteId(noteId)
    if (!studioOpen) {
      setStudioOpen(true)
      setStudioTab('note')
    }
    const loc = doc ? findNote(doc, noteId) : null
    if (loc) {
      setSelectedMeasure(loc.measureIndex)
      if (event?.shiftKey && doc) {
        // Shift+click a second note to slur from the previously selected note.
        // (Only when a different pitched note was already selected.)
        const prev = selectionRef.current
        if (prev && isPitched(prev.note) && isPitched(loc.note) && prev.note.id !== loc.note.id && prev.part.id === loc.part.id) {
          void runOps([{ op: 'add_slur', part: loc.part.id, from: prev.note.id, to: loc.note.id }], () => {
            setSelectedNoteId(loc.note.id)
          })
          return
        }
      }
    }
    seekToNote(noteId)
  }

  // ---- Detected-event editing (Notes drawer, re-engrave) ----
  const changeEvents = (next: NoteEvent[], pushHistory = true) => {
    if (pushHistory) setUndoStack((stack) => [...stack.slice(-24), draftEvents])
    setDraftEvents(next)
    setDirty(true)
  }

  const undoEvents = () => {
    if (undoStack.length === 0) return
    const prev = undoStack[undoStack.length - 1]
    setUndoStack(undoStack.slice(0, -1))
    setDraftEvents(prev)
    setDirty(true)
    if (selectedEventId && !prev.some((e) => e.id === selectedEventId)) setSelectedEventId(null)
  }

  const discardEvents = () => {
    setDraftEvents(serverEvents)
    setUndoStack([])
    setDirty(false)
    setSelectedEventId(null)
  }

  const apply = async (eventsToApply: NoteEvent[], settingsToApply: ScoreSettings, closeAfter: boolean) => {
    setBusy(true)
    setActionError(null)
    try {
      const res = await reengrave(job.id, {
        settings: settingsToApply as unknown as Partial<ScoreSettings>,
        events: eventsToApply,
      })
      setSettings(res.job.settings)
      props.onReengraved(res.job, res.score_map)
      if (closeAfter) setDrawer(null)
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  // ---- Studio operations ----
  const selection = useMemo<NoteLocation | null>(
    () => (doc ? findNote(doc, selectedNoteId) : null),
    [doc, selectedNoteId],
  )
  const selectionRef = useRef<NoteLocation | null>(null)
  selectionRef.current = selection

  const runOps = async (ops: ScoreOp[], after?: (res: ScoreSaveResponse) => void) => {
    if (opBusyRef.current || !doc) return
    opBusyRef.current = true
    setOpBusy(true)
    setActionError(null)
    const before = doc
    try {
      const res = await scoreOps(job.id, ops)
      setUndoDocs((stack) => [...stack.slice(-39), before])
      setRedoDocs([])
      setDoc(res.score_doc)
      props.onScoreUpdated(res)
      setSelectedNoteId((prev) => (prev && findNote(res.score_doc, prev) ? prev : null))
      after?.(res)
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err))
    } finally {
      opBusyRef.current = false
      setOpBusy(false)
    }
  }

  const undoScore = async () => {
    if (opBusyRef.current || undoDocs.length === 0 || !doc) return
    const target = undoDocs[undoDocs.length - 1]
    opBusyRef.current = true
    setOpBusy(true)
    setActionError(null)
    try {
      const res = await putScore(job.id, target)
      setUndoDocs((stack) => stack.slice(0, -1))
      setRedoDocs((stack) => [...stack.slice(-39), doc])
      setDoc(res.score_doc)
      props.onScoreUpdated(res)
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err))
    } finally {
      opBusyRef.current = false
      setOpBusy(false)
    }
  }

  const redoScore = async () => {
    if (opBusyRef.current || redoDocs.length === 0 || !doc) return
    const target = redoDocs[redoDocs.length - 1]
    opBusyRef.current = true
    setOpBusy(true)
    setActionError(null)
    try {
      const res = await putScore(job.id, target)
      setRedoDocs((stack) => stack.slice(0, -1))
      setUndoDocs((stack) => [...stack.slice(-39), doc])
      setDoc(res.score_doc)
      props.onScoreUpdated(res)
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err))
    } finally {
      opBusyRef.current = false
      setOpBusy(false)
    }
  }

  const inputDuration = () => Math.round(inputDur * (inputDot ? 1.5 : 1) * 1e6) / 1e6

  const deleteSelectedNote = () => {
    const sel = selectionRef.current
    if (!sel || !isPitched(sel.note)) return
    const { note, part, measureIndex, staffIndex, voiceNumber, beat } = sel
    void runOps([{ op: 'delete_note', note_id: note.id }], (res) => {
      const rest = res.score_doc.parts
        .find((p) => p.id === part.id)
        ?.measures[measureIndex]?.voices.find((v) => v.staff === staffIndex && v.voice === voiceNumber)
        ?.notes.find((n) => n.rest && Math.abs(n.onset_q - beat) <= 1e-3)
      setSelectedNoteId(rest ? rest.id : null)
    })
  }

  const insertAtSelection = (pitch: number, spelled: string, durQ: number, chord: boolean) => {
    const sel = selectionRef.current
    if (!doc || !sel) {
      setActionError('Select a note or rest on the sheet first — note input writes at the selected position.')
      return
    }
    const { part, measure, measureIndex, staffIndex, voiceNumber, beat, absBeat } = sel
    if (beat + durQ > measure.length_q + 1e-4) {
      setActionError(
        `A ${durationLabel(durQ)} note does not fit after beat ${formatBeat(beat)} of measure ${measure.number}. Pick a shorter length or move the cursor.`,
      )
      return
    }
    const chordMode = chord && isPitched(sel.note)
    const op: ScoreOp = {
      op: 'add_note',
      part: part.id,
      measure: measure.number,
      staff: staffIndex,
      voice: voiceNumber,
      onset_q: beat,
      dur_q: durQ,
      pitch,
      spelled,
    }
    if (chordMode) op.chord = true
    lastInputRef.current = { pitch, spelled, dur_q: durQ }
    void runOps([op], (res) => {
      if (chordMode) {
        setSelectedNoteId(sel.note.id)
        return
      }
      const newPart = res.score_doc.parts.find((p) => p.id === part.id)
      if (!newPart) return
      const next =
        slotAt(res.score_doc, newPart, staffIndex, voiceNumber, absBeat + durQ) ??
        slotAfter(res.score_doc, newPart, staffIndex, voiceNumber, absBeat + durQ - 1e-3)
      if (next) {
        setSelectedNoteId(next.note.id)
        if (next.measureIndex !== measureIndex) setSelectedMeasure(next.measureIndex)
        return
      }
      const inserted = newPart.measures[measureIndex]?.voices
        .find((v) => v.staff === staffIndex && v.voice === voiceNumber)
        ?.notes.find((n) => !n.rest && Math.abs(n.onset_q - beat) <= 1e-3 && n.pitch === pitch)
      setSelectedNoteId(inserted ? inserted.id : null)
    })
  }

  const insertLetter = (letter: string, chord: boolean) => {
    const sel = selectionRef.current
    if (!sel) {
      setActionError('Select a note or rest on the sheet first — note input writes at the selected position.')
      return
    }
    const refPitch = isPitched(sel.note) ? (sel.note.pitch as number) : (lastInputRef.current?.pitch ?? null)
    const { pitch, spelled } = letterToPitch(letter, refPitch, inputAcc)
    insertAtSelection(pitch, spelled, inputDuration(), chord)
  }

  const repeatLastInput = () => {
    const last = lastInputRef.current
    if (!last) return
    insertAtSelection(last.pitch, last.spelled, last.dur_q, false)
  }

  const moveSelectionSlot = (direction: -1 | 1) => {
    const sel = selectionRef.current
    if (!doc || !sel) return
    const slots = voiceSlots(sel.part, sel.staffIndex, sel.voiceNumber)
    const index = slots.findIndex((slot) => Math.abs(slot.absBeat - sel.absBeat) <= 1e-3)
    if (index < 0) return
    const next = slots[index + direction]
    if (!next) return
    const target = next.members[0]
    setSelectedNoteId(target.id)
    if (next.measureIndex !== sel.measureIndex) {
      setSelectedMeasure(next.measureIndex)
      seekToMeasureIndex(next.measureIndex)
    }
  }

  const shiftSelectedPitch = (delta: number) => {
    const sel = selectionRef.current
    if (!sel || !isPitched(sel.note)) return
    const current = sel.note.pitch as number
    const next = Math.max(0, Math.min(127, current + delta))
    if (next === current) return
    void runOps([{ op: 'set_pitch', note_id: sel.note.id, pitch: next }])
  }

  // Keyboard handling for the Studio (note input, cursor movement, ties).
  const handleStudioKey = (event: KeyboardEvent) => {
    if (!studioOpen || !doc || drawer) return
    if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return
    const target = event.target as HTMLElement | null
    if (target) {
      const tag = target.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable) return
    }
    const key = event.key
    if (key === 'Escape') {
      if (noteInput) {
        event.preventDefault()
        setNoteInput(false)
      }
      return
    }
    // WCAG 2.2 AA 2.1.4: single-character shortcuts must be disableable.
    // When disabled, every Studio action remains available through its button.
    if (!shortcutsEnabled) return
    if (!noteInput) {
      if (key === 'n' || key === 'N') {
        event.preventDefault()
        setNoteInput(true)
        setStudioTab('note')
      }
      return
    }
    // Note input mode
    if (key.length === 1 && /^[a-gA-G]$/.test(key)) {
      event.preventDefault()
      if (opBusyRef.current) return
      insertLetter(key.toLowerCase(), event.shiftKey)
      return
    }
    if (key.length === 1 && DURATION_BY_DIGIT[key] != null) {
      event.preventDefault()
      setInputDur(DURATION_BY_DIGIT[key])
      return
    }
    if (key === '.') {
      event.preventDefault()
      setInputDot((v) => !v)
      return
    }
    if (key === '0') {
      event.preventDefault()
      deleteSelectedNote()
      return
    }
    if (key === 'r' || key === 'R') {
      event.preventDefault()
      if (opBusyRef.current) return
      repeatLastInput()
      return
    }
    if (key === 't' || key === 'T') {
      event.preventDefault()
      const sel = selectionRef.current
      if (sel && isPitched(sel.note)) void runOps(toggleTieOps(doc, sel))
      return
    }
    if (key === 'ArrowLeft' || key === 'ArrowRight') {
      event.preventDefault()
      moveSelectionSlot(key === 'ArrowRight' ? 1 : -1)
      return
    }
    if (key === 'ArrowUp' || key === 'ArrowDown') {
      event.preventDefault()
      const step = event.shiftKey ? 12 : 1
      shiftSelectedPitch(key === 'ArrowUp' ? step : -step)
      return
    }
    if (key === 'Backspace' || key === 'Delete') {
      event.preventDefault()
      deleteSelectedNote()
    }
  }

  useEffect(() => {
    keyHandlerRef.current = handleStudioKey
  })

  useEffect(() => {
    if (!studioOpen || !doc) return
    const listener = (event: KeyboardEvent) => keyHandlerRef.current(event)
    window.addEventListener('keydown', listener)
    return () => window.removeEventListener('keydown', listener)
  }, [studioOpen, Boolean(doc)])

  const hitNotes = useMemo(() => (doc ? buildHitNotes(doc) : []), [doc])
  const staffMap = useMemo(() => (doc ? staffOrder(doc) : []), [doc])

  const notation = job.report?.notation
  const transcription = job.report?.transcription
  const timing = job.report?.timing
  const exportsMap = job.report?.exports ?? {}
  const invariants = scoreMap?.invariants ?? {}
  const warnings = scoreMap?.warnings ?? []
  const hasWarning = warnings.some((w) => /ambiguous|varies|estimate|uncertain|missed|not reliable/i.test(w))
  const keyAmbiguous = settings.key == null && Boolean(timing?.key_ambiguous ?? scoreMap?.key_ambiguous)
  const meterAmbiguous = settings.time_signature == null && Boolean(timing?.meter_ambiguous ?? scoreMap?.meter_ambiguous)
  const isTemplate = job.source_kind === 'template' || job.report?.kind === 'template'
  const imported = job.source_kind === 'import' || job.report?.kind === 'import'
  const allowOriginal = !imported && !isTemplate
  const playbackDuration = timeline?.duration_sec ?? eventsDoc?.duration_sec ?? 0
  const writtenCount = doc ? countWrittenNotes(doc) : (notation?.written_notes ?? 0)

  if (!scoreMap || !eventsDoc || !scoreXml) {
    return (
      <div className="viewer">
        <header className="topbar">
          <div className="topbar-left">
            <button type="button" className="icon-btn on-dark" onClick={props.onBack} aria-label="Back to all sheets">
              <Icon name="arrow-left" />
            </button>
            <button type="button" className="brand brand-on-dark" onClick={props.onBack} aria-label="music-notation-extractor home">
              <img className="brand-mark" src={APP_ICON_SRC} alt="" aria-hidden="true" width={28} height={28} />
              <span className="brand-word">music-notation-extractor</span>
              <span className="brand-version" aria-label={`Version ${health?.engine_version ?? APP_VERSION}`}>
                v{health?.engine_version ?? APP_VERSION}
              </span>
            </button>
          </div>
        </header>
        <main className="stage">
          <section className="sheet-paper score-paper is-loading" aria-busy="true">
            <p className="score-loading-text">Setting the sheet…</p>
          </section>
        </main>
      </div>
    )
  }

  const healthDynamics = health?.score_engine?.dynamics ?? ['pp', 'p', 'mp', 'mf', 'f', 'ff']
  const healthArticulations = health?.score_engine?.articulations ?? ['staccato', 'accent', 'tenuto', 'marcato', 'fermata']
  const healthClefs = health?.score_engine?.clefs ?? ['treble', 'treble-8vb', 'bass', 'alto', 'tenor', 'percussion']
  const instruments = props.templates?.instruments ?? []
  const busyAny = busy || opBusy

  const runTheoryRecheck = async () => {
    if (theoryBusy) return
    setTheoryBusy(true)
    setActionError(null)
    try {
      const res = await theoryCheck(job.id, { autofix: false })
      setTheoryReport(res.report)
      setTheoryLastFixCount(null)
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err))
    } finally {
      setTheoryBusy(false)
    }
  }

  const runTheoryAutofix = async () => {
    if (theoryBusy || opBusyRef.current || !doc) return
    opBusyRef.current = true
    setTheoryBusy(true)
    setOpBusy(true)
    setActionError(null)
    const before = doc
    try {
      const res = await theoryCheck(job.id, { autofix: true })
      setTheoryReport(res.report)
      setTheoryLastFixCount(res.changes.length)
      setTheoryLastFixPersisted(res.persisted)
      const saved = res.score
      if (res.persisted && saved) {
        setUndoDocs((stack) => [...stack.slice(-39), before])
        setRedoDocs([])
        setDoc(saved.score_doc)
        props.onScoreUpdated(saved)
        setSelectedNoteId((prev) => (prev && findNote(saved.score_doc, prev) ? prev : null))
      }
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err))
    } finally {
      opBusyRef.current = false
      setTheoryBusy(false)
      setOpBusy(false)
    }
  }

  return (
    <div className={`viewer${studioOpen ? ' studio-open' : ''}`}>
      <header className="topbar viewer-topbar" inert={drawer ? true : undefined}>
        <div className="topbar-left">
          <button type="button" className="icon-btn on-dark" onClick={props.onBack} aria-label="Back to all sheets" title="All sheets">
            <Icon name="arrow-left" />
          </button>
          <button type="button" className="brand brand-on-dark" onClick={props.onBack} aria-label="music-notation-extractor home">
            <img className="brand-mark" src={APP_ICON_SRC} alt="" aria-hidden="true" width={28} height={28} />
            <span className="brand-word">music-notation-extractor</span>
            <span className="brand-version" aria-label={`Version ${health?.engine_version ?? APP_VERSION}`}>
              v{health?.engine_version ?? APP_VERSION}
            </span>
          </button>
        </div>
        <div className="topbar-actions" role="group" aria-label="Sheet tools">
          <button
            type="button"
            className={`tool-btn${studioOpen ? ' is-active' : ''}`}
            aria-pressed={studioOpen}
            aria-label="Score studio — edit written notes"
            title="Studio — edit written notes, marks, parts and layout"
            onClick={() => setStudioOpen((v) => !v)}
          >
            <Icon name="studio" />
            <span className="tool-label">Studio</span>
          </button>
          <button
            type="button"
            className={`tool-btn${drawer === 'notes' ? ' is-active' : ''}`}
            aria-pressed={drawer === 'notes'}
            aria-label="Edit detected notes"
            title="Detected notes (re-engrave from audio events)"
            onClick={(event) => toggleDrawer('notes', event)}
          >
            <Icon name="notes" />
            <span className="tool-label">Notes</span>
          </button>
          <button
            type="button"
            className={`tool-btn${drawer === 'settings' ? ' is-active' : ''}`}
            aria-pressed={drawer === 'settings'}
            aria-label="Score settings"
            title="Score settings"
            onClick={(event) => toggleDrawer('settings', event)}
          >
            <Icon name="sliders" />
            <span className="tool-label">Score</span>
          </button>
          <button
            type="button"
            className={`tool-btn${drawer === 'export' ? ' is-active' : ''}`}
            aria-pressed={drawer === 'export'}
            aria-label="Export sheet"
            title="Export sheet"
            onClick={(event) => toggleDrawer('export', event)}
          >
            <Icon name="download" />
            <span className="tool-label">Export</span>
          </button>
          <button
            type="button"
            className={`tool-btn${drawer === 'details' ? ' is-active' : ''}`}
            aria-pressed={drawer === 'details'}
            aria-label={hasWarning ? 'Details, has notes to review' : 'Details'}
            title="Details"
            onClick={(event) => toggleDrawer('details', event)}
          >
            <Icon name="info" />
            <span className="tool-label">Details</span>
            {hasWarning && <span className="tool-dot" aria-hidden="true" />}
          </button>
        </div>
      </header>

      <main className="stage" inert={drawer ? true : undefined}>
        <section className="score-sheet" aria-label="Score and playback">
          <div className="sheet-paper score-paper">
            <header className="score-head">
              <div className="score-head-row">
                <h1 className="sheet-title">{doc?.title || job.title}</h1>
                <div className="sheet-mode" role="group" aria-label="Notation system">
                  <button
                    type="button"
                    className={notationView === 'staff' ? 'is-on' : ''}
                    aria-pressed={notationView === 'staff'}
                    aria-label="Staff notation"
                    onClick={() => setNotationView('staff')}
                  >
                    Staff
                  </button>
                  <button
                    type="button"
                    className={notationView === 'sargam' ? 'is-on' : ''}
                    aria-pressed={notationView === 'sargam'}
                    aria-label="Sargam notation, Sa Re Ga Ma"
                  onClick={() => setNotationView('sargam')}
                >
                  Sargam
                </button>
                <button
                  type="button"
                  className={notationView === 'engraved' ? 'is-on' : ''}
                  aria-pressed={notationView === 'engraved'}
                  aria-label="Engraved page proof, matches the printed score"
                  onClick={() => setNotationView('engraved')}
                >
                  Engraved
                </button>
              </div>
              </div>
              {(doc?.subtitle || doc?.composer) && (
                <p className="sheet-credit">
                  {doc?.composer ? `by ${doc.composer}` : ''}
                  {doc?.composer && doc?.subtitle ? ' · ' : ''}
                  {doc?.subtitle ?? ''}
                </p>
              )}
              {(keyAmbiguous || meterAmbiguous) && (
                <div className="sheet-estimate-badges" role="status" aria-label="Estimated musical details">
                  {meterAmbiguous && (
                    <button
                      type="button"
                      className="estimate-badge"
                      onClick={(event) => {
                        drawerOpenerRef.current = event.currentTarget
                        setDrawer('settings')
                      }}
                      title="Meter was estimated from audio. Open Score settings to override it."
                    >
                      Meter estimated · {scoreMap.meter}
                    </button>
                  )}
                  {keyAmbiguous && (
                    <button
                      type="button"
                      className="estimate-badge"
                      onClick={(event) => {
                        drawerOpenerRef.current = event.currentTarget
                        setDrawer('settings')
                      }}
                      title="Key was estimated from audio. Open Score settings to override it."
                    >
                      Key estimated · {scoreMap.key}
                    </button>
                  )}
                </div>
              )}
              {hasWarning && (
                <button
                  type="button"
                  className="sheet-warning"
                  onClick={(event) => {
                    drawerOpenerRef.current = event.currentTarget
                    setDrawer('details')
                  }}
                >
                  <Icon name="warning" size={16} />
                  Some musical details are estimated. Review
                </button>
              )}
            </header>
            {notationView === 'engraved' ? (
              <EngravedSheet
                jobId={job.id}
                revision={job.revision}
                onOpenEngrave={() => {
                  setStudioOpen(true)
                  setStudioTab('engrave')
                }}
              />
            ) : notationView === 'staff' ? (
              <ScoreViewer
                xml={scoreXml}
                measures={measures}
                hitNotes={hitNotes}
                staffOrder={staffMap}
                selectedNoteId={selectedNoteId}
                selectedMeasure={selectedMeasure}
                activeMeasure={activeMeasure}
                onSelectMeasure={handleSelectMeasure}
                onSelectNote={handleSelectScoreNote}
              />
            ) : (
              <SargamView
                jobId={job.id}
                revision={job.revision}
                measures={measures}
                activeMeasure={activeMeasure}
                selectedMeasure={selectedMeasure}
                onSelectMeasure={handleSelectMeasure}
                sa={sargamSa}
                thaat={sargamThaat}
                onSaChange={setSargamSa}
                onThaatChange={setSargamThaat}
                options={health?.sargam ?? null}
              />
            )}
          </div>

          <Transport
            jobId={job.id}
            filename={job.filename}
            mediaType={job.media_type}
            events={draftEvents}
            measures={playMeasures}
            bpm={timeline?.bpm ?? scoreMap.bpm}
            fallbackDuration={playbackDuration}
            loopRange={loopRange}
            loopEnabled={loopEnabled}
            allowOriginal={allowOriginal}
            scoreNotes={scoreNotes}
            scoreDuration={timeline?.duration_sec ?? null}
            timelineMeasures={timeline?.measures ?? null}
            onLoopEnabled={setLoopEnabled}
            seekRequest={seekRequest}
            rateRequest={rateRequest}
            onTime={setCurrentTime}
          />
        </section>
      </main>

      {studioOpen && doc && (
        <StudioPanel
          doc={doc}
          selection={selection}
          selectedMeasure={selectedMeasure ?? 0}
          instruments={instruments}
          keys={health?.supported_keys ?? []}
          meters={health?.supported_meters ?? ['2/4', '3/4', '4/4', '6/8']}
          dynamics={healthDynamics}
          articulations={healthArticulations}
          clefs={healthClefs}
          busy={busyAny}
          canUndo={undoDocs.length > 0 && !busyAny}
          canRedo={redoDocs.length > 0 && !busyAny}
          noteInput={noteInput}
          inputDur={inputDur}
          inputDot={inputDot}
          inputAcc={inputAcc}
          tab={studioTab}
          onTab={setStudioTab}
          onToggleNoteInput={() => {
            setNoteInput((v) => !v)
            setStudioTab('note')
          }}
          onSetInputDur={setInputDur}
          onSetInputDot={setInputDot}
          onSetInputAcc={setInputAcc}
          onRun={(ops, after) => void runOps(ops, after)}
          onUndo={() => void undoScore()}
          onRedo={() => void redoScore()}
          onClose={() => {
            setStudioOpen(false)
            setNoteInput(false)
          }}
          onSelectMeasure={handleSelectMeasure}
          onSelectNote={setSelectedNoteId}
          scoreWarnings={props.scoreWarnings}
          engravingPresets={props.templates?.engraving_presets ?? []}
          preflight={props.preflight}
          challenge={
            doc.source?.challenge ||
            props.templates?.templates.find((t) => t.id === doc.source?.template_id)?.challenge ||
            ''
          }
          shortcutsEnabled={shortcutsEnabled}
          onToggleShortcuts={toggleShortcuts}
          onPracticeRate={practiceRate}
          onStartLoop={startLoop}
          theoryReport={theoryReport}
          theoryBusy={theoryBusy}
          theoryLastFixCount={theoryLastFixCount}
          theoryLastFixPersisted={theoryLastFixPersisted}
          onTheoryRecheck={() => void runTheoryRecheck()}
          onTheoryAutofix={() => void runTheoryAutofix()}
          inert={Boolean(drawer)}
        />
      )}

      {drawer && (
        <>
          <div
            className="drawer-scrim"
            onMouseDown={(event) => {
              if (event.target === event.currentTarget) setDrawer(null)
            }}
          />
          <aside className="drawer" role="dialog" aria-modal="true" aria-labelledby="drawer-title">
            <header className="drawer-head">
              <h2 id="drawer-title">{DRAWER_TITLE[drawer]}</h2>
              <button
                type="button"
                className="icon-btn on-paper"
                onClick={() => setDrawer(null)}
                aria-label="Close panel"
                autoFocus
              >
                <Icon name="close" />
              </button>
            </header>

            <div className="drawer-body">
              {drawer === 'notes' && (
                <NoteEditor
                  events={draftEvents}
                  scoreMap={scoreMap}
                  measures={measures}
                  selectedEventId={selectedEventId}
                  currentTime={currentTime}
                  busy={busy}
                  dirty={dirty}
                  undoCount={undoStack.length}
                  onSelect={setSelectedEventId}
                  onChange={changeEvents}
                  onUndo={undoEvents}
                  onDiscard={discardEvents}
                  onApply={() => void apply(draftEvents, settings, true)}
                  onSeek={seekTo}
                />
              )}

              {drawer === 'settings' && (
                <SettingsPanel
                  settings={settings}
                  health={health}
                  scoreMap={scoreMap}
                  report={job.report}
                  busy={busy}
                  onApply={(next) => void apply(draftEvents, next, true)}
                />
              )}

              {drawer === 'export' && (
                <ExportBar
                  job={job}
                  sa={sargamSa}
                  thaat={sargamThaat}
                  timeline={timeline}
                  scoreTitle={doc?.title || job.title || job.filename}
                />
              )}

              {drawer === 'details' && (
                <div className="details">
                  {isTemplate && (
                    <div className="paper-alert paper-alert-soft">
                      <strong>Built from a template</strong>
                      <p>
                        This score was written in the Studio rather than detected from audio. The written score is the
                        source of truth: edit notes, marks, parts and bars in the Studio, and playback follows them.
                      </p>
                    </div>
                  )}
                  {job.config?.mode === 'indian_melody' && !isTemplate && (
                    <div className="paper-alert paper-alert-soft">
                      <strong>Indian melody mode (experimental)</strong>
                      <p>
                        One melody line is tracked with SwiftF0 on this computer. Chords and mixed songs are not
                        separated. Sa and scale come from estimates; check them against the recording, and change Sa or
                        Scale on the Sargam sheet. Raga is not identified.
                      </p>
                    </div>
                  )}
                  {warnings.length > 0 && (
                    <div className="paper-alert paper-alert-soft">
                      <strong>Notes about this sheet</strong>
                      <ul className="detail-list">
                        {warnings.map((w, i) => (
                          <li key={i}>{w}</li>
                        ))}
                      </ul>
                    </div>
                  )}

                  <dl className="detail-grid">
                    <div>
                      <dt>Tempo</dt>
                      <dd>
                        {doc?.tempo ?? scoreMap.bpm} BPM{' '}
                        {timing?.tempo_stability ? <span className="muted">({timing.tempo_stability})</span> : null}
                      </dd>
                    </div>
                    <div>
                      <dt>Meter used</dt>
                      <dd>
                        {doc?.time_signature ?? scoreMap.meter} {timing?.meter_ambiguous ? <span className="pill pill-warn">ambiguous</span> : null}
                      </dd>
                    </div>
                    <div>
                      <dt>Key used</dt>
                      <dd>
                        {doc?.key ?? scoreMap.key} {timing?.key_ambiguous ? <span className="pill pill-warn">ambiguous</span> : null}
                      </dd>
                    </div>
                    <div>
                      <dt>Chords</dt>
                      <dd>
                        {scoreMap.chord_symbols && scoreMap.chord_symbols.length > 0
                          ? scoreMap.chord_symbols.map((c) => `m.${c.measure} ${c.symbol}`).join(' · ')
                          : 'None'}
                      </dd>
                    </div>
                    <div>
                      <dt>Sheet</dt>
                      <dd>
                        {measures.length} measures · {writtenCount} written notes
                        {doc ? ` · ${doc.parts.length} part${doc.parts.length === 1 ? '' : 's'}` : ''}
                      </dd>
                    </div>
                    <div>
                      <dt>Score document</dt>
                      <dd>
                        score_doc v{doc?.schema_version ?? '1.0.0'}
                        {timeline ? ` · ${Math.round(timeline.duration_sec * 10) / 10} s playback` : ''}
                        {timeline && timeline.measures.length !== measures.length
                          ? ` · ${timeline.measures.length} played bars (repeats unrolled)`
                          : ''}
                      </dd>
                    </div>
                    <div>
                      <dt>Detected events</dt>
                      <dd>
                        {eventsDoc.events.length} detected or edited · {scoreMap.removed_events.length} hidden
                      </dd>
                    </div>
                    <div>
                      <dt>Model</dt>
                      <dd>
                        {transcription?.model ?? transcription?.backend ?? (isTemplate ? 'Template' : '—')}
                        {transcription?.model_version ? ` · v${transcription.model_version}` : ''}
                        {transcription?.runtime_sec != null ? ` · ${transcription.runtime_sec.toFixed(1)} s` : ''}
                      </dd>
                    </div>
                    <div>
                      <dt>Notation checks</dt>
                      <dd className={invariants.violations && (invariants.violations as unknown[]).length ? 'bad' : 'good'}>
                        {(invariants.violations as unknown[] | undefined)?.length
                          ? `${(invariants.violations as unknown[]).length} issue(s)`
                          : 'Balanced measures · continuous ties · traceable'}
                      </dd>
                    </div>
                    <div>
                      <dt>Exports</dt>
                      <dd>
                        MusicXML {exportsMap.musicxml?.ok !== false ? '✓' : '✗'} · PDF {exportsMap.pdf?.ok ? '✓' : '✗'} · Score MIDI{' '}
                        {exportsMap.score_midi?.ok ? '✓' : '✗'} · Performance MIDI{' '}
                        {exportsMap.performance_midi?.ok ? '✓' : '✗'}
                      </dd>
                    </div>
                  </dl>

                  <p className="drawer-hint">
                    Click a note or rest on the sheet to edit it in the Studio. Click a measure, or focus the sheet and
                    press ← or →, to choose a measure for looping and seeking.
                  </p>

                  <section className="detail-section">
                    <h3>Limits</h3>
                    <p>
                      Solo piano uses Basic Pitch; Indian melody uses SwiftF0, a monophonic tracker (one voice or
                      instrument). Both were tested on controlled synthetic fixtures only, not real recordings or full
                      mixes. Pitch and onset are stronger than note lengths, so check durations and sustained notes
                      before trusting an export. Sargam maps equal-tempered pitches to Sa Re Ga Ma; Sa and the scale
                      template are estimates and raga is not identified. Studio edits are saved to the local score
                      document and regenerate MusicXML, PDF, score MIDI and the score map; the original recording is
                      never modified.
                    </p>
                  </section>

                  <section className="detail-section">
                    <h3>Files &amp; licenses</h3>
                    <p>
                      Source media, events, score and exports stay in the local data folder until you delete this sheet.
                      Licenses: Basic Pitch (Apache-2.0) · SwiftF0 (MIT) · music21 (BSD-3-Clause) · Verovio (LGPL-3.0) ·
                      OpenSheetMusicDisplay (BSD-3-Clause) · FFmpeg via imageio-ffmpeg (LGPL/GPL build).
                    </p>
                  </section>
                </div>
              )}
            </div>
          </aside>
        </>
      )}

      {actionError && (
        <div className="toast toast-error" role="alert">
          <span>{actionError}</span>
          <button type="button" className="toast-close" onClick={() => setActionError(null)} aria-label="Dismiss message">
            <Icon name="close" size={20} />
          </button>
        </div>
      )}
    </div>
  )
}
