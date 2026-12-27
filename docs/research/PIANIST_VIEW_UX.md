# Pianist-view UI/UX — research and design record

Date: 2026-12-17. Scope: the frontend of ScoreScribe (React 19, TypeScript, Vite 8, OpenSheetMusicDisplay 3.0.0). No detection, timing or backend behaviour changed in this pass.

## 1. The brief

Design the app as a pianist sees it: a sheet on a piano, with only three lines of notation on screen at a time — one previous, one playing, one about to play. Keep the interface simple and minimal, with no unnecessary information.

## 2. What the research says

| Source | What it reports | What it means for this UI |
| --- | --- | --- |
| VizScore (Shafer, 2015, University of Nebraska at Omaha) — <https://digitalcommons.unomaha.edu/musicfacpub/33> | A score follower that shows the previous, current and following systems in a segmented display, with short slide transitions between them. | Supports a local previous/current/next window and brief motion instead of a page turn. It is a prototype concept, not a controlled comparison with a full page. |
| Eye–hand span research in pianists — Frontiers in Psychology, 2022: <https://www.frontiersin.org/journals/psychology/articles/10.3389/fpsyg.2022.933106/full> (with earlier work by Rosemann et al. and others) | Pianists read a small distance ahead of their hands. The span varies with skill, tempo and task; it is not a fixed number of notes. | A rolling local window matches sight-reading better than a page that hides the next line. It does not prove that three systems is the best number. |
| Digital music stand study (University of Waikato) — <https://researchcommons.waikato.ac.nz/server/api/core/bitstreams/9eae2a15-6faa-4266-96e2-6e74617efafa/content> | The study reports that abrupt jumps and continuous scrolling disturb players. Performers value control over display, stable layout and large notation. | Keep the sheet fixed on the desk. Move systems upward together in one short slide, only when the playing line changes. Give the player direct control of position. |
| forScore "Reflow" — <https://forscore.co/kb/reflow> | An alternative pattern: reflow the score into lines and scroll horizontally, like a teleprompter. | Shows that there is more than one workable pattern. A vertical system window is kept here because a grand staff is read left to right and pages are read top to bottom. |

### What the evidence does not say

- There is no controlled evidence that exactly three systems is optimal. It is a reasonable default: enough for the current line, one line of past context and one line of preview, without showing a whole page.
- No pianist usability study was run for this rebuild. The claims here are about legibility, layout and consistency, observed in a browser.
- The window shows one or two measures per line, so "three lines" is between three and six measures of context, depending on screen width.

### Design consequences

1. **Reading direction stays vertical.** A fixed paper sheet holds a clipped window of three system slots. When the playing system changes, the visible systems slide up by one slot (320 ms, ease-out).
2. **The playing line is always the strongest element.** Current system: full ink. Previous system: 48% ink. Next system: 72% ink. A second upcoming line at the start, or a second previous line at the end, fills the third slot at 55% / 48%.
3. **Only the playing measure has a mark.** A light terracotta wash sits behind the active measure, with a 2 px left edge. A 3 px terracotta mark in the left margin points at the playing slot.
4. **The player keeps control.** Click any measure to jump there and loop it. Left and Right arrow keys move the selected measure. Loop, Play/Pause, scrubber, and Original/Preview sit in one line under the sheet.
5. **Tools stay out of the way.** Notes, Score, Export and Details open in a side drawer, not in the reading area. The sheet behind the drawer is dimmed, not blurred.

## 3. What was built

| Area | Change |
| --- | --- |
| Home | Dark teal "desk" background, warm cream upload paper, short serif hero ("Hear the piano. See the score."), recent sheets list, one primary button (Analyze recording), format hint, footer limits. No marketing sections. |
| Viewer | Paper sheet with one title (plus a review prompt only when a warning exists), the three-line score window, and the transport bar. Top bar keeps only: All sheets / brand, and four tool buttons (Notes, Score, Export, Details). |
| Three-line window | `ScoreViewer.tsx` renders the full MusicXML with OSMD 3.0.0, forces 2 measures per system when the score viewport is at least 760 px wide and 1 measure otherwise, groups every top-level SVG element into a `<g class="score-system">`, and places only three systems in fixed slots. `windowStart = clamp(currentSystem - 1, 0, systemCount - 3)`. Systems outside the window are moved away and hidden. |
| Motion | Systems slide 320 ms (`--ease-out`); opacity changes in 200 ms; the active-measure wash and margin mark follow in 200/320 ms. `prefers-reduced-motion` removes all of it. Re-layouts on resize do not animate. |
| Short windows | For desktop-width windows up to 920 px high, a compact layout reduces the top bar to 56 px, tightens the title block and gaps, and the viewer scales the staff (`osmd.Zoom`) so all three systems plus the transport fit without scrolling. Zoom is clamped between 0.72 and 1. Below a 320 px score viewport, zoom is 0.82 so dense measures stay readable. |
| Drawers | Right side panel (440 px) at desktop widths; bottom sheet (max 88dvh) at 720 px and below. Close button receives focus. Escape and the backdrop close the panel. Background top bar and stage are made `inert` while a panel is open. |
| Notes | Compact selected-note card (pitch stepper, start, length, model score), add-note row, low-confidence list, and a compact event table. Apply/Undo/Discard sit in a sticky action bar. Enable states and "Unsaved" pill show edit state. |
| Score settings | Condensed form: key, meter, tempo, pickup, quantization grid, triplets, sensitivity, Rebuild sheet. Auto options read "Auto · C major" / "Auto · 4/4". |
| Export / Details | Export rows for MusicXML, PDF, Score MIDI, Performance MIDI, plus Diagnostics. Details keeps limits and file/licence sections. |
| Upload formats | Hint lists WAV, MP3, FLAC, M4A, OGG or video, in that order. |

### Visual system

- **Color:** one anchor hue in OKLCH, H = 188 (teal), with a split-complementary accent at H = 38 (terracotta, lower chroma). Tinted neutrals carry 2–8% of the anchor hue. Desk surfaces use dark tinted neutrals; paper uses warm cream tokens as a material, not as generic UI white. Semantic success/warning/danger tokens are tuned to the same lightness/chroma range. All colors are exposed as CSS variables in `frontend/src/styles.css`; components use semantic roles.
- **60-30-10:** desk and paper surfaces dominate; structure (top bar, transport, muted ink, hairlines) is secondary; teal is the main action color (Analyze, Play, Apply/Rebuild) and terracotta is used only for the playing mark and the review prompt.
- **Typography:** two families only. Display serif (`Iowan Old Style`, `Palatino Linotype`, `Book Antiqua`, Georgia) is used for the brand, hero and sheet titles. UI sans (`Aptos`, `Segoe UI`, system-ui) is used for everything else. Weights 400/600/700; sizes 12/14/16/20/24/32/40 (H1 40 px on desktop, 36 px on mobile). Time and counters use tabular numerals. No mono family.
- **Shape and icons:** radius scale 2/4/8/12/16/pill. One inline SVG icon family with 1.75 px strokes. Icon-only buttons are 44×44 px with labels for assistive technology; Play is 48 px tall; fields are 44 px tall.
- **Motion:** 120 ms (micro), 200 ms (base), 320 ms (the one large transition, the line roll).

### Measured contrast (calculated from token hex, WCAG relative luminance)

These are calculated ratios, not pixel samples. Fully opaque text pairs use paper-50 as the worst case.

| Pair | Ratio |
| --- | --- |
| Ink on paper (`--ink` / `--paper-50`) | 16.72:1 |
| Secondary ink on paper (`--ink-2`) | 9.21:1 |
| Tertiary ink on paper (`--ink-3`) | 6.53:1 |
| Teal link/action on paper (`--teal-700`) | 7.74:1 |
| Terracotta prompt on paper (`--accent-700`) | 6.94:1 (6.84:1 on `--accent-50` hover) |
| Success / warning / danger on paper | 7.20 / 7.91 / 6.77:1 |
| Paper label on teal button (`--paper-50` on `--teal-600`) | 5.46:1 |
| Paper label on teal-700 | 7.74:1 |
| Desk text / secondary / muted on `--desk-900` | 16.06 / 9.57 / 6.41:1 |
| Previous system, 48% ink (calculated with `--ink` as a proxy for black OSMD ink) | 3.10–3.18:1 |
| Later upcoming system, 55% ink | 3.81–3.92:1 |
| Next system, 72% ink | 6.58–6.92:1 |

An earlier build used 38% opacity for a second previous system; that gave about 2.35:1. It was removed: any visible line before the current line now uses 48%, so every visible system is at or above the 3:1 non-text threshold. Notes are drawn in OSMD's default black, which is slightly higher contrast than these conservative ink figures.

### Responsive rules

- `> 720 px` wide: desktop layout; top bar shows tool labels. Short desktop windows (≤ 920 px high) use the compact layout and fitted staff zoom.
- `≤ 720 px` wide: single-column home; top bar shows icons only (44 px buttons); transport uses a two-row grid (Play/time, scrubber, Loop, Original/Preview); drawers become bottom sheets; paper padding drops to 8 px.
- `≤ 360 px` wide: two-column form fields collapse to one column.

## 4. What was verified

All checks were done on the live app at `http://127.0.0.1:8000` serving the rebuilt `frontend/dist`, in the preview browser. UI interactions were triggered with DOM `.click()` and `dispatchEvent` on the real React/OSMD handlers. Screenshots and DOM measurements were used.

| Check | Observed |
| --- | --- |
| Build | `cd frontend && npm run build` passes (`tsc --noEmit` + Vite). Only the existing OSMD chunk-size warning (about 1.75 MB) remains. |
| Desktop viewer (1440×1000) | Three systems visible in a 612 px window, 4 systems total (2 measures per line); current system at full ink, upcoming lines dimmed, active measure washed in terracotta, margin mark beside the playing slot. Paper is 940 px wide. |
| Playback and rolling window | Play started the original audio. At about 5.7 s the second system became current; at the end the last system was in the bottom slot, earlier systems dimmed; Play label returned to Play. |
| Measure click and keys | Clicking measure 3 (`#osmd-m2-0`) during playback sought to 5.4335 s, moved the window so system 2 was current, and set the loop label to "Loop m.3". Left arrow from the focused score moved the selected measure and enabled "Loop m.7". Loop toggled `aria-pressed`. |
| Notes drawer | Opened from the top bar; 440 px panel; 97 event rows. Selecting row 3 (G3 at 0:00.7) showed the selected-note card. Raising pitch one semitone changed the row to G#3 with "edited", showed "Unsaved", and enabled Apply/Undo/Discard. Undo, then Discard, returned to 97 unedited rows and disabled all three buttons. |
| Other drawers | Score settings, Export (four download links present with `href` and `download`), and Details opened from the top bar. Escape closed the open drawer. Close button was focused after opening Notes and Score settings. |
| Short laptop windows | Fresh loads at 1366×768, 1280×720 and 1366×650 show all three systems and the full transport without vertical scrolling (`scrollHeight` equals inner height). Staff zoom in the final build measured 0.91, 0.83 and 0.73 respectively. |
| Mobile (390×844) | Home fits in one column with no horizontal overflow. Viewer shows one measure per line and three systems in the paper (326 px score viewport). Bottom-sheet Notes drawer opens at 375 px wide; table fits without horizontal overflow (row area 343 px). |
| Narrow (320×720) | Home and viewer have no horizontal overflow (client width 305 px). With zoom 0.82, three measures are visible in the paper and the transport follows below; the page scrolls about 60–90 px to reach the lower transport row. Dense measures remain tight at this width. |
| Tablet (768×1024) | One measure per line, eight systems total, three visible in a 594 px window; title, score and transport fit; no horizontal overflow. |
| Drawer styles | Scrim dims the sheet without blur. Drawer width 440 px at 1440 px. |
| Packaged desktop 0.2.0 | `ScoreScribe-Setup-0.2.0.exe` built (exit 0); bundled frontend matches `frontend/dist`; packaged `--smoke-test` exits 0 with `SMOKE_OK` (new home UI rendered, title `ScoreScribe — piano to paper`, health ok, Basic Pitch available). |

## 5. Not verified

- **No sound was heard.** Playback checks rely on `audio.currentTime`, labels and button state.
- **No pianist test.** The three-line window, dim levels and transitions were judged by inspection only.
- **One demo score only** (`eval_01_minuet_c`, 8 measures). Scores with fewer than three systems, many systems, long titles, or a review warning were not visually checked in the new layout. The fitted zoom accounts for the warning button height when present.
- **Resize while visible.** Fresh loads at each size were checked. The debounced resize handler (140 ms) could not be observed firing in the hidden preview tab, so live window resizing and switching between compact and tall layouts are implemented but not visually confirmed.
- **Return focus after closing a drawer** was implemented but not separately observed.
- **Keyboard-only walkthrough, screen reader, browser text zoom at 200%** were not run.
- **Other browsers and operating systems** (Firefox, Safari, macOS, Linux) were not tested. Fonts fall back to system serif/sans where named fonts are absent; rendering was seen only on Windows.
- **Packaged desktop app UI** was not inspected visually. The desktop 0.2.0 package passed its DOM smoke test and its bundled frontend matches `frontend/dist` byte for byte, but no screenshot of the Electron window was taken.

## 6. Mr Perfect pass: findings fixed in this rebuild

These are self-assessed findings with exact before/after values. No numeric score is given because the old build was not scored against the same rubric.

| ID | Severity | Finding | Fix |
| --- | --- | --- | --- |
| H-1 | P1 | Workspace put reading, editing, export and details on one page, so no single focal point existed. | Fixed paper sheet as the focus; Notes, Score, Export and Details moved to a drawer; top bar keeps brand and four tools; one primary action per state. |
| L-1 | P1 | At 1366×768 the transport sat below the fold (paper ended at 757 px, transport at 781–829 px, `scrollHeight` 878 px). | Compact short-window layout and fitted staff zoom; paper ends at 669 px and transport at 729 px, `scrollHeight` 768 px. Same fit at 1280×720 and 1366×650. |
| C-1 | P1 | Dimmed systems were too faint: previous at 46% ink was 2.99:1; a second previous line at 38% was about 2.35:1. | Previous at 48% is 3.10–3.18:1; the 38% tier was removed; next stays at 72% (6.58–6.92:1); later upcoming at 55% is 3.81–3.92:1. Every visible system is at least 3:1. |
| C-2 | P2 | Drawer scrim used `backdrop-filter: blur(2px)`, which blurred the sheet being reviewed. | Plain 56% dim scrim, no blur. |
| A-1 | P2 | Drawer background stayed keyboard-reachable, and focus was lost on close. | Top bar and stage are `inert` while a drawer is open; the opener is stored and refocused on close. Focus on the Close button was observed; return focus was not separately observed. |
| N-1 | P2 | Selected-note pitch input stretched across the whole card because `.field input[type='number']` overrode `.stepper input`. | Explicit 72 px flex-basis on `.stepper input[type='number']`. The stepper is now compact. |
| S-1 | P2 | Auto key option was clipped to "Auto (estimated: C majo". | Auto options now read "Auto · C major" and "Auto · 4/4". |
| M-1 | P2 | At a 320 px score viewport, dense measures were crowded and noteheads touched. | Zoom 0.82 below 320 px. Measures remain tight but separated. |
| Sp-1 | P3 | New chrome used off-scale spacing: top bar padding 10 px/6 px, compact title padding 10 px, 6 px icon gap, 2 px title gap. | Replaced with 4/8/16/12 px tokens (`--space-1/2/3/4`). |
| M-2 | P3 | Measure number "7" was grouped with system 2 and peeked into the bottom of the third line. | Measure-number labels are grouped to the nearest system top. DOM check: labels 3, 5, 7 belong to systems 1, 2, 3; 7 is hidden outside the window. |
| Mo-1 | P3 | The margin now-mark jumped to its new slot while systems slid. | Added a 320 ms top transition, disabled together with the system transitions on resize. |
