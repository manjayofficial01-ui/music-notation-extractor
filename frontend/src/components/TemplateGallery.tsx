import { useEffect, useMemo, useState } from 'react'
import type { TemplatesResponse } from '../types'

interface CreatePayload {
  template_id: string
  title?: string
  key?: string
  meter?: string
  tempo?: number
  measures?: number
}

interface Props {
  templates: TemplatesResponse | null
  keys: string[]
  meters: string[]
  busy: boolean
  onCreate: (payload: CreatePayload) => Promise<void>
}

const FALLBACK_METERS = ['2/4', '3/4', '4/4', '6/8']

export default function TemplateGallery({ templates, keys, meters, busy, onCreate }: Props) {
  const list = templates?.templates ?? []
  const [selectedId, setSelectedId] = useState<string>('blank_piano')
  const [title, setTitle] = useState('')
  const [key, setKey] = useState('')
  const [meter, setMeter] = useState('')
  const [tempo, setTempo] = useState('')
  const [measures, setMeasures] = useState('')
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (list.length === 0) return
    if (!list.some((t) => t.id === selectedId)) setSelectedId(list[0].id)
  }, [list, selectedId])

  const selected = useMemo(() => list.find((t) => t.id === selectedId) ?? null, [list, selectedId])
  const [numerator, denominator] = (meter || selected?.meter || '4/4').split('/').map(Number)
  const scaleBars = Math.ceil(16 / (numerator * Math.max(1, 4 / denominator)))
  const defaultBars = selected?.id === 'practice_scales' ? Math.max(4, scaleBars) : selected?.measures

  const submit = async () => {
    if (!selected || busy) return
    setError(null)
    const payload: CreatePayload = { template_id: selected.id }
    if (title.trim()) payload.title = title.trim()
    if (key) payload.key = key
    if (meter) payload.meter = meter
    const tempoValue = Number.parseFloat(tempo)
    if (Number.isFinite(tempoValue)) payload.tempo = tempoValue
    const measureValue = Number.parseInt(measures, 10)
    if (Number.isFinite(measureValue)) payload.measures = measureValue
    try {
      await onCreate(payload)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }

  return (
    <section className="sheet-paper template-paper" aria-label="Start from a template">
      <header className="template-head">
        <h2>Or start from a template</h2>
        <p>
          Blank staves or a starter sketch you can rewrite note by note in the Studio. Every template opens as an
          editable score with parts, clefs, key, meter and tempo already set — and exports to MusicXML, PDF and MIDI.
        </p>
      </header>

      {list.length === 0 ? (
        <p className="upload-hint">Templates are not available yet. They appear once the local engine is ready.</p>
      ) : (
        <>
          <div className="template-grid" role="radiogroup" aria-label="Score templates">
            {list.map((t) => (
              <button
                key={t.id}
                type="button"
                role="radio"
                aria-checked={selectedId === t.id}
                className={`template-card${selectedId === t.id ? ' is-on' : ''}`}
                onClick={() => setSelectedId(t.id)}
              >
                <span className="template-cat">{t.category}</span>
                <strong>{t.name}</strong>
                <span className="template-desc">{t.description}</span>
                <span className="template-meta">{t.instruments.join(' · ')}</span>
                <span className="template-meta">
                  {t.meter} · {t.key} · {t.tempo} BPM · {t.measures} bars · {t.has_starter ? 'starter notes' : 'blank'}
                </span>
                {t.challenge && <span className="template-challenge">Practice: {t.challenge}</span>}
              </button>
            ))}
          </div>

          <div className="template-options">
            <label className="field template-field-wide">
              <span>Title (optional)</span>
              <input
                type="text"
                value={title}
                placeholder={selected ? selected.name : 'Score title'}
                onChange={(event) => setTitle(event.target.value)}
                aria-label="Title for the new score"
              />
            </label>
            <label className="field">
              <span>Key</span>
              <select value={key} onChange={(event) => setKey(event.target.value)} aria-label="Key for the new score">
                <option value="">Template default{selected ? ` (${selected.key})` : ''}</option>
                {keys.map((k) => (
                  <option key={k} value={k}>
                    {k}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>Meter</span>
              <select value={meter} onChange={(event) => setMeter(event.target.value)} aria-label="Meter for the new score">
                <option value="">Template default{selected ? ` (${selected.meter})` : ''}</option>
                {(meters.length > 0 ? meters : FALLBACK_METERS).map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>Tempo (BPM)</span>
              <input
                type="number"
                min={20}
                max={400}
                step={1}
                value={tempo}
                placeholder={selected ? String(selected.tempo) : '90'}
                onChange={(event) => setTempo(event.target.value)}
                aria-label="Tempo for the new score"
              />
            </label>
            <label className="field">
              <span>Measures</span>
              <input
                type="number"
                min={1}
                max={64}
                step={1}
                value={measures}
                placeholder={String(defaultBars ?? 8)}
                onChange={(event) => setMeasures(event.target.value)}
                aria-label="Measure count for the new score"
              />
            </label>
            <button
              type="button"
              className="btn btn-primary template-submit"
              disabled={!selected || busy}
              onClick={() => void submit()}
            >
              {busy ? 'Creating…' : selected ? `Create “${selected.name}”` : 'Create score'}
            </button>
          </div>
          {selected && (
            <p className="upload-hint">
              {selected.part_count} part{selected.part_count === 1 ? '' : 's'} · {selected.staves} staff
              {selected.staves === 1 ? '' : 's'} · {selected.has_starter ? 'Starter notes follow the selected key.' : 'Ready for note entry.'}
              {selected.id === 'practice_scales' && ` The full scale takes ${scaleBars} bars.`}
              {selected.has_starter && Number(measures) > 0 && Number(measures) < (selected.id === 'practice_scales' ? scaleBars : 4) &&
                ' The selected length includes only the beginning of the exercise.'}
            </p>
          )}
        </>
      )}

      {error && (
        <p className="paper-note paper-note-error" role="alert">
          {error}
        </p>
      )}
    </section>
  )
}
