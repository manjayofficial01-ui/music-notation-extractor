import { describe, expect, it } from 'vitest'
import {
  APS_JOB_KEY_PREFIX,
  STORAGE_STATUS_EN,
  classifyAnnaError,
  emptyJobIndex,
  exportArtifactSummary,
  jobRecordKey,
  mergeJobIndexEntry,
  removeJobIndexEntry,
  shouldRetryOnce,
  annaConfirmedDownloadUrl,
  annaNegotiatedUpload,
} from './annaHost'
import { stripBlobsForAps } from './annaStore'

describe('annaHost error classification', () => {
  it('treats timeouts and quota as final (never retried)', () => {
    expect(classifyAnnaError(new Error('APP_TIMEOUT: deadline elapsed')).retryable).toBe(false)
    expect(classifyAnnaError(new Error('Request timeout after 30000 ms')).retryable).toBe(false)
    expect(classifyAnnaError(new Error('APP_QUOTA_EXCEEDED (429)')).retryable).toBe(false)
    expect(classifyAnnaError(new Error('permission_denied: storage not declared')).retryable).toBe(false)
    expect(classifyAnnaError(new Error('APP_INVALID_REQUEST: malformed args')).retryable).toBe(false)
  })

  it('treats transport errors as retryable once', () => {
    const err = new Error('TypeError: fetch failed: network error')
    expect(classifyAnnaError(err).retryable).toBe(true)
    expect(shouldRetryOnce(1, err)).toBe(true)
    expect(shouldRetryOnce(2, err)).toBe(false)
    expect(classifyAnnaError(new Error(' Totally unknown ')).retryable).toBe(true)
    expect(classifyAnnaError(undefined).message.length).toBeGreaterThan(0)
  })

  it('keeps human-readable messages for every classified case', () => {
    for (const e of [
      'timeout',
      'APP_QUOTA_EXCEEDED',
      'permission_denied',
      'APP_INVALID_REQUEST',
      'network glitch',
    ]) {
      expect(classifyAnnaError(new Error(e)).message.length).toBeGreaterThan(10)
    }
  })
})

describe('annaHost job index', () => {
  const entry = (id: string, created: string, updated = created) => ({
    id,
    title: `t-${id}`,
    updated_utc: updated,
    created_utc: created,
    bytes: 10,
  })

  it('dedupes by id and sorts newest-created first', () => {
    let idx = emptyJobIndex()
    idx = mergeJobIndexEntry(idx, entry('b', '2026-01-02T00:00:00Z'))
    idx = mergeJobIndexEntry(idx, entry('a', '2026-01-03T00:00:00Z'))
    idx = mergeJobIndexEntry(idx, entry('b', '2026-01-01T00:00:00Z', '2026-01-04T00:00:00Z'))
    expect(idx.jobs.map((j) => j.id)).toEqual(['a', 'b'])
    expect(idx.jobs[1].updated_utc).toBe('2026-01-04T00:00:00Z')
    expect(idx.jobs).toHaveLength(2)
  })

  it('removes entries by id', () => {
    let idx = emptyJobIndex()
    idx = mergeJobIndexEntry(idx, entry('a', '2026-01-03T00:00:00Z'))
    idx = mergeJobIndexEntry(idx, entry('b', '2026-01-02T00:00:00Z'))
    idx = removeJobIndexEntry(idx, 'a')
    expect(idx.jobs.map((j) => j.id)).toEqual(['b'])
  })

  it('keys records under the app-scoped prefix', () => {
    expect(jobRecordKey('job-1')).toBe(`${APS_JOB_KEY_PREFIX}job-1`)
    expect(APS_JOB_KEY_PREFIX.startsWith('jobs/')).toBe(true)
  })

  it('has an English string for every storage status', () => {
    for (const status of ['pending', 'durable', 'session', 'failed'] as const) {
      expect(STORAGE_STATUS_EN[status].length).toBeGreaterThan(10)
    }
  })

  it('labels export artifacts with the score title', () => {
    expect(exportArtifactSummary('musicxml', 'Minuet')).toBe('MusicXML (editable notation) — Minuet')
    expect(exportArtifactSummary('pdf', '')).toBe('PDF (print-ready sheet)')
    expect(exportArtifactSummary('unknown_kind', 'x')).toBe('unknown_kind — x')
  })
})

describe('APS record stripping', () => {
  it('removes session-only blobs and keeps everything else', () => {
    const rec = {
      job: { id: 'j1', title: 'T' },
      score_doc: { title: 'T' },
      audio_blob: new Blob(['x']),
      upload_blob: new Blob(['y']),
      upload_name: 'clip.wav',
      warnings: [],
    }
    const out = stripBlobsForAps(rec) as Record<string, unknown>
    expect(out.audio_blob).toBeUndefined()
    expect(out.upload_blob).toBeUndefined()
    expect(out.job).toEqual({ id: 'j1', title: 'T' })
    expect(out.score_doc).toEqual({ title: 'T' })
    expect(out.upload_name).toBe('clip.wav')
  })
})

describe('Anna R2 upload shapes (negotiate / confirm)', () => {
  it('extracts the presigned PUT target from a negotiate result', () => {
    const nego = {
      r2_key: 'app-uploads/u/app/invoke/user_artifact/x.bin',
      put_url: 'https://r2.example.com/put?sig=1',
      headers: { 'Content-Type': 'application/octet-stream', extra: 42 },
      expires_in: 600,
    }
    const target = annaNegotiatedUpload(nego)
    expect(target).not.toBeNull()
    expect(target!.r2Key).toBe(nego.r2_key)
    expect(target!.putUrl).toBe(nego.put_url)
    expect(target!.headers).toEqual({ 'Content-Type': 'application/octet-stream' })
  })

  it('returns null for partial or malformed negotiate results', () => {
    expect(annaNegotiatedUpload(null)).toBeNull()
    expect(annaNegotiatedUpload('nope')).toBeNull()
    expect(annaNegotiatedUpload({ r2_key: 'k' })).toBeNull()
    expect(annaNegotiatedUpload({ put_url: 'https://x' })).toBeNull()
  })

  it('extracts the presigned read URL from a confirm result', () => {
    expect(annaConfirmedDownloadUrl({ url: 'https://r2.example.com/get?sig=2' })).toBe('https://r2.example.com/get?sig=2')
    expect(annaConfirmedDownloadUrl({ download_url: 'https://r2.example.com/get?sig=3', bytes_size: 16 })).toBe(
      'https://r2.example.com/get?sig=3',
    )
    expect(annaConfirmedDownloadUrl({ r2_key: 'k' })).toBeNull()
    expect(annaConfirmedDownloadUrl(undefined)).toBeNull()
  })
})
