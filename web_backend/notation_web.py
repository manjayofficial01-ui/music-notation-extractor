"""Notation stage helpers for the hosted (serverless) pipeline.

The primary hosted transcription path runs the desktop's own music21 notation
inside ``sc_engine.pipeline.run_pipeline`` (music21 is installed on Vercel and
``scripts/test_web_parity.py`` proves bit-identical output). The helpers here
are the music21-free notation path used where the desktop pipeline is not
entered: the soundfile-decode fallback in ``app.py`` (when the bundled FFmpeg
cannot run) and the stateless re-engrave endpoint. ``build_score_map`` is the
same quantizer the desktop uses; ``doc_from_score_map`` builds a native
``score_doc`` without a music21 ``Score``.
"""

from __future__ import annotations

from typing import Any

from sc_engine.notation import build_score_map
from sc_engine.score_doc import ScoreDocError, normalize_score_doc, validate_score_doc
from sc_engine.schema import BeatGrid, NoteEvent, ScoreSettings
from sc_engine.score_ops import doc_from_score_map


def build_score_map_pure(
    events: list[NoteEvent],
    beat_grid: BeatGrid,
    settings: ScoreSettings | None = None,
    *,
    duration_sec: float | None = None,
    title: str | None = None,
    pitch_spellings: dict[str, str] | None = None,
    score_start_q: float | None = None,
) -> dict[str, Any]:
    """Same result shape as ``sc_engine.pipeline.reengrave_score`` / ``build_score``."""
    built = build_score_map(
        events, beat_grid, settings,
        duration_sec=duration_sec, title=title,
        pitch_spellings=pitch_spellings, score_start_q=score_start_q,
    )
    return {
        "score_map": built.score_map,
        "warnings": built.warnings,
        "removed_events": built.removed,
        "invariants": built.invariants,
    }


def doc_from_quantized_score_map(
    score_map: dict[str, Any],
    *,
    source_kind: str = "detected",
    job_id: str | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    doc = doc_from_score_map(score_map, source_kind=source_kind, job_id=job_id, title=title)
    clean = normalize_score_doc(doc)
    validate_score_doc(clean)
    return clean


__all__ = ["ScoreDocError", "build_score_map_pure", "doc_from_quantized_score_map"]
