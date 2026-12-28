import type {
  EngravedProof,
  Health,
  Job,
  NoteEventsDoc,
  ReengraveResult,
  SargamDoc,
  ScoreDoc,
  ScoreMap,
  ScoreOp,
  ScoreResponse,
  ScoreSaveResponse,
  TemplatesResponse,
  TheoryCheckResult,
} from './types'
import { IS_WEB_SERVERLESS } from './lib/runtime'
import * as web from './webApi'

async function handle<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `Request failed (${res.status})`
    try {
      const data = await res.json()
      if (data && typeof data.detail === 'string') detail = data.detail
    } catch {
      // keep the generic message
    }
    throw new Error(detail)
  }
  return (await res.json()) as T
}

export function getHealth(): Promise<Health> {
  if (IS_WEB_SERVERLESS) return web.getHealth()
  return fetch('/api/health').then((r) => handle<Health>(r))
}

/** Desktop and local web only: fetch the optional high-resolution piano checkpoint (~172 MB). */
export async function downloadPianoModel(): Promise<{ backend: string; available: boolean; path: string }> {
  if (IS_WEB_SERVERLESS) return Promise.reject(new Error('Model download is available in the desktop and local web apps.'))
  return fetch('/api/backends/bytedance_piano/download', { method: 'POST' }).then((r) => handle<{ backend: string; available: boolean; path: string }>(r))
}

export async function listJobs(): Promise<Job[]> {
  if (IS_WEB_SERVERLESS) return web.listJobs()
  const data = await fetch('/api/jobs').then((r) => handle<{ jobs: Job[] }>(r))
  return data.jobs
}

export function getJob(id: string): Promise<Job> {
  if (IS_WEB_SERVERLESS) return web.getJob(id)
  return fetch(`/api/jobs/${id}`).then((r) => handle<Job>(r))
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

export async function createJob(file: File, opts: UploadOptions, onProgress?: (message: string) => void): Promise<Job> {
  if (IS_WEB_SERVERLESS) return web.createJob(file, opts, onProgress)
  const form = new FormData()
  form.append('file', file)
  form.append('mode', opts.mode)
  form.append('refine_offsets', String(opts.refineOffsets ?? true))
  if (opts.backend) form.append('backend', opts.backend)
  form.append('min_confidence', String(opts.minConfidence ?? 0.35))
  form.append('grid', String(opts.grid ?? 16))
  form.append('triplets', String(Boolean(opts.triplets)))
  if (opts.title) form.append('title', opts.title)
  if (opts.key) form.append('key', opts.key)
  if (opts.timeSignature) form.append('time_signature', opts.timeSignature)
  return fetch('/api/jobs', { method: 'POST', body: form }).then((r) => handle<Job>(r))
}

export async function importScore(file: File, title?: string): Promise<Job> {
  if (IS_WEB_SERVERLESS) return web.importScore(file, title)
  const form = new FormData()
  form.append('file', file)
  if (title) form.append('title', title)
  return fetch('/api/jobs/import', { method: 'POST', body: form }).then((r) => handle<Job>(r))
}

export function cancelJob(id: string): Promise<Job> {
  if (IS_WEB_SERVERLESS) return web.cancelJob(id)
  return fetch(`/api/jobs/${id}/cancel`, { method: 'POST' }).then((r) => handle<Job>(r))
}

export function retryJob(id: string): Promise<Job> {
  if (IS_WEB_SERVERLESS) return web.retryJob(id)
  return fetch(`/api/jobs/${id}/retry`, { method: 'POST' }).then((r) => handle<Job>(r))
}

export function deleteJob(id: string): Promise<{ deleted: string }> {
  if (IS_WEB_SERVERLESS) return web.deleteJob(id)
  return fetch(`/api/jobs/${id}`, { method: 'DELETE' }).then((r) => handle<{ deleted: string }>(r))
}

export function getEvents(id: string): Promise<NoteEventsDoc> {
  if (IS_WEB_SERVERLESS) return web.getEvents(id)
  return fetch(`/api/jobs/${id}/events`).then((r) => handle<NoteEventsDoc>(r))
}

export async function fetchScoreMap(id: string): Promise<ScoreMap> {
  if (IS_WEB_SERVERLESS) return web.fetchScoreMap(id)
  const res = await fetch(`/api/jobs/${id}/files/score_map`)
  if (!res.ok) throw new Error('Score map is not available yet.')
  return (await res.json()) as ScoreMap
}

export async function fetchMusicXml(id: string): Promise<string> {
  if (IS_WEB_SERVERLESS) return web.fetchMusicXml(id)
  const res = await fetch(`/api/jobs/${id}/files/musicxml`)
  if (!res.ok) throw new Error('MusicXML is not available yet.')
  return await res.text()
}

export function reengrave(
  id: string,
  payload: { settings?: Partial<ScoreSettingsPayload>; events?: unknown[]; title?: string },
): Promise<ReengraveResult> {
  if (IS_WEB_SERVERLESS) return web.reengrave(id, payload)
  return fetch(`/api/jobs/${id}/reengrave`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }).then((r) => handle<ReengraveResult>(r))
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

export function artifactUrl(id: string, kind: string): string {
  if (IS_WEB_SERVERLESS) return web.artifactUrl(id, kind)
  return `/api/jobs/${id}/files/${kind}`
}

export async function fetchSargam(
  id: string,
  opts: { sa: string; thaat: string },
  signal?: AbortSignal,
): Promise<SargamDoc> {
  if (IS_WEB_SERVERLESS) return web.fetchSargam(id, opts, signal)
  const params = new URLSearchParams({ sa: opts.sa, thaat: opts.thaat })
  const res = await fetch(`/api/jobs/${id}/sargam?${params.toString()}`, { signal, cache: 'no-store' })
  if (!res.ok) {
    let detail = `Sargam request failed (${res.status})`
    try {
      const data = await res.json()
      if (data && typeof data.detail === 'string') detail = data.detail
    } catch {
      // keep the generic message
    }
    throw new Error(detail)
  }
  return (await res.json()) as SargamDoc
}

export function sargamTextUrl(id: string, opts: { sa: string; thaat: string }): string {
  if (IS_WEB_SERVERLESS) return web.sargamTextUrl(id, opts)
  const params = new URLSearchParams({ format: 'text', sa: opts.sa, thaat: opts.thaat })
  return `/api/jobs/${id}/sargam?${params.toString()}`
}

export function mediaUrl(id: string): string {
  if (IS_WEB_SERVERLESS) return web.mediaUrl(id)
  return `/api/jobs/${id}/media`
}

/* ---------- Studio: editable score document, templates ---------- */

export function getTemplates(): Promise<TemplatesResponse> {
  if (IS_WEB_SERVERLESS) return web.getTemplates()
  return fetch('/api/templates').then((r) => handle<TemplatesResponse>(r))
}

export function createFromTemplate(payload: {
  template_id: string
  title?: string
  key?: string
  meter?: string
  tempo?: number
  measures?: number
}): Promise<Job> {
  if (IS_WEB_SERVERLESS) return web.createFromTemplate(payload)
  return fetch('/api/jobs/from-template', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }).then((r) => handle<Job>(r))
}

export function getScore(id: string): Promise<ScoreResponse> {
  if (IS_WEB_SERVERLESS) return web.getScore(id)
  return fetch(`/api/jobs/${id}/score`).then((r) => handle<ScoreResponse>(r))
}

export function getEngravedPages(id: string): Promise<EngravedProof> {
  if (IS_WEB_SERVERLESS) return web.getEngravedPages(id)
  return fetch(`/api/jobs/${id}/engraved`).then((r) => handle<EngravedProof>(r))
}

export function putScore(id: string, doc: ScoreDoc): Promise<ScoreSaveResponse> {
  if (IS_WEB_SERVERLESS) return web.putScore(id, doc)
  return fetch(`/api/jobs/${id}/score`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ score_doc: doc }),
  }).then((r) => handle<ScoreSaveResponse>(r))
}

export function scoreOps(id: string, ops: ScoreOp[]): Promise<ScoreSaveResponse> {
  if (IS_WEB_SERVERLESS) return web.scoreOps(id, ops)
  return fetch(`/api/jobs/${id}/score/ops`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ops }),
  }).then((r) => handle<ScoreSaveResponse>(r))
}

export function theoryCheck(
  id: string,
  opts: { autofix?: boolean; codes?: string[]; categories?: string[]; score_doc?: ScoreDoc } = {},
): Promise<TheoryCheckResult> {
  if (IS_WEB_SERVERLESS) return web.theoryCheck(id, opts)
  return fetch(`/api/jobs/${id}/theory-check`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(opts),
  }).then((r) => handle<TheoryCheckResult>(r))
}
