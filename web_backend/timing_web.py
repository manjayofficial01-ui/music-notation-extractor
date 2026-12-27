"""Tempo, beat, meter and key estimation for serverless (NumPy/SciPy only).

Reuses `sc_engine.timing`'s exact meter classifier (`estimate_meter_candidates`),
bass-meter disambiguation (`bass_meter`), bar line interpolation (`bar_starts`) and
ensemble key-profile estimator (`estimate_key_ensemble`: Krumhansl-Schmuckler +
Temperley + Bellman-Budge fused with detected note events).

Replaces only librosa's signal front-end (onset strength, beat tracking, chroma)
with self-contained STFT spectral flux, autocorrelation + dynamic-programming beat
tracking, and STFT pitch-class chroma.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from sc_engine.schema import SUPPORTED_KEYS, SUPPORTED_METERS, BeatGrid, NoteEvent
from sc_engine.timing import (
    bar_starts,
    bass_meter,
    estimate_key_ensemble,
    estimate_meter_candidates,
)
from sc_engine.theory import meter_quarters

SR = 22050
HOP = 512


def _stft_mag(y: np.ndarray, n_fft: int, hop: int) -> np.ndarray:
    pad = n_fft // 2
    padded = np.pad(np.asarray(y, dtype=np.float64), (pad, pad), mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(padded, n_fft)[::hop]
    window = np.hanning(n_fft)
    spec = np.fft.rfft(frames * window, axis=1)
    return np.abs(spec).T  # (freq_bins, time_frames)


def onset_strength_envelope(y: np.ndarray, sr: int = SR, hop: int = HOP, n_fft: int = 2048) -> np.ndarray:
    mag = _stft_mag(y, n_fft=n_fft, hop=hop)
    # Log-compressed magnitude difference (spectral flux), half-wave rectified.
    log_mag = np.log1p(100.0 * mag)
    diff = np.diff(log_mag, axis=1, prepend=log_mag[:, :1])
    flux = np.maximum(0.0, diff).mean(axis=0)
    mean_val = float(np.mean(flux)) if flux.size else 0.0
    if mean_val > 1e-9:
        flux = flux / mean_val
    return np.asarray(flux, dtype=np.float64)


def _estimate_bpm(onset_env: np.ndarray, sr: int = SR, hop: int = HOP, tempo_hint: float | None = None) -> float:
    if tempo_hint and 20.0 <= tempo_hint <= 400.0:
        return float(tempo_hint)
    n = len(onset_env)
    if n < 16:
        return 120.0
    env = onset_env - float(np.mean(onset_env))
    fps = sr / float(hop)
    # FFT autocorrelation.
    n_fft = int(2 ** np.ceil(np.log2(2 * n)))
    spec = np.fft.rfft(env, n=n_fft)
    ac = np.fft.irfft(spec * np.conj(spec), n=n_fft)[:n]
    if ac[0] <= 1e-9:
        return 120.0
    ac = ac / ac[0]

    bpms = np.linspace(45.0, 220.0, 701)
    lags = fps * 60.0 / bpms
    lag_lo = np.floor(lags).astype(int)
    frac = lags - lag_lo
    lag_hi = np.minimum(lag_lo + 1, n - 1)
    lag_lo = np.minimum(lag_lo, n - 1)
    vals = ac[lag_lo] * (1.0 - frac) + ac[lag_hi] * frac
    # Soft log-normal tempo prior centred at 120 BPM (standard music perception prior).
    prior = np.exp(-0.5 * (np.log2(bpms / 120.0) / 0.75) ** 2)
    scores = np.maximum(vals, 0.0) * (0.25 + 0.75 * prior)
    best = float(bpms[int(np.argmax(scores))])
    if not np.isfinite(best) or best < 30.0 or best > 300.0:
        return 120.0
    return round(best, 2)


def _track_beats_dp(onset_env: np.ndarray, bpm: float, sr: int = SR, hop: int = HOP) -> list[float]:
    n = len(onset_env)
    if n < 8:
        return []
    period = 60.0 * sr / (float(bpm) * hop)
    if period < 2:
        period = 2.0
    min_step = max(1, int(round(period * 0.55)))
    max_step = int(round(period * 1.8))
    steps = np.arange(min_step, max_step + 1, dtype=int)
    # Log-interval tightness penalty.
    penalties = 6.0 * (np.log2(steps / period) ** 2)

    scores = np.zeros(n, dtype=np.float64)
    back = np.full(n, -1, dtype=int)
    for i in range(n):
        prev = i - steps
        valid = prev >= 0
        vals = np.full(len(steps), -np.inf, dtype=np.float64)
        if valid.any():
            vals[valid] = scores[prev[valid]] - penalties[valid]
        # Allow starting a beat chain without penalty (covers music beginning mid-buffer).
        start_vals = -penalties * 1.5
        vals = np.maximum(vals, start_vals)
        k = int(np.argmax(vals))
        scores[i] = onset_env[i] + vals[k]
        # Only link to a real previous beat if it genuinely beats starting fresh.
        best_prev = prev[k] if (valid[k] and scores[prev[k]] - penalties[k] >= start_vals[k]) else -1
        back[i] = int(best_prev)

    # Choose a strong endpoint in the last 2 beats.
    tail = max(0, n - int(round(2 * period)))
    end_idx = tail + int(np.argmax(scores[tail:])) if n > tail else n - 1
    chain: list[int] = []
    cur = int(end_idx)
    guard = 0
    while cur >= 0 and guard < n + 5:
        chain.append(cur)
        nxt = int(back[cur])
        if nxt >= cur:
            break
        cur = nxt
        guard += 1
    chain.reverse()
    if len(chain) < 2:
        return []
    times = [round(float(c) * hop / float(sr), 4) for c in chain]
    # Trim trailing beats that extend well past the onset envelope support.
    max_t = (n - 1) * hop / float(sr)
    times = [t for t in times if t <= max_t + 1e-3]
    return times if len(times) >= 2 else []


def stft_chroma(y: np.ndarray, sr: int = SR, n_fft: int = 4096, hop: int = 2048) -> np.ndarray:
    mag = _stft_mag(y, n_fft=n_fft, hop=hop)
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
    chroma = np.zeros(12, dtype=np.float64)
    valid = (freqs >= 27.5) & (freqs <= 4186.0)
    if not valid.any():
        return chroma
    midi = 69.0 + 12.0 * np.log2(freqs[valid] / 440.0)
    pcs = np.mod(np.rint(midi).astype(int), 12)
    # Square-root compression reduces dominance of strong fundamentals/partials.
    weights = np.sqrt(mag[valid]).mean(axis=1)
    for pc, w in zip(pcs, weights):
        chroma[int(pc)] += float(w)
    return chroma


def analyze_timing_web(
    y_22050: np.ndarray,
    duration_sec: float,
    *,
    meter_hint: str | None = None,
    key_hint: str | None = None,
    tempo_bpm_hint: float | None = None,
    events: list[NoteEvent] | None = None,
) -> BeatGrid:
    meter_hint = meter_hint if meter_hint in SUPPORTED_METERS else None
    key_hint = key_hint if key_hint in SUPPORTED_KEYS else None
    hints_used = [
        name
        for name, value in (("meter", meter_hint), ("key", key_hint), ("tempo", tempo_bpm_hint)) if value
    ]
    hint_note = f" User hints applied before analysis: {', '.join(hints_used)}." if hints_used else ""

    onset_env = onset_strength_envelope(y_22050, SR, HOP)
    if not np.any(onset_env) or float(np.max(onset_env)) <= 0:
        bpm = float(tempo_bpm_hint or 120.0)
        n = max(1, int(duration_sec * bpm / 60.0) + 1)
        beats = [round(i * 60.0 / bpm, 4) for i in range(n)]
        meter = meter_hint or "4/4"
        meter_conf = 1.0 if meter_hint else None
        meter_amb = meter_hint is None
        phase = 0
        downbeats = bar_starts(beats, meter, phase)
        key, key_conf, key_amb = key_hint, (1.0 if key_hint else None), (key_hint is None)
        key_cands: list[dict[str, Any]] = []
        if key_hint is None and events:
            key, key_conf, key_amb, key_cands = estimate_key_ensemble(None, events=events)
        return BeatGrid(
            method="constant_fallback",
            bpm=bpm,
            beats=beats,
            downbeats=[round(float(x), 4) for x in downbeats],
            meter=meter,
            meter_confidence=meter_conf,
            meter_ambiguous=meter_amb,
            key=key,
            key_confidence=key_conf,
            key_ambiguous=key_amb,
            tempo_stability="unknown",
            note="Weak onset envelope; fell back to a constant beat grid." + hint_note,
        )

    bpm_est = _estimate_bpm(onset_env, SR, HOP, tempo_hint=tempo_bpm_hint)
    beats = _track_beats_dp(onset_env, bpm_est, SR, HOP)
    method = "web_spectral_flux_dp_beat"
    if len(beats) < 2:
        method = "constant_fallback"
        bpm_est = bpm_est or 120.0
        n = max(1, int(duration_sec * bpm_est / 60.0) + 1)
        beats = [round(i * 60.0 / bpm_est, 4) for i in range(n)]
        tempo_cv = None
        stability = "unknown"
    else:
        ibi = np.diff(np.asarray(beats, dtype=np.float64))
        tempo_cv = float(np.std(ibi) / (np.mean(ibi) + 1e-9)) if len(ibi) >= 2 else None
        if tempo_cv is None:
            stability = "unknown"
        elif tempo_cv < 0.04:
            stability = "steady"
        else:
            stability = "variable"
        if tempo_bpm_hint is None and 30.0 <= bpm_est <= 300.0:
            # Refine BPM estimate from median inter-beat interval for stability.
            med_ibi = float(np.median(ibi))
            if med_ibi > 0.15:
                refined = 60.0 / med_ibi
                if 0.85 <= refined / bpm_est <= 1.18:
                    bpm_est = round(refined, 2)

    bpm: float | None = round(float(bpm_est), 2) if bpm_est and 30.0 <= float(bpm_est) <= 300.0 else 120.0

    meter_grouping: str | None = None
    meter_candidates: list[dict[str, Any]] = []
    if meter_hint:
        meter, meter_conf, meter_amb = meter_hint, 1.0, False
    else:
        meter, meter_conf, meter_amb, meter_grouping, meter_candidates = estimate_meter_candidates(
            onset_env, beats, SR
        )

    bass = bass_meter(events, beats) if events and not meter_hint and meter_amb else None
    phase = 0
    if bass:
        meter, phase = bass
        meter_conf, meter_amb = None, False
        hint_note += " Recurring low-note attacks supplied the meter and downbeat."
    elif not meter_hint and not meter_amb:
        period_q = meter_quarters(meter)
        if period_q == int(period_q) and period_q >= 2:
            period = int(period_q)
            frame_idx = np.clip((np.asarray(beats) * SR / HOP).astype(int), 0, len(onset_env) - 1)
            strengths = np.array([float(np.max(onset_env[max(0, i - 2) : i + 3])) for i in frame_idx])
            phase = int(np.argmax([strengths[p::period].mean() if len(strengths[p::period]) else 0 for p in range(period)]))
    downbeats = bar_starts(beats, meter, phase)

    key, key_conf, key_amb = key_hint, (1.0 if key_hint else None), (key_hint is None)
    key_candidates: list[dict[str, Any]] = []
    if key_hint is None:
        try:
            chroma = stft_chroma(y_22050, SR)
            key, key_conf, key_amb, key_candidates = estimate_key_ensemble(np.asarray(chroma), events=events)
            if events and len({e.pitch % 12 for e in events}) < 5:
                key_amb = True
        except Exception:
            pass

    return BeatGrid(
        method=method,
        bpm=bpm,
        beats=[round(float(b), 4) for b in beats],
        downbeats=[round(float(b), 4) for b in downbeats],
        meter=meter,
        meter_confidence=meter_conf,
        meter_ambiguous=meter_amb,
        key=key,
        key_confidence=key_conf,
        key_ambiguous=key_amb,
        tempo_stability=stability,
        tempo_cv=round(tempo_cv, 4) if tempo_cv is not None else None,
        meter_grouping=meter_grouping,
        meter_candidates=meter_candidates,
        key_candidates=key_candidates,
        note=(
            "Tempo and beat positions are estimates (web STFT spectral-flux + dynamic-programming beat tracking; "
            "ensemble meter and KS/Temperley/Bellman-Budge key analysis). Meter and key are flagged when ambiguous; "
            "overrides in score settings do not re-run note detection." + hint_note
        ),
    )
