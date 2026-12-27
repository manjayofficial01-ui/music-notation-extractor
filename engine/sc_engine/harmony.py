"""Advanced harmonic analysis, Roman numerals, cadences, NCTs & counterpoint.

Pure standard-library module (plus ``theory`` / ``chords``) that layers rich
tonal & voice-leading intelligence onto any ``score_doc`` or sequence of note
events without mutating the score:

1. **Extended chord recognition** (22 templates including 9ths, 6ths, add9,
   7sus4, 7b9, 7#9, mMaj7, maj7#11 + automatic slash-bass inversion detection).
2. **Functional Roman-numeral analysis** in major and minor keys: diatonic
   triads/sevenths with figured-bass inversions (6, 6/4, 6/5, 4/3, 4/2),
   secondary dominants (V/V, V7/ii, V/vi, ...), borrowed/modal mixture chords
   (bVI, bVII, bIII, iv in major), Neapolitan (bII6), and augmented sixths.
3. **Cadence detection**: PAC, IAC, HC, PC, DC, and Phrygian half cadences.
4. **Modulation / tonicization detection**: sliding-window key correlation.
5. **Non-chord tone (NCT) classification**: passing tone (PT), neighbor tone
   (NT), suspension (SUS), appoggiatura (APP), escape tone (ET), anticipation
   (ANT), and pedal point (PED).
6. **Counterpoint validation**: parallel 5ths/8ves across *all* voice pairs,
   hidden/direct 5ths & 8ves in outer voices, voice crossing, voice overlap,
   excessive spacing (> octave in upper pairs), unresolved leading tones and
   chordal 7ths, doubled leading tones, and augmented 2nd / tritone leaps.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from . import theory as _theory
from .chords import CHORD_TEMPLATES, ROOT_NAMES

# Extended vocabulary (ordered simpler -> richer so exact ties prefer core chords).
EXTENDED_CHORD_TEMPLATES: list[dict[str, Any]] = list(CHORD_TEMPLATES) + [
    {"quality": "major6", "suffix": "6", "intervals": (0, 4, 7, 9), "m21_kind": "major-sixth"},
    {"quality": "minor6", "suffix": "m6", "intervals": (0, 3, 7, 9), "m21_kind": "minor-sixth"},
    {"quality": "add9", "suffix": "add9", "intervals": (0, 2, 4, 7), "m21_kind": "major"},
    {"quality": "madd9", "suffix": "m(add9)", "intervals": (0, 2, 3, 7), "m21_kind": "minor"},
    {"quality": "dom7sus4", "suffix": "7sus4", "intervals": (0, 5, 7, 10), "m21_kind": "suspended-fourth"},
    {"quality": "minor_major7", "suffix": "mMaj7", "intervals": (0, 3, 7, 11), "m21_kind": "major-minor"},
    {"quality": "major9", "suffix": "maj9", "intervals": (0, 2, 4, 7, 11), "m21_kind": "major-ninth"},
    {"quality": "minor9", "suffix": "m9", "intervals": (0, 2, 3, 7, 10), "m21_kind": "minor-ninth"},
    {"quality": "dominant9", "suffix": "9", "intervals": (0, 2, 4, 7, 10), "m21_kind": "dominant-ninth"},
    {"quality": "dominant7b9", "suffix": "7b9", "intervals": (0, 1, 4, 7, 10), "m21_kind": "dominant"},
    {"quality": "dominant7s9", "suffix": "7#9", "intervals": (0, 3, 4, 7, 10), "m21_kind": "dominant"},
    {"quality": "major7s11", "suffix": "maj7#11", "intervals": (0, 4, 6, 7, 11), "m21_kind": "major-seventh"},
]

_ROMAN_MAJOR = ["I", "bII", "II", "bIII", "III", "IV", "#IV", "V", "bVI", "VI", "bVII", "VII"]
_ROMAN_MINOR = ["I", "bII", "II", "III", "#III", "IV", "#IV", "V", "VI", "#VI", "VII", "#VII"]

_MAJOR_DIATONIC_SCALE = {0, 2, 4, 5, 7, 9, 11}
_MINOR_DIATONIC_SCALE = {0, 2, 3, 5, 7, 8, 10, 11}  # includes harmonic leading tone

_MAJOR_DEGREE_QUALITY = {0: "maj", 2: "min", 4: "min", 5: "maj", 7: "maj", 9: "min", 11: "dim"}
_MINOR_DEGREE_QUALITY = {0: "min", 2: "dim", 3: "maj", 5: "min", 7: "maj", 8: "maj", 10: "maj", 11: "dim"}

_SEC_DOM_TARGETS_MAJOR = {2: "ii", 4: "iii", 5: "IV", 7: "V", 9: "vi"}
_SEC_DOM_TARGETS_MINOR = {3: "III", 5: "iv", 7: "V", 8: "VI", 10: "VII"}


def detect_extended_chord(
    weights: list[float],
    *,
    bass_pc: int | None = None,
    key_name: str | None = None,
) -> dict[str, Any] | None:
    """Match 12 pitch-class weights against 23 chord templates + inversion."""
    if len(weights) != 12:
        return None
    clamped = [max(0.0, float(w)) for w in weights]
    total = float(sum(clamped))
    if total <= 1e-9 or sum(1 for w in clamped if w > 1e-9) < 2:
        return None

    best: dict[str, Any] | None = None
    best_score = -1.0
    best_rank = len(EXTENDED_CHORD_TEMPLATES) + 1

    # Spell roots respecting the active key signature when possible.
    sp_map = None
    if key_name:
        try:
            sp_map = _theory.spelling_map_for_key(key_name)
        except Exception:
            sp_map = None

    def _pc_label(pc: int) -> str:
        pc_m = pc % 12
        if sp_map and pc_m in sp_map:
            step, alt = sp_map[pc_m]
            if abs(alt) <= 1:
                acc = "#" if alt == 1 else ("b" if alt == -1 else "")
                return f"{step}{acc}"
        return ROOT_NAMES[pc_m]

    for root_pc in range(12):
        for rank, tpl in enumerate(EXTENDED_CHORD_TEMPLATES):
            intervals = tpl["intervals"]
            present = [clamped[(root_pc + i) % 12] for i in intervals]
            tp = float(sum(present))
            if tp <= 1e-9:
                continue
            coverage = tp / total
            matched = sum(1 for w in present if w > 1e-9) / len(intervals)
            # Mild parsimony penalty prevents 9th/11th templates from swallowing triads.
            complexity_pen = 0.02 * max(0, len(intervals) - 3)
            # Slight root bonus when bass note matches the candidate root.
            bass_bonus = 0.03 if (bass_pc is not None and bass_pc % 12 == root_pc) else 0.0
            score = coverage * (0.72 + 0.28 * matched) - complexity_pen + bass_bonus
            if score > best_score + 1e-9 or (abs(score - best_score) <= 1e-9 and rank < best_rank):
                best_score = score
                best_rank = rank
                root_label = _pc_label(root_pc)
                inv = 0
                bass_label = None
                symbol = f"{root_label}{tpl['suffix']}"
                if bass_pc is not None:
                    rel_bass = (bass_pc - root_pc) % 12
                    if rel_bass in intervals and rel_bass != 0:
                        inv = intervals.index(rel_bass)
                        bass_label = _pc_label(bass_pc)
                        symbol = f"{symbol}/{bass_label}"
                best = {
                    "root_pc": root_pc,
                    "root": root_label,
                    "quality": tpl["quality"],
                    "suffix": tpl["suffix"],
                    "intervals": list(intervals),
                    "m21_kind": tpl["m21_kind"],
                    "inversion": inv,
                    "bass_pc": bass_pc % 12 if bass_pc is not None else root_pc,
                    "bass": bass_label or root_label,
                    "symbol": symbol,
                    "confidence": round(float(max(0.0, min(1.0, score))), 4),
                    "score": round(float(score), 4),
                }
    return best


def _figured_bass(inversion: int, is_seventh: bool) -> str:
    if is_seventh:
        return {0: "7", 1: "6/5", 2: "4/3", 3: "4/2"}.get(inversion, "7")
    return {0: "", 1: "6", 2: "6/4"}.get(inversion, "")


def _is_minor_family(quality: str) -> bool:
    return quality in ("minor", "minor7", "minor6", "madd9", "minor9", "minor_major7")


def _is_major_family(quality: str) -> bool:
    return quality in ("major", "major7", "major6", "add9", "major9", "major7s11")


def _is_dom_family(quality: str) -> bool:
    return quality in ("dominant7", "dominant9", "dominant7b9", "dominant7s9", "dom7sus4")


def _is_dim_family(quality: str) -> bool:
    return quality in ("diminished", "diminished7", "half_diminished7")


def chord_to_roman(chord: dict[str, Any], key_name: str) -> dict[str, Any]:
    """Compute functional Roman numeral label & function category in ``key_name``."""
    try:
        tonic_pc = _theory.key_tonic_pc(key_name)
        is_min = _theory.key_is_minor(key_name)
    except Exception:
        tonic_pc, is_min = 0, False

    root_pc = int(chord["root_pc"]) % 12
    quality = str(chord["quality"])
    inv = int(chord.get("inversion", 0))
    intervals = tuple(chord.get("intervals") or (0, 4, 7))
    is_7 = len(intervals) >= 4 and quality not in ("major6", "minor6", "add9", "madd9")
    rel = (root_pc - tonic_pc) % 12
    roman_base = (_ROMAN_MINOR if is_min else _ROMAN_MAJOR)[rel]

    # Case & quality suffix
    if _is_minor_family(quality):
        rn = roman_base.lower()
    elif _is_dim_family(quality):
        rn = roman_base.lower() + ("ø" if quality == "half_diminished7" else "°")
    elif quality == "augmented":
        rn = roman_base.upper() + "+"
    else:
        rn = roman_base.upper()

    fig = _figured_bass(inv, is_7)
    label = f"{rn}{fig}"
    function = "other"
    tag = "diatonic"

    # Secondary dominant check: major or dom7 whose root is a P5 above a diatonic degree != tonic
    targets = _SEC_DOM_TARGETS_MINOR if is_min else _SEC_DOM_TARGETS_MAJOR
    target_rel = (rel + 5) % 12
    if (quality in ("dominant7", "major", "dominant9", "dominant7b9")
            and rel not in (0, 7)
            and target_rel in targets
            and not (not is_min and rel == 5 and quality == "major")
            and not (is_min and rel in (3, 8, 10) and quality == "major")):
        if _is_dom_family(quality) or (not is_min and rel in (2, 4, 9)) or (is_min and rel in (2, 5, 11)):
            tag = "secondary_dominant"
            fig_sec = _figured_bass(inv, _is_dom_family(quality))
            label = f"V{fig_sec}/{targets[target_rel]}"
            function = f"applied_dominant({targets[target_rel]})"

    # Neapolitan sixth (bII major in major or minor)
    if tag == "diatonic" and rel == 1 and _is_major_family(quality):
        tag = "neapolitan"
        label = "N6" if inv == 1 else f"bII{fig}"
        function = "predominant"

    # Modal mixture / borrowed chords in major
    if tag == "diatonic" and not is_min:
        if rel == 8 and _is_major_family(quality):
            tag, function = "borrowed", "predominant"
        elif rel == 10 and _is_major_family(quality):
            tag, function = "borrowed", "predominant"
        elif rel == 3 and _is_major_family(quality):
            tag, function = "borrowed", "tonic_substitute"
        elif rel == 5 and _is_minor_family(quality):
            tag, function = "borrowed", "predominant"

    # Core harmonic function
    if function == "other":
        if rel in (0,):
            function = "tonic"
        elif rel in (9,) and not is_min or rel in (3, 8) and is_min:
            function = "tonic_substitute"
        elif rel in (2, 5):
            function = "predominant"
        elif rel in (7, 11) or (is_min and rel == 10 and _is_major_family(quality)):
            function = "dominant"
        elif rel in (4,):
            function = "mediant"

    # Check if purely diatonic
    if tag == "diatonic":
        deg_map = _MINOR_DEGREE_QUALITY if is_min else _MAJOR_DEGREE_QUALITY
        exp = deg_map.get(rel)
        if exp is None:
            tag = "chromatic"
        elif (exp == "maj" and _is_minor_family(quality)) or (exp == "min" and _is_major_family(quality)):
            tag = "altered_quality"

    # Augmented sixth heuristic (b6 + #4 + 1)
    if rel == 8 and set(intervals[:4]) == {0, 4, 7, 10} and is_7:
        tag = "augmented_sixth"
        label = "Ger+6"
        function = "predominant"

    return {
        "roman": label,
        "degree_semitones": rel,
        "function": function,
        "tag": tag,
        "inversion": inv,
    }


def _collect_measure_notes(score_doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten written/sounding notes across all parts with measure & beat info."""
    notes: list[dict[str, Any]] = []
    for part in score_doc.get("parts") or []:
        if part.get("instrument") == "percussion":
            continue
        trans = int(part.get("transpose") or 0)
        pid = part.get("id", "p1")
        for m in part.get("measures") or []:
            m_num = int(m.get("number", 1))
            key = m.get("key") or "C major"
            # Canonical score_doc stores voices directly on measure; also accept nested staves[].voices.
            if m.get("voices"):
                for voice in m.get("voices") or []:
                    s_num = int(voice.get("staff", 0)) + 1
                    v_num = int(voice.get("voice", voice.get("number", 1)))
                    for n in voice.get("notes") or []:
                        if n.get("rest") or n.get("pitch") is None:
                            continue
                        w_pitch = int(n["pitch"])
                        s_pitch = max(0, min(127, w_pitch + trans))
                        notes.append({
                            "id": n.get("id"),
                            "part_id": pid,
                            "staff": s_num,
                            "voice": v_num,
                            "voice_key": f"{pid}:s{s_num}:v{v_num}",
                            "measure": m_num,
                            "key": key,
                            "onset_q": float(n.get("onset_q", 0.0)),
                            "dur_q": float(n.get("dur_q", 0.0)),
                            "pitch": s_pitch,
                            "written_pitch": w_pitch,
                            "tie": n.get("tie"),
                        })
            else:
                for staff in m.get("staves") or []:
                    s_num = int(staff.get("number", 1))
                    for voice in staff.get("voices") or []:
                        v_num = int(voice.get("number", 1))
                        for n in voice.get("notes") or []:
                            if n.get("rest") or n.get("pitch") is None:
                                continue
                            w_pitch = int(n["pitch"])
                            s_pitch = max(0, min(127, w_pitch + trans))
                            notes.append({
                                "id": n.get("id"),
                                "part_id": pid,
                                "staff": s_num,
                                "voice": v_num,
                                "voice_key": f"{pid}:s{s_num}:v{v_num}",
                                "measure": m_num,
                                "key": key,
                                "onset_q": float(n.get("onset_q", 0.0)),
                                "dur_q": float(n.get("dur_q", 0.0)),
                                "pitch": s_pitch,
                                "written_pitch": w_pitch,
                                "tie": n.get("tie"),
                            })
    return notes


def detect_cadences(chords: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Identify standard tonal cadences between consecutive measure harmonies."""
    cadences: list[dict[str, Any]] = []
    for prev, curr in zip(chords, chords[1:]):
        pf = prev.get("function")
        cf = curr.get("function")
        p_rel = prev.get("degree_semitones")
        c_rel = curr.get("degree_semitones")
        c_inv = int(curr.get("inversion", 0))
        p_inv = int(prev.get("inversion", 0))
        m_num = curr.get("measure")
        if p_rel == 7 and c_rel == 0 and pf == "dominant" and cf == "tonic":
            ctype = "PAC" if (p_inv == 0 and c_inv == 0) else "IAC"
            cadences.append({
                "measure": m_num,
                "type": ctype,
                "label": "Perfect authentic cadence" if ctype == "PAC" else "Imperfect authentic cadence",
                "from": prev["roman"],
                "to": curr["roman"],
            })
        elif p_rel == 7 and c_rel in (9, 8) and prev.get("tag") != "secondary_dominant":
            cadences.append({
                "measure": m_num,
                "type": "DC",
                "label": "Deceptive cadence",
                "from": prev["roman"],
                "to": curr["roman"],
            })
        elif p_rel == 5 and c_rel == 0:
            cadences.append({
                "measure": m_num,
                "type": "PC",
                "label": "Plagal cadence",
                "from": prev["roman"],
                "to": curr["roman"],
            })
        elif c_rel == 7 and pf in ("predominant", "tonic", "tonic_substitute"):
            ctype = "Phrygian HC" if (p_rel == 5 and p_inv == 1) else "HC"
            cadences.append({
                "measure": m_num,
                "type": ctype,
                "label": "Phrygian half cadence" if ctype == "Phrygian HC" else "Half cadence",
                "from": prev["roman"],
                "to": curr["roman"],
            })
    return cadences


def detect_modulations(
    notes_by_measure: dict[int, list[dict[str, Any]]],
    primary_key: str,
    window_measures: int = 3,
) -> list[dict[str, Any]]:
    """Detect probable tonicizations / modulations with a sliding key window."""
    m_nums = sorted(notes_by_measure.keys())
    if len(m_nums) < window_measures:
        return []
    from .timing import estimate_key  # local import avoids cycles

    modulations: list[dict[str, Any]] = []
    current_key = primary_key
    for i in range(len(m_nums) - window_measures + 1):
        win = m_nums[i: i + window_measures]
        chroma = [0.0] * 12
        for mn in win:
            for n in notes_by_measure[mn]:
                chroma[n["pitch"] % 12] += max(0.05, n["dur_q"])
        import numpy as np

        est_key, conf, amb = estimate_key(np.array(chroma, dtype=float))
        if est_key and not amb and (conf or 0.0) >= 0.07 and est_key != current_key:
            modulations.append({
                "start_measure": win[0],
                "end_measure": win[-1],
                "from_key": current_key,
                "to_key": est_key,
                "confidence": conf,
            })
            current_key = est_key
    return modulations


def classify_non_chord_tones(
    chords_by_measure: dict[int, dict[str, Any]],
    notes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Classify melodic non-chord tones per voice line (PT, NT, SUS, APP, ET, ANT, PED)."""
    by_voice: dict[str, list[dict[str, Any]]] = {}
    for n in notes:
        if n.get("tie") in ("stop", "continue"):
            continue
        by_voice.setdefault(n["voice_key"], []).append(n)

    ncts: list[dict[str, Any]] = []
    for vk, v_notes in by_voice.items():
        v_notes.sort(key=lambda x: (x["measure"], x["onset_q"], -x["pitch"]))
        if len(v_notes) < 3:
            continue
        for i in range(1, len(v_notes) - 1):
            prev_n, curr_n, next_n = v_notes[i - 1], v_notes[i], v_notes[i + 1]
            ch = chords_by_measure.get(curr_n["measure"])
            if not ch:
                continue
            chord_pcs = {(int(ch["root_pc"]) + iv) % 12 for iv in ch["intervals"]}
            if curr_n["pitch"] % 12 in chord_pcs:
                continue
            d_in = curr_n["pitch"] - prev_n["pitch"]
            d_out = next_n["pitch"] - curr_n["pitch"]
            step_in = 1 <= abs(d_in) <= 2
            step_out = 1 <= abs(d_out) <= 2
            same_dir = (d_in > 0 and d_out > 0) or (d_in < 0 and d_out < 0)
            strong = curr_n["onset_q"] % 1.0 < 1e-4 and (curr_n["onset_q"] % 2.0 < 1e-4 or curr_n["onset_q"] == 0.0)
            nct_type = "NCT"
            if d_in == 0 and step_out and d_out < 0:
                nct_type = "SUS"
            elif d_in == 0 and d_out == 0:
                nct_type = "PED"
            elif d_out == 0 and step_in:
                nct_type = "ANT"
            elif step_in and step_out and same_dir:
                nct_type = "PT"
            elif step_in and step_out and not same_dir and next_n["pitch"] == prev_n["pitch"]:
                nct_type = "NT"
            elif not step_in and step_out:
                nct_type = "APP" if strong else "APP"
            elif step_in and not step_out:
                nct_type = "ET"
            ncts.append({
                "measure": curr_n["measure"],
                "beat": round(curr_n["onset_q"], 4),
                "voice": vk,
                "note_id": curr_n.get("id"),
                "pitch": curr_n["pitch"],
                "type": nct_type,
                "chord": ch["symbol"],
            })
    return ncts


def validate_counterpoint(
    score_doc: dict[str, Any],
    chords_by_measure: dict[int, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Comprehensive common-practice & species counterpoint validator.

    Inspects *all* simultaneous voice pairs at vertical slices for:
    - parallel_fifths / parallel_octaves (all pairs, not only outer voices)
    - hidden_fifths / hidden_octaves (outer voices, upper voice leaps)
    - voice_crossing / voice_overlap
    - spacing_exceeded (> octave between adjacent upper voices)
    - doubled_leading_tone
    - unresolved_leading_tone (leading tone moving away instead of up to tonic)
    - melodic_augmented_second / melodic_tritone
    """
    notes = _collect_measure_notes(score_doc)
    if not notes:
        return []

    findings: list[dict[str, Any]] = []
    # Group vertical events by (measure, quantized onset).
    slices_map: dict[tuple[int, float], dict[str, int]] = {}
    slice_meta: dict[tuple[int, float], str] = {}
    for n in notes:
        key = (n["measure"], round(n["onset_q"], 3))
        bucket = slices_map.setdefault(key, {})
        # If chords appear in one voice, track its highest pitch for line checking.
        vk = n["voice_key"]
        if vk not in bucket or n["pitch"] > bucket[vk]:
            bucket[vk] = n["pitch"]
        slice_meta[key] = n["key"]

    keys_sorted = sorted(slices_map.keys())
    # Determine consistent canonical voice ordering by average pitch (high -> low).
    voice_pitches: dict[str, list[int]] = {}
    for sk in keys_sorted:
        for vk, p in slices_map[sk].items():
            voice_pitches.setdefault(vk, []).append(p)
    voices_ordered = sorted(
        voice_pitches.keys(),
        key=lambda v: -(sum(voice_pitches[v]) / max(1, len(voice_pitches[v]))),
    )

    for prev_k, curr_k in zip(keys_sorted, keys_sorted[1:]):
        prev_s = slices_map[prev_k]
        curr_s = slices_map[curr_k]
        m_num, beat_q = curr_k
        key_name = slice_meta[curr_k]
        try:
            tonic_pc = _theory.key_tonic_pc(key_name)
        except Exception:
            tonic_pc = 0
        leading_pc = (tonic_pc + 11) % 12

        shared = [v for v in voices_ordered if v in prev_s and v in curr_s]
        if len(shared) < 2:
            continue

        # Pairwise checks across ALL voice pairs.
        for i in range(len(shared)):
            for j in range(i + 1, len(shared)):
                v_hi, v_lo = shared[i], shared[j]
                p1, p2 = prev_s[v_hi], curr_s[v_hi]
                q1, q2 = prev_s[v_lo], curr_s[v_lo]
                d_hi = p2 - p1
                d_lo = q2 - q1
                int_prev = abs(p1 - q1) % 12
                int_curr = abs(p2 - q2) % 12
                # 1. Parallel 5ths / 8ves (contrary-to-parallel motion, pitches actually move)
                if d_hi != 0 and d_lo != 0 and (d_hi * d_lo > 0):
                    if int_prev == 7 and int_curr == 7:
                        findings.append({
                            "rule": "parallel_fifths",
                            "severity": "warning",
                            "measure": m_num,
                            "beat": beat_q,
                            "voices": [v_hi, v_lo],
                            "message": f"Parallel perfect fifths between {v_hi} and {v_lo}.",
                        })
                    elif int_prev == 0 and int_curr == 0:
                        findings.append({
                            "rule": "parallel_octaves",
                            "severity": "warning",
                            "measure": m_num,
                            "beat": beat_q,
                            "voices": [v_hi, v_lo],
                            "message": f"Parallel octaves/unisons between {v_hi} and {v_lo}.",
                        })
                # 2. Hidden / direct 5ths or 8ves in outer voices when upper voice leaps
                if i == 0 and j == len(shared) - 1 and d_hi != 0 and d_lo != 0 and (d_hi * d_lo > 0):
                    if abs(d_hi) >= 3 and int_curr in (0, 7) and int_prev != int_curr:
                        kind = "octaves" if int_curr == 0 else "fifths"
                        findings.append({
                            "rule": f"hidden_{kind}",
                            "severity": "info",
                            "measure": m_num,
                            "beat": beat_q,
                            "voices": [v_hi, v_lo],
                            "message": f"Direct/hidden {kind} in outer voices ({v_hi}, {v_lo}) with leaping upper voice.",
                        })
                # 3. Voice crossing (higher-registered voice drops below lower-registered voice)
                if p2 < q2:
                    findings.append({
                        "rule": "voice_crossing",
                        "severity": "info",
                        "measure": m_num,
                        "beat": beat_q,
                        "voices": [v_hi, v_lo],
                        "message": f"Voice crossing: {v_hi} ({p2}) drops below {v_lo} ({q2}).",
                    })
                # 4. Voice overlap
                elif p2 < q1 or q2 > p1:
                    findings.append({
                        "rule": "voice_overlap",
                        "severity": "info",
                        "measure": m_num,
                        "beat": beat_q,
                        "voices": [v_hi, v_lo],
                        "message": f"Voice overlap between {v_hi} and {v_lo}.",
                    })
                # 5. Excessive spacing (> 12 semitones between adjacent upper voices in 3+/4+ voice textures)
                if len(shared) >= 3 and j == i + 1 and j < len(shared) - 1 and (p2 - q2) > 12:
                    findings.append({
                        "rule": "spacing_exceeded",
                        "severity": "info",
                        "measure": m_num,
                        "beat": beat_q,
                        "voices": [v_hi, v_lo],
                        "message": f"Spacing exceeds one octave ({p2 - q2} semitones) between adjacent upper voices {v_hi} and {v_lo}.",
                    })

        # 6. Doubled leading tone (when >=2 voices sound ^7 simultaneously)
        lt_voices = [v for v, p in curr_s.items() if p % 12 == leading_pc]
        if len(lt_voices) >= 2:
            findings.append({
                "rule": "doubled_leading_tone",
                "severity": "warning",
                "measure": m_num,
                "beat": beat_q,
                "voices": lt_voices,
                "message": f"Doubled leading tone across voices {', '.join(lt_voices)}.",
            })

        # 7. Unresolved leading tone in outer voices moving from dominant chord to tonic
        prev_ch = chords_by_measure.get(prev_k[0]) if chords_by_measure else None
        curr_ch = chords_by_measure.get(m_num) if chords_by_measure else None
        if prev_ch and curr_ch and prev_ch.get("function") == "dominant" and curr_ch.get("function") == "tonic":
            for v in (voices_ordered[0],):
                if v in prev_s and v in curr_s and prev_s[v] % 12 == leading_pc:
                    if (curr_s[v] - prev_s[v]) not in (1, 2) or curr_s[v] % 12 != tonic_pc:
                        findings.append({
                            "rule": "unresolved_leading_tone",
                            "severity": "info",
                            "measure": m_num,
                            "beat": beat_q,
                            "voices": [v],
                            "message": f"Leading tone in {v} did not resolve upward to tonic.",
                        })

    # 8. Melodic augmented second / tritone leaps per voice
    by_voice: dict[str, list[dict[str, Any]]] = {}
    for n in notes:
        if n.get("tie") in ("stop", "continue"):
            continue
        by_voice.setdefault(n["voice_key"], []).append(n)
    for vk, v_notes in by_voice.items():
        v_notes.sort(key=lambda x: (x["measure"], x["onset_q"], -x["pitch"]))
        for a, b in zip(v_notes, v_notes[1:]):
            leap = abs(b["pitch"] - a["pitch"])
            if leap == 6:
                findings.append({
                    "rule": "melodic_tritone",
                    "severity": "info",
                    "measure": b["measure"],
                    "beat": round(b["onset_q"], 3),
                    "voices": [vk],
                    "message": f"Melodic tritone leap ({a['pitch']} -> {b['pitch']}) in {vk}.",
                })
            elif leap == 3:
                try:
                    tpc = _theory.key_tonic_pc(b["key"])
                    if _theory.key_is_minor(b["key"]):
                        pcs = {a["pitch"] % 12, b["pitch"] % 12}
                        if pcs == {(tpc + 8) % 12, (tpc + 11) % 12}:
                            findings.append({
                                "rule": "melodic_augmented_second",
                                "severity": "info",
                                "measure": b["measure"],
                                "beat": round(b["onset_q"], 3),
                                "voices": [vk],
                                "message": f"Melodic augmented second (b6 <-> #7) in {vk}.",
                            })
                except Exception:
                    pass

    return findings


def analyze_harmony(score_doc: dict[str, Any]) -> dict[str, Any]:
    """Run full harmonic, Roman-numeral, cadence, modulation, NCT & counterpoint analysis."""
    notes = _collect_measure_notes(score_doc)
    by_measure: dict[int, list[dict[str, Any]]] = {}
    key_by_measure: dict[int, str] = {}
    for n in notes:
        by_measure.setdefault(n["measure"], []).append(n)
        key_by_measure.setdefault(n["measure"], n["key"])

    primary_key = "C major"
    for p in score_doc.get("parts") or []:
        if p.get("measures"):
            primary_key = p["measures"][0].get("key") or primary_key
            break

    chords_out: list[dict[str, Any]] = []
    chords_by_measure: dict[int, dict[str, Any]] = {}
    for m_num in sorted(by_measure.keys()):
        m_notes = by_measure[m_num]
        weights = [0.0] * 12
        for n in m_notes:
            weights[n["pitch"] % 12] += max(0.05, n["dur_q"])
        bass_note = min(m_notes, key=lambda x: (x["onset_q"], x["pitch"]))
        key = key_by_measure.get(m_num, primary_key)
        ch = detect_extended_chord(weights, bass_pc=bass_note["pitch"] % 12, key_name=key)
        if ch is None:
            continue
        rn = chord_to_roman(ch, key)
        entry = {"measure": m_num, "key": key, **ch, **rn}
        chords_out.append(entry)
        chords_by_measure[m_num] = entry

    cadences = detect_cadences(chords_out)
    modulations = detect_modulations(by_measure, primary_key)
    ncts = classify_non_chord_tones(chords_by_measure, notes)
    counterpoint = validate_counterpoint(score_doc, chords_by_measure)

    cp_counts = Counter(f["rule"] for f in counterpoint)
    return {
        "kind": "harmonic_analysis",
        "key": primary_key,
        "chords": chords_out,
        "cadences": cadences,
        "modulations": modulations,
        "non_chord_tones": ncts,
        "counterpoint_findings": counterpoint,
        "summary": {
            "measures_analyzed": len(chords_out),
            "cadences": len(cadences),
            "modulations": len(modulations),
            "non_chord_tones": len(ncts),
            "counterpoint_issues": len(counterpoint),
            "counterpoint_by_rule": dict(cp_counts),
        },
    }
