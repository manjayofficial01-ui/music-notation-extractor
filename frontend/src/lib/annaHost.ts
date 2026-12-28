/**
 * Anna OS host contract — pure, dependency-free helpers.
 *
 * Both the gated adapter (`annaStore.ts`) and Node/Vitest tests import this
 * module; the web and desktop builds never call it at runtime. Keep it free of
 * browser/SDK imports so it can be unit-tested in Node.
 */

/** The stateless compute engine the Anna app calls (same engine as the desktop app — parity-proven). */
export const ANNA_API_BASE = 'https://music-notation-extractor.vercel.app'

/** APS KV key holding the durable job index (scope "app"; own scope needs no manifest declaration). */
export const APS_JOB_INDEX_KEY = 'jobs/index/v1'

/** APS KV prefix holding per-job metadata records (scope "app"). */
export const APS_JOB_KEY_PREFIX = 'jobs/record/'

export interface AnnaJobIndexEntry {
  id: string
  title: string
  updated_utc: string
  created_utc: string
  /** Serialized JSON byte length of the mirrored record (without audio blobs). */
  bytes: number
}

export interface AnnaJobIndex {
  version: 1
  jobs: AnnaJobIndexEntry[]
}

export function emptyJobIndex(): AnnaJobIndex {
  return { version: 1, jobs: [] }
}

export function jobRecordKey(id: string): string {
  return `${APS_JOB_KEY_PREFIX}${id}`
}

/** Merge one job entry into the index (newest updated_utc wins), sorted by created_utc desc. */
export function mergeJobIndexEntry(index: AnnaJobIndex, entry: AnnaJobIndexEntry): AnnaJobIndex {
  const jobs = index.jobs.filter((j) => j.id !== entry.id)
  jobs.push(entry)
  jobs.sort((a, b) => (b.created_utc || '').localeCompare(a.created_utc || ''))
  return { version: 1, jobs }
}

export function removeJobIndexEntry(index: AnnaJobIndex, id: string): AnnaJobIndex {
  return { version: 1, jobs: index.jobs.filter((j) => j.id !== id) }
}

/** Keys a stored job record may not carry into APS (blobs live only in the session mirror). */
export const APS_STRIPPED_KEYS = ['audio_blob', 'upload_blob'] as const

export type AnnaStorageStatus = 'pending' | 'durable' | 'session' | 'failed'

export const STORAGE_STATUS_EN: Record<AnnaStorageStatus, string> = {
  pending: 'Saving to your Anna library…',
  durable: 'Saved to your Anna library — available on every device',
  session: 'Saved for this session only (Anna storage unavailable)',
  failed: 'Not saved to your Anna library — this session only',
}

/**
 * Classify an Anna Host API / network error for the circuit breaker.
 * Timeout and quota are final (never retried) per the platform rules; only
 * provider/unknown transport errors may be retried once.
 */
export interface AnnaErrorClass {
  retryable: boolean
  /** Human-readable English message for the UI. */
  message: string
}

export function classifyAnnaError(err: unknown): AnnaErrorClass {
  const raw = err instanceof Error ? err.message : String(err ?? 'Unknown error')
  const text = raw.toLowerCase()
  if (text.includes('timeout') || text.includes('app_timeout') || text.includes('deadline')) {
    return { retryable: false, message: 'The Anna host did not answer in time. Try again in a moment.' }
  }
  if (text.includes('quota') || text.includes('app_quota_exceeded')) {
    return { retryable: false, message: 'Anna quota exceeded for this account. Free up quota and retry.' }
  }
  if (text.includes('permission') || text.includes('not_declared') || text.includes('not granted') || text.includes('app_not_granted')) {
    return { retryable: false, message: 'Anna did not grant this app access to the storage it needs.' }
  }
  if (text.includes('invalid') || text.includes('app_invalid_request') || text.includes('malformed')) {
    return { retryable: false, message: 'Anna rejected the request as invalid.' }
  }
  if (text.includes('network') || text.includes('fetch') || text.includes('failed to')) {
    return { retryable: true, message: 'Could not reach the Anna host. Check the connection and try again.' }
  }
  return { retryable: true, message: raw }
}

/**
 * True when the engine call can be re-attempted once. This app performs no
 * Anna AI calls (Tier 0, 0 Energy): the only network call is the hosted
 * transcription engine, retried at most once on transport errors.
 */
export function shouldRetryOnce(attempt: number, err: unknown): boolean {
  if (attempt > 1) return false
  return classifyAnnaError(err).retryable
}

/** Human label for an export artifact card in the Anna conversation. */
export function exportArtifactSummary(kind: string, title: string): string {
  const labels: Record<string, string> = {
    musicxml: 'MusicXML (editable notation)',
    pdf: 'PDF (print-ready sheet)',
    score_midi: 'Score MIDI (quantized timing)',
    performance_midi: 'Performance MIDI (detected timing)',
    sargam_txt: 'Sargam notes (Sa Re Ga Ma TXT)',
    score_doc: 'Score document JSON',
    note_events: 'Note events JSON',
    score_map: 'Score map JSON',
    beat_grid: 'Beat grid JSON',
    timing_csv: 'Timing CSV',
    report: 'Report JSON',
  }
  const label = labels[kind] ?? kind
  return title ? `${label} — ${title}` : label
}

/** The fields the bundle needs from a successful `upload.negotiate` result. */
export interface AnnaNegotiatedUpload {
  r2Key: string
  putUrl: string
  /** Headers the presigned PUT must send verbatim (at least `Content-Type`). */
  headers: Record<string, string> | null
}

/**
 * Extract the presigned-PUT target from an `upload.negotiate` result. The host
 * answers `{ r2_key, put_url, headers, expires_in, expires_at }`; anything else
 * (or a partial shape) yields `null` so the caller can raise a clear error.
 */
export function annaNegotiatedUpload(nego: unknown): AnnaNegotiatedUpload | null {
  if (!nego || typeof nego !== 'object') return null
  const o = nego as Record<string, unknown>
  const r2Key = typeof o.r2_key === 'string' ? o.r2_key : null
  const putUrl = typeof o.put_url === 'string' ? o.put_url : null
  if (!r2Key || !putUrl) return null
  let headers: Record<string, string> | null = null
  if (o.headers && typeof o.headers === 'object' && !Array.isArray(o.headers)) {
    const entries = Object.entries(o.headers as Record<string, unknown>).filter(
      (entry): entry is [string, string] => typeof entry[1] === 'string',
    )
    headers = Object.fromEntries(entries)
  }
  return { r2Key, putUrl, headers }
}

/**
 * Extract the presigned read URL from an `upload.confirm` result. The host may
 * return it as `url` or `download_url`; both are short-lived presigned GETs the
 * hosted engine fetches by URL.
 */
export function annaConfirmedDownloadUrl(conf: unknown): string | null {
  if (!conf || typeof conf !== 'object') return null
  const o = conf as Record<string, unknown>
  if (typeof o.url === 'string' && o.url) return o.url
  if (typeof o.download_url === 'string' && o.download_url) return o.download_url
  return null
}
