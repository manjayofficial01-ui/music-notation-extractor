from __future__ import annotations

import sys
from pathlib import Path

import pytest

ENGINE_ROOT = Path(__file__).resolve().parents[1]
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from sc_engine.schema import BeatGrid, NoteEvent, ScoreSettings  # noqa: E402


def make_event(
    eid: str,
    pitch: int,
    onset_q: float,
    dur_q: float,
    *,
    bpm: float = 120.0,
    conf: float | None = 0.8,
    velocity: int | None = None,
    edited: bool = False,
    source: str = "model",
) -> NoteEvent:
    spb = 60.0 / bpm
    onset = round(onset_q * spb, 5)
    offset = round((onset_q + dur_q) * spb, 5)
    return NoteEvent(
        id=eid,
        pitch=pitch,
        onset=onset,
        offset=offset,
        confidence=None if edited else conf,
        confidence_kind=None if edited else "uncalibrated_model_score",
        velocity=velocity,
        edited=edited,
        source=source,
    )


def constant_grid(bpm: float = 120.0, meter: str = "4/4", key: str = "C major") -> BeatGrid:
    beats = [round(i * 60.0 / bpm, 5) for i in range(256)]
    return BeatGrid(
        method="constant_fallback",
        bpm=bpm,
        beats=beats,
        meter=meter,
        meter_ambiguous=False,
        key=key,
        key_ambiguous=False,
        tempo_stability="steady",
    )


def base_settings(**overrides) -> ScoreSettings:
    data = dict(
        time_signature="4/4",
        key="C major",
        tempo_bpm=120.0,
        pickup_beats=0,
        beat_origin=0.0,
        min_confidence=0.0,
        reduce_harmonic_bleed=False,
    )
    data.update(overrides)
    return ScoreSettings(**data)


@pytest.fixture
def event_factory():
    return make_event
