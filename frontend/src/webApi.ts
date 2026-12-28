/**
 * Hosted web (Vercel serverless) API adapter.
 *
 * Unlike the local/desktop FastAPI server, Vercel functions are stateless and do
 * not share a persistent disk across invocations. Here each score job (score_doc,
 * score_map, timeline, MusicXML, events, beat grid, MIDI base64, and the original
 * audio Blob for <audio> playback) is persisted in the browser's IndexedDB, and
 * score computation is delegated to stateless `/api/compute/*` endpoints.
 *
 * `webApi.ts` intentionally never imports `api.ts` so `api.ts` can delegate to it
 * without circular imports.
 */
import type {
  EngravedProof,
  EngravingStyle,
  Health,
  Job,
  NoteEventsDoc,
  PreflightReport,
  ReengraveResult,
  SargamDoc,
  ScoreDoc,
  ScoreMap,
  ScoreOp,
  ScoreResponse,
  ScoreSaveResponse,
  ScoreSettings,
  ScoreWarning,
  TemplatesResponse,
  TheoryCheckResult,
  TheoryReport,
  Timeline,
} from './types'
import { resolveUpload, stripExtension, WEB_MAX_UPLOAD_BYTES } from './lib/webAudioPrepare'
import { HOSTED_API_BASE, IS_ANNA } from './lib/runtime'
import * as annaStore from './lib/annaStore'

export { WEB_MAX_UPLOAD_BYTES }

/**
 * Hosted API base: relative on the web deployment (same origin as the function),
 * absolute in the Anna bundle (the iframe origin is anna.partners, so /api
 * there is the platform, not this app's engine).
 */
function apiUrl(path: string): string {
  return `${HOSTED_API_BASE}${path}`
}

export interface UploadOptions {
  refineOffsets?: boolean
  mode: string
  backend?: string
  minConfidence?: number
  grid?: number
  triplets?: boolean
  title?: string
  key?: string
  timeSignature?: string
}

export interface ScoreSettingsPayload {
  time_signature: string | null
  key: string | null
  tempo_bpm: number | null
  grid: number
  triplets: boolean
  pickup_beats: number | null
  min_confidence: number
  reduce_harmonic_bleed: boolean
  emit_chord_symbols?: boolean
  chord_overrides?: Record<string, string>
}

interface ServerBundle {
  score_doc: ScoreDoc
  score_map: ScoreMap
  timeline: Timeline
  engraving_style?: EngravingStyle
  preflight?: PreflightReport
  warnings: string[]
  score_warnings?: ScoreWarning[]
  theory?: TheoryReport
  invariants: Record<string, unknown>
  musicxml: string
  exports: Record<string, { ok: boolean; error?: string }>
  settings: ScoreSettings
  /** Job-level transcription settings for imports (the default config the local job store records). */
  config?: Record<string, unknown>
  report: Job['report'] & Record<string, unknown>
  events_doc: NoteEventsDoc
  beat_grid?: Record<string, unknown>
  timing_csv?: string | null
  score_midi_b64?: string | null
  performance_midi_b64?: string | null
  removed_events_count?: number
  /** "pipeline" when `musicxml` is the desktop pipeline's own file rather than a serialization of the document. */
  musicxml_source?: 'pipeline' | 'doc'
}

interface StoredRecord {
  job: Job
  score_doc: ScoreDoc
  score_map: ScoreMap
  timeline: Timeline
  engraving_style?: EngravingStyle
  preflight?: PreflightReport
  warnings: string[]
  score_warnings?: ScoreWarning[]
  theory?: TheoryReport
  exports: Record<string, { ok: boolean; error?: string }>
  invariants: Record<string, unknown>
  musicxml: string
  events_doc: NoteEventsDoc
  beat_grid?: Record<string, unknown>
  timing_csv?: string | null
  score_midi_b64?: string | null
  performance_midi_b64?: string | null
  /** True while `musicxml` is still the desktop pipeline's own file (false once the score is edited). */
  pipeline_musicxml?: boolean
  audio_blob?: Blob | null
  /** What is actually sent to /api/compute/transcribe: the original file, or the browser-converted WAV/Ogg for files over the hosted limit. */
  upload_blob?: Blob | null
  upload_name?: string | null
  upload_opts?: UploadOptions
  upload_config?: Record<string, unknown>
  sargam_text_cache?: Record<string, string>
}

const DB_NAME = 'music-notation-extractor-web'
const DB_VERSION = 1
const STORE_NAME = 'jobs'
const KEEP_PREVIOUS = '__KEEP_PREVIOUS__'

const records = new Map<string, StoredRecord>()
const mediaUrls = new Map<string, string>()
let loadAllPromise: Promise<void> | null = null
let dbPromise: Promise<IDBDatabase> | null = null
let idbDisabled = false

function openDb(): Promise<IDBDatabase> {
  if (idbDisabled) return Promise.reject(new Error('IndexedDB unavailable'))
  if (dbPromise) return dbPromise
  dbPromise = new Promise<IDBDatabase>((resolve, reject) => {
    if (typeof indexedDB === 'undefined') {
      idbDisabled = true
      reject(new Error('IndexedDB is not available in this browser.'))
      return
    }
    try {
      const req = indexedDB.open(DB_NAME, DB_VERSION)
      req.onupgradeneeded = () => {
        const db = req.result
        if (!db.objectStoreNames.contains(STORE_NAME)) {
          db.createObjectStore(STORE_NAME, { keyPath: 'job.id' })
        }
      }
      req.onsuccess = () => resolve(req.result)
      req.onerror = () => {
        idbDisabled = true
        dbPromise = null
        reject(req.error ?? new Error('Could not open browser job database.'))
      }
    } catch (err) {
      idbDisabled = true
      dbPromise = null
      reject(err instanceof Error ? err : new Error(String(err)))
    }
  })
  return dbPromise
}

async function idbPut(record: StoredRecord): Promise<void> {
  try {
    const db = await openDb()
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readwrite')
      tx.objectStore(STORE_NAME).put(record)
      tx.oncomplete = () => resolve()
      tx.onerror = () => reject(tx.error ?? new Error('Failed to save score locally.'))
      tx.onabort = () => reject(tx.error ?? new Error('Local score save aborted.'))
    })
  } catch (err) {
    // Memory store still keeps the current session fully functional if browser
    // quota is exceeded or private mode blocks IndexedDB writes.
    console.warn('[web-storage] Could not persist job to IndexedDB:', err)
  }
  // Anna: the sandboxed iframe shares anna.partners' origin store, so IndexedDB
  // is only the instant-boot mirror; APS is the durable copy (fires debounced).
  if (IS_ANNA) annaStore.mirrorRecord(record as unknown as annaStore.AnnaRecordLike)
}

async function idbDelete(id: string): Promise<void> {
  if (IS_ANNA) annaStore.deleteRecord(id)
  try {
    const db = await openDb()
    await new Promise<void>((resolve) => {
      const tx = db.transaction(STORE_NAME, 'readwrite')
      tx.objectStore(STORE_NAME).delete(id)
      tx.oncomplete = () => resolve()
      tx.onerror = () => resolve()
      tx.onabort = () => resolve()
    })
  } catch {
    // Ignore — memory store is authoritative for this session.
  }
}

async function idbGetAll(): Promise<StoredRecord[]> {
  const db = await openDb()
  return await new Promise<StoredRecord[]>((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, 'readonly')
    const req = tx.objectStore(STORE_NAME).getAll()
    req.onsuccess = () => resolve((req.result as StoredRecord[]) || [])
    req.onerror = () => reject(req.error ?? new Error('Failed to read local scores.'))
  })
}

function ensureMediaUrl(id: string, blob?: Blob | null): void {
  if (!blob) return
  const existing = mediaUrls.get(id)
  if (existing) return
  try {
    mediaUrls.set(id, URL.createObjectURL(blob))
  } catch {
    // Ignore URL creation errors.
  }
}

async function ensureLoaded(): Promise<void> {
  if (loadAllPromise) return loadAllPromise
  loadAllPromise = (async () => {
    try {
      const list = await idbGetAll()
      for (const rec of list) {
        if (!rec || !rec.job?.id) continue
        // Jobs left in a non-terminal state by an interrupted session cannot be
        // polled on a stateless server; mark them failed with a clear message.
        if (['queued', 'running', 'cancelling'].includes(rec.job.status)) {
          rec.job = {
            ...rec.job,
            status: 'error',
            error: 'The browser was closed before transcription finished. Use Retry to analyze again.',
            message: 'Interrupted',
            updated_utc: new Date().toISOString(),
          }
          void idbPut(rec)
        }
        records.set(rec.job.id, rec)
        ensureMediaUrl(rec.job.id, rec.audio_blob)
      }
    } catch {
      // Memory-only fallback: keep loadAllPromise resolved so subsequent calls work.
    }
    // Anna: restore scores saved to APS that this session mirror does not have
    // yet (fresh session, another device, or an evicted origin store).
    if (IS_ANNA) {
      try {
        await annaStore.hydrateInto(records as unknown as Map<string, annaStore.AnnaRecordLike>, (rec) => {
          const stored = rec as unknown as StoredRecord
          if (stored.job?.id) ensureMediaUrl(stored.job.id, stored.audio_blob ?? null)
        })
      } catch (err) {
        console.warn('[web-storage] Anna APS hydration failed:', err)
      }
    }
  })()
  return loadAllPromise
}

function newId(): string {
  try {
    if (typeof crypto !== 'undefined' && crypto.randomUUID) return crypto.randomUUID()
  } catch {
    // fall through
  }
  return `web-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

async function handle<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `Request failed (${res.status})`
    try {
      const data = await res.json()
      if (data && typeof data.detail === 'string') detail = data.detail
    } catch {
      // keep generic message
    }
    if (res.status === 413) {
      detail = `${detail} (Hosted web uploads and requests are limited to about 4 MB.)`
    }
    throw new Error(detail)
  }
  return (await res.json()) as T
}

/** POST the recording to the stateless transcribe endpoint (same form as the upload panel). */
async function postTranscribe(upload: Blob, filename: string, opts: UploadOptions): Promise<ServerBundle> {
  const form = new FormData()
  form.append('file', upload, filename)
  form.append('mode', opts.mode)
  form.append('refine_offsets', String(opts.refineOffsets ?? true))
  if (opts.backend) form.append('backend', opts.backend)
  form.append('min_confidence', String(opts.minConfidence ?? 0.35))
  form.append('grid', String(opts.grid ?? 16))
  form.append('triplets', String(Boolean(opts.triplets)))
  if (opts.title) form.append('title', opts.title)
  if (opts.key) form.append('key', opts.key)
  if (opts.timeSignature) form.append('time_signature', opts.timeSignature)
  return fetch(apiUrl('/api/compute/transcribe'), { method: 'POST', body: form }).then((r) => handle<ServerBundle>(r))
}

/** POST a storage-URL transcription request (Anna path for recordings of any size). */
async function postTranscribeRemote(url: string, filename: string, opts: UploadOptions): Promise<ServerBundle> {
  const body: Record<string, unknown> = {
    url,
    filename,
    mode: opts.mode,
    refine_offsets: opts.refineOffsets ?? true,
    min_confidence: opts.minConfidence ?? 0.35,
    grid: opts.grid ?? 16,
    triplets: Boolean(opts.triplets),
  }
  if (opts.backend) body.backend = opts.backend
  if (opts.title) body.title = opts.title
  if (opts.key) body.key = opts.key
  if (opts.timeSignature) body.time_signature = opts.timeSignature
  return postJson<ServerBundle>(apiUrl('/api/compute/transcribe-remote'), body)
}

/**
 * Send one recording to the hosted engine over the right transport: direct
 * multipart while it fits the hosted request-body cap, otherwise — inside the
 * Anna app only — the original bytes go to Anna object storage (presigned PUT,
 * full quality, no size limit) and the engine fetches them by URL.
 */
async function transcribeWithTransport(blob: Blob, filename: string, opts: UploadOptions): Promise<ServerBundle> {
  if (IS_ANNA && blob.size > WEB_MAX_UPLOAD_BYTES) {
    const url = await annaStore.uploadViaAnnaR2(blob, filename, blob.type || 'application/octet-stream')
    return postTranscribeRemote(url, filename, opts)
  }
  return postTranscribe(blob, filename, opts)
}

/** The transcription settings the server used, as a TranscriptionConfig dict (like job.config locally). */
function jobConfig(bundle: ServerBundle, opts: UploadOptions): Record<string, unknown> {
  const fromServer = bundle.report?.config
  if (fromServer && typeof fromServer === 'object') return fromServer
  return {
    backend: opts.backend || (opts.mode === 'indian_melody' ? 'swift_f0' : 'basic_pitch'),
    mode: opts.mode,
  }
}

function postJson<T>(url: string, body: unknown, signal?: AbortSignal): Promise<T> {
  return fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  }).then((r) => handle<T>(r))
}

function scoreResponseFromRecord(rec: StoredRecord): ScoreResponse {
  return {
    score_doc: rec.score_doc,
    score_map: rec.score_map,
    timeline: rec.timeline,
    engraving_style: rec.engraving_style,
    preflight: rec.preflight,
    warnings: rec.warnings,
    score_warnings: rec.score_warnings,
    theory: rec.theory,
  }
}

function scoreSaveResponseFromRecord(rec: StoredRecord): ScoreSaveResponse {
  return {
    job: rec.job,
    ...scoreResponseFromRecord(rec),
    musicxml: rec.musicxml,
    exports: rec.exports,
    invariants: rec.invariants,
  }
}

function defaultStages(): Job['stages'] {
  return [
    { id: 'decode', label: 'Decode audio', status: 'done' },
    { id: 'transcribe', label: 'Detect notes', status: 'done' },
    { id: 'notation', label: 'Quantize and engrave', status: 'done' },
    { id: 'theory', label: 'Theory check', status: 'done' },
  ]
}

function buildJobFromBundle(
  bundle: ServerBundle,
  opts: {
    id?: string
    filename: string
    title?: string
    mediaType?: string | null
    sizeBytes?: number
    createdUtc?: string
    revision?: number
    sourceKind?: string
    config?: Record<string, unknown>
  },
): Job {
  const now = new Date().toISOString()
  const title = bundle.score_doc.title || opts.title || 'Untitled score'
  const kind = opts.sourceKind
  return {
    id: opts.id ?? newId(),
    title,
    filename: opts.filename,
    media_type: opts.mediaType ?? null,
    size_bytes: opts.sizeBytes ?? 0,
    created_utc: opts.createdUtc ?? now,
    updated_utc: now,
    status: 'done',
    stage: null,
    stage_progress: 1,
    progress: 1,
    message: 'Score ready',
    error: null,
    config: opts.config ?? {},
    settings: bundle.settings,
    stages: defaultStages(),
    artifacts: bundle.report?.artifacts ?? {},
    report: bundle.report,
    runtime_sec: (bundle.report?.total_runtime_sec as number | undefined) ?? null,
    revision: opts.revision ?? 0,
    ...(kind ? { source_kind: kind } : {}),
  }
}

function recordFromBundle(
  bundle: ServerBundle,
  extras: Partial<StoredRecord> & { job: Job },
): StoredRecord {
  return {
    job: extras.job,
    score_doc: bundle.score_doc,
    score_map: bundle.score_map,
    timeline: bundle.timeline,
    engraving_style: bundle.engraving_style,
    preflight: bundle.preflight,
    warnings: bundle.warnings,
    score_warnings: bundle.score_warnings,
    theory: bundle.theory,
    exports: bundle.exports,
    invariants: bundle.invariants,
    musicxml: bundle.musicxml,
    events_doc: bundle.events_doc,
    beat_grid: bundle.beat_grid,
    timing_csv: bundle.timing_csv,
    score_midi_b64: bundle.score_midi_b64,
    performance_midi_b64:
      bundle.performance_midi_b64 === KEEP_PREVIOUS
        ? (extras.performance_midi_b64 ?? null)
        : (bundle.performance_midi_b64 ?? null),
    pipeline_musicxml: bundle.musicxml_source === 'pipeline',
    audio_blob: extras.audio_blob ?? null,
    upload_blob: extras.upload_blob ?? null,
    upload_name: extras.upload_name ?? null,
    upload_opts: extras.upload_opts,
    upload_config: extras.upload_config,
    sargam_text_cache: extras.sargam_text_cache ?? {},
  }
}

/** Merge a fresh server bundle into an existing stored job (bumps revision). */
function mergeBundleIntoRecord(rec: StoredRecord, bundle: ServerBundle, message = 'Score updated'): StoredRecord {
  const prevReport = rec.job.report ?? {}
  const prevKind = prevReport.kind
  const report = {
    ...prevReport,
    ...bundle.report,
    kind: bundle.report?.kind ?? prevKind ?? 'pipeline',
    config: rec.job.config,
    input_file: bundle.report?.input_file || prevReport.input_file || rec.job.filename,
    total_runtime_sec: prevReport.total_runtime_sec ?? bundle.report?.total_runtime_sec,
  }
  const job: Job = {
    ...rec.job,
    title: bundle.score_doc.title || rec.job.title,
    updated_utc: new Date().toISOString(),
    revision: (rec.job.revision ?? 0) + 1,
    settings: { ...rec.job.settings, ...bundle.settings },
    message,
    artifacts: bundle.report?.artifacts ?? rec.job.artifacts,
    report,
  }
  return {
    ...rec,
    job,
    // An edited score is printed and drawn from its document from now on, as on the desktop.
    pipeline_musicxml: false,
    score_doc: bundle.score_doc,
    score_map: bundle.score_map,
    timeline: bundle.timeline,
    engraving_style: bundle.engraving_style,
    preflight: bundle.preflight,
    warnings: bundle.warnings,
    score_warnings: bundle.score_warnings,
    theory: bundle.theory,
    exports: bundle.exports,
    invariants: bundle.invariants,
    musicxml: bundle.musicxml,
    events_doc: bundle.events_doc ?? rec.events_doc,
    beat_grid: bundle.beat_grid ?? rec.beat_grid,
    timing_csv: bundle.timing_csv !== undefined ? bundle.timing_csv : rec.timing_csv,
    score_midi_b64: bundle.score_midi_b64 !== undefined ? bundle.score_midi_b64 : rec.score_midi_b64,
    performance_midi_b64:
      bundle.performance_midi_b64 === KEEP_PREVIOUS || bundle.performance_midi_b64 === undefined
        ? rec.performance_midi_b64
        : bundle.performance_midi_b64,
  }
}

async function storeRecord(rec: StoredRecord): Promise<StoredRecord> {
  records.set(rec.job.id, rec)
  ensureMediaUrl(rec.job.id, rec.audio_blob)
  await idbPut(rec)
  return rec
}

async function requireRecord(id: string): Promise<StoredRecord> {
  await ensureLoaded()
  const rec = records.get(id)
  if (!rec) throw new Error('Score not found in this browser. It may have been deleted.')
  return rec
}

function contextForCompute(rec: StoredRecord): Record<string, unknown> {
  return {
    source_kind: rec.job.source_kind || 'detected',
    previous_score_map: rec.score_map,
    previous_report: rec.job.report,
    settings: rec.job.settings,
    events_doc: rec.events_doc,
    beat_grid: rec.beat_grid,
  }
}

/* ---------------- Health, templates, jobs ---------------- */

export function getHealth(): Promise<Health> {
  return fetch(apiUrl('/api/health'), { cache: 'no-store' }).then((r) => handle<Health>(r))
}

export function getTemplates(): Promise<TemplatesResponse> {
  return fetch(apiUrl('/api/templates')).then((r) => handle<TemplatesResponse>(r))
}

export async function listJobs(): Promise<Job[]> {
  await ensureLoaded()
  return [...records.values()]
    .map((r) => r.job)
    .sort((a, b) => (b.created_utc || '').localeCompare(a.created_utc || ''))
}

export async function getJob(id: string): Promise<Job> {
  return (await requireRecord(id)).job
}

export async function createJob(file: File, opts: UploadOptions, onProgress?: (message: string) => void): Promise<Job> {
  await ensureLoaded()
  // Inside Anna, recordings larger than the hosted 4 MB body cap skip browser
  // conversion entirely: the original file (audio or video, full quality, any
  // size) goes to Anna object storage and the engine fetches it by URL.
  // Web builds convert oversized files to mono WAV / Ogg Vorbis in the browser
  // first (never resampled); smaller files always go up untouched so the server
  // decodes them with the same FFmpeg as the desktop app.
  const annaDirect = IS_ANNA && file.size > WEB_MAX_UPLOAD_BYTES
  const upload = annaDirect
    ? { blob: file as Blob, filename: file.name, mode: 'original' as const }
    : await resolveUpload(file, onProgress)
  if (!annaDirect && upload.blob.size > WEB_MAX_UPLOAD_BYTES) {
    throw new Error(
      `"${file.name}" is larger than the ${(WEB_MAX_UPLOAD_BYTES / 1048576).toFixed(1)} MB hosted web limit even after conversion. ` +
        'Trim the audio clip, or download the desktop app for offline files up to 500 MB.',
    )
  }
  onProgress?.('Analyzing recording…')
  const bundle = await transcribeWithTransport(upload.blob, upload.filename, opts)
  const config = jobConfig(bundle, opts)
  const id = newId()
  const job = buildJobFromBundle(bundle, {
    id,
    filename: file.name,
    title: bundle.score_doc.title || stripExtension(file.name),
    mediaType: file.type || 'audio/wav',
    sizeBytes: file.size,
    sourceKind: 'detected',
    config,
  })
  job.report = { ...job.report, config }
  const rec = recordFromBundle(bundle, {
    job,
    audio_blob: file,
    upload_blob: upload.mode === 'original' ? null : upload.blob,
    upload_name: upload.mode === 'original' ? null : upload.filename,
    upload_opts: opts,
    upload_config: config,
  })
  await storeRecord(rec)
  return job
}

export async function importScore(file: File, title?: string): Promise<Job> {
  await ensureLoaded()
  if (file.size > WEB_MAX_UPLOAD_BYTES) {
    throw new Error('Score file is larger than the 4 MB hosted web limit.')
  }
  const form = new FormData()
  form.append('file', file)
  if (title) form.append('title', title)
  const bundle = await fetch(apiUrl('/api/compute/import'), { method: 'POST', body: form }).then((r) =>
    handle<ServerBundle>(r),
  )
  const job = buildJobFromBundle(bundle, {
    filename: file.name,
    mediaType: file.type || null,
    sizeBytes: file.size,
    sourceKind: 'import',
    config: bundle.config ?? bundle.report?.config ?? {},
  })
  const rec = recordFromBundle(bundle, { job })
  await storeRecord(rec)
  return job
}

export async function createFromTemplate(payload: {
  template_id: string
  title?: string
  key?: string
  meter?: string
  tempo?: number
  measures?: number
}): Promise<Job> {
  await ensureLoaded()
  const bundle = await postJson<ServerBundle>(apiUrl('/api/compute/from-template'), payload)
  const filename = `${(bundle.score_doc.title || 'template').replace(/[^\w .-]+/g, '_')}.score`
  const job = buildJobFromBundle(bundle, {
    filename,
    title: bundle.score_doc.title,
    mediaType: null,
    sizeBytes: 0,
    sourceKind: 'template',
    config: {},
  })
  job.report = { ...job.report, template_id: payload.template_id, kind: 'template' }
  const rec = recordFromBundle(bundle, { job })
  await storeRecord(rec)
  return job
}

export async function deleteJob(id: string): Promise<{ deleted: string }> {
  await ensureLoaded()
  records.delete(id)
  const url = mediaUrls.get(id)
  if (url) {
    try {
      URL.revokeObjectURL(url)
    } catch {
      // ignore
    }
    mediaUrls.delete(id)
  }
  await idbDelete(id)
  return { deleted: id }
}

export async function cancelJob(id: string): Promise<Job> {
  const rec = await requireRecord(id)
  if (['queued', 'running', 'cancelling'].includes(rec.job.status)) {
    const job: Job = {
      ...rec.job,
      status: 'cancelled',
      stage: null,
      message: 'Cancelled',
      updated_utc: new Date().toISOString(),
    }
    await storeRecord({ ...rec, job })
    return job
  }
  return rec.job
}

export async function retryJob(id: string): Promise<Job> {
  const rec = await requireRecord(id)
  if (!rec.audio_blob) {
    throw new Error('Only audio transcription jobs with a stored recording can be re-analyzed. This score can be edited in Studio.')
  }
  const opts: UploadOptions = rec.upload_opts ?? {
    mode: (rec.job.config?.mode as string) || 'solo_piano',
    backend: (rec.job.config?.backend as string) || 'basic_pitch',
  }
  const blob = rec.audio_blob
  // Re-use the browser-converted upload for recordings that needed it; otherwise
  // the original file — sent via Anna object storage when it exceeds the hosted
  // body cap (same transport as the first upload).
  const rebuilt = new File([blob], rec.job.filename || 'recording.wav', { type: rec.job.media_type || blob.type || 'audio/wav' })
  const upload =
    rec.upload_blob && rec.upload_name
      ? { blob: rec.upload_blob as Blob, filename: rec.upload_name }
      : IS_ANNA && rebuilt.size > WEB_MAX_UPLOAD_BYTES
        ? { blob: rebuilt as Blob, filename: rebuilt.name }
        : await resolveUpload(rebuilt)
  const running: Job = {
    ...rec.job,
    status: 'running',
    message: 'Re-analyzing recording…',
    error: null,
    updated_utc: new Date().toISOString(),
  }
  await storeRecord({ ...rec, job: running })
  try {
    const bundle = await transcribeWithTransport(upload.blob, upload.filename, opts)
    const nextJob = buildJobFromBundle(bundle, {
      id: rec.job.id,
      filename: rec.job.filename,
      title: bundle.score_doc.title || rec.job.title,
      mediaType: rec.job.media_type,
      sizeBytes: rec.job.size_bytes,
      createdUtc: rec.job.created_utc,
      revision: (rec.job.revision ?? 0) + 1,
      sourceKind: 'detected',
      config: rec.upload_config ?? rec.job.config,
    })
    nextJob.report = { ...nextJob.report, config: nextJob.config }
    const nextRec = recordFromBundle(bundle, {
      job: nextJob,
      audio_blob: blob,
      upload_blob: rec.upload_blob ?? null,
      upload_name: rec.upload_name ?? null,
      upload_opts: opts,
      upload_config: nextJob.config,
    })
    await storeRecord(nextRec)
    return nextJob
  } catch (err) {
    const failed: Job = {
      ...running,
      status: 'error',
      error: err instanceof Error ? err.message : String(err),
      message: 'Retry failed',
      updated_utc: new Date().toISOString(),
    }
    await storeRecord({ ...rec, job: failed })
    throw err
  }
}

/* ---------------- Artifacts & score reads ---------------- */

export async function getEvents(id: string): Promise<NoteEventsDoc> {
  return (await requireRecord(id)).events_doc
}

export async function fetchScoreMap(id: string): Promise<ScoreMap> {
  return (await requireRecord(id)).score_map
}

export async function fetchMusicXml(id: string): Promise<string> {
  return (await requireRecord(id)).musicxml
}

export async function getScore(id: string): Promise<ScoreResponse> {
  return scoreResponseFromRecord(await requireRecord(id))
}

export async function getEngravedPages(id: string): Promise<EngravedProof> {
  const rec = await requireRecord(id)
  return postJson<EngravedProof>(apiUrl('/api/compute/engraved'), {
    score_doc: rec.score_doc,
    job_id: id,
    revision: rec.job.revision,
  })
}

/* ---------------- Mutations ---------------- */

export async function putScore(id: string, doc: ScoreDoc): Promise<ScoreSaveResponse> {
  const rec = await requireRecord(id)
  const bundle = await postJson<ServerBundle>(apiUrl('/api/compute/save-score'), {
    score_doc: doc,
    ...contextForCompute(rec),
  })
  const updated = mergeBundleIntoRecord(rec, bundle)
  await storeRecord(updated)
  return scoreSaveResponseFromRecord(updated)
}

export async function scoreOps(id: string, ops: ScoreOp[]): Promise<ScoreSaveResponse> {
  const rec = await requireRecord(id)
  const bundle = await postJson<ServerBundle>(apiUrl('/api/compute/ops'), {
    score_doc: rec.score_doc,
    ops,
    ...contextForCompute(rec),
  })
  const updated = mergeBundleIntoRecord(rec, bundle)
  await storeRecord(updated)
  return scoreSaveResponseFromRecord(updated)
}

export async function reengrave(
  id: string,
  payload: { settings?: Partial<ScoreSettingsPayload> | Partial<ScoreSettings>; events?: unknown[]; title?: string },
): Promise<ReengraveResult> {
  const rec = await requireRecord(id)
  if (rec.job.source_kind === 'template' || rec.job.report?.kind === 'template') {
    throw new Error(
      'This score was created from a template, so the written score is the source of truth. ' +
        'Change key, meter, tempo or notes in the score editor instead.',
    )
  }
  const mergedSettings = { ...rec.job.settings, ...(payload.settings ?? {}) }
  const bundle = await postJson<ServerBundle>(apiUrl('/api/compute/reengrave'), {
    ...contextForCompute(rec),
    events: payload.events ?? rec.events_doc.events,
    settings: mergedSettings,
    duration_sec: rec.events_doc.duration_sec ?? null,
    title: payload.title ?? rec.job.title ?? bundleTitleOr(rec),
  })
  const updated = mergeBundleIntoRecord(rec, bundle, 'Score settings applied')
  updated.events_doc = bundle.events_doc
  await storeRecord(updated)
  return {
    job: updated.job,
    score_map: updated.score_map,
    warnings: updated.warnings,
    invariants: updated.invariants,
  }
}

function bundleTitleOr(rec: StoredRecord): string {
  return rec.score_doc?.title || 'score'
}

/* ---------------- Theory re-check & auto-fix ---------------- */

export async function theoryCheck(
  id: string,
  opts: { autofix?: boolean; codes?: string[]; categories?: string[]; score_doc?: ScoreDoc } = {},
): Promise<TheoryCheckResult> {
  const rec = await requireRecord(id)
  const scoreDoc = opts.score_doc ?? rec.score_doc
  const res = await postJson<TheoryCheckResult & { save_bundle?: ServerBundle | null }>(
    apiUrl('/api/compute/theory'),
    {
      score_doc: scoreDoc,
      autofix: Boolean(opts.autofix),
      ...(opts.codes ? { codes: opts.codes } : {}),
      ...(opts.categories ? { categories: opts.categories } : {}),
      job_id: id,
      ...contextForCompute(rec),
    },
  )

  if (res.save_bundle && res.changed && res.contract_valid) {
    // Persist the auto-fixed score in the browser store BEFORE returning so the
    // workspace immediately reflects the new revision and post-fix report.
    const updated = mergeBundleIntoRecord(rec, res.save_bundle, 'Music theory auto-fix')
    await storeRecord(updated)
    return {
      job_id: id,
      report: updated.theory ?? res.report,
      theory: updated.theory ?? res.theory,
      before: res.before,
      changes: res.changes,
      changed: true,
      contract_valid: true,
      contract_error: null,
      persisted: true,
      fixed_score_doc: updated.score_doc,
      score: scoreSaveResponseFromRecord(updated),
    }
  }

  return {
    job_id: id,
    report: res.report,
    theory: res.theory,
    before: res.before ?? null,
    changes: res.changes ?? [],
    changed: Boolean(res.changed),
    contract_valid: res.contract_valid !== false,
    contract_error: res.contract_error ?? null,
    persisted: false,
    fixed_score_doc: res.fixed_score_doc ?? null,
    score: null,
  }
}

/* ---------------- Sargam ---------------- */

export async function fetchSargam(
  id: string,
  opts: { sa: string; thaat: string },
  signal?: AbortSignal,
): Promise<SargamDoc> {
  const rec = await requireRecord(id)
  const data = await postJson<{ sargam: SargamDoc; text: string }>(
    apiUrl('/api/compute/sargam'),
    { score_map: rec.score_map, sa: opts.sa, thaat: opts.thaat },
    signal,
  )
  const key = `${opts.sa}|${opts.thaat}`
  const nextCache = { ...(rec.sargam_text_cache ?? {}), [key]: data.text }
  await storeRecord({ ...rec, sargam_text_cache: nextCache })
  return data.sargam
}

/* ---------------- Downloads (Blob based, proper filenames) ---------------- */

function b64ToUint8Array(b64: string): Uint8Array {
  const bin = atob(b64)
  const out = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i)
  return out
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.rel = 'noopener'
  a.style.display = 'none'
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  window.setTimeout(() => {
    try {
      URL.revokeObjectURL(url)
    } catch {
      // ignore
    }
  }, 30_000)
}

function artifactBlobAndName(rec: StoredRecord, kind: string): { blob: Blob; name: string } | null {
  switch (kind) {
    case 'musicxml':
      return {
        blob: new Blob([rec.musicxml], { type: 'application/vnd.recordare.musicxml+xml;charset=utf-8' }),
        name: 'score.musicxml',
      }
    case 'score_midi':
      return rec.score_midi_b64
        ? {
            blob: new Blob([b64ToUint8Array(rec.score_midi_b64) as BlobPart], { type: 'audio/midi' }),
            name: 'score.mid',
          }
        : null
    case 'performance_midi':
      return rec.performance_midi_b64
        ? {
            blob: new Blob([b64ToUint8Array(rec.performance_midi_b64) as BlobPart], { type: 'audio/midi' }),
            name: 'performance.mid',
          }
        : null
    case 'score_doc':
      return { blob: new Blob([JSON.stringify(rec.score_doc, null, 2)], { type: 'application/json' }), name: 'score_doc.json' }
    case 'note_events':
      return { blob: new Blob([JSON.stringify(rec.events_doc, null, 2)], { type: 'application/json' }), name: 'note_events.json' }
    case 'score_map':
      return { blob: new Blob([JSON.stringify(rec.score_map, null, 2)], { type: 'application/json' }), name: 'score_map.json' }
    case 'beat_grid':
      return { blob: new Blob([JSON.stringify(rec.beat_grid ?? {}, null, 2)], { type: 'application/json' }), name: 'beat_grid.json' }
    case 'timing_csv':
      return rec.timing_csv
        ? { blob: new Blob([rec.timing_csv], { type: 'text/csv;charset=utf-8' }), name: 'timing.csv' }
        : null
    case 'report':
      return { blob: new Blob([JSON.stringify(rec.job.report ?? {}, null, 2)], { type: 'application/json' }), name: 'report.json' }
    default:
      return null
  }
}

const artifactUrlCache = new Map<string, string>()

export function artifactUrl(id: string, kind: string): string {
  if (kind === 'pdf') return '#web-pdf-download'
  const rec = records.get(id)
  if (!rec) return '#'
  const cacheKey = `${id}:${rec.job.revision}:${kind}`
  const cached = artifactUrlCache.get(cacheKey)
  if (cached) return cached
  const built = artifactBlobAndName(rec, kind)
  if (!built) return '#'
  const url = URL.createObjectURL(built.blob)
  artifactUrlCache.set(cacheKey, url)
  return url
}

export function sargamTextUrl(_id: string, _opts: { sa: string; thaat: string }): string {
  return '#web-sargam-download'
}

/** Deliver an export: browser download on web/desktop; Anna conversation file card in the Anna app. */
async function deliverExport(rec: StoredRecord, blob: Blob, name: string, kind: string): Promise<void> {
  if (IS_ANNA) {
    await annaStore.exportViaArtifact(blob, name, blob.type || 'application/octet-stream', kind, String(rec.job.title ?? ''))
    return
  }
  triggerBlobDownload(blob, name)
}

export async function downloadWebArtifact(
  id: string,
  kind: string,
  sargamOpts?: { sa: string; thaat: string },
): Promise<void> {
  if (kind === 'pdf') {
    await downloadWebPdf(id)
    return
  }
  if (kind === 'sargam_txt') {
    await downloadWebSargamText(id, sargamOpts ?? { sa: 'auto', thaat: 'auto' })
    return
  }
  const rec = await requireRecord(id)
  const built = artifactBlobAndName(rec, kind)
  if (!built) throw new Error(`This export (${kind}) is not available for the current score.`)
  await deliverExport(rec, built.blob, built.name, kind)
}

export async function downloadWebPdf(id: string): Promise<void> {
  const rec = await requireRecord(id)
  // Like the desktop: an unedited transcription or MIDI import is printed from the
  // pipeline's own MusicXML; after any edit the document is the source.
  const pipelineMusicxml = Boolean(rec.pipeline_musicxml) ? rec.musicxml : undefined
  const res = await fetch(apiUrl('/api/compute/pdf'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ score_doc: rec.score_doc, ...(pipelineMusicxml ? { musicxml: pipelineMusicxml } : {}) }),
  })
  if (!res.ok) {
    let detail = `PDF export failed (${res.status})`
    try {
      const data = await res.json()
      if (data && typeof data.detail === 'string') detail = data.detail
    } catch {
      // keep generic
    }
    throw new Error(detail)
  }
  const blob = await res.blob()
  await deliverExport(rec, blob, 'score.pdf', 'pdf')
}

export async function downloadWebSargamText(id: string, opts: { sa: string; thaat: string }): Promise<void> {
  const rec = await requireRecord(id)
  const key = `${opts.sa}|${opts.thaat}`
  let text = rec.sargam_text_cache?.[key]
  if (!text) {
    const data = await postJson<{ sargam: SargamDoc; text: string }>(apiUrl('/api/compute/sargam'), {
      score_map: rec.score_map,
      sa: opts.sa,
      thaat: opts.thaat,
    })
    text = data.text
    await storeRecord({ ...rec, sargam_text_cache: { ...(rec.sargam_text_cache ?? {}), [key]: text } })
  }
  await deliverExport(rec, new Blob([text], { type: 'text/plain;charset=utf-8' }), 'sargam.txt', 'sargam_txt')
}

export function mediaUrl(id: string): string {
  const cached = mediaUrls.get(id)
  if (cached) return cached
  const rec = records.get(id)
  if (rec?.audio_blob) {
    ensureMediaUrl(id, rec.audio_blob)
    return mediaUrls.get(id) ?? ''
  }
  return ''
}
