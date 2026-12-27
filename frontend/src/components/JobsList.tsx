import type { Job, JobStatus } from '../types'
import Icon from './Icon'

interface Props {
  jobs: Job[]
  currentId: string | null
  onOpen: (id: string) => void
  onDelete: (id: string) => void
}

const STATUS_LABEL: Record<JobStatus, string> = {
  queued: 'Queued',
  running: 'Analyzing',
  cancelling: 'Stopping',
  done: 'Ready',
  error: 'Failed',
  cancelled: 'Stopped',
}

function formatWhen(iso: string): string {
  try {
    const d = new Date(iso)
    return d.toLocaleString(undefined, { month: 'short', day: 'numeric' })
  } catch {
    return iso
  }
}

export default function JobsList({ jobs, currentId, onOpen, onDelete }: Props) {
  return (
    <aside className="recent" aria-label="Recent sheets">
      <div className="recent-head">
        <h2>Recent sheets</h2>
        {jobs.length > 0 && <span className="recent-count">{jobs.length}</span>}
      </div>
      {jobs.length === 0 ? (
        <p className="recent-empty">No sheets yet. Import a recording to make the first one.</p>
      ) : (
        <ul className="job-list">
          {jobs.map((j) => {
            const isActive = j.status === 'queued' || j.status === 'running' || j.status === 'cancelling'
            return (
              <li key={j.id} className={`job-row${j.id === currentId ? ' is-current' : ''}`}>
                <button type="button" className="job-open" onClick={() => onOpen(j.id)}>
                  <span className="job-title">{j.title}</span>
                  <span className="job-meta">
                    <span className={`status-dot status-${j.status}`} aria-hidden="true" />
                    {STATUS_LABEL[j.status]} · {formatWhen(j.created_utc)}
                  </span>
                </button>
                <button
                  type="button"
                  className="icon-btn job-delete"
                  disabled={isActive}
                  aria-label={`Delete ${j.title}`}
                  title={isActive ? 'Stop the analysis before deleting' : 'Delete sheet and its files'}
                  onClick={() => {
                    if (window.confirm(`Delete "${j.title}" and all of its files from this computer?`)) onDelete(j.id)
                  }}
                >
                  <Icon name="trash" size={20} />
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </aside>
  )
}
