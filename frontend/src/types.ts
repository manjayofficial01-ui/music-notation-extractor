export interface BackendStatus {
  available: boolean
  detail: string
  model: string
}

export interface SargamOptions {
  tonics: { pc: number; name: string }[]
  thaats: { id: string; name: string; pattern: string; chromatic: boolean }[]
}

export interface ScoreEngineInfo {
  schema_version: string
  divisions: number
  articulations: string[]
  dynamics: string[]
  clefs: string[]
  ties: string[]
  templates: number
}

export interface Health {
  status: string
  engine_version: string
  validated_scope: string
  supported_modes?: string[]
  backends: Record<string, BackendStatus>
  sargam?: SargamOptions
  score_engine?: ScoreEngineInfo
  max_upload_mb: number
  supported_meters: string[]
  supported_keys: string[]
  supported_extensions: string[]
  import_extensions?: string[]
}

export type StageStatus = 'pending' | 'active' | 'done' | 'failed' | 'cancelled'

export interface StageInfo {
  id: string
  label: string
  status: StageStatus
}

export interface ScoreSettings {
  time_signature: string | null
  key: string | null
  tempo_bpm: number | null
  grid: number
  triplets: boolean
  pickup_beats: number | null
  min_confidence: number
  reduce_harmonic_bleed: boolean
  min_note_ms: number
  meter_changes: { measure: number; time_signature: string }[]
  beat_origin: number | null
  emit_dynamics: boolean
  emit_chord_symbols?: boolean
  chord_overrides?: Record<string, string>
  title: string | null
}

export interface NoteEvent {
  id: string
  pitch: number
  onset: number
  offset: number
  velocity?: number | null
  confidence?: number | null
  confidence_kind?: string | null
  instrument?: string | null
  source?: string
  edited?: boolean
  source_event_ids?: string[]
  pitch_bend?: number[] | null
  hand?: 'RH' | 'LH' | null
}

export interface NoteEventsDoc {
  schema_version: string
  validated_scope: string
  source_file?: string | null
  duration_sec?: number | null
  config?: Record<string, unknown> | null
  events: NoteEvent[]
  transcription?: {
    backend?: string
    model?: string
    model_version?: string | null
    runtime_sec?: number
    device?: string
    warnings?: string[]
  }
  [key: string]: unknown
}

export interface MeasureInfo {
  pulse_times?: number[]
  number: number
  start_q: number
  length_q: number
  meter: string
  is_pickup: boolean
  start_sec: number
  end_sec: number
}

export interface WrittenNote {
  id: string
  measure: number
  staff: string
  voice: number
  pitch: number
  spelled: string
  q_on: number
  q_len: number
  offset_in_measure_q: number
  source_event_id: string | null
  tie: string | null
  edited: boolean
}

export interface RemovedEvent {
  event_id: string
  reason: string
  detail: string
}

export interface ChordSymbolInfo {
  measure: number
  offset_q: number
  symbol: string
  root: string
  quality: string
  confidence?: number | null
  source_event_ids?: string[]
  overridden?: boolean
}

export interface ScoreMap {
  kind: string
  schema_version: string
  title: string
  bpm: number
  meter: string
  key: string
  key_signature_sharps: number
  key_confidence?: number | null
  key_ambiguous?: boolean
  meter_confidence?: number | null
  meter_ambiguous?: boolean
  grid: number
  triplets: boolean
  settings: ScoreSettings
  measures: MeasureInfo[]
  written_notes: WrittenNote[]
  chord_symbols?: ChordSymbolInfo[]
  removed_events: RemovedEvent[]
  kept_event_ids: string[]
  warnings: string[]
  invariants: Record<string, unknown>
  [key: string]: unknown
}

export interface JobReport {
  kind?: string
  engine_version?: string
  created_utc?: string
  input_file?: string
  config?: Record<string, unknown>
  settings?: ScoreSettings
  stages?: Record<string, number>
  warnings?: string[]
  transcription_warnings?: string[]
  notation_warnings?: string[]
  transcription?: {
    backend?: string
    model?: string
    model_version?: string | null
    runtime_sec?: number
    device?: string
    tuning_cents?: number | null
  }
  timing?: {
    bpm?: number | null
    meter?: string
    meter_confidence?: number | null
    meter_ambiguous?: boolean
    key?: string | null
    key_confidence?: number | null
    key_ambiguous?: boolean
    tempo_stability?: string
    method?: string
    hints_used?: string[]
  }
  notation?: {
    invariants?: Record<string, unknown>
    removed_events?: number
    written_notes?: number
    measures?: number
    key_used?: string
    meter_used?: string
    bpm_used?: number
  }
  exports?: Record<string, { ok: boolean; error?: string }>
  artifacts?: Record<string, string | null>
  total_runtime_sec?: number
  [key: string]: unknown
}

export type JobStatus = 'queued' | 'running' | 'cancelling' | 'done' | 'error' | 'cancelled'

export interface Job {
  id: string
  title: string
  filename: string
  media_type?: string | null
  size_bytes: number
  created_utc: string
  updated_utc: string
  status: JobStatus
  stage: string | null
  stage_progress: number
  progress: number
  message: string
  error: string | null
  config: Record<string, unknown>
  settings: ScoreSettings
  stages: StageInfo[]
  artifacts: Record<string, string | null>
  report: JobReport | null
  runtime_sec: number | null
  revision: number
  source_kind?: string
}

export interface ReengraveResult {
  job: Job
  score_map: ScoreMap
  warnings: string[]
  invariants: Record<string, unknown>
}

export interface SargamSwara {
  offset: number
  swara: string
  variant: 'shuddha' | 'komal' | 'tivra'
  register: number
  register_name: string
  midi: number
  sa_midi: number
  label: string
  text: string
  aria: string
  outside_scale: boolean
  spelled?: string | null
  source_event_id?: string | null
  edited?: boolean
}

export interface SargamCell {
  offset_q: number
  q_len: number
  beats: number
  beat_label: string
  tie: string | null
  continuation: boolean
  swaras: SargamSwara[]
  aria: string
}

export interface SargamRow {
  label: string
  staff: string
  voice: number
  cells: SargamCell[]
}

export interface SargamMeasure {
  number: number
  meter: string
  is_pickup: boolean
  start_sec: number | null
  end_sec: number | null
  rows: SargamRow[]
}

/* ---------- Editable score document ("Studio") ---------- */

export interface ScoreNote {
  id: string
  rest?: boolean
  onset_q: number
  dur_q: number
  pitch?: number | null
  spelled?: string | null
  accidental?: string | null
  tie?: string | null
  articulations?: string[]
  lyric?: string
  velocity?: number | null
  source?: string
  source_event_id?: string | null
  edited?: boolean
}

export interface ScoreVoice {
  staff: number
  voice: number
  notes: ScoreNote[]
}

export interface TempoChange {
  beat: number
  bpm: number
}

export interface ClefChange {
  staff: number
  clef: string
}

export interface ScoreChordMark {
  id: string
  beat: number
  symbol: string
}

export interface ScoreDynamicMark {
  id: string
  beat: number
  mark: string
  staff: number
}

export interface ScoreDirectionMark {
  id: string
  beat: number
  text: string
  style: string
  staff: number
}

export interface ScoreMeasure {
  number: number
  length_q: number
  pickup?: boolean
  meter: string
  key: string
  fifths: number
  clef_changes: ClefChange[]
  tempo_changes: TempoChange[]
  repeat_start?: boolean
  repeat_end?: number
  chords: ScoreChordMark[]
  dynamics: ScoreDynamicMark[]
  directions: ScoreDirectionMark[]
  voices: ScoreVoice[]
}

export interface ScoreStaff {
  id: string
  name: string
  clef: string
  line?: number | null
}

export interface ScorePart {
  id: string
  name: string
  abbreviation: string
  instrument: string
  program: number
  /** Semitones from written to sounding pitch; 0 = concert pitch. */
  transpose?: number
  volume: number
  pan: number
  muted: boolean
  staves: ScoreStaff[]
  measures: ScoreMeasure[]
}

export interface ScoreSlur {
  id: string
  part: string
  from: string
  to: string
}

export interface EngravingStyle {
  schema_version: string
  preset: string
  page_size: string
  orientation: string
  margin_top: number
  margin_bottom: number
  margin_left: number
  margin_right: number
  staff_height_mm: number
  staff_distance: number
  system_distance: number
  measures_per_system: number
  first_system_measures: number
  justify_last_system: boolean
  show_title: boolean
  show_subtitle: boolean
  show_composer: boolean
  show_lyricist: boolean
  show_part_names: boolean
  show_part_abbreviations: boolean
  show_measure_numbers: boolean
  show_metronome_marks: boolean
}

export interface PreflightFinding {
  severity: 'error' | 'warning' | 'info'
  code: string
  message: string
  measure: number | null
  part: string | null
}

export interface PreflightReport {
  ready: boolean
  preset: string
  page_size: string
  counts: { errors: number; warnings: number; info: number }
  findings: PreflightFinding[]
}

export interface EngravedProof {
  job_id: string
  revision: number
  page_size: string
  orientation: string
  engraving_style: EngravingStyle
  preflight: PreflightReport
  pages: string[]
  page_count: number
}

export interface EngravingPreset {
  id: string
  name: string
  style: EngravingStyle
}

export interface ScoreDoc {
  schema_version: string
  kind: string
  title: string
  subtitle: string
  composer: string
  lyricist: string
  tempo: number
  key: string
  time_signature: string
  engraving_style?: EngravingStyle
  source?: { kind?: string; template_id?: string; job_id?: string; schema_version?: string; challenge?: string } | null
  parts: ScorePart[]
  slurs: ScoreSlur[]
}

export interface ScoreOp {
  op: string
  [key: string]: unknown
}

export interface TimelineMeasure {
  pulse_times?: number[]
  index: number
  number: number
  pass: number
  start_q: number
  length_q: number
  start_sec: number
  end_sec: number
  meter: string
  pickup: boolean
  start_bpm: number
  tempo_map: [number, number][]
}

export interface TimelineNote {
  id: string
  note_ids: string[]
  part: string
  part_index?: number
  staff: number
  voice: number
  pitch: number
  written_pitch?: number
  transpose?: number
  q_on: number
  q_off: number
  onset_sec: number
  offset_sec: number
  dur_sec: number
  velocity: number
  program: number
  family: string
  instrument?: string
  pan?: number
  articulations?: string[]
  slur_from_prev?: boolean
  slur_to_next?: boolean
  beat_strength?: number
  measure_index: number
  measure_number: number
  pass: number
  volume: number
  muted: boolean
}

export interface Timeline {
  bpm: number
  duration_sec: number
  measures: TimelineMeasure[]
  tempo_segments: { q: number; sec: number; bpm: number }[]
  fermata_holds?: { q: number; onset_q: number; sec: number }[]
  pedal_suggested?: boolean
  notes: TimelineNote[]
}

/** Measure-indexed warning surfaced from import/notation/export report data. */
export interface ScoreWarning {
  message: string
  measure: number | null
  kind: string
}

export type TheorySeverity = 'error' | 'warning' | 'info'

export interface TheoryFinding {
  code: string
  category: string
  severity: TheorySeverity
  title: string
  message: string
  principle: string
  reference: string
  part: string | null
  part_index: number | null
  measure: number | null
  staff: number | null
  voice: number | null
  note_id: string | null
  note_ids?: string[]
  onset_q: number | null
  beat: number | null
  fixable: boolean
}

export interface TheoryReport {
  kind: string
  version: string
  source: string
  checked_utc: string
  passed: boolean
  clean: boolean
  counts: { error: number; warning: number; info: number; total: number; fixable: number }
  by_category: Record<string, { label: string; error: number; warning: number; info: number; total: number }>
  parts_checked: number
  measures_checked: number
  notes_checked: number
  finding_codes: string[]
  findings: TheoryFinding[]
  rule_info: Record<string, { code: string; principle: string; reference: string; fixable: boolean }>
  categories: Record<string, string>
}

export interface TheoryCheckResult {
  job_id: string
  report: TheoryReport
  theory: TheoryReport
  before: TheoryReport | null
  changes: { type: string; reason?: string; measure?: number; part?: string; [key: string]: unknown }[]
  changed: boolean
  contract_valid: boolean
  contract_error: string | null
  persisted: boolean
  fixed_score_doc: ScoreDoc | null
  score: ScoreSaveResponse | null
}

export interface ScoreResponse {
  score_doc: ScoreDoc
  score_map: ScoreMap
  timeline: Timeline
  engraving_style?: EngravingStyle
  preflight?: PreflightReport
  warnings: string[]
  score_warnings?: ScoreWarning[]
  theory?: TheoryReport
}

export interface ScoreSaveResponse extends ScoreResponse {
  job: Job
  musicxml: string
  exports: Record<string, { ok: boolean; error?: string }>
  invariants: Record<string, unknown>
}

export interface TemplateInfo {
  id: string
  schema_version: string
  challenge: string
  layout_presets?: { systems_per_view: number; page: string; editable?: boolean; note?: string }
  engraving_presets?: EngravingPreset[]
  name: string
  category: string
  description: string
  meter: string
  key: string
  tempo: number
  measures: number
  instruments: string[]
  part_count: number
  staves: number
  has_starter: boolean
}

export interface InstrumentInfo {
  id: string
  name: string
  family: string
  program: number
  default_clef: string
  transpose: number
  transposing: boolean
}

export interface TemplatesResponse {
  templates: TemplateInfo[]
  instruments: InstrumentInfo[]
  engraving_presets?: EngravingPreset[]
}

export interface SargamDoc {
  kind: string
  schema_version: string
  title: string
  sa: {
    pc: number
    name: string
    midi: number
    octave: number
    label: string
    source: 'key_estimate' | 'note_histogram' | 'manual'
    confidence?: number | null
    confidence_kind?: string | null
  }
  thaat: {
    id: string
    name: string
    pattern: string
    offsets: number[]
    auto: boolean
    chromatic: boolean
  }
  measures: SargamMeasure[]
  warnings: string[]
  notice: string
}
