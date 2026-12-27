# Audio to score implementation plan

**Goal:** Improve the duration and readability of a local transcription, and let musicians practice the same metric groupings from editable templates.

**Architecture:** Keep the existing local models. Retain raw offsets when signal evidence changes an estimate. Use the engine's quarter-note timebase for bar lines and a separate grouping map for notation and playback. Expose new exercises through the existing gallery contract.

**Stack:** Python, NumPy, SciPy, music21, FastAPI, React and TypeScript. No new runtime dependencies. This workspace has no Git metadata; preserve previous installers and fixture reports.

1. Reproduce greedy matching and denominator errors in `engine/tests/test_evaluation.py`. Use independent maximum matchings in `evaluation.py` and compare the same model predictions under the corrected metric.
2. Test early, late, missing and repeated releases. Apply local energy analysis only to Basic Pitch piano output in `transcribe.py`; wire provenance and opt-out through pipeline, CLI, API and upload form.
3. Test fractional bars, ambiguous meter, pickup alignment, asymmetric grouping and tied notes. Integrate `timing.py`, `export.py`, `theory.py`, `notation.py`, `score_xml.py` and playback.
4. Test scale completeness, key spelling and practice patterns through `score_ops.py`, template API and MusicXML. Verify desktop build, frontend tests, offline pipeline, synthetic benchmarks and limitations in the research report.
