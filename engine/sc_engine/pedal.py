"""Acoustic sustain-pedal (damper / CC64) estimation and notation mapping.

When a dedicated pedal model (e.g. ByteDance high-resolution piano CRNN) is not
available, this module estimates likely sustain-pedal intervals directly from
the audio signal by comparing each note's detected release against the lingering
harmonic energy of that pitch in the analysis WAV.

Important honesty note: acoustic proxy pedal detection is heuristic and cannot
distinguish a held finger from a depressed damper pedal with 100% certainty.
Every event is tagged ``source="acoustic_proxy"`` with a confidence score so
the UI, MIDI and MusicXML exports always disclose provenance.
"""

from __future__ import annotations

from typing import Any
from pathlib import Path

import numpy as np
import soundfile as sf

from .schema import NoteEvent


def _goertzel_envelope(
    y: np.ndarray,
    sr: int,
    freq: float,
    hop: int,
    win_len: int,
) -> np.ndarray:
    """Compute magnitude envelope at ``freq`` using a Hann-windowed projection."""
    if len(y) < win_len or hop < 1:
        return np.zeros(0, dtype=np.float32)
    window = np.hanning(win_len).astype(np.float32)
    t = np.arange(win_len, dtype=np.float32) / float(sr)
    kernel = (window * np.exp(-2j * np.pi * freq * t)) / max(float(window.sum()), 1e-9)
    frames = np.lib.stride_tricks.sliding_window_view(y, win_len)[::hop]
    return np.abs(np.einsum("ij,j->i", frames, kernel)).astype(np.float32)


def detect_sustain_pedal(
    wav_path: str | Path,
    events: list[NoteEvent],
    *,
    min_duration_sec: float = 0.25,
    linger_ratio_threshold: float = 0.32,
    min_confidence: float = 0.45,
) -> list[dict[str, Any]]:
    """Estimate sustain-pedal (CC64) down/up intervals from lingering resonance.

    Algorithm:
    1. Build a global pedal-evidence timeline at 20 ms hop resolution.
    2. For each note event (ignoring very short micro-notes), inspect the energy
       at its fundamental immediately *before* its release (``at``) and in the
       120..500 ms *after* its release (up to the next same-pitch attack).
       On a dry (unpedaled) piano, damping drops the fundamental sharply within
       ~80-120 ms; under the damper pedal, it continues decaying gently while
       still holding a large fraction of its pre-release level.
    3. Require at least either two overlapping/nearby lingering notes or one
       clearly prolonged decay tail before opening a pedal interval; merge
       close intervals separated by brief pedal changes (<120 ms).
    """
    if not events:
        return []
    p = Path(wav_path)
    if not p.exists():
        return []

    y, sr = sf.read(str(p), dtype="float32", always_2d=True)
    mono = y.mean(axis=1)
    dur_sec = len(mono) / float(sr)
    if dur_sec < 0.3:
        return []

    # Estimate global broadband noise floor so quiet noisy rooms don't look like pedal.
    frame = max(1, int(0.025 * sr))
    n_blocks = len(mono) // frame
    noise_floor = 0.0
    if n_blocks >= 8:
        rms_blocks = np.sqrt(np.mean(mono[: n_blocks * frame].reshape(n_blocks, frame) ** 2, axis=1))
        noise_floor = float(np.percentile(rms_blocks, 10))
    # Empirical per-bin narrowband floor (roughly noise_floor / sqrt(win_bins)).
    bin_noise = noise_floor * 0.22 + 1e-4

    step = 0.020
    n_grid = max(1, int(np.ceil(dur_sec / step)))
    evidence = np.zeros(n_grid, dtype=np.float32)
    counts = np.zeros(n_grid, dtype=np.float32)

    hop = max(1, round(0.020 * sr))
    win_len = max(64, round(0.060 * sr))

    ordered = sorted(events, key=lambda e: (e.onset, e.pitch))
    next_same_pitch: dict[int, float] = {}
    following_limit: list[float] = [dur_sec] * len(ordered)
    for i in range(len(ordered) - 1, -1, -1):
        ev = ordered[i]
        following_limit[i] = next_same_pitch.get(ev.pitch, dur_sec)
        next_same_pitch[ev.pitch] = ev.onset

    # Pre-check: track whether multiple notes are simultaneously overlapping in acoustic ring.
    for ev, next_on in zip(ordered, following_limit):
        if ev.duration < 0.08 or ev.pitch < 33 or ev.pitch > 96:
            continue
        post_end = min(dur_sec, next_on - 0.04, ev.offset + 0.90)
        if post_end - ev.offset < 0.14:
            continue
        pre_start = max(ev.onset, ev.offset - 0.10)
        left = max(0, int(round(pre_start * sr)) - win_len // 2)
        right = min(len(mono), int(round(post_end * sr)) + win_len // 2)
        seg = mono[left:right]
        if len(seg) < win_len + 2 * hop:
            continue
        freq = 440.0 * (2.0 ** ((ev.pitch - 69) / 12.0))
        env = _goertzel_envelope(seg, sr, freq, hop, win_len)
        if len(env) < 4:
            continue
        times = (left + win_len / 2.0 + np.arange(len(env)) * hop) / float(sr)
        pre_mask = (times >= pre_start) & (times <= ev.offset + 0.01)
        if not np.any(pre_mask):
            continue
        at_level = float(np.median(env[pre_mask]))
        if at_level < max(bin_noise * 4.0, 0.008):
            continue
        # Sample post-release frames beginning 100 ms after note offset.
        post_mask = (times >= ev.offset + 0.10) & (times <= post_end)
        if not np.any(post_mask):
            continue
        post_env = env[post_mask]
        post_times = times[post_mask]
        # Exclude any sudden upward re-attack (sympathetic/unmodeled note).
        ratios = post_env / max(at_level, 1e-9)
        lingering = (ratios >= linger_ratio_threshold) & (ratios <= 1.15) & (post_env >= bin_noise * 3.0)
        if int(np.sum(lingering)) < 2:
            continue
        # Measure how gently it decays: a true damper lift falls >12 dB in 100 ms;
        # a sustained pedal tail holds >~0.32x across multiple consecutive frames.
        for t_val, r_val, is_ling in zip(post_times, ratios, lingering):
            gi = int(round(t_val / step))
            if 0 <= gi < n_grid and is_ling:
                score = float(min(1.0, (r_val - linger_ratio_threshold) / 0.45 + 0.35))
                evidence[gi] += score
                counts[gi] += 1.0

    # Require corroboration: either strong single-note sustain (>0.65) or >=2 notes ringing.
    raw_score = np.where(counts > 0, evidence / np.maximum(counts, 1.0), 0.0)
    # Boost corroborated regions where multiple voices ring past offset simultaneously.
    corroborated = np.where(counts >= 2.0, np.minimum(1.0, raw_score * 1.25), raw_score * 0.85)
    active = corroborated >= min_confidence

    # Morphological close across brief 120 ms dips (normal legato/re-pedal).
    max_gap = int(round(0.12 / step))
    i = 0
    while i < n_grid:
        if not active[i]:
            j = i
            while j < n_grid and not active[j]:
                j += 1
            if i > 0 and j < n_grid and (j - i) <= max_gap:
                active[i:j] = True
            i = j
        else:
            i += 1

    # Extract contiguous pedal intervals.
    pedal_events: list[dict[str, Any]] = []
    i = 0
    while i < n_grid:
        if active[i]:
            j = i
            while j < n_grid and active[j]:
                j += 1
            onset = round(i * step, 4)
            offset = round(min(dur_sec, j * step), 4)
            if offset - onset >= min_duration_sec:
                conf = round(float(np.mean(corroborated[i:j])), 4)
                pedal_events.append({
                    "onset": onset,
                    "offset": offset,
                    "confidence": conf,
                    "kind": "sustain",
                    "source": "acoustic_proxy",
                })
            i = j
        else:
            i += 1
    return pedal_events


def is_time_pedaled(t: float, pedal_events: list[dict[str, Any]] | None) -> bool:
    if not pedal_events:
        return False
    for ev in pedal_events:
        on = ev.get("onset")
        off = ev.get("offset")
        if isinstance(on, (int, float)) and isinstance(off, (int, float)):
            if on <= t <= off:
                return True
    return False


def pedal_events_to_measure_marks(
    pedal_events: list[dict[str, Any]] | None,
    beat_map: Any,
    measures: list[dict[str, Any]],
) -> dict[int, list[dict[str, Any]]]:
    """Map pedal down/up intervals (seconds) to measure-indexed marks.

    Returns ``{measure_number: [{"type": "start"|"stop", "beat": float, ...}]}``.
    """
    out: dict[int, list[dict[str, Any]]] = {}
    if not pedal_events or not measures:
        return out
    sorted_m = sorted(measures, key=lambda m: float(m.get("start_q", 0.0)))

    def _locate(q: float) -> tuple[int, float] | None:
        for m in sorted_m:
            s_q = float(m.get("start_q", 0.0))
            l_q = float(m.get("length_q", 4.0))
            if s_q - 1e-5 <= q < s_q + l_q - 1e-5:
                return int(m.get("number", m.get("index", 1))), round(max(0.0, q - s_q), 4)
        last = sorted_m[-1]
        s_q = float(last.get("start_q", 0.0))
        l_q = float(last.get("length_q", 4.0))
        if abs(q - (s_q + l_q)) <= 0.1:
            return int(last.get("number", last.get("index", 1))), round(max(0.0, l_q - 0.01), 4)
        return None

    for pev in pedal_events:
        on = pev.get("onset")
        off = pev.get("offset")
        if not isinstance(on, (int, float)) or not isinstance(off, (int, float)) or off <= on:
            continue
        q_on = float(beat_map.sec_to_q(float(on)))
        q_off = float(beat_map.sec_to_q(float(off)))
        loc_on = _locate(q_on)
        loc_off = _locate(q_off)
        if loc_on is None or loc_off is None:
            continue
        m_on, b_on = loc_on
        m_off, b_off = loc_off
        if m_on == m_off and b_off <= b_on:
            continue
        conf = pev.get("confidence")
        src = str(pev.get("source") or "acoustic_proxy")
        out.setdefault(m_on, []).append({
            "type": "start", "beat": b_on, "confidence": conf, "source": src,
        })
        out.setdefault(m_off, []).append({
            "type": "stop", "beat": b_off, "confidence": conf, "source": src,
        })
    for m_num in out:
        out[m_num].sort(key=lambda x: (float(x["beat"]), 0 if x["type"] == "stop" else 1))
    return out
