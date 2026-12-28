"""Musical timing analysis: tempo, beats, meter (simple/compound/asymmetric) and ensemble key.

These estimates are kept separate from note events. A wrong beat grid never
rewrites a detected note; it only changes how notes are grouped in notation.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .schema import SUPPORTED_KEYS, SUPPORTED_METERS, BeatGrid, NoteEvent
from .theory import ASYMMETRIC_GROUPS, is_compound_meter, meter_beat_q, meter_quarters

HOP = 512
SR = 22050

# Krumhansl-Schmuckler (1990) probe-tone profiles.
KS_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
KS_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])

# Temperley (2007) key-profile weights (stronger on classical polyphonic piano).
TEMP_MAJOR = np.array([5.0, 2.0, 3.5, 2.0, 4.5, 4.0, 2.0, 4.5, 2.0, 3.5, 1.5, 4.0])
TEMP_MINOR = np.array([5.0, 2.0, 3.5, 4.5, 2.0, 4.0, 2.0, 4.5, 3.5, 2.0, 1.5, 4.0])

# Bellman-Budge (2005) corpus-derived key profiles.
BB_MAJOR = np.array([16.80, 0.86, 12.95, 1.41, 13.49, 11.93, 1.25, 20.28, 1.80, 8.04, 0.62, 10.57])
BB_MINOR = np.array([18.16, 0.69, 12.99, 13.34, 1.07, 11.15, 1.38, 21.07, 7.49, 1.53, 0.92, 10.21])

MAJOR_NAMES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
MINOR_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "G#", "A", "Bb", "B"]

# Default metric accent templates on the *eighth-note* grid for compound & asymmetric meters.
# Values encode expected relative accent strength (1.0 downbeat, 0.5 secondary group start, 0 weak).
_METER_SUBBEAT_TEMPLATES: dict[str, tuple[tuple[float, ...], str]] = {
    "3/8": ((1.0, 0.0, 0.0), "3"),
    "6/8": ((1.0, 0.0, 0.0, 0.65, 0.0, 0.0), "3+3"),
    "9/8": ((1.0, 0.0, 0.0, 0.55, 0.0, 0.0, 0.55, 0.0, 0.0), "3+3+3"),
    "12/8": ((1.0, 0.0, 0.0, 0.45, 0.0, 0.0, 0.70, 0.0, 0.0, 0.45, 0.0, 0.0), "3+3+3+3"),
    "5/8": ((1.0, 0.0, 0.65, 0.0, 0.0), "2+3"),
    "7/8": ((1.0, 0.0, 0.60, 0.0, 0.65, 0.0, 0.0), "2+2+3"),
}
_ALT_GROUPINGS: dict[str, list[tuple[tuple[float, ...], str]]] = {
    "5/8": [((1.0, 0.0, 0.0, 0.65, 0.0), "3+2")],
    "7/8": [
        ((1.0, 0.0, 0.65, 0.0, 0.0, 0.60, 0.0), "2+3+2"),
        ((1.0, 0.0, 0.0, 0.65, 0.0, 0.60, 0.0), "3+2+2"),
    ],
}


def bar_starts(beats: list[float], meter: str, phase: int = 0, beat_unit_q: float = 1.0) -> list[float]:
    """Interpolate fractional bar lines without inserting beats into BeatMap."""
    if not beats:
        return []
    unit = beat_unit_q if beat_unit_q and beat_unit_q > 0 else 1.0
    step_beats = meter_quarters(meter) / unit
    if step_beats <= 0:
        step_beats = meter_quarters(meter)
    positions = np.arange(phase, len(beats) - 1 + 1e-7, step_beats)
    return np.interp(positions, np.arange(len(beats)), beats).tolist()


def _onset_cluster_centroid(cands: list[tuple[float, float]], center: float, tol: float) -> float:
    """Proximity-weighted mean of onset times near ``center`` (chord-aware)."""
    near = [(t, w) for t, w in cands if abs(t - center) <= tol]
    if not near:
        return float(center)
    sigma = max(1e-4, 0.6 * tol)
    weights = [w * float(np.exp(-0.5 * ((t - center) / sigma) ** 2)) for t, w in near]
    total = sum(weights)
    if total <= 0:
        return float(center)
    return float(sum(t * wt for (t, _w), wt in zip(near, weights)) / total)


def _cluster_attacks(attack_pts: list[tuple[float, float]], merge_tol: float = 0.035) -> list[tuple[float, float]]:
    """Group near-simultaneous note onsets into chord attack clusters."""
    clusters: list[tuple[float, float]] = []
    cur: list[tuple[float, float]] = []
    for t, w in attack_pts:
        if cur and t - cur[-1][0] > merge_tol:
            clusters.append((sum(x for x, _ in cur) / len(cur), float(min(4, len(cur)))))
            cur = []
        cur.append((t, w))
    if cur:
        clusters.append((sum(x for x, _ in cur) / len(cur), float(min(4, len(cur)))))
    return clusters


def refine_beats(
    beats: list[float],
    onset_env: np.ndarray,
    events: list[NoteEvent] | None = None,
    sr: int = SR,
    hop_length: int = HOP,
) -> list[float]:
    """Align tracked beats to real attacks, fill missed beats and extend backward.

    Librosa's dynamic-programming beat tracker occasionally starts on beat 2 of
    bar 1 (skipping the opening downbeat), starts on half-phase beats between
    real attacks before locking on, locks onto noise pulses in soft passages, or
    sits ~30-45 ms late relative to note attacks. Any of those shifts barlines by
    a beat or a fraction of a beat and creates false anacrusis bars or negative
    bar-1 times. We snap tracked beats to chord-aware note-onset clusters (the
    most accurate attack timestamps we have), fill clearly missing interior
    beats, drop off-grid leading beats before an onset-locked run, fall back to a
    regular attack grid when tracked beats mostly miss attacks, and extend
    backward with a local (walking) inter-beat interval so tempo drift and missed
    opening beats land on real leading attacks. Returns times in seconds (>= 0).
    """
    clean_beats = sorted({round(float(b), 6) for b in (beats or []) if b is not None and float(b) >= 0.0})
    if len(clean_beats) < 2:
        return [round(b, 4) for b in clean_beats]
    ibi0 = float(np.median(np.diff(np.asarray(clean_beats, dtype=np.float64))))
    if ibi0 <= 0.05:
        return [round(b, 4) for b in clean_beats]

    # Chord onsets carry higher total weight than single passing notes. Equal
    # base weight avoids letting dense ornamentation pull beats off the pulse.
    attack_pts: list[tuple[float, float]] = []
    for e in events or []:
        if e is None:
            continue
        onset = float(getattr(e, "onset", 0.0))
        dur = float(getattr(e, "offset", onset)) - onset
        if dur >= 0.05 and onset >= 0.0:
            attack_pts.append((round(onset, 5), 1.0))
    attack_pts.sort(key=lambda x: x[0])
    if len(attack_pts) < 4:
        # Without precise NoteEvent attack timestamps, spectral-flux minima of
        # decaying percussion land in inter-note gaps rather than on attacks;
        # keep the tracker's beat positions rather than pulling them off phase.
        return [round(b, 4) for b in clean_beats]
    cands = _cluster_attacks(attack_pts)
    if len(cands) < 4:
        return [round(b, 4) for b in clean_beats]

    ibi = ibi0
    beats_cur = clean_beats
    for _ in range(2):
        snapped = [_onset_cluster_centroid(cands, b, 0.15 * ibi) for b in beats_cur]
        merged: list[float] = []
        for b in snapped:
            if merged and b - merged[-1] < 0.45 * ibi:
                continue
            merged.append(b)
        if len(merged) >= 2:
            beats_cur = merged
            ibi = float(np.median(np.diff(np.asarray(beats_cur, dtype=np.float64))))

    # Fill interior gaps that correspond to an integer number of missed beats.
    filled = [beats_cur[0]]
    for nxt in beats_cur[1:]:
        gap = nxt - filled[-1]
        k = int(round(gap / ibi))
        if k >= 2 and abs(gap - k * ibi) <= 0.28 * ibi:
            for j in range(1, k):
                expected = filled[-1] + (nxt - filled[-1]) * (j / k)
                pt = _onset_cluster_centroid(cands, expected, 0.12 * ibi)
                if pt - filled[-1] >= 0.4 * ibi and nxt - pt >= 0.4 * ibi:
                    filled.append(pt)
                else:
                    filled.append(expected)
        filled.append(nxt)
    beats_cur = filled

    t_first = cands[0][0]
    ct = np.array([c[0] for c in cands], dtype=np.float64)
    lock_tol = min(0.06, 0.12 * ibi)
    locked = [bool(np.min(np.abs(ct - b)) <= lock_tol) for b in beats_cur]
    n_locked = sum(locked)

    # Trim leading off-grid beats that precede an onset-locked run: the tracker
    # sometimes enters on half-phase beats between attacks before locking on.
    if n_locked >= 3 and not all(locked[:3]) and t_first < beats_cur[0] - 0.25 * ibi:
        for k in range(1, len(beats_cur) - 2):
            if not locked[k]:
                continue
            tail = locked[k:]
            if sum(tail) < 3 or sum(tail) < 0.85 * len(tail):
                continue
            tail_diffs = np.diff(np.asarray(beats_cur[k:], dtype=np.float64))
            local_ibi = float(np.median(tail_diffs[:3])) if len(tail_diffs) else ibi
            gap_to_tail = beats_cur[k] - t_first
            m = int(round(gap_to_tail / max(1e-3, local_ibi)))
            if m >= 1 and abs(gap_to_tail - m * local_ibi) <= 0.32 * m * local_ibi:
                beats_cur = beats_cur[k:]
                ibi = local_ibi
                locked = [bool(np.min(np.abs(ct - b)) <= min(0.06, 0.12 * ibi)) for b in beats_cur]
                n_locked = sum(locked)
                break

    # Attack-grid rescue: tracked beats largely miss note attacks, while the
    # attacks themselves form a steady pulse (e.g. soft notes under 18 dB noise).
    if n_locked < 0.6 * len(beats_cur):
        cdiffs = np.diff(ct)
        ibi_c = float(np.median(cdiffs)) if len(cdiffs) else 0.0
        if 0.25 <= ibi_c <= 1.5 and float(np.std(cdiffs)) / (ibi_c + 1e-9) < 0.12 and abs(ibi_c - ibi) > 0.15 * ibi_c:
            n_beats = max(4, min(64, int(np.ceil((clean_beats[-1] - t_first) / ibi_c)) + 1))
            rebuilt: list[float] = []
            for k in range(n_beats):
                expected = t_first + k * ibi_c
                if rebuilt and expected - rebuilt[-1] < 0.4 * ibi_c:
                    continue
                sc = _onset_cluster_centroid(cands, expected, 0.2 * ibi_c)
                rebuilt.append(sc if abs(sc - expected) < 0.22 * ibi_c else expected)
            if len(rebuilt) >= 4:
                beats_cur = rebuilt
                ibi = ibi_c

    # Extend backward over missed leading beats using a walking local IBI so
    # tempo drift / rubato does not cause premature stopping or overshoot.
    diffs0 = np.diff(np.asarray(beats_cur, dtype=np.float64))
    prev_ibi = float(np.median(diffs0[:3])) if len(diffs0) else ibi
    added = 0
    while beats_cur[0] - t_first > 0.35 * prev_ibi and added < 32:
        cand = beats_cur[0] - prev_ibi
        if cand < 0.0:
            break
        sc = _onset_cluster_centroid(cands, cand, 0.18 * prev_ibi)
        step = beats_cur[0] - sc
        if sc < 0.0 or step < 0.45 * prev_ibi or step > 1.7 * prev_ibi:
            break
        beats_cur.insert(0, sc)
        prev_ibi = 0.35 * prev_ibi + 0.65 * step
        added += 1

    return [round(float(b), 4) for b in beats_cur]


def _beat_unit_for_meter(meter: str, tracked_bpm: float | None) -> float:
    """Quarter-note length of one tracked pulse given meter and pulse rate.

    In compound meter (6/8, 9/8, 12/8, 3/8) the conductor's beat is a dotted
    quarter (1.5 q); trackers sometimes lock onto the dotted quarter and
    sometimes onto eighth notes. For simple meters one tracked beat is one
    quarter (for /8 asymmetric meters, either an eighth or a quarter pulse).
    """
    m = meter or "4/4"
    bpm = float(tracked_bpm or 0.0)
    try:
        num_s, den_s = m.split("/", 1)
        num, den = int(num_s), int(den_s)
    except (ValueError, AttributeError):
        return 1.0
    if is_compound_meter(m):
        dotted = meter_beat_q(m)  # 1.5 for /8, 3.0 for /4
        unit_eighth = 4.0 / den
        # Only re-map the tracked pulse when the pulse rate unambiguously
        # indicates eighth-note tracking (>= 150 BPM) or a clear dotted-quarter
        # pulse (<= 95 BPM). In the middle band (e.g. slow 6/8 or 9/8 played at
        # ~115 BPM where beats are eighths or quarters), keep 1 beat = 1 quarter.
        if bpm >= 150.0:
            return float(unit_eighth)
        if 0 < bpm <= 95.0:
            return float(dotted)
        return 1.0
    if den == 8:
        return 0.5 if bpm > 140.0 else 1.0
    if den == 2:
        return 2.0
    if den in (4, 16):
        # Half-note pulse tracking on a moderate quarter-note tempo (e.g. 100 BPM
        # piece with strong beats every 1.2 s tracked as ~50 BPM): 1 tracked
        # pulse spans 2 quarter notes so quarter-note tempo is 2x tracked BPM.
        if 20.0 < bpm < 74.0 and 80.0 <= bpm * 2.0 <= 160.0:
            return 2.0
        return 1.0
    return 1.0


def bass_meter(events: list[NoteEvent], beats: list[float]) -> tuple[str, int] | None:
    """Recurring isolated bass attacks can disambiguate weak acoustic accents."""
    if len(beats) < 9:
        return None
    attacks = [e.onset for e in events if e.pitch < 53 and beats[0] - 0.1 <= e.onset <= beats[-1] + 0.1]
    positions = np.interp(attacks, beats, np.arange(len(beats)))
    aligned = np.unique(np.rint(positions[np.abs(positions - np.rint(positions)) < 0.2]).astype(int))
    if len(aligned) < 3:
        return None
    candidates = []
    for period in (3, 4, 5, 6, 7):
        if len(beats) < period * 2:
            continue
        counts = np.bincount(aligned % period, minlength=period)
        phase = int(counts.argmax())
        hits = counts[phase]
        min_hits = 3 if period in (3, 4) else 5
        min_share = 0.75 if period in (3, 4) else 0.85
        min_cov = 0.65 if period in (3, 4) else 0.80
        if hits >= min_hits and hits >= min_share * len(aligned) and hits >= min_cov * len(beats[phase::period]):
            meter_label = "6/8" if period == 6 else f"{period}/4"
            candidates.append((meter_label, phase))
    # Prefer 3/4 or 4/4 if tied with a multiple (e.g. 6/4 vs 3/4).
    if len(candidates) == 1:
        return candidates[0]
    for pref in ("3/4", "4/4"):
        for cand in candidates:
            if cand[0] == pref:
                return cand
    return None


def _corr_scores(chroma: np.ndarray, maj_prof: np.ndarray, min_prof: np.ndarray) -> dict[str, float]:
    scores: dict[str, float] = {}
    for tonic in range(12):
        for profile, names, mode in ((maj_prof, MAJOR_NAMES, "major"), (min_prof, MINOR_NAMES, "minor")):
            rotated = np.roll(profile, tonic)
            val = float(np.corrcoef(chroma, rotated)[0, 1])
            if np.isfinite(val):
                scores[f"{names[tonic]} {mode}"] = val
    return scores


def estimate_key_ensemble(
    chroma: np.ndarray | None,
    *,
    events: list[NoteEvent] | None = None,
    top_k: int = 3,
) -> tuple[str | None, float | None, bool, list[dict[str, Any]]]:
    """Ensemble key estimation: Krumhansl-Schmuckler + Temperley + Bellman-Budge.

    When ``events`` are provided, also fuses event duration-weighted chroma
    plus gentle bass-note and final-cadence tonic evidence to break common
    relative/dominant ties (e.g. C major vs G major).
    """
    has_chroma = (
        chroma is not None
        and np.all(np.isfinite(chroma))
        and float(np.sum(chroma)) > 1e-9
        and float(np.ptp(chroma)) >= 1e-9
    )
    event_chroma = np.zeros(12, dtype=np.float64)
    bass_pc_w = np.zeros(12, dtype=np.float64)
    final_pc_w = np.zeros(12, dtype=np.float64)
    if events:
        max_end = max(e.offset for e in events)
        for e in events:
            w = max(0.05, min(float(e.duration), 6.0))
            pc = int(e.pitch) % 12
            event_chroma[pc] += w
            if e.pitch < 55:
                bass_pc_w[pc] += w
            if e.offset >= max_end - 1.5:
                final_pc_w[pc] += w

    if not has_chroma and float(np.sum(event_chroma)) <= 1e-9:
        return None, None, True, []

    if has_chroma:
        c_vec = np.asarray(chroma, dtype=np.float64)
        c_norm = c_vec / (float(np.sum(c_vec)) + 1e-12)
    else:
        c_norm = None

    if float(np.sum(event_chroma)) > 1e-9 and float(np.ptp(event_chroma)) > 1e-9:
        e_norm = event_chroma / (float(np.sum(event_chroma)) + 1e-12)
    else:
        e_norm = None

    if c_norm is not None and e_norm is not None:
        fused = 0.55 * c_norm + 0.45 * e_norm
    elif c_norm is not None:
        fused = c_norm
    else:
        fused = e_norm  # type: ignore[assignment]

    if float(np.ptp(fused)) < 1e-9:
        return None, None, True, []

    ks = _corr_scores(fused, KS_MAJOR, KS_MINOR)
    tp = _corr_scores(fused, TEMP_MAJOR, TEMP_MINOR)
    bb = _corr_scores(fused, BB_MAJOR, BB_MINOR)

    bass_sum = float(np.sum(bass_pc_w))
    final_sum = float(np.sum(final_pc_w))

    combined: list[tuple[str, float, float]] = []
    for k_name in set(ks) | set(tp) | set(bb):
        base = 0.35 * ks.get(k_name, 0.0) + 0.40 * tp.get(k_name, 0.0) + 0.25 * bb.get(k_name, 0.0)
        # Small musical priors from bass root and final cadence tonic.
        tonic_tok = k_name.split()[0]
        names_tbl = MINOR_NAMES if k_name.endswith("minor") else MAJOR_NAMES
        t_pc = names_tbl.index(tonic_tok) if tonic_tok in names_tbl else 0
        bass_bonus = 0.06 * (bass_pc_w[t_pc] / bass_sum) if bass_sum > 0 else 0.0
        final_bonus = 0.05 * (final_pc_w[t_pc] / final_sum) if final_sum > 0 else 0.0
        total = base + bass_bonus + final_bonus
        combined.append((k_name, total, base))

    combined.sort(key=lambda x: -x[1])
    best_key, best_score, best_raw = combined[0]
    second_score = combined[1][1] if len(combined) > 1 else -1.0
    margin = best_score - second_score
    confidence = round(float(max(0.0, min(1.0, margin * 2.5))), 4)
    ambiguous = bool(best_raw < 0.50 or margin < 0.035)
    candidates = [
        {"key": k, "score": round(float(s), 4), "raw_correlation": round(float(r), 4)}
        for k, s, r in combined[:top_k]
    ]
    return best_key, confidence, ambiguous, candidates


def estimate_key(chroma: np.ndarray | None) -> tuple[str | None, float | None, bool]:
    """Backwards-compatible key estimator using the ensemble key profile."""
    key, conf, amb, _cands = estimate_key_ensemble(chroma)
    return key, conf, amb


def _subbeat_meter_candidates(
    onset_env: np.ndarray,
    beats: list[float],
    sr: int = SR,
    hop_length: int = HOP,
) -> list[dict[str, Any]]:
    """Score compound (6/8, 9/8, 12/8, 3/8) and asymmetric (5/8, 7/8) meters.

    Samples onset strength on an interpolated eighth-note grid (2 subdivisions
    per tracked quarter pulse, OR direct eighth-note spacing when tracked pulses
    are fast) and correlates against canonical accent templates with all phase
    rotations.
    """
    if len(beats) < 6 or len(onset_env) < 16:
        return []
    ibi = float(np.median(np.diff(np.asarray(beats, dtype=np.float64))))
    if ibi <= 0.12 or ibi >= 2.0:
        return []

    # Sample half-beat (eighth-note) points across the beat sequence.
    half_times = np.interp(np.arange(0, len(beats) - 1 + 0.01, 0.5), np.arange(len(beats)), beats)
    idx = np.clip((half_times * sr / hop_length).astype(int), 0, len(onset_env) - 1)
    strengths = np.array([float(np.max(onset_env[max(0, i - 1): i + 2])) for i in idx], dtype=np.float64)
    if len(strengths) < 12 or float(np.std(strengths)) < 1e-6:
        return []
    norm = (strengths - float(np.mean(strengths))) / (float(np.std(strengths)) + 1e-9)

    results: list[dict[str, Any]] = []
    # Also evaluate simple meters (2/4, 3/4, 4/4) on the same normalized scale so
    # 3/4 vs 6/8 and 4/4 vs 12/8 compete head-to-head fairly!
    all_specs: list[tuple[str, tuple[float, ...], str]] = [
        ("2/4", (1.0, 0.0, 0.35, 0.0), "2"),
        ("3/4", (1.0, 0.0, 0.30, 0.0, 0.30, 0.0), "3"),
        ("4/4", (1.0, 0.0, 0.25, 0.0, 0.60, 0.0, 0.25, 0.0), "4"),
    ]
    for m_name, (tpl, grp) in _METER_SUBBEAT_TEMPLATES.items():
        all_specs.append((m_name, tpl, grp))
        for alt_tpl, alt_grp in _ALT_GROUPINGS.get(m_name, []):
            all_specs.append((m_name, alt_tpl, alt_grp))

    best_by_meter: dict[str, dict[str, Any]] = {}
    for m_name, tpl, grp in all_specs:
        period = len(tpl)
        if len(norm) < period * 2:
            continue
        t_arr = np.asarray(tpl, dtype=np.float64)
        t_arr = t_arr - float(np.mean(t_arr))
        t_std = float(np.std(t_arr))
        if t_std < 1e-9:
            continue
        best_corr = -1.0
        best_phase = 0
        for phase in range(period):
            tiled = np.tile(np.roll(t_arr, phase), int(np.ceil(len(norm) / period)))[: len(norm)]
            c = float(np.corrcoef(norm, tiled)[0, 1])
            if np.isfinite(c) and c > best_corr:
                best_corr = c
                best_phase = phase
        # Mild simplicity prior so 4/4 doesn't lose to 12/8 or 3/4 to 6/8 on ties.
        if m_name in ("3/4", "4/4"):
            adj = best_corr + 0.04
        elif m_name in ("2/4", "6/8"):
            adj = best_corr + 0.02
        else:
            adj = best_corr
        cand = {
            "meter": m_name,
            "grouping": grp,
            "score": round(float(adj), 4),
            "correlation": round(float(best_corr), 4),
            "phase_subbeats": best_phase,
            "compound": is_compound_meter(m_name),
            "asymmetric": m_name in ASYMMETRIC_GROUPS,
        }
        prev = best_by_meter.get(m_name)
        if prev is None or cand["score"] > prev["score"]:
            best_by_meter[m_name] = cand

    results = sorted(best_by_meter.values(), key=lambda x: -x["score"])
    return results


def estimate_meter_candidates(
    onset_env: np.ndarray,
    beats: list[float],
    sr: int = SR,
    hop_length: int = HOP,
) -> tuple[str, float | None, bool, str | None, list[dict[str, Any]]]:
    """Classify meter across simple (2/4, 3/4, 4/4), compound (6/8, 9/8, 12/8, 3/8)
    and asymmetric (5/8, 7/8) meters with honest ambiguity detection.
    """
    if len(beats) < 8 or len(onset_env) < 16:
        return "4/4", None, True, None, []

    # 1. Classic beat-level accent contrast (very crisp for clear 3/4 vs 4/4).
    frame_idx = np.clip((np.array(beats) * sr / hop_length).astype(int), 0, len(onset_env) - 1)
    strengths = np.array(
        [float(np.max(onset_env[max(0, i - 2): i + 3])) for i in frame_idx], dtype=float
    )
    if np.std(strengths) < 1e-6:
        return "4/4", None, True, None, []

    beat_effects: dict[str, float] = {}
    for m_name, period in (("2/4", 2), ("3/4", 3), ("4/4", 4), ("5/4", 5), ("7/4", 7)):
        if len(strengths) < period * 2:
            continue
        best_eff = -np.inf
        for phase in range(period):
            on = strengths[phase::period]
            off = np.concatenate([strengths[p::period] for p in range(period) if p != phase])
            if len(on) == 0 or len(off) == 0:
                continue
            eff = float((on.mean() - off.mean()) / (np.std(strengths) + 1e-9))
            best_eff = max(best_eff, eff)
        beat_effects[m_name] = best_eff

    # 2. Sub-beat (eighth-note) template correlation for compound & asymmetric meters.
    sub_cands = _subbeat_meter_candidates(onset_env, beats, sr, hop_length)

    # Decide if a clear beat-level 3/4 or 4/4 wins decisively.
    e3 = beat_effects.get("3/4", -np.inf)
    e4 = beat_effects.get("4/4", -np.inf)
    best_34 = "3/4" if e3 >= e4 else "4/4"
    best_eff = max(e3, e4)
    margin_34 = abs(e3 - e4) if np.isfinite(e3) and np.isfinite(e4) else 0.0

    # Check if a compound or asymmetric meter strongly beats simple 3/4 & 4/4.
    if sub_cands:
        top_sub = sub_cands[0]
        simple_top_corr = max(
            (c["correlation"] for c in sub_cands if c["meter"] in ("2/4", "3/4", "4/4")),
            default=-1.0,
        )
        if (
            top_sub["meter"] not in ("2/4", "3/4", "4/4")
            and len(beats) >= 10
            and top_sub["correlation"] >= 0.48
            and (top_sub["correlation"] - simple_top_corr) >= 0.12
        ):
            runner_up = sub_cands[1]["score"] if len(sub_cands) > 1 else -1.0
            conf = round(float(max(0.0, min(1.0, top_sub["correlation"]))), 4)
            amb = (top_sub["score"] - runner_up) < 0.06
            return top_sub["meter"], conf, amb, top_sub["grouping"], sub_cands[:5]

    if np.isfinite(best_eff) and best_eff >= 0.80 and margin_34 >= 0.35:
        conf = round(float(max(0.0, min(1.0, best_eff / 2.0, margin_34))), 4)
        grp = "3" if best_34 == "3/4" else "4"
        return best_34, conf, False, grp, sub_cands[:5]

    # Check if a 5/4 or 7/4 beat-level asymmetric meter is strongly isolated
    # (require enough beats so short 4-bar phrases never falsely trigger odd meters).
    if len(beats) >= 18:
        for asym_m in ("5/4", "7/4"):
            ea = beat_effects.get(asym_m, -np.inf)
            if np.isfinite(ea) and ea >= 1.35 and (ea - best_eff) >= 0.45:
                conf = round(float(max(0.0, min(1.0, ea / 2.0))), 4)
                return asym_m, conf, False, asym_m.split("/")[0], sub_cands[:5]

    conf = round(float(max(0.0, min(1.0, best_eff / 2.0, margin_34))), 4) if np.isfinite(best_eff) else None
    return "4/4", conf, True, None, sub_cands[:5]


def _estimate_meter(onset_env: np.ndarray, beats: list[float], sr: int = SR) -> tuple[str, float | None, bool]:
    """Backwards-compatible wrapper returning ``(meter, confidence, ambiguous)``."""
    meter, conf, amb, _grp, _cands = estimate_meter_candidates(onset_env, beats, sr)
    return meter, conf, amb


def analyze_timing(
    wav_path: str | Path | None,
    duration_sec: float | None = None,
    *,
    meter_hint: str | None = None,
    key_hint: str | None = None,
    events: list[NoteEvent] | None = None,
) -> BeatGrid:
    """Estimate tempo map, beats, downbeats, meter and key from audio.

    ``meter_hint`` and ``key_hint`` are user assumptions supplied before
    analysis. They are validated against the supported values, then override
    the audio estimate and clear the ambiguity flag. Beat tracking still runs
    so tempo and measure positions come from the recording.
    """
    meter_hint = meter_hint if meter_hint in SUPPORTED_METERS else None
    key_hint = key_hint if key_hint in SUPPORTED_KEYS else None
    hints_used = [name for name, value in (("meter", meter_hint), ("key", key_hint)) if value]
    hint_note = f" User hints applied before analysis: {', '.join(hints_used)}." if hints_used else ""

    if wav_path is None:
        return BeatGrid(
            method="none", bpm=None, beats=[],
            meter=meter_hint or "4/4", meter_confidence=1.0 if meter_hint else None,
            meter_ambiguous=meter_hint is None,
            key=key_hint, key_confidence=1.0 if key_hint else None,
            key_ambiguous=key_hint is None, tempo_stability="unknown",
            note="No audio available for timing analysis." + hint_note,
        )
    import librosa

    try:
        y, sr = librosa.load(str(wav_path), sr=SR, mono=True)
    except Exception as exc:
        return BeatGrid(
            method="failed", bpm=None, beats=[],
            meter=meter_hint or "4/4", meter_confidence=1.0 if meter_hint else None,
            meter_ambiguous=meter_hint is None,
            key=key_hint, key_confidence=1.0 if key_hint else None,
            key_ambiguous=key_hint is None, tempo_stability="unknown",
            note=f"Timing analysis could not load audio: {exc}" + hint_note,
        )
    dur = float(len(y) / sr) if duration_sec is None else duration_sec
    onset_env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=HOP)

    bpm: float | None = None
    beats: list[float] = []
    method = "librosa_dynamic_beat"
    try:
        tempo, beat_frames = librosa.beat.beat_track(onset_envelope=onset_env, sr=sr, hop_length=HOP)
        tempo_val = float(np.atleast_1d(tempo)[0])
        beats = [float(b) for b in librosa.frames_to_time(beat_frames, sr=sr, hop_length=HOP)]
        if 30.0 <= tempo_val <= 300.0:
            bpm = round(tempo_val, 2)
        if len(beats) < 2:
            beats = []
    except Exception:
        beats = []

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
        beats = refine_beats(beats, onset_env, events=events, sr=sr, hop_length=HOP)
        ibi = np.diff(np.array(beats))
        tempo_cv = float(np.std(ibi) / (np.mean(ibi) + 1e-9)) if len(ibi) >= 2 else None
        if tempo_cv is None:
            stability = "unknown"
        elif tempo_cv < 0.04:
            stability = "steady"
        else:
            stability = "variable"
        # Keep bpm consistent with the actual inter-beat spacing of ``beats``
        # (autocorrelation tempo can be an octave or histogram artifact away).
        tracked_pulse_bpm = float(60.0 / np.median(ibi)) if len(ibi) and np.median(ibi) > 0 else (bpm or 120.0)
    # After meter selection below, bpm is normalized to quarter-note BPM.

    meter_grouping: str | None = None
    meter_candidates: list[dict[str, Any]] = []
    if meter_hint:
        meter, meter_conf, meter_ambiguous = meter_hint, 1.0, False
    else:
        meter, meter_conf, meter_ambiguous, meter_grouping, meter_candidates = estimate_meter_candidates(
            onset_env, beats, sr
        )

    bass = bass_meter(events, beats) if events and not meter_hint and meter_ambiguous else None
    phase = 0
    if bass:
        meter, phase = bass
        meter_conf, meter_ambiguous = None, False
        hint_note += " Recurring low-note attacks supplied the meter and downbeat."
        beat_unit_q = 1.0
    else:
        # User-supplied meter hints use the classic quarter-unit beat map
        # (1 tracked beat = 1 quarter); auto-detected compound meters may map a
        # dotted-quarter pulse to 1.5 quarters when pulse rate warrants it.
        beat_unit_q = 1.0 if meter_hint else (_beat_unit_for_meter(meter, tracked_pulse_bpm) if beats else 1.0)
        if not meter_hint and not meter_ambiguous:
            period_q = meter_quarters(meter) / beat_unit_q
            if abs(period_q - round(period_q)) < 1e-3 and int(round(period_q)) >= 2:
                period = int(round(period_q))
                frame_idx = np.clip((np.array(beats) * sr / HOP).astype(int), 0, len(onset_env) - 1)
                strengths = np.array([float(np.max(onset_env[max(0, i - 2): i + 3])) for i in frame_idx])
                phase = int(np.argmax([strengths[p::period].mean() if len(strengths[p::period]) else 0 for p in range(period)]))
    downbeats = bar_starts(beats, meter, phase, beat_unit_q=beat_unit_q)
    if method != "constant_fallback" and len(ibi) > 0 and float(np.median(ibi)) > 0:
        bpm = round(float(60.0 / np.median(ibi)) * beat_unit_q, 2)
        if method == "librosa_dynamic_beat" and beat_unit_q != 1.0:
            hint_note += f" Quarter-note tempo {bpm:.2f} BPM from tracked pulse ({beat_unit_q:g} quarter notes per tracked beat)."
    if bpm is None:
        bpm = 120.0

    key, key_conf, key_ambiguous = key_hint, (1.0 if key_hint else None), (key_hint is None)
    key_candidates: list[dict[str, Any]] = []
    if key_hint is None and np.any(y):
        try:
            # Harmonic component suppresses percussive noise for cleaner chroma.
            try:
                y_harm = librosa.effects.harmonic(y)
            except Exception:
                y_harm = y
            chroma = librosa.feature.chroma_cqt(y=y_harm, sr=sr).mean(axis=1)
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
