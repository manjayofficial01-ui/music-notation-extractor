import { useCallback, useEffect, useRef, useState } from 'react'
import {
  cancelJob,
  createFromTemplate,
  createJob,
  deleteJob,
  fetchMusicXml,
  fetchScoreMap,
  getEvents,
  getHealth,
  getJob,
  getScore,
  getTemplates,
  importScore,
  listJobs,
  retryJob,
} from './api'
import Icon from './components/Icon'
import { APP_ICON_SRC, APP_VERSION, IS_ANNA, IS_WEB_SERVERLESS } from './lib/runtime'
import { STORAGE_STATUS_EN, type AnnaStorageStatus } from './lib/annaHost'
import JobProgress from './components/JobProgress'
import JobsList from './components/JobsList'
import TemplateGallery from './components/TemplateGallery'
import UploadPanel, { type UploadHints } from './components/UploadPanel'
import Workspace from './components/Workspace'
import type { Health, Job, NoteEventsDoc, ScoreMap, ScoreResponse, ScoreSaveResponse, TemplatesResponse } from './types'

export default function App() {
  const [health, setHealth] = useState<Health | null>(null)
  const [templates, setTemplates] = useState<TemplatesResponse | null>(null)
  const [jobs, setJobs] = useState<Job[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [job, setJob] = useState<Job | null>(null)
  const [eventsDoc, setEventsDoc] = useState<NoteEventsDoc | null>(null)
  const [scoreMap, setScoreMap] = useState<ScoreMap | null>(null)
  const [scoreXml, setScoreXml] = useState<string>('')
  const [scoreResp, setScoreResp] = useState<ScoreResponse | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)
  const [uploadStatus, setUploadStatus] = useState<string | null>(null)
  const loadedKeyRef = useRef<string | null>(null)
  // Anna: truthful save-status reporting for the durable APS library.
  const [annaSaveStatus, setAnnaSaveStatus] = useState<AnnaStorageStatus | null>(null)
  const annaStatusTimer = useRef<number | null>(null)

  useEffect(() => {
    if (!IS_ANNA) return
    const onStorage = (e: Event) => {
      const status = (e as CustomEvent<{ status?: AnnaStorageStatus }>).detail?.status
      if (!status) return
      setAnnaSaveStatus(status)
      if (annaStatusTimer.current) window.clearTimeout(annaStatusTimer.current)
      // Durable confirmations auto-clear; problems stay visible.
      if (status === 'durable') annaStatusTimer.current = window.setTimeout(() => setAnnaSaveStatus(null), 4000)
    }
    window.addEventListener('anna:storage', onStorage)
    return () => window.removeEventListener('anna:storage', onStorage)
  }, [])

  const refreshJobs = useCallback(async () => {
    try {
      setJobs(await listJobs())
    } catch {
      // The toast already reports server problems.
    }
  }, [])

  useEffect(() => {
    getHealth()
      .then(setHealth)
      .catch((err: Error) => setNotice(`Backend is not reachable: ${err.message}`))
    getTemplates()
      .then(setTemplates)
      .catch(() => undefined)
    void refreshJobs()
  }, [refreshJobs])

  const loadArtifacts = useCallback(async (id: string, revision: number) => {
    const key = `${id}:${revision}`
    try {
      // The editable score document is optional: a score problem must never
      // hide a sheet that was read successfully.
      const [ev, sm, xml, sc] = await Promise.all([
        getEvents(id),
        fetchScoreMap(id),
        fetchMusicXml(id),
        getScore(id).catch(() => null),
      ])
      setEventsDoc(ev)
      setScoreMap(sc ? sc.score_map : sm)
      setScoreXml(xml)
      setScoreResp(sc)
      loadedKeyRef.current = key
    } catch (err) {
      loadedKeyRef.current = null
      setNotice(err instanceof Error ? err.message : String(err))
    }
  }, [])

  // Poll the selected job while it is active.
  useEffect(() => {
    if (!selectedId || !job || job.id !== selectedId) return
    if (!['queued', 'running', 'cancelling'].includes(job.status)) return
    const timer = window.setTimeout(() => {
      getJob(selectedId)
        .then((next) => {
          setJob(next)
          if (next.status === 'done' || next.status === 'error' || next.status === 'cancelled') void refreshJobs()
        })
        .catch((err: Error) => setNotice(err.message))
    }, 600)
    return () => window.clearTimeout(timer)
  }, [job, selectedId, refreshJobs])

  // Load score artifacts whenever a done job (or a new score revision) appears.
  useEffect(() => {
    if (!selectedId || !job || job.id !== selectedId || job.status !== 'done') return
    const key = `${selectedId}:${job.revision}`
    if (loadedKeyRef.current === key) return
    void loadArtifacts(selectedId, job.revision)
  }, [job, selectedId, loadArtifacts])

  const resetArtifacts = () => {
    setEventsDoc(null)
    setScoreMap(null)
    setScoreXml('')
    setScoreResp(null)
    loadedKeyRef.current = null
  }

  const selectJob = useCallback(async (id: string) => {
    setSelectedId(id)
    setJob(null)
    setEventsDoc(null)
    setScoreMap(null)
    setScoreXml('')
    setScoreResp(null)
    setNotice(null)
    loadedKeyRef.current = null
    try {
      setJob(await getJob(id))
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err))
      setSelectedId(null)
    }
  }, [])

  const goHome = useCallback(() => {
    setSelectedId(null)
    setJob(null)
    setEventsDoc(null)
    setScoreMap(null)
    setScoreXml('')
    setScoreResp(null)
    loadedKeyRef.current = null
    void refreshJobs()
  }, [refreshJobs])

  const handleUpload = async (file: File, mode: string, hints: UploadHints) => {
    setUploading(true)
    setUploadStatus(null)
    setNotice(null)
    try {
      const created = await createJob(
        file,
        {
          mode,
          backend: mode === 'indian_melody' ? 'swift_f0' : (hints.backend ?? 'basic_pitch'),
          key: hints.key,
          timeSignature: hints.timeSignature,
          refineOffsets: hints.refineOffsets,
        },
        setUploadStatus,
      )
      await refreshJobs()
      setSelectedId(created.id)
      setJob(created)
      resetArtifacts()
    } finally {
      setUploading(false)
    }
  }

  const handleImport = async (file: File) => {
    setUploading(true)
    setNotice(null)
    try {
      const created = await importScore(file)
      await refreshJobs()
      setSelectedId(created.id)
      setJob(created)
      resetArtifacts()
    } finally {
      setUploading(false)
    }
  }

  const handleCreateFromTemplate = async (payload: {
    template_id: string
    title?: string
    key?: string
    meter?: string
    tempo?: number
    measures?: number
  }) => {
    setUploading(true)
    setNotice(null)
    try {
      const created = await createFromTemplate(payload)
      await refreshJobs()
      setSelectedId(created.id)
      setJob(created)
      resetArtifacts()
    } finally {
      setUploading(false)
    }
  }

  // Studio edits: the server returns the new document, score map, timeline and MusicXML.
  const handleScoreUpdated = useCallback((res: ScoreSaveResponse) => {
    setJob(res.job)
    setScoreMap(res.score_map)
    setScoreXml(res.musicxml)
    setScoreResp({
      score_doc: res.score_doc,
      score_map: res.score_map,
      timeline: res.timeline,
      engraving_style: res.engraving_style,
      preflight: res.preflight,
      warnings: res.warnings,
      score_warnings: res.score_warnings,
      theory: res.theory,
    })
    loadedKeyRef.current = `${res.job.id}:${res.job.revision}`
  }, [])

  const handleReengraved = useCallback((updated: Job, sm: ScoreMap) => {
    setJob(updated)
    setScoreMap(sm)
    const key = `${updated.id}:${updated.revision}`
    loadedKeyRef.current = key
    Promise.all([getEvents(updated.id), fetchMusicXml(updated.id), getScore(updated.id)])
      .then(([ev, xml, sc]) => {
        setEventsDoc(ev)
        setScoreXml(xml)
        setScoreResp(sc)
        setScoreMap(sc.score_map)
      })
      .catch((err: Error) => {
        loadedKeyRef.current = null
        setNotice(err.message)
      })
  }, [])

  const handleCancel = async () => {
    if (!job) return
    try {
      setJob(await cancelJob(job.id))
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err))
    }
  }

  const handleRetry = async () => {
    if (!job) return
    try {
      const next = await retryJob(job.id)
      setJob(next)
      void refreshJobs()
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err))
    }
  }

  const handleDelete = async (id: string) => {
    try {
      await deleteJob(id)
      if (selectedId === id) goHome()
      else void refreshJobs()
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err))
    }
  }

  const showWorkspace = Boolean(job && job.id === selectedId && job.status === 'done')

  return (
    <div className="app">
      {IS_ANNA && annaSaveStatus && (
        <div className={`toast anna-save-toast${annaSaveStatus === 'failed' || annaSaveStatus === 'session' ? ' toast-error' : ''}`} role="status">
          <span>{STORAGE_STATUS_EN[annaSaveStatus]}</span>
        </div>
      )}
      {notice && (
        <div className="toast toast-error" role="alert">
          <span>{notice}</span>
          <button type="button" className="toast-close" onClick={() => setNotice(null)} aria-label="Dismiss message">
            <Icon name="close" size={20} />
          </button>
        </div>
      )}

      {!selectedId && (
        <div className="home-view">
          <header className="topbar">
            <button type="button" className="brand brand-on-dark" onClick={() => void refreshJobs()} aria-label="music-notation-extractor home">
              <img className="brand-mark" src={APP_ICON_SRC} alt="" aria-hidden="true" width={28} height={28} />
              <span className="brand-word">music-notation-extractor</span>
              <span className="brand-version" aria-label={`Version ${health?.engine_version ?? APP_VERSION}`}>
                v{health?.engine_version ?? APP_VERSION}
              </span>
            </button>
            <span className="scope-tag">Piano · Sargam · Studio</span>
          </header>

          <main className="home-main">
            <section className="home-copy">
              <h1>
                Hear the melody.
                <br />
                See the score.
              </h1>
              <p>
                Turn a piano or melody recording into a sheet you can check and export — or write your own from a
                template and edit every written note, mark and part in the Studio, in staff notation or Sa Re Ga Ma.
              </p>
            </section>

            <div className="home-layout">
              <UploadPanel
                health={health}
                busy={uploading}
                busyLabel={uploadStatus ?? undefined}
                onUpload={handleUpload}
                onImport={handleImport}
                onHealthRefresh={() => getHealth().then(setHealth).catch(() => undefined)}
              />
              <JobsList jobs={jobs} currentId={selectedId} onOpen={(id) => void selectJob(id)} onDelete={(id) => void handleDelete(id)} />
            </div>

            <TemplateGallery
              templates={templates}
              keys={health?.supported_keys ?? []}
              meters={health?.supported_meters ?? []}
              busy={uploading}
              onCreate={handleCreateFromTemplate}
            />

            <footer className="home-footer">
              <span>
                {IS_ANNA
                  ? 'Analysis runs on the music-notation-extractor cloud engine (0 Energy — no Anna AI calls). Scores are saved to your Anna library until you delete them.'
                  : IS_WEB_SERVERLESS
                    ? 'Hosted on Vercel. Scores and recordings are stored in this browser until you delete them.'
                    : 'Runs on this computer. Files stay until you delete them.'}
              </span>
              <details className="fine-print">
                <summary>Limits &amp; licenses</summary>
                {IS_WEB_SERVERLESS ? (
                  <p>
                    Validated on clean synthetic solo-piano inputs only; not on real recordings or full mixes. Indian melody
                    mode (SwiftF0, MIT) is monophonic and experimental; Sargam uses estimated Sa and a thaat scale template,
                    not raga identification. Note lengths and key or meter estimates are not yet reliable, so check them
                    before export. Hosted limits:{' '}
                    {IS_ANNA
                      ? 'no upload size limit — recordings up to 10 minutes per analysis pass are uploaded at full quality through Anna storage (never re-encoded in the app)'
                      : 'clips up to 3 minutes; files over 4 MB are converted to mono in your browser (WAV, or Ogg Vorbis via wasm-media-encoders, MIT) before upload'}
                    . Analysis runs the same engine as the
                    desktop app: Basic Pitch (Apache-2.0, ONNX Runtime) and SwiftF0 (MIT) on serverless CPU, FFmpeg decoding
                    via imageio-ffmpeg (LGPL/GPL build), the music-notation-extractor notation and theory engine with Verovio
                    (LGPL-3.0) engraving and ReportLab PDF. Sheet drawing: OpenSheetMusicDisplay (BSD-3-Clause).
                  </p>
                ) : (
                  <p>
                    Validated on clean synthetic solo-piano inputs only; not on real recordings or full mixes. Indian melody
                    mode (SwiftF0, MIT) is monophonic and experimental; Sargam uses estimated Sa and a thaat scale template,
                    not raga identification. Note lengths and key or meter estimates are not yet reliable, so check them
                    before export. Detection: Basic Pitch (Apache-2.0) and SwiftF0 (MIT) on CPU. Notation: music21
                    (BSD-3-Clause) and Verovio (LGPL-3.0). Sheet drawing: OpenSheetMusicDisplay (BSD-3-Clause). Audio: FFmpeg
                    via imageio-ffmpeg (LGPL/GPL build).
                  </p>
                )}
              </details>
            </footer>
          </main>
        </div>
      )}

      {selectedId && !job && (
        <div className="boot-view">
          <img src={APP_ICON_SRC} alt="" aria-hidden="true" width={36} height={36} />
          <p>Opening sheet…</p>
        </div>
      )}

      {selectedId && job && !showWorkspace && (
        <JobProgress job={job} onCancel={() => void handleCancel()} onRetry={() => void handleRetry()} onBack={goHome} />
      )}

      {showWorkspace && (
        <Workspace
          job={job as Job}
          health={health}
          eventsDoc={eventsDoc}
          scoreMap={scoreMap}
          scoreXml={scoreXml}
          scoreDoc={scoreResp?.score_doc ?? null}
          timeline={scoreResp?.timeline ?? null}
          scoreWarnings={scoreResp?.score_warnings ?? []}
          preflight={scoreResp?.preflight ?? null}
          theory={scoreResp?.theory ?? null}
          templates={templates}
          onBack={goHome}
          onReengraved={handleReengraved}
          onScoreUpdated={handleScoreUpdated}
        />
      )}
    </div>
  )
}
