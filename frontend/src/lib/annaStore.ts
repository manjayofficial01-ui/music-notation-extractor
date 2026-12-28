/**
 * Anna OS gated adapter: APS persistence + chat-artifact exports + theme/locale.
 *
 * Anna-only code — the web/desktop builds never call these functions (every
 * call site is gated on `IS_ANNA`). Built on the pure helpers in `annaHost.ts`
 * per the retrofit playbook: one host-only adapter, no renderer fork.
 *
 * Durable state lives in APS (scope "app"); IndexedDB stays the instant-boot
 * session mirror. Every write reports what actually persisted
 * (`pending → durable | session | failed`) via the `anna:storage` DOM event.
 */
import {
  ANNA_API_BASE,
  APS_JOB_INDEX_KEY,
  APS_STRIPPED_KEYS,
  annaConfirmedDownloadUrl,
  annaNegotiatedUpload,
  classifyAnnaError,
  emptyJobIndex,
  exportArtifactSummary,
  jobRecordKey,
  mergeJobIndexEntry,
  removeJobIndexEntry,
  type AnnaJobIndex,
  type AnnaJobIndexEntry,
  type AnnaStorageStatus,
} from './annaHost'
import { HOSTED_API_BASE } from './runtime'

/** Minimal shape of the webApi StoredRecord (kept loose to avoid a circular runtime import). */
export interface AnnaRecordLike {
  job: {
    id: string
    title?: string
    created_utc?: string
    updated_utc?: string
    [k: string]: unknown
  }
  [k: string]: unknown
}

type AnnaSdk = Record<string, any> & {
  runtimeState?: { bootedOnce?: boolean } | null
  entryPayload?: unknown
  theme?: string | null
  locale?: string | null
  onThemeChange: (fn: (e: { theme: string }) => void) => void
  onLocaleChange: (fn: (e: { lang: string }) => void) => void
}

let sdk: AnnaSdk | null = null
let connectPromise: Promise<AnnaSdk | null> | null = null
let available = false
let hydrated = false
const flushTimers = new Map<string, number>()
const pendingRecords = new Map<string, AnnaRecordLike>()

function dispatchStatus(status: AnnaStorageStatus, jobId?: string): void {
  try {
    window.dispatchEvent(new CustomEvent('anna:storage', { detail: { status, jobId } }))
  } catch {
    // Non-DOM environment (Node tests) — ignore.
  }
}

function b64encode(text: string): string {
  const bytes = new TextEncoder().encode(text)
  let bin = ''
  const CHUNK = 0x8000
  for (let i = 0; i < bytes.length; i += CHUNK) {
    bin += String.fromCharCode(...bytes.subarray(i, i + CHUNK))
  }
  return btoa(bin)
}

function b64decode(b64: string): string {
  const bin = atob(b64)
  const bytes = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i)
  return new TextDecoder().decode(bytes)
}

/** Strip session-only Blobs before serializing a record for APS. */
export function stripBlobsForAps(rec: AnnaRecordLike): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const [k, v] of Object.entries(rec)) {
    if ((APS_STRIPPED_KEYS as readonly string[]).includes(k)) continue
    out[k] = v
  }
  return out
}

function extractStoredRef(result: unknown): string | null {
  if (!result || typeof result !== 'object') return null
  const obj = result as Record<string, unknown>
  for (const key of ['r2_key', 'object_key', 'key', 'file_key', 'ref', 'storage_key']) {
    const v = obj[key]
    if (typeof v === 'string' && v) return v
  }
  const data = obj.data
  if (data && typeof data === 'object') return extractStoredRef(data)
  return null
}

async function apsSet(key: string, value: unknown): Promise<void> {
  await sdk!.storage.set({ key, value, scope: 'app' }, { timeoutMs: 60000 })
}

async function apsGet(key: string): Promise<unknown> {
  const res = await sdk!.storage.get({ key, scope: 'app' }, { timeoutMs: 30000 })
  if (!res || typeof res !== 'object') return null
  const obj = res as Record<string, unknown>
  if (obj.exists === false || obj.value === undefined) return obj.value ?? null
  return obj.value
}

/**
 * Write one job record durably: APS object upload for the payload (via
 * `upload.inline`), a compact KV record carrying the reference. Falls back to
 * a direct KV write for small records when object storage refuses the payload.
 * At most one retry on retryable transport errors — never a loop.
 */
async function writeJobRecord(id: string, rec: AnnaRecordLike): Promise<AnnaStorageStatus> {
  const json = JSON.stringify(stripBlobsForAps(rec))
  const entry: AnnaJobIndexEntry = {
    id,
    title: String(rec.job.title ?? ''),
    updated_utc: String(rec.job.updated_utc ?? new Date().toISOString()),
    created_utc: String(rec.job.created_utc ?? rec.job.updated_utc ?? new Date().toISOString()),
    bytes: json.length,
  }
  let ref: string | null = null
  try {
    const res = await sdk!.upload.inline(
      {
        filename: `${id}.job.json`,
        mime_type: 'application/json',
        content_b64: b64encode(json),
        purpose: 'user_artifact',
      },
      { timeoutMs: 90000 },
    )
    ref = extractStoredRef(res)
  } catch (err) {
    const cls = classifyAnnaError(err)
    if (!cls.retryable) {
      // Object storage unavailable for this payload — try the KV path below.
      ref = null
    } else {
      try {
        const res2 = await sdk!.upload.inline(
          {
            filename: `${id}.job.json`,
            mime_type: 'application/json',
            content_b64: b64encode(json),
            purpose: 'user_artifact',
          },
          { timeoutMs: 90000 },
        )
        ref = extractStoredRef(res2)
      } catch {
        ref = null
      }
    }
  }
  try {
    if (ref) {
      await apsSet(jobRecordKey(id), { ref, ...entry })
    } else {
      // KV fallback: fine for small records; larger ones stay session-only.
      if (json.length > 200_000) return 'session'
      await apsSet(jobRecordKey(id), { inline: json, ...entry })
    }
  } catch (err) {
    const cls = classifyAnnaError(err)
    dispatchStatus('failed', id)
    console.warn('[anna-store] APS record write failed:', cls.message)
    return 'failed'
  }
  const indexRaw = await apsGet(APS_JOB_INDEX_KEY).catch(() => null)
  const index: AnnaJobIndex =
    indexRaw && typeof indexRaw === 'object' && Array.isArray((indexRaw as AnnaJobIndex).jobs)
      ? (indexRaw as AnnaJobIndex)
      : emptyJobIndex()
  await apsSet(APS_JOB_INDEX_KEY, mergeJobIndexEntry(index, entry))
  return 'durable'
}

/** Debounced APS mirror of one stored record (called from webApi after the IndexedDB put). */
export function mirrorRecord(rec: AnnaRecordLike): void {
  if (!available) return
  const id = rec.job.id
  pendingRecords.set(id, rec)
  dispatchStatus('pending', id)
  const existing = flushTimers.get(id)
  if (existing) window.clearTimeout(existing)
  const timer = window.setTimeout(() => {
    flushTimers.delete(id)
    const next = pendingRecords.get(id)
    if (!next) return
    pendingRecords.delete(id)
    void writeJobRecord(id, next)
      .then((status) => dispatchStatus(status, id))
      .catch((err) => {
        console.warn('[anna-store] APS mirror failed:', err)
        dispatchStatus('session', id)
      })
  }, 800)
  flushTimers.set(id, timer)
}

export function deleteRecord(id: string): void {
  if (!available) return
  const timer = flushTimers.get(id)
  if (timer) {
    window.clearTimeout(timer)
    flushTimers.delete(id)
    pendingRecords.delete(id)
  }
  void (async () => {
    try {
      await sdk!.storage.delete({ key: jobRecordKey(id), scope: 'app' }, { timeoutMs: 30000 })
      const indexRaw = await apsGet(APS_JOB_INDEX_KEY).catch(() => null)
      if (indexRaw && typeof indexRaw === 'object' && Array.isArray((indexRaw as AnnaJobIndex).jobs)) {
        await apsSet(APS_JOB_INDEX_KEY, removeJobIndexEntry(indexRaw as AnnaJobIndex, id))
      }
    } catch (err) {
      console.warn('[anna-store] APS delete failed:', err)
    }
  })()
}

function rebuildRecord(json: Record<string, unknown>): AnnaRecordLike | null {
  if (!json || typeof json !== 'object') return null
  const job = json.job
  if (!job || typeof job !== 'object' || !(job as Record<string, unknown>).id) return null
  return json as AnnaRecordLike
}

async function fetchJobRecord(entry: AnnaJobIndexEntry): Promise<AnnaRecordLike | null> {
  const raw = await apsGet(jobRecordKey(entry.id)).catch(() => null)
  if (!raw || typeof raw !== 'object') return null
  const rec = raw as Record<string, unknown>
  if (typeof rec.inline === 'string') return rebuildRecord(JSON.parse(rec.inline))
  if (typeof rec.ref === 'string') {
    // Object-storage read. Try the RPC download first (same channel, no CSP
    // involvement); a presigned URL would need an undeclared connect-src.
    try {
      const dl = await sdk!.files.download({ key: rec.ref }, { timeoutMs: 60000 })
      const obj = (dl ?? {}) as Record<string, unknown>
      const b64 =
        (typeof obj.content_b64 === 'string' && obj.content_b64) ||
        (typeof obj.data_b64 === 'string' && obj.data_b64) ||
        (typeof (obj.data as Record<string, unknown> | undefined)?.content_b64 === 'string'
          ? ((obj.data as Record<string, unknown>).content_b64 as string)
          : '')
      if (b64) return rebuildRecord(JSON.parse(b64decode(b64)))
    } catch (err) {
      console.warn('[anna-store] APS object read failed for', entry.id, err)
    }
  }
  return null
}

/** Hydrate APS jobs into the in-memory store. Records already present win (session is fresher). */
export async function hydrateInto(
  records: Map<string, AnnaRecordLike>,
  onRecord: (rec: AnnaRecordLike) => void,
): Promise<number> {
  if (!available || hydrated) return 0
  hydrated = true
  let restored = 0
  try {
    const indexRaw = await apsGet(APS_JOB_INDEX_KEY)
    if (!indexRaw || typeof indexRaw !== 'object') return 0
    const index = indexRaw as AnnaJobIndex
    if (!Array.isArray(index.jobs)) return 0
    for (const entry of index.jobs) {
      if (!entry?.id || records.has(entry.id)) continue
      const rec = await fetchJobRecord(entry)
      if (rec) {
        records.set(entry.id, rec)
        onRecord(rec)
        restored += 1
      }
    }
  } catch (err) {
    console.warn('[anna-store] APS hydration failed:', err)
  }
  return restored
}

export function isAvailable(): boolean {
  return available
}

export function getSdk(): AnnaSdk | null {
  return sdk
}

export function apiBase(): string {
  return HOSTED_API_BASE || ANNA_API_BASE
}

function bytesToB64(bytes: Uint8Array): string {
  let bin = ''
  const CHUNK = 0x8000
  for (let i = 0; i < bytes.length; i += CHUNK) {
    bin += String.fromCharCode(...bytes.subarray(i, i + CHUNK))
  }
  return btoa(bin)
}

/**
 * Export one artifact the Anna-native way: bytes go to APS object storage
 * (`upload.inline`) and a file card is appended to the user's conversation
 * (`chat.append_artifact`, nested `artifact` arg per the platform contract).
 * Sandboxed app iframes have no `allow-downloads`, so anchor-click downloads
 * are unavailable — the conversation card is the export surface.
 */
export async function exportViaArtifact(
  blob: Blob,
  filename: string,
  mime: string,
  kind: string,
  title: string,
): Promise<void> {
  if (!available) {
    throw new Error('Anna storage is unavailable in this session, so exports cannot be shared to the conversation.')
  }
  const bytes = new Uint8Array(await blob.arrayBuffer())
  const uploaded = await sdk!.upload.inline(
    { filename, mime_type: mime || 'application/octet-stream', content_b64: bytesToB64(bytes), purpose: 'user_artifact' },
    { timeoutMs: 90000 },
  )
  const ref = extractStoredRef(uploaded)
  if (!ref) throw new Error('Anna did not return a storage reference for the export.')
  const summary = exportArtifactSummary(kind, title)
  try {
    await sdk!.chat.append_artifact({ artifact: { kind: 'file', summary, payload_ref: ref } })
  } catch (err) {
    // Some host versions may not accept kind:"file" with a payload_ref; fall
    // back to a text card that still carries the reference.
    console.warn('[anna-store] file artifact rejected, trying text card:', err)
    await sdk!.chat.append_artifact({
      artifact: { kind: 'text', summary, data: JSON.stringify({ filename, mime, ref }) },
    })
  }
}

/**
 * Upload one source file (audio or video, any size) to Anna's object storage
 * via the presigned flow: `upload.negotiate` mints a PUT URL, the browser PUTs
 * the raw bytes straight to R2 (no host request-body limit, no re-encoding —
 * the hosted engine analyses the original media), and `upload.confirm`
 * finalizes the object and returns a short-lived presigned read URL that the
 * hosted transcription endpoint fetches. Purpose is the whitelisted
 * `user_artifact` bucket.
 */
export async function uploadViaAnnaR2(file: Blob, filename: string, mime: string): Promise<string> {
  if (!available) {
    throw new Error('Anna storage is unavailable in this session, so large recordings cannot be uploaded.')
  }
  const nego = annaNegotiatedUpload(
    await sdk!.upload.negotiate(
      {
        filename,
        mime_type: mime || 'application/octet-stream',
        size_bytes: file.size,
        purpose: 'user_artifact',
      },
      { timeoutMs: 120000 },
    ),
  )
  if (!nego) throw new Error('Anna storage did not return an upload target for this recording.')
  const putRes = await fetch(nego.putUrl, {
    method: 'PUT',
    body: file,
    headers: nego.headers ?? undefined,
  })
  if (!putRes.ok) {
    throw new Error(`Anna storage rejected the recording upload (HTTP ${putRes.status}). Please try again.`)
  }
  const conf = await sdk!.upload.confirm({ r2_key: nego.r2Key }, { timeoutMs: 120000 })
  const url = annaConfirmedDownloadUrl(conf)
  if (!url) throw new Error('Anna storage did not return a readable link for the uploaded recording.')
  return url
}

function applyTheme(theme: string | null | undefined): void {
  if (!theme) return
  document.documentElement.dataset.annaTheme = theme
}

/** Connect to the Anna host. Resolves to `null` (degraded session-only mode) when the SDK is absent. */
export function connectAnna(): Promise<AnnaSdk | null> {
  if (connectPromise) return connectPromise
  connectPromise = (async () => {
    try {
      // Same-origin SDK module (CSP 'self'); resolved at runtime so plain-browser
      // dev builds and Vite static analysis both stay happy.
      const sdkUrl = '/static/anna-apps/_sdk/latest/index.js'
      const mod = (await import(/* @vite-ignore */ sdkUrl)) as {
        AnnaAppRuntime: { connect: () => Promise<AnnaSdk> }
      }
      const rt = await mod.AnnaAppRuntime.connect()
      sdk = rt
      available = true
      applyTheme(rt.theme)
      rt.onThemeChange?.((e) => applyTheme(e?.theme))
      rt.onLocaleChange?.(() => undefined) // English-only UI in this version
      // Hydration is driven by webApi's ensureLoaded() (which owns the real
      // record map) once the app renders — never kicked off from here.
      return rt
    } catch (err) {
      // No SDK (plain-browser dev against `npm run dev`): session-only mode.
      console.warn('[anna-store] Anna SDK unavailable; job state stays session-only:', err)
      available = false
      return null
    }
  })()
  return connectPromise
}
