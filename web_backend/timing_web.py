"""Timing analysis for the hosted (serverless) pipeline.

This is a line-by-line mirror of ``sc_engine.timing.analyze_timing`` — the
desktop/server timing stage — with librosa's signal front-end replaced by the
verified NumPy port in ``web_backend.librosa_port``:

* ``librosa.onset.onset_strength``  -> ``librosa_port.onset_strength``
* ``librosa.beat.beat_track``       -> ``librosa_port.beat_track``
* ``librosa.effects.harmonic`` +
  ``librosa.feature.chroma_cqt``    -> ``librosa_port.harmonic`` / ``chroma_cqt``

The meter classifier (``estimate_meter_candidates``), bass-meter
disambiguation (``bass_meter``), bar-line interpolation (``bar_starts``) and
ensemble key estimator (``estimate_key_ensemble``) are the exact same
``sc_engine`` functions, so a given audio signal produces the same ``BeatGrid``
as the local pipeline (verified by ``scripts/test_web_parity.py``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from sc_engine.schema import SUPPORTED_KEYS, SUPPORTED_METERS, BeatGrid, NoteEvent
from sc_engine.timing import (
    _beat_unit_for_meter,
    bar_starts,
    bass_meter,
    estimate_key_ensemble,
    estimate_meter_candidates,
    refine_beats,
)
from sc_engine.theory import meter_quarters

from .librosa_port import beat_track, chroma_cqt, harmonic, onset_strength

SR = 22050
HOP = 512

# Same identifier as the local pipeline: downstream notation code keys off this
# value to align bar lines with the detected downbeat phase.
_DYNAMIC_BEAT_METHOD = "librosa_dynamic_beat"


def frames_to_time(frames: np.ndarray, *, sr: int = SR, hop_length: int = HOP) -> np.ndarray:
    """librosa.frames_to_time(frames, sr, hop_length)."""
    return np.asarray(frames) * hop_length / float(sr)


def analyze_timing_web(
    y_22050: np.ndarray | str | Path,
    duration_sec: float | None = None,
    *,
    meter_hint: str | None = None,
    key_hint: str | None = None,
    tempo_bpm_hint: float | None = None,
    events: list[NoteEvent] | None = None,
) -> BeatGrid:
    """Mirror of ``sc_engine.timing.analyze_timing`` on an already-decoded 22.05 kHz mono signal.

    ``y_22050`` may also be the path of a 22.05 kHz mono analysis WAV (it is then
    read as float32 exactly like ``librosa.load``). ``tempo_bpm_hint`` is accepted
    for backwards compatibility and ignored, because the local pipeline does not
    feed a tempo override into beat tracking (tempo overrides are applied later,
    when notes are quantized).
    """
    meter_hint = meter_hint if meter_hint in SUPPORTED_METERS else None
    key_hint = key_hint if key_hint in SUPPORTED_KEYS else None
    hints_used = [name for name, value in (("meter", meter_hint), ("key", key_hint)) if value]
    hint_note = f" User hints applied before analysis: {', '.join(hints_used)}." if hints_used else ""

    if y_22050 is None:
        return BeatGrid(
            method="none", bpm=None, beats=[],
            meter=meter_hint or "4/4", meter_confidence=1.0 if meter_hint else None,
            meter_ambiguous=meter_hint is None,
            key=key_hint, key_confidence=1.0 if key_hint else None,
            key_ambiguous=key_hint is None, tempo_stability="unknown",
            note="No audio available for timing analysis." + hint_note,
        )

    try:
        y = _load_analysis_audio(y_22050)
    except Exception as exc:
        return BeatGrid(
            method="failed", bpm=None, beats=[],
            meter=meter_hint or "4/4", meter_confidence=1.0 if meter_hint else None,
            meter_ambiguous=meter_hint is None,
            key=key_hint, key_confidence=1.0 if key_hint else None,
            key_ambiguous=key_hint is None, tempo_stability="unknown",
            note=f"Timing analysis could not load audio: {exc}" + hint_note,
        )
    dur = float(len(y) / SR) if duration_sec is None else float(duration_sec)
    onset_env = onset_strength(y, sr=SR, hop_length=HOP)

    bpm: float | None = None
    beats: list[float] = []
    method = _DYNAMIC_BEAT_METHOD
    try:
        tempo, beat_frames = beat_track(onset_envelope=onset_env, sr=SR, hop_length=HOP)
        tempo_val = float(np.atleast_1d(tempo)[0])
        beats = [float(b) for b in frames_to_time(beat_frames, sr=SR, hop_length=HOP)]
        if 30.0 <= tempo_val <= 300.0:
            bpm = round(tempo_val, 2)
        if len(beats) < 2:
            beats = []
    except Exception:
        beats = []

    tempo_cv: float | None = None
    stability = "unknown"
    beat_unit_q = 1.0
    tracked_pulse_bpm: float | None = bpm
    ibi = np.array([], dtype=np.float64)
    if not beats:
        method = "constant_fallback"
        bpm = bpm or 120.0
        n = max(1, int(dur * bpm / 60.0) + 1)
        beats = [round(i * 60.0 / bpm, 4) for i in range(n)]
        tempo_cv = None
        stability = "unknown"
    else:
        beats = refine_beats(beats, onset_env, events=events, sr=SR, hop_length=HOP)
        ibi = np.diff(np.array(beats))
        tempo_cv = float(np.std(ibi) / (np.mean(ibi) + 1e-9)) if len(ibi) >= 2 else None
        if tempo_cv is None:
            stability = "unknown"
        elif tempo_cv < 0.04:
            stability = "steady"
        else:
            stability = "variable"
        tracked_pulse_bpm = float(60.0 / np.median(ibi)) if len(ibi) and np.median(ibi) > 0 else (bpm or 120.0)

    meter_grouping: str | None = None
    meter_candidates: list[dict[str, Any]] = []
    if meter_hint:
        meter, meter_conf, meter_ambiguous = meter_hint, 1.0, False
    else:
        meter, meter_conf, meter_ambiguous, meter_grouping, meter_candidates = estimate_meter_candidates(
            onset_env, beats, SR
        )

    bass = bass_meter(events, beats) if events and not meter_hint and meter_ambiguous else None
    phase = 0
    if bass:
        meter, phase = bass
        meter_conf, meter_ambiguous = None, False
        hint_note += " Recurring low-note attacks supplied the meter and downbeat."
        beat_unit_q = 1.0
    else:
        beat_unit_q = 1.0 if meter_hint else (_beat_unit_for_meter(meter, tracked_pulse_bpm) if beats else 1.0)
        if not meter_hint and not meter_ambiguous:
            period_q = meter_quarters(meter) / beat_unit_q
            if abs(period_q - round(period_q)) < 1e-3 and int(round(period_q)) >= 2:
                period = int(round(period_q))
                frame_idx = np.clip((np.array(beats) * SR / HOP).astype(int), 0, len(onset_env) - 1)
                strengths = np.array([float(np.max(onset_env[max(0, i - 2): i + 3])) for i in frame_idx])
                phase = int(np.argmax([strengths[p::period].mean() if len(strengths[p::period]) else 0 for p in range(period)]))
    downbeats = bar_starts(beats, meter, phase, beat_unit_q=beat_unit_q)
    if method != "constant_fallback" and len(ibi) > 0 and float(np.median(ibi)) > 0:
        bpm = round(float(60.0 / np.median(ibi)) * beat_unit_q, 2)
        if method == _DYNAMIC_BEAT_METHOD and beat_unit_q != 1.0:
            hint_note += f" Quarter-note tempo {bpm:.2f} BPM from tracked pulse ({beat_unit_q:g} quarter notes per tracked beat)."
    if bpm is None:
        bpm = 120.0

    key, key_conf, key_ambiguous = key_hint, (1.0 if key_hint else None), (key_hint is None)
    key_candidates: list[dict[str, Any]] = []
    if key_hint is None and np.any(y):
        try:
            chroma = chroma_cqt(y=harmonic(y), sr=SR).mean(axis=1)
            key, key_conf, key_ambiguous, key_candidates = estimate_key_ensemble(
                np.asarray(chroma), events=events
            )
            if events and len({e.pitch % 12 for e in events}) < 5:
                key_ambiguous = True
        except Exception:
            pass

    return BeatGrid(
        method=method,
        bpm=bpm,
        beats=[round(b, 4) for b in beats],
        downbeats=[round(b, 4) for b in downbeats],
        meter=meter,
        meter_confidence=meter_conf,
        meter_ambiguous=meter_ambiguous,
        key=key,
        key_confidence=key_conf,
        key_ambiguous=key_ambiguous,
        tempo_stability=stability,
        tempo_cv=round(tempo_cv, 4) if tempo_cv is not None else None,
        meter_grouping=meter_grouping,
        meter_candidates=meter_candidates,
        key_candidates=key_candidates,
        beat_unit_q=beat_unit_q,
        note=(
            "Tempo and beat positions are estimates (simple, compound and asymmetric meters evaluated; "
            "ensemble KS/Temperley/Bellman-Budge key analysis). Meter and key are flagged when ambiguous; "
            "overrides in score settings do not re-run note detection." + hint_note
        ),
    )


def _load_analysis_audio(y_22050: np.ndarray | str | Path) -> np.ndarray:
    """Accept a decoded signal or a 22.05 kHz mono analysis WAV path (read like librosa.load)."""
    if isinstance(y_22050, (str, Path)):
        import soundfile as sf

        audio, sr = sf.read(str(y_22050), dtype="float32", always_2d=True)
        y = audio.T.mean(axis=0) if audio.shape[1] > 1 else audio[:, 0]
        if int(sr) != SR:
            from .audio_web import resample_like_librosa

            y = resample_like_librosa(np.asarray(y, dtype=np.float32), int(sr), SR)
        return np.ascontiguousarray(np.asarray(y, dtype=np.float32))
    return np.ascontiguousarray(np.asarray(y_22050, dtype=np.float32))


__all__ = ["analyze_timing_web", "frames_to_time", "SR", "HOP"]
