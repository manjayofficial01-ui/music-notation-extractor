import { useEffect, useMemo, useState } from 'react'
import type { Health, JobReport, ScoreMap, ScoreSettings } from '../types'

interface Props {
  settings: ScoreSettings
  health: Health | null
  scoreMap: ScoreMap | null
  report: JobReport | null
  busy: boolean
  onApply: (next: ScoreSettings) => void
}

function formatOverrides(overrides: Record<string, string> | undefined): string {
  return Object.entries(overrides ?? {})
    .sort((a, b) => Number(a[0]) - Number(b[0]))
    .map(([measure, symbol]) => `${measure}=${symbol}`)
    .join(', ')
}

function parseOverrides(text: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const part of text.split(/[,\n]/)) {
    const [measureRaw, ...symbolParts] = part.split('=')
    const measure = Number.parseInt((measureRaw ?? '').trim(), 10)
    const symbol = symbolParts.join('=').trim()
    if (Number.isFinite(measure) && measure >= 1 && symbol) out[String(measure)] = symbol
  }
  return out
}

export default function SettingsPanel(props: Props) {
  const { settings, health, scoreMap, report, busy } = props
  const [local, setLocal] = useState<ScoreSettings>(settings)
  const [chordText, setChordText] = useState(formatOverrides(settings.chord_overrides))

  useEffect(() => {
    setLocal(settings)
    setChordText(formatOverrides(settings.chord_overrides))
  }, [settings])

  const dirty = useMemo(() => JSON.stringify(local) !== JSON.stringify(settings), [local, settings])
  const timing = report?.timing

  const update = (patch: Partial<ScoreSettings>) => setLocal((prev) => ({ ...prev, ...patch }))

  const keyValue = local.key ?? ''
  const meterValue = local.time_signature ?? ''
  const pickupValue = local.pickup_beats == null ? '' : String(local.pickup_beats)

  return (
    <div className="settings-panel">
      <p className="drawer-hint">Rebuilds the sheet only. Note detection and timing stay the same.</p>

      <div className="field-grid two">
        <label className="field">
          <span>Quantization grid</span>
          <select value={local.grid} onChange={(e) => update({ grid: Number(e.target.value) })}>
            <option value={4}>1/4 note</option>
            <option value={8}>1/8 note</option>
            <option value={16}>1/16 note</option>
            <option value={32}>1/32 note</option>
          </select>
        </label>
        <label className="field field-check">
          <span>Triplets</span>
          <span className="check">
            <input type="checkbox" checked={local.triplets} onChange={(e) => update({ triplets: e.target.checked })} />
            Allow triplet subdivisions
          </span>
        </label>
        <label className="field">
          <span>Key signature</span>
          <select value={keyValue} onChange={(e) => update({ key: e.target.value || null })}>
            <option value="">
              Auto · {timing?.key ?? 'unknown'}
              {timing?.key_ambiguous ? ' (ambiguous)' : ''}
            </option>
            {(health?.supported_keys ?? []).map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Time signature</span>
          <select value={meterValue} onChange={(e) => update({ time_signature: e.target.value || null })}>
            <option value="">
              Auto · {timing?.meter ?? scoreMap?.meter ?? '4/4'}
              {timing?.meter_ambiguous ? ' (ambiguous)' : ''}
            </option>
            {(health?.supported_meters ?? ['2/4', '3/4', '4/4', '6/8']).map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Tempo override (BPM)</span>
          <input
            type="number"
            min={20}
            max={400}
            step={1}
            placeholder={`Auto (${timing?.bpm ?? '—'})`}
            value={local.tempo_bpm ?? ''}
            onChange={(e) => update({ tempo_bpm: e.target.value === '' ? null : Number(e.target.value) })}
          />
        </label>
        <label className="field">
          <span>Pickup</span>
          <select value={pickupValue} onChange={(e) => update({ pickup_beats: e.target.value === '' ? null : Number(e.target.value) })}>
            <option value="">Auto</option>
            <option value="0">None</option>
            <option value="1">1 beat</option>
            <option value="2">2 beats</option>
          </select>
        </label>
      </div>

      <label className="field sensitivity-field">
        <span>
          Keep notes with model score ≥ <strong>{local.min_confidence.toFixed(2)}</strong>
        </span>
        <input
          type="range"
          min={0}
          max={0.8}
          step={0.05}
          value={local.min_confidence}
          onChange={(e) => update({ min_confidence: Number(e.target.value) })}
        />
        <small>The score is uncalibrated. Higher keeps fewer notes. Edited notes are always kept.</small>
      </label>

      <label className="check bleed-check">
        <input
          type="checkbox"
          checked={local.reduce_harmonic_bleed}
          onChange={(e) => update({ reduce_harmonic_bleed: e.target.checked })}
        />
        Reduce overtone ghosts (drop weaker octave or fifth above a stronger note)
      </label>

      <label className="check bleed-check">
        <input
          type="checkbox"
          checked={local.emit_chord_symbols !== false}
          onChange={(e) => update({ emit_chord_symbols: e.target.checked })}
        />
        Show chord symbols above the staff
      </label>
      {local.emit_chord_symbols !== false && (
        <label className="field chord-overrides-field">
          <span>Chord overrides</span>
          <input
            type="text"
            placeholder="e.g. 1=C, 2=Am, 4=G7"
            value={chordText}
            onChange={(e) => {
              setChordText(e.target.value)
              update({ chord_overrides: parseOverrides(e.target.value) })
            }}
          />
          <small>Optional measure=symbol pairs. Leave blank to use the chord guessed from the notes.</small>
        </label>
      )}

      {scoreMap && (
        <p className="settings-current">
          Current: {scoreMap.key} · {scoreMap.meter} · ♩ ≈ {scoreMap.bpm} · grid 1/{scoreMap.grid}
          {scoreMap.triplets ? ' with triplets' : ''} · {scoreMap.measures.length} measure{scoreMap.measures.length === 1 ? '' : 's'}
        </p>
      )}

      <div className="editor-actions settings-actions">
        <button type="button" className="btn btn-primary" disabled={!dirty || busy} onClick={() => props.onApply(local)}>
          {busy ? 'Rebuilding…' : 'Rebuild sheet'}
        </button>
        <button
          type="button"
          className="btn"
          disabled={!dirty || busy}
          onClick={() => {
            setLocal(settings)
            setChordText(formatOverrides(settings.chord_overrides))
          }}
        >
          Reset
        </button>
        {dirty && <span className="pill pill-warn">Unsaved</span>}
      </div>
    </div>
  )
}
