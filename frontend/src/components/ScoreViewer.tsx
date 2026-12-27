import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { OpenSheetMusicDisplay } from 'opensheetmusicdisplay'
import type { HitNote } from '../lib/score'
import type { MeasureInfo } from '../types'

interface StaffRef {
  partId: string
  staffIndex: number
  label: string
}

interface Props {
  xml: string
  measures: MeasureInfo[]
  /** Every written event (pitched notes, chord members and rests) of the score document. */
  hitNotes: HitNote[]
  /** Flat staff order across parts, matching OSMD's staff index. */
  staffOrder: StaffRef[]
  selectedNoteId: string | null
  selectedMeasure: number | null
  activeMeasure: number | null
  onSelectMeasure: (index: number) => void
  onSelectNote: (noteId: string, event?: { shiftKey?: boolean }) => void
}

interface SystemEntry {
  index: number
  top: number
  bottom: number
  height: number
  el: SVGGElement | null
}

interface MeasureBox {
  x: number
  y: number
  w: number
  h: number
}

interface Layout {
  systems: SystemEntry[]
  systemOfMeasure: number[]
  measureRects: (MeasureBox | null)[]
  slotH: number
  viewportH: number
}

type LayoutWithScale = Layout & { scale: number }

const SVG_NS = 'http://www.w3.org/2000/svg'
const PREV_OPACITY = 0.48
const NEXT_OPACITY = 0.72
/** Vertical room added to the tallest system before it becomes one slot. */
const SLOT_PADDING = 28

function assignSystems(container: HTMLDivElement, measureCount: number): LayoutWithScale | null {
  const svg = container.querySelector('svg') as SVGSVGElement | null
  if (!svg) return null
  const svgRect = svg.getBoundingClientRect()
  if (svgRect.width < 10 || svgRect.height < 10) return null
  const viewBox = svg.viewBox?.baseVal
  const scale = viewBox && viewBox.width > 0 ? svgRect.width / viewBox.width : 1

  const staffGroups = Array.from(svg.children).filter(
    (el): el is SVGGElement => el instanceof SVGGElement && el.classList.contains('osmd-staffline'),
  )

  const rawSystems = new Map<number, { top: number; bottom: number }>()
  const measureSystemHint: (number | null)[] = new Array(measureCount).fill(null)

  for (const group of staffGroups) {
    const match = /^osmd-staffline(\d+)-/.exec(group.id)
    if (!match) continue
    const systemIndex = Number(match[1])
    const r = group.getBoundingClientRect()
    const top = r.top - svgRect.top
    const bottom = r.bottom - svgRect.top
    const prev = rawSystems.get(systemIndex)
    rawSystems.set(systemIndex, {
      top: prev ? Math.min(prev.top, top) : top,
      bottom: prev ? Math.max(prev.bottom, bottom) : bottom,
    })
    const measuresInGroup = group.querySelectorAll('g[id^="osmd-m"]')
    measuresInGroup.forEach((el) => {
      const mm = /^osmd-m(\d+)-\d+$/.exec(el.id)
      if (!mm) return
      const mi = Number(mm[1])
      if (mi >= 0 && mi < measureCount) measureSystemHint[mi] = systemIndex
    })
  }

  if (rawSystems.size === 0) return null

  const systems: SystemEntry[] = Array.from(rawSystems.entries())
    .sort((a, b) => a[0] - b[0])
    .map(([index, raw]) => ({
      index,
      top: raw.top,
      bottom: raw.bottom,
      height: Math.max(1, raw.bottom - raw.top),
      el: null,
    }))

  const systemIndexToPos = new Map<number, number>()
  systems.forEach((s, pos) => systemIndexToPos.set(s.index, pos))

  // Every measure on the drawing, including both staves of the grand staff.
  const measureEls = new Map<number, Element[]>()
  svg.querySelectorAll('g[id^="osmd-m"]').forEach((el) => {
    const mm = /^osmd-m(\d+)-\d+$/.exec(el.id)
    if (!mm) return
    const mi = Number(mm[1])
    if (mi < 0 || mi >= measureCount) return
    const list = measureEls.get(mi)
    if (list) list.push(el)
    else measureEls.set(mi, [el])
  })

  const measureRects: (MeasureBox | null)[] = []
  for (let mi = 0; mi < measureCount; mi++) {
    const els = measureEls.get(mi) ?? []
    if (els.length === 0) {
      measureRects.push(null)
      continue
    }
    let left = Infinity
    let right = -Infinity
    let top = Infinity
    let bottom = -Infinity
    for (const el of els) {
      const r = el.getBoundingClientRect()
      left = Math.min(left, r.left - svgRect.left)
      right = Math.max(right, r.right - svgRect.left)
      top = Math.min(top, r.top - svgRect.top)
      bottom = Math.max(bottom, r.bottom - svgRect.top)
    }
    measureRects.push({ x: left, y: top, w: Math.max(1, right - left), h: Math.max(1, bottom - top) })
  }

  const systemOfMeasure = measureSystemHint.map((hint) => {
    if (hint != null) return systemIndexToPos.get(hint) ?? 0
    return 0
  })

  // Group every top-level drawing element (staves, brace, measure number) under
  // its system so it can be faded and moved independently.
  const topLevel = Array.from(svg.children).filter((el) => {
    const tag = el.tagName.toLowerCase()
    if (tag === 'defs' || tag === 'style' || tag === 'title' || tag === 'desc') return false
    const r = el.getBoundingClientRect()
    return r.width > 0 && r.height > 0 && r.height < svgRect.height * 0.85
  })

  const sortedByCenter = systems.map((s) => (s.top + s.bottom) / 2)
  const grouped = new Map<number, Element[]>()
  for (const el of topLevel) {
    let pos: number | null = null
    const match = /^osmd-staffline(\d+)-/.exec(el.id)
    if (match) pos = systemIndexToPos.get(Number(match[1])) ?? null
    if (pos == null) {
      const r = el.getBoundingClientRect()
      const center = r.top - svgRect.top + r.height / 2
      let best = Infinity
      if (el.classList.contains('osmd-measure-number')) {
        // Measure numbers sit just above the first staffline of their own
        // system, which can be closer to the previous system's centre.
        systems.forEach((system, index) => {
          const d = Math.abs(center - system.top)
          if (d < best) {
            best = d
            pos = index
          }
        })
      } else {
        sortedByCenter.forEach((c, index) => {
          const d = Math.abs(center - c)
          if (d < best) {
            best = d
            pos = index
          }
        })
      }
    }
    if (pos == null) continue
    const list = grouped.get(pos)
    if (list) list.push(el)
    else grouped.set(pos, [el])
  }

  systems.forEach((system, pos) => {
    const els = grouped.get(pos)
    if (!els || els.length === 0) return
    const wrapper = document.createElementNS(SVG_NS, 'g')
    wrapper.setAttribute('class', 'score-system')
    wrapper.setAttribute('data-system', String(system.index))
    wrapper.style.transformOrigin = '0 0'
    wrapper.style.opacity = '0'
    for (const el of els) wrapper.appendChild(el)
    svg.appendChild(wrapper)
    system.el = wrapper
  })

  const tallest = Math.max(...systems.map((s) => s.height))
  const slotH = Math.ceil(tallest + SLOT_PADDING)
  return {
    systems,
    systemOfMeasure,
    measureRects,
    slotH,
    // Reserve only the slots that exist; short scores do not need a blank third system.
    viewportH: slotH * Math.min(3, systems.length),
    scale,
  }
}

interface AppliedRef {
  layout: Layout
  pos: number
}

interface Mark {
  x: number
  y: number
  w: number
  h: number
}

function highlightSelection(container: HTMLElement | null, noteId: string | null) {
  if (!container) return
  container.querySelectorAll('.score-note-hit.is-selected').forEach((el) => el.classList.remove('is-selected'))
  if (!noteId) return
  const escaped = typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(noteId) : noteId
  container.querySelectorAll(`[data-note-id="${escaped}"]`).forEach((el) => el.classList.add('is-selected'))
}

export default function ScoreViewer(props: Props) {
  const { xml, measures, hitNotes, staffOrder, selectedNoteId, selectedMeasure, activeMeasure } = props
  const containerRef = useRef<HTMLDivElement | null>(null)
  const viewportRef = useRef<HTMLDivElement | null>(null)

  const [layout, setLayout] = useState<Layout | null>(null)
  const [ready, setReady] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [mark, setMark] = useState<Mark | null>(null)

  const layoutRef = useRef<LayoutWithScale | null>(null)
  const appliedRef = useRef<AppliedRef | null>(null)
  const activeRef = useRef<number | null>(activeMeasure)
  const selectedRef = useRef<number | null>(selectedMeasure)
  const measureCountRef = useRef(measures.length)
  const onSelectRef = useRef(props.onSelectMeasure)
  const onSelectNoteRef = useRef(props.onSelectNote)
  const hitNotesRef = useRef(hitNotes)
  const staffOrderRef = useRef(staffOrder)
  const selectedNoteRef = useRef(selectedNoteId)
  const measuresRef = useRef(measures)

  activeRef.current = activeMeasure
  selectedRef.current = selectedMeasure
  measureCountRef.current = measures.length
  onSelectRef.current = props.onSelectMeasure
  onSelectNoteRef.current = props.onSelectNote
  hitNotesRef.current = hitNotes
  staffOrderRef.current = staffOrder
  selectedNoteRef.current = selectedNoteId
  measuresRef.current = measures

  // Keep the highlight in sync when selection changes without a re-render of the sheet.
  useEffect(() => {
    highlightSelection(containerRef.current, selectedNoteId)
  }, [selectedNoteId, layout, ready])

  const applyFocus = useCallback((nextLayout: LayoutWithScale, curPos: number, measureIndex: number, animate: boolean) => {
    const svg = containerRef.current?.querySelector('svg') as SVGSVGElement | null
    if (svg && !animate) svg.classList.add('score-no-anim')

    const scale = nextLayout.scale || 1
    const count = nextLayout.systems.length
    // A rolling three-line window: previous, current, next. At the start there
    // is no previous, so a third upcoming line fills the page; at the end a
    // second previous line does the same. Three lines stay visible for count >= 3.
    const windowStart = Math.max(0, Math.min(curPos - 1, count - 3))
    nextLayout.systems.forEach((entry, pos) => {
      if (!entry.el) return
      const slot = pos - windowStart
      if (slot < 0 || slot > 2) {
        entry.el.style.opacity = '0'
        const hiddenTop = slot < 0 ? -nextLayout.slotH * 2 : nextLayout.viewportH + nextLayout.slotH
        entry.el.style.transform = `translateY(${((hiddenTop - entry.top) / scale).toFixed(2)}px)`
        return
      }
      const desiredTop = slot * nextLayout.slotH + (nextLayout.slotH - entry.height) / 2
      entry.el.style.transform = `translateY(${((desiredTop - entry.top) / scale).toFixed(2)}px)`
      // Every visible line stays above 3:1 contrast against the paper:
      // previous 0.48 (>= 3.1:1), next 0.72 (>= 6.5:1), later 0.55 (>= 3.8:1).
      let opacity = 1
      if (pos < curPos) opacity = PREV_OPACITY
      else if (pos > curPos) opacity = pos === curPos + 1 ? NEXT_OPACITY : 0.55
      entry.el.style.opacity = String(opacity)
    })

    const sysPos = nextLayout.systemOfMeasure[measureIndex] ?? curPos
    const entry = nextLayout.systems[sysPos]
    const rect = nextLayout.measureRects[measureIndex]
    const slot = sysPos - windowStart
    if (entry && rect && slot >= 0 && slot <= 2) {
      const desiredTop = slot * nextLayout.slotH + (nextLayout.slotH - entry.height) / 2
      const visualY = desiredTop + (rect.y - entry.top)
      setMark({
        x: Math.round(rect.x - 3),
        y: Math.round(visualY - 3),
        w: Math.round(rect.w + 6),
        h: Math.round(rect.h + 6),
      })
    } else {
      setMark(null)
    }

    if (svg && !animate) {
      window.requestAnimationFrame(() => {
        window.requestAnimationFrame(() => svg.classList.remove('score-no-anim'))
      })
    }
  }, [])

  useEffect(() => {
    const container = containerRef.current
    const viewport = viewportRef.current
    if (!container || !viewport || !xml) return

    let cancelled = false
    let resizeTimer = 0
    let observer: ResizeObserver | null = null
    let onWindowResize: (() => void) | null = null
    let lastWidth = 0
    setError(null)
    setReady(false)
    setLayout(null)
    setMark(null)
    layoutRef.current = null
    appliedRef.current = null
    container.innerHTML = ''

    const osmd = new OpenSheetMusicDisplay(container, {
      autoResize: false,
      backend: 'svg',
      drawingParameters: 'compacttight',
      drawTitle: false,
      drawSubtitle: false,
      drawComposer: false,
      drawLyricist: false,
      drawCredits: false,
      drawPartNames: false,
      drawPartAbbreviations: false,
      drawMeasureNumbers: true,
      drawMeasureNumbersOnlyAtSystemStart: true,
      drawMetronomeMarks: false,
      drawFingerings: false,
      disableCursor: true,
    } as unknown as ConstructorParameters<typeof OpenSheetMusicDisplay>[1])

    // Scale the staff so three systems and the transport fit a short window.
    // The compact CSS (height <= 920px, width > 720px) leaves ~176px for the
    // top bar, title, gaps and transport; the rest is for the three systems.
    const fitZoom = (width: number) => {
      if (width < 320) return 0.82
      if (width < 721 || window.innerHeight > 920) return 1
      const viewer = viewport.closest('.viewer')
      const topbar = viewer?.querySelector('.viewer-topbar')?.getBoundingClientRect().height ?? 56
      const stage = viewport.closest('.stage')
      const stageStyle = stage ? window.getComputedStyle(stage) : null
      const sheet = viewport.closest('.score-sheet')
      const sheetStyle = sheet ? window.getComputedStyle(sheet) : null
      const paper = viewport.closest('.score-paper')
      const paperStyle = paper ? window.getComputedStyle(paper) : null
      const head = paper?.querySelector('.score-head')?.getBoundingClientRect().height ?? 0
      const transport = sheet?.querySelector('.transport')?.getBoundingClientRect().height ?? 48
      const px = (value: string | undefined) => Number.parseFloat(value ?? '0') || 0
      const overhead =
        topbar +
        px(stageStyle?.paddingTop) +
        px(stageStyle?.paddingBottom) +
        head +
        px(paperStyle?.paddingBottom) +
        px(paperStyle?.borderTopWidth) +
        px(paperStyle?.borderBottomWidth) +
        px(sheetStyle?.rowGap) +
        transport +
        6
      // 644/600 are conservative base heights for three slots at zoom 1.
      const base = width >= 760 ? 644 : 600
      const target = (window.innerHeight - overhead) / base
      return Math.floor(Math.max(0.72, Math.min(1, target)) * 100) / 100
    }

    let lastZoom = 1

    const renderAndLayout = (animate: boolean) => {
      // Keep each line short enough that three systems always carry real context.
      const width = Math.round(viewport.getBoundingClientRect().width)
      const perLine = width >= 760 ? 2 : 1
      osmd.EngravingRules.RenderXMeasuresPerLineAkaSystem = perLine
      osmd.EngravingRules.StretchLastSystemLine = true
      lastZoom = fitZoom(width)
      osmd.Zoom = lastZoom
      osmd.render()
      const built = assignSystems(container, measureCountRef.current)
      if (!built) throw new Error('The score layout could not be read.')
      layoutRef.current = built
      const svg = container.querySelector('svg')
      if (svg) {
        // Clicking a notehead or rest selects that written event in the Studio;
        // clicking elsewhere in a measure keeps the measure/loop selection.
        const hitsByKey = new Map<string, HitNote[]>()
        for (const hit of hitNotesRef.current) {
          const key = `${hit.measureIndex}|${hit.partId}|${hit.staffIndex}|${hit.rest ? 'r' : hit.pitch}`
          const list = hitsByKey.get(key)
          if (list) list.push(hit)
          else hitsByKey.set(key, [hit])
        }
        const staffMap = staffOrderRef.current
        const measureList = osmd.GraphicSheet?.MeasureList ?? []
        for (let mi = 0; mi < measureList.length && mi < measureCountRef.current; mi++) {
          const staffMeasures = measureList[mi] ?? []
          for (let si = 0; si < staffMeasures.length; si++) {
            const staff = staffMap[si]
            if (!staff) continue
            const gm = staffMeasures[si] as unknown as {
              staffEntries?: {
                relInMeasureTimestamp?: { RealValue?: number }
                graphicalVoiceEntries?: {
                  notes?: {
                    sourceNote?: { halfTone?: number; isRest?: () => boolean }
                    getSVGGElement?: () => SVGGElement
                    /** Index of this note inside its VexFlow chord's note_heads. */
                    vfnoteIndex?: number
                    vfnote?: [unknown, number]
                  }[]
                }[]
              }[]
            }
            if (!gm?.staffEntries) continue
            for (const entry of gm.staffEntries) {
              const offsetQ = (entry.relInMeasureTimestamp?.RealValue ?? 0) * 4
              for (const gve of entry.graphicalVoiceEntries ?? []) {
                for (const gn of gve.notes ?? []) {
                  const src = gn.sourceNote
                  if (!src) continue
                  const rest = typeof src.isRest === 'function' ? src.isRest() : false
                  if (!rest && src.halfTone == null) continue
                  // OSMD's Pitch.halfTone sits an octave below MIDI (C4 is 48
                  // there and 60 in the score document), so lift it by 12.
                  const pitchKey = rest ? 'r' : String((src.halfTone ?? 0) + 12)
                  const candidates = hitsByKey.get(`${mi}|${staff.partId}|${staff.staffIndex}|${pitchKey}`)
                  if (!candidates || candidates.length === 0) continue
                  let best = candidates[0]
                  let bestDist = Math.abs(best.offsetQ - offsetQ)
                  for (const candidate of candidates.slice(1)) {
                    const dist = Math.abs(candidate.offsetQ - offsetQ)
                    if (dist < bestDist) {
                      best = candidate
                      bestDist = dist
                    }
                  }
                  const noteEl = gn.getSVGGElement?.()
                  if (!noteEl) continue
                  // Chord members share one VexFlow stave-note group, so target
                  // their own notehead path instead of overwriting the group's id.
                  let hitEl: Element = noteEl
                  const heads = noteEl.querySelectorAll('path.vf-notehead')
                  if (heads.length > 1) {
                    const member = typeof gn.vfnoteIndex === 'number' ? gn.vfnoteIndex : (gn.vfnote?.[1] ?? -1)
                    if (member >= 0 && member < heads.length) hitEl = heads[member]
                  }
                  hitEl.classList.add('score-note-hit')
                  hitEl.classList.add(best.rest ? 'score-rest-hit' : 'score-pitched-hit')
                  hitEl.setAttribute('data-note-id', best.id)
                  if (best.source === 'user') hitEl.classList.add('score-note-user')
                  hitEl.addEventListener('click', (noteEvent) => {
                    noteEvent.stopPropagation()
                    onSelectNoteRef.current(best.id, { shiftKey: (noteEvent as MouseEvent).shiftKey })
                  })
                }
              }
            }
          }
        }
        highlightSelection(container, selectedNoteRef.current)
        svg.addEventListener('click', (event) => {
          const target = event.target as Element | null
          const measureEl = target?.closest?.('g[id^="osmd-m"]')
          if (!measureEl) return
          const mm = /^osmd-m(\d+)-\d+$/.exec(measureEl.id)
          if (!mm) return
          const index = Number(mm[1])
          if (index >= 0 && index < measureCountRef.current) onSelectRef.current(index)
        })
      }
      const mi = activeRef.current ?? selectedRef.current ?? 0
      const curPos = built.systemOfMeasure[mi] ?? 0
      applyFocus(built, curPos, mi, animate)
      appliedRef.current = { layout: built, pos: curPos }
      setLayout(built)
      setReady(true)
    }

    const run = async () => {
      try {
        await osmd.load(xml)
        if (cancelled) return
        renderAndLayout(false)
        lastWidth = Math.round(viewport.getBoundingClientRect().width)
        const scheduleRender = () => {
          window.clearTimeout(resizeTimer)
          resizeTimer = window.setTimeout(() => {
            if (cancelled) return
            try {
              renderAndLayout(false)
            } catch (err) {
              setError(err instanceof Error ? err.message : String(err))
            }
          }, 140)
        }
        onWindowResize = () => {
          const width = Math.round(viewport.getBoundingClientRect().width)
          const zoomChanged = Math.abs(fitZoom(width) - lastZoom) >= 0.01
          if (width && Math.abs(width - lastWidth) >= 12) {
            lastWidth = width
            scheduleRender()
          } else if (zoomChanged) {
            scheduleRender()
          }
        }
        observer = new ResizeObserver((entries) => {
          const width = Math.round(entries[0].contentRect.width)
          if (!width || Math.abs(width - lastWidth) < 12) return
          lastWidth = width
          scheduleRender()
        })
        observer.observe(viewport)
        window.addEventListener('resize', onWindowResize)
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : String(err))
          setReady(false)
        }
      }
    }
    void run()

    return () => {
      cancelled = true
      observer?.disconnect()
      if (onWindowResize) window.removeEventListener('resize', onWindowResize)
      window.clearTimeout(resizeTimer)
      container.innerHTML = ''
      layoutRef.current = null
      appliedRef.current = null
    }
  }, [xml, applyFocus, hitNotes, staffOrder])

  const currentSystemPos = useMemo(() => {
    if (!layout) return 0
    const mi = activeMeasure ?? selectedMeasure ?? 0
    return layout.systemOfMeasure[mi] ?? 0
  }, [layout, activeMeasure, selectedMeasure])

  const windowStart = useMemo(() => {
    if (!layout) return 0
    return Math.max(0, Math.min(currentSystemPos - 1, layout.systems.length - 3))
  }, [layout, currentSystemPos])

  const currentSlot = currentSystemPos - windowStart

  useEffect(() => {
    if (!layout || !ready) return
    const built = layoutRef.current
    if (!built) return
    const mi = activeMeasure ?? selectedMeasure ?? 0
    const applied = appliedRef.current
    const sameLayout = applied?.layout === layout
    if (!sameLayout || applied.pos !== currentSystemPos) {
      applyFocus(built, currentSystemPos, mi, Boolean(sameLayout))
      appliedRef.current = { layout, pos: currentSystemPos }
    } else {
      // Same system, next measure: move only the subtle playing wash.
      const entry = built.systems[currentSystemPos]
      const rect = built.measureRects[mi]
      const slot = currentSlot
      if (entry && rect) {
        const desiredTop = slot * built.slotH + (built.slotH - entry.height) / 2
        setMark({
          x: Math.round(rect.x - 3),
          y: Math.round(desiredTop + (rect.y - entry.top) - 3),
          w: Math.round(rect.w + 6),
          h: Math.round(rect.h + 6),
        })
      } else {
        setMark(null)
      }
    }
  }, [layout, ready, currentSystemPos, currentSlot, activeMeasure, selectedMeasure, applyFocus])

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
    const total = measureCountRef.current
    if (total < 1) return
    event.preventDefault()
    const base = activeRef.current ?? selectedRef.current ?? 0
    const next = Math.max(0, Math.min(total - 1, base + (event.key === 'ArrowRight' ? 1 : -1)))
    onSelectRef.current(next)
  }

  if (!xml) {
    return <div className="score-empty">No score is available yet.</div>
  }

  return (
    <div className="score-viewer">
      {error && (
        <div className="paper-alert" role="alert">
          <strong>The sheet could not be drawn.</strong>
          <p>{error}. Open Export to download MusicXML or PDF instead.</p>
        </div>
      )}
      {!error && (
        <>
          <div
            ref={viewportRef}
            className={`score-viewport${ready ? ' is-ready' : ''}`}
            style={ready && layout ? { height: `${layout.viewportH}px` } : undefined}
            tabIndex={0}
            role="group"
            aria-label="Sheet music. Up to three systems are shown: previous, playing, next. Click a note or rest to select it in the Studio, click a measure to loop it, or press Left and Right arrow keys to choose a measure."
            onKeyDown={onKeyDown}
          >
            {ready && layout && (
              <span
                className="now-mark"
                style={{ top: `${(currentSlot + 0.5) * layout.slotH}px` }}
                aria-hidden="true"
              />
            )}
            <div className="score-moving" style={{ opacity: ready ? 1 : 0 }}>
              <div ref={containerRef} className="osmd-container" aria-label="Sheet music preview" />
              {ready && mark && (
                <span
                  className="measure-played"
                  style={{ left: `${mark.x}px`, top: `${mark.y}px`, width: `${mark.w}px`, height: `${mark.h}px` }}
                  aria-hidden="true"
                />
              )}
            </div>
            {!ready && <div className="score-loading">Setting the sheet…</div>}
          </div>
          <p className="visually-hidden" aria-live="off">
            {ready && layout
              ? `Rolling score window, lines ${windowStart + 1} to ${Math.min(layout.systems.length, windowStart + 3)} of ${layout.systems.length}. Playing line ${currentSystemPos + 1}.`
              : ''}
          </p>
        </>
      )}
    </div>
  )
}
