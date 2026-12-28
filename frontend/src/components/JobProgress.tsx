import type { Job, StageStatus } from '../types'
import { APP_ICON_SRC, APP_VERSION } from '../lib/runtime'
import Icon from './Icon'

interface Props {
  job: Job
  onCancel: () => void
  onRetry: () => void
  onBack: () => void
}

const STAGE_NOTE: Partial<Record<StageStatus, string>> = {
  active: 'Now',
  failed: 'Failed',
  cancelled: 'Stopped',
}

export default function JobProgress({ job, onCancel, onRetry, onBack }: Props) {
  const active = job.status === 'queued' || job.status === 'running' || job.status === 'cancelling'
  const pct = Math.round((job.progress ?? 0) * 100)

  return (
    <div className="progress-view">
      <header className="topbar">
        <div className="topbar-left">
          <button type="button" className="icon-btn on-dark" onClick={onBack} aria-label="Back to all sheets">
            <Icon name="arrow-left" />
          </button>
          <button type="button" className="brand brand-on-dark" onClick={onBack} aria-label="music-notation-extractor home">
            <img className="brand-mark" src={APP_ICON_SRC} alt="" aria-hidden="true" width={28} height={28} />
            <span className="brand-word">music-notation-extractor</span>
            <span className="brand-version" aria-label={`Version ${APP_VERSION}`}>v{APP_VERSION}</span>
          </button>
        </div>
      </header>

      <main className="progress-main">
        <section className="sheet-paper progress-paper" aria-live="polite">
          <p className="paper-kicker">
            {job.status === 'error' ? 'Analysis failed' : job.status === 'cancelled' ? 'Analysis stopped' : 'Analyzing'}
          </p>
          <h1 className="sheet-title">{job.title}</h1>
          <p className="progress-file">{job.filename}</p>

          {active && (
            <>
              <div className="progress-track" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
                <span style={{ width: `${Math.max(3, pct)}%` }} />
              </div>
              <p className="progress-message">
                {job.message || 'Working…'} <span>{pct}%</span>
              </p>
            </>
          )}

          <ol className="stage-list">
            {job.stages.map((stage) => (
              <li key={stage.id} className={`stage stage-${stage.status}`}>
                <span className="stage-mark" aria-hidden="true">
                  {stage.status === 'done' ? (
                    <Icon name="check" size={16} />
                  ) : stage.status === 'failed' ? (
                    <Icon name="warning" size={16} />
                  ) : stage.status === 'cancelled' ? (
                    <span className="stage-dash" />
                  ) : (
                    <span className="stage-dot" />
                  )}
                </span>
                <span className="stage-label">{stage.label}</span>
                {STAGE_NOTE[stage.status] && <span className="stage-note">{STAGE_NOTE[stage.status]}</span>}
                <span className="visually-hidden">: {stage.status}</span>
              </li>
            ))}
          </ol>

          {active && (
            <div className="progress-actions">
              <button type="button" className="btn btn-ghost" onClick={onCancel} disabled={job.status === 'cancelling'}>
                {job.status === 'cancelling' ? 'Stopping…' : 'Cancel analysis'}
              </button>
              <p className="progress-note">Cancel stops between segments or after the current stage.</p>
            </div>
          )}

          {job.status === 'error' && (
            <div className="paper-alert" role="alert">
              <strong>Something stopped the analysis.</strong>
              <p>{job.error ?? 'Unknown error'}</p>
              <div className="paper-alert-actions">
                <button type="button" className="btn btn-primary" onClick={onRetry}>
                  Try again
                </button>
                <button type="button" className="link-btn" onClick={onBack}>
                  Choose another file
                </button>
              </div>
            </div>
          )}

          {job.status === 'cancelled' && (
            <div className="paper-alert">
              <strong>Analysis stopped.</strong>
              <p>{job.message}</p>
              <div className="paper-alert-actions">
                <button type="button" className="btn btn-primary" onClick={onRetry}>
                  Run again
                </button>
                <button type="button" className="link-btn" onClick={onBack}>
                  Choose another file
                </button>
              </div>
            </div>
          )}
        </section>
      </main>
    </div>
  )
}
