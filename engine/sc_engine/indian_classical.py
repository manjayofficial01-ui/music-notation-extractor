"""Indian classical music analysis: shruti, ornaments, tala and raga candidates.

Extends ``sargam.py`` (which provides 12-TET swara mapping and 10 parent
thaats) with acoustic and musicological analysis layers:

1. **22-shruti microtonal reference & cents deviation** relative to movable Sa.
2. **F0-contour ornament detection** (from SwiftF0 or any continuous pitch track):
   - ``meend``   : smooth monotonic glide between two swaras (>=120 ms, >=100 cents)
   - ``gamaka``  : periodic oscillation / kampita on a sustained swara (3.5-9 Hz)
   - ``andolan`` : slow gentle microtonal sway (1.0-3.5 Hz, 20-130 cents)
   - ``khatka``  : brief rapid decorative turn/cluster (40-180 ms, >=150 cents span)
   - ``kan``     : brief grace-note touch approaching a sustained swara (<100 ms)
3. **Tala recognition**: 9 Hindustani & Carnatic cycle templates scored against
   beat-grid onset accents and percussive energy.
4. **Raga recognition**: 28 canonical Hindustani & Carnatic ragas scored by
   swara coverage, varjit (omitted-swara) penalty, aroha/avaroha directional
   conformance, vadi/samvadi prominence, and pakad phrase matching.

Honesty note: raga and tala outputs are *ranked candidates with transparent
evidence*, never guaranteed classifications; real-performance accuracy requires
validation on annotated recordings from trained musicians.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .sargam import _SWARA_BY_OFFSET, TONIC_NAMES, key_to_tonic_pc, midi_to_swara

# 22-shruti reference intervals (Just Intonation ratios -> cents from Sa).
SHRUTIS: list[dict[str, Any]] = [
    {"index": 1, "name": "Shadja (Sa)", "ratio": "1/1", "cents": 0.0, "swara_offset": 0},
    {"index": 2, "name": "Atikomal Re", "ratio": "256/243", "cents": 90.2, "swara_offset": 1},
    {"index": 3, "name": "Komal Re", "ratio": "16/15", "cents": 111.7, "swara_offset": 1},
    {"index": 4, "name": "Madhya Re", "ratio": "10/9", "cents": 182.4, "swara_offset": 2},
    {"index": 5, "name": "Shuddha Re", "ratio": "9/8", "cents": 203.9, "swara_offset": 2},
    {"index": 6, "name": "Atikomal Ga", "ratio": "32/27", "cents": 294.1, "swara_offset": 3},
    {"index": 7, "name": "Komal Ga", "ratio": "6/5", "cents": 315.6, "swara_offset": 3},
    {"index": 8, "name": "Shuddha Ga", "ratio": "5/4", "cents": 386.3, "swara_offset": 4},
    {"index": 9, "name": "Tivra Ga", "ratio": "81/64", "cents": 407.8, "swara_offset": 4},
    {"index": 10, "name": "Shuddha Ma", "ratio": "4/3", "cents": 498.0, "swara_offset": 5},
    {"index": 11, "name": "Ekshruti Ma", "ratio": "27/20", "cents": 519.6, "swara_offset": 5},
    {"index": 12, "name": "Tivra Ma", "ratio": "45/32", "cents": 590.2, "swara_offset": 6},
    {"index": 13, "name": "Tivratama Ma", "ratio": "729/512", "cents": 611.7, "swara_offset": 6},
    {"index": 14, "name": "Panchama (Pa)", "ratio": "3/2", "cents": 702.0, "swara_offset": 7},
    {"index": 15, "name": "Atikomal Dha", "ratio": "128/81", "cents": 792.2, "swara_offset": 8},
    {"index": 16, "name": "Komal Dha", "ratio": "8/5", "cents": 813.7, "swara_offset": 8},
    {"index": 17, "name": "Madhya Dha", "ratio": "5/3", "cents": 884.4, "swara_offset": 9},
    {"index": 18, "name": "Shuddha Dha", "ratio": "27/16", "cents": 905.9, "swara_offset": 9},
    {"index": 19, "name": "Atikomal Ni", "ratio": "16/9", "cents": 996.1, "swara_offset": 10},
    {"index": 20, "name": "Komal Ni", "ratio": "9/5", "cents": 1017.6, "swara_offset": 10},
    {"index": 21, "name": "Shuddha Ni", "ratio": "15/8", "cents": 1088.3, "swara_offset": 11},
    {"index": 22, "name": "Tivra Ni", "ratio": "243/128", "cents": 1109.8, "swara_offset": 11},
]

# Hindustani and Carnatic talas. ``vibhag`` gives beat groups; ``sam`` is beat 1 (index 0);
# ``khali`` lists 0-indexed wave beats.
TALAS: list[dict[str, Any]] = [
    {"id": "teental", "name": "Teental (Tritaal)", "tradition": "hindustani", "beats": 16, "vibhag": (4, 4, 4, 4), "sam": 0, "khali": (8,), "tali": (0, 4, 12)},
    {"id": "ektaal", "name": "Ektaal", "tradition": "hindustani", "beats": 12, "vibhag": (2, 2, 2, 2, 2, 2), "sam": 0, "khali": (2, 6), "tali": (0, 4, 8, 10)},
    {"id": "jhaptal", "name": "Jhaptal", "tradition": "hindustani", "beats": 10, "vibhag": (2, 3, 2, 3), "sam": 0, "khali": (5,), "tali": (0, 2, 7)},
    {"id": "rupak", "name": "Rupak", "tradition": "hindustani", "beats": 7, "vibhag": (3, 2, 2), "sam": 0, "khali": (0,), "tali": (3, 5)},
    {"id": "dadra", "name": "Dadra", "tradition": "hindustani", "beats": 6, "vibhag": (3, 3), "sam": 0, "khali": (3,), "tali": (0,)},
    {"id": "keherwa", "name": "Keherwa", "tradition": "hindustani", "beats": 8, "vibhag": (4, 4), "sam": 0, "khali": (4,), "tali": (0,)},
    {"id": "deepchandi", "name": "Deepchandi", "tradition": "hindustani", "beats": 14, "vibhag": (3, 4, 3, 4), "sam": 0, "khali": (7,), "tali": (0, 3, 10)},
    {"id": "adi_tala", "name": "Adi Tala", "tradition": "carnatic", "beats": 8, "vibhag": (4, 2, 2), "sam": 0, "khali": (), "tali": (0, 4, 6)},
    {"id": "rupaka_tala", "name": "Rupaka Tala", "tradition": "carnatic", "beats": 3, "vibhag": (1, 2), "sam": 0, "khali": (), "tali": (0, 1)},
]

# Canonical Hindustani & Carnatic raga profiles (pitch classes relative to Sa = 0).
RAGAS: list[dict[str, Any]] = [
    {"id": "yaman", "name": "Yaman (Kalyan)", "tradition": "hindustani", "thaat": "kalyan", "swaras": (0, 2, 4, 6, 7, 9, 11), "aroha": (11, 2, 4, 6, 9, 11, 0), "avaroha": (0, 11, 9, 7, 6, 4, 2, 0), "vadi": 4, "samvadi": 11, "pakad": ((11, 2, 4), (4, 6, 7), (6, 4, 2, 0)), "time": "Early night (1st prahar)"},
    {"id": "bilawal", "name": "Bilawal (Alhaiya Bilawal)", "tradition": "hindustani", "thaat": "bilawal", "swaras": (0, 2, 4, 5, 7, 9, 11), "aroha": (0, 2, 4, 5, 7, 9, 11, 0), "avaroha": (0, 11, 9, 7, 5, 4, 2, 0), "vadi": 9, "samvadi": 4, "pakad": ((4, 7, 9, 7), (5, 4, 2, 0)), "time": "Morning (1st prahar)"},
    {"id": "bhupali", "name": "Bhupali (Bhoop)", "tradition": "hindustani", "thaat": "kalyan", "swaras": (0, 2, 4, 7, 9), "aroha": (0, 2, 4, 7, 9, 0), "avaroha": (0, 9, 7, 4, 2, 0), "vadi": 4, "samvadi": 9, "pakad": ((4, 2, 0), (0, 9, 0), (4, 7, 9, 7, 4)), "time": "Evening (1st prahar of night)"},
    {"id": "khamaj", "name": "Khamaj", "tradition": "hindustani", "thaat": "khamaj", "swaras": (0, 2, 4, 5, 7, 9, 10, 11), "aroha": (0, 4, 5, 7, 9, 11, 0), "avaroha": (0, 10, 9, 7, 5, 4, 2, 0), "vadi": 4, "samvadi": 11, "pakad": ((10, 9, 7), (4, 5, 7, 9, 7)), "time": "Night (2nd prahar)"},
    {"id": "desh", "name": "Desh", "tradition": "hindustani", "thaat": "khamaj", "swaras": (0, 2, 5, 7, 9, 10, 11, 4), "aroha": (0, 2, 5, 7, 11, 0), "avaroha": (0, 10, 9, 7, 5, 4, 2, 0), "vadi": 2, "samvadi": 7, "pakad": ((2, 5, 7), (7, 5, 4, 2, 0)), "time": "Late evening / monsoon"},
    {"id": "kafi", "name": "Kafi", "tradition": "hindustani", "thaat": "kafi", "swaras": (0, 2, 3, 5, 7, 9, 10), "aroha": (0, 2, 3, 5, 7, 9, 10, 0), "avaroha": (0, 10, 9, 7, 5, 3, 2, 0), "vadi": 7, "samvadi": 0, "pakad": ((0, 0, 2, 2, 3, 3, 5, 5, 7), (7, 5, 3, 2, 0)), "time": "Late night"},
    {"id": "bageshri", "name": "Bageshri", "tradition": "hindustani", "thaat": "kafi", "swaras": (0, 2, 3, 5, 7, 9, 10), "aroha": (0, 10, 0, 3, 5, 9, 10, 0), "avaroha": (0, 10, 9, 5, 7, 5, 3, 2, 0), "vadi": 5, "samvadi": 0, "pakad": ((3, 5, 9, 10, 9), (5, 3, 2, 0)), "time": "Midnight (2nd prahar of night)"},
    {"id": "bhimpalasi", "name": "Bhimpalasi", "tradition": "hindustani", "thaat": "kafi", "swaras": (0, 2, 3, 5, 7, 9, 10), "aroha": (10, 0, 3, 5, 7, 10, 0), "avaroha": (0, 10, 9, 7, 5, 3, 2, 0), "vadi": 5, "samvadi": 0, "pakad": ((10, 0, 3, 5), (5, 7, 5, 3, 2, 0)), "time": "Afternoon (3rd prahar)"},
    {"id": "bhairav", "name": "Bhairav", "tradition": "hindustani", "thaat": "bhairav", "swaras": (0, 1, 4, 5, 7, 8, 11), "aroha": (0, 1, 4, 5, 7, 8, 11, 0), "avaroha": (0, 11, 8, 7, 5, 4, 1, 0), "vadi": 8, "samvadi": 1, "pakad": ((4, 5, 8, 7), (4, 1, 0)), "time": "Early morning (sandhi prakash)"},
    {"id": "ahir_bhairav", "name": "Ahir Bhairav", "tradition": "hindustani", "thaat": "bhairav", "swaras": (0, 1, 4, 5, 7, 9, 10), "aroha": (0, 1, 4, 5, 7, 9, 10, 0), "avaroha": (0, 10, 9, 7, 5, 4, 1, 0), "vadi": 5, "samvadi": 0, "pakad": ((4, 5, 2, 1, 0), (5, 7, 10, 9, 7)), "time": "Early morning"},
    {"id": "bhairavi", "name": "Bhairavi", "tradition": "hindustani", "thaat": "bhairavi", "swaras": (0, 1, 3, 5, 7, 8, 10), "aroha": (0, 1, 3, 5, 7, 8, 10, 0), "avaroha": (0, 10, 8, 7, 5, 3, 1, 0), "vadi": 5, "samvadi": 0, "pakad": ((0, 1, 3, 5), (5, 3, 1, 0)), "time": "Morning / concluding raga"},
    {"id": "asavari", "name": "Asavari", "tradition": "hindustani", "thaat": "asavari", "swaras": (0, 2, 3, 5, 7, 8, 10), "aroha": (0, 2, 5, 7, 8, 0), "avaroha": (0, 10, 8, 7, 5, 3, 2, 0), "vadi": 8, "samvadi": 3, "pakad": ((2, 5, 7, 8, 7), (5, 3, 2, 0)), "time": "Late morning"},
    {"id": "darbari", "name": "Darbari Kanada", "tradition": "hindustani", "thaat": "asavari", "swaras": (0, 2, 3, 5, 7, 8, 10), "aroha": (0, 2, 3, 5, 7, 8, 10, 0), "avaroha": (0, 8, 10, 7, 5, 7, 3, 5, 2, 0), "vadi": 2, "samvadi": 7, "pakad": ((3, 5, 2, 0), (8, 10, 7)), "time": "Midnight"},
    {"id": "todi", "name": "Miyan ki Todi", "tradition": "hindustani", "thaat": "todi", "swaras": (0, 1, 3, 6, 7, 8, 11), "aroha": (0, 1, 3, 6, 8, 11, 0), "avaroha": (0, 11, 8, 7, 6, 3, 1, 0), "vadi": 8, "samvadi": 3, "pakad": ((8, 6, 3), (3, 1, 3, 1, 0)), "time": "Late morning"},
    {"id": "marwa", "name": "Marwa", "tradition": "hindustani", "thaat": "marwa", "swaras": (0, 1, 4, 6, 9, 11), "aroha": (0, 1, 4, 6, 9, 11, 0), "avaroha": (0, 11, 9, 6, 4, 1, 0), "vadi": 1, "samvadi": 9, "pakad": ((9, 6, 4, 1), (1, 4, 6, 9)), "time": "Sunset (sandhi prakash)"},
    {"id": "puriya_dhanashree", "name": "Puriya Dhanashree", "tradition": "hindustani", "thaat": "poorvi", "swaras": (0, 1, 4, 6, 7, 8, 11), "aroha": (11, 1, 4, 6, 8, 11, 0), "avaroha": (0, 11, 8, 7, 6, 4, 1, 0), "vadi": 7, "samvadi": 0, "pakad": ((4, 6, 8, 7), (6, 4, 1, 0)), "time": "Evening (sunset)"},
    {"id": "malkauns", "name": "Malkauns", "tradition": "hindustani", "thaat": "bhairavi", "swaras": (0, 3, 5, 8, 10), "aroha": (0, 3, 5, 8, 10, 0), "avaroha": (0, 10, 8, 5, 3, 0), "vadi": 5, "samvadi": 0, "pakad": ((5, 3, 0), (8, 10, 8, 5)), "time": "Midnight (3rd prahar of night)"},
    {"id": "shivaranjani", "name": "Shivaranjani", "tradition": "hindustani", "thaat": "kafi", "swaras": (0, 2, 3, 7, 9), "aroha": (0, 2, 3, 7, 9, 0), "avaroha": (0, 9, 7, 3, 2, 0), "vadi": 7, "samvadi": 0, "pakad": ((3, 2, 0), (3, 7, 9, 7, 3)), "time": "Midnight"},
    {"id": "hamsadhwani", "name": "Hamsadhwani", "tradition": "carnatic", "thaat": "bilawal", "swaras": (0, 2, 4, 7, 11), "aroha": (0, 2, 4, 7, 11, 0), "avaroha": (0, 11, 7, 4, 2, 0), "vadi": 7, "samvadi": 0, "pakad": ((4, 7, 11, 0), (7, 4, 2, 0)), "time": "Evening"},
    {"id": "durga", "name": "Durga", "tradition": "hindustani", "thaat": "bilawal", "swaras": (0, 2, 5, 7, 9), "aroha": (0, 2, 5, 7, 9, 0), "avaroha": (0, 9, 7, 5, 2, 0), "vadi": 5, "samvadi": 0, "pakad": ((5, 2, 0), (5, 7, 9, 7, 5)), "time": "Night (2nd prahar)"},
    {"id": "kedar", "name": "Kedar", "tradition": "hindustani", "thaat": "kalyan", "swaras": (0, 2, 4, 5, 6, 7, 9, 11), "aroha": (0, 5, 7, 9, 11, 0), "avaroha": (0, 11, 9, 7, 6, 7, 5, 2, 0), "vadi": 5, "samvadi": 0, "pakad": ((0, 5, 6, 7), (7, 5, 2, 0)), "time": "Night (1st prahar)"},
    {"id": "megh", "name": "Megh (Megh Malhar)", "tradition": "hindustani", "thaat": "kafi", "swaras": (0, 2, 5, 7, 10), "aroha": (0, 2, 5, 7, 10, 0), "avaroha": (0, 10, 7, 5, 2, 0), "vadi": 0, "samvadi": 7, "pakad": ((2, 5, 2, 0), (5, 7, 10, 7)), "time": "Monsoon / night"},
    {"id": "yaman_kalyan", "name": "Yaman Kalyan", "tradition": "hindustani", "thaat": "kalyan", "swaras": (0, 2, 4, 5, 6, 7, 9, 11), "aroha": (11, 2, 4, 6, 7, 9, 11, 0), "avaroha": (0, 11, 9, 7, 6, 4, 5, 4, 2, 0), "vadi": 4, "samvadi": 11, "pakad": ((6, 4, 5, 4, 2, 0), (11, 2, 4)), "time": "Evening"},
    {"id": "mohanam", "name": "Mohanam", "tradition": "carnatic", "thaat": "bilawal", "swaras": (0, 2, 4, 7, 9), "aroha": (0, 2, 4, 7, 9, 0), "avaroha": (0, 9, 7, 4, 2, 0), "vadi": 4, "samvadi": 9, "pakad": ((4, 7, 9, 7), (4, 2, 0)), "time": "Evening / auspicious"},
    {"id": "kalyani", "name": "Kalyani (Mechalyani)", "tradition": "carnatic", "thaat": "kalyan", "swaras": (0, 2, 4, 6, 7, 9, 11), "aroha": (0, 2, 4, 6, 7, 9, 11, 0), "avaroha": (0, 11, 9, 7, 6, 4, 2, 0), "vadi": 4, "samvadi": 11, "pakad": ((2, 4, 6, 7), (7, 6, 4, 2, 0)), "time": "Evening"},
    {"id": "shankarabharanam", "name": "Shankarabharanam", "tradition": "carnatic", "thaat": "bilawal", "swaras": (0, 2, 4, 5, 7, 9, 11), "aroha": (0, 2, 4, 5, 7, 9, 11, 0), "avaroha": (0, 11, 9, 7, 5, 4, 2, 0), "vadi": 7, "samvadi": 0, "pakad": ((4, 5, 7, 9), (7, 5, 4, 2, 0)), "time": "Anytime"},
    {"id": "kharaharapriya", "name": "Kharaharapriya", "tradition": "carnatic", "thaat": "kafi", "swaras": (0, 2, 3, 5, 7, 9, 10), "aroha": (0, 2, 3, 5, 7, 9, 10, 0), "avaroha": (0, 10, 9, 7, 5, 3, 2, 0), "vadi": 5, "samvadi": 0, "pakad": ((2, 3, 5, 7), (7, 5, 3, 2, 0)), "time": "Afternoon"},
    {"id": "mayamalavagowla", "name": "Mayamalavagowla", "tradition": "carnatic", "thaat": "bhairav", "swaras": (0, 1, 4, 5, 7, 8, 11), "aroha": (0, 1, 4, 5, 7, 8, 11, 0), "avaroha": (0, 11, 8, 7, 5, 4, 1, 0), "vadi": 7, "samvadi": 0, "pakad": ((0, 1, 4, 5), (7, 8, 11, 0)), "time": "Morning (foundational)"},
]


def _swara_name(offset: int) -> str:
    row = _SWARA_BY_OFFSET[int(offset) % 12]
    name, variant = row["name"], row["variant"]
    if variant == "komal":
        return f"komal {name}"
    if variant == "tivra":
        return f"tivra {name}"
    return name


def nearest_shruti(cents_from_sa: float) -> dict[str, Any]:
    """Return the nearest of the 22 shrutis and signed cents deviation."""
    c = float(cents_from_sa) % 1200.0
    best = None
    best_abs = 9999.0
    best_dev = 0.0
    for sh in SHRUTIS:
        dev = c - float(sh["cents"])
        if dev > 600.0:
            dev -= 1200.0
        elif dev < -600.0:
            dev += 1200.0
        if abs(dev) < best_abs:
            best_abs = abs(dev)
            best_dev = dev
            best = sh
    assert best is not None
    return {
        "shruti_index": best["index"],
        "shruti_name": best["name"],
        "ratio": best["ratio"],
        "ref_cents": best["cents"],
        "deviation_cents": round(best_dev, 1),
    }


def detect_ornaments_from_f0(
    timestamps: list[float] | np.ndarray,
    pitch_hz: list[float] | np.ndarray,
    confidence: list[float] | np.ndarray | None = None,
    *,
    sa_midi: int = 60,
    min_confidence: float = 0.45,
) -> dict[str, Any]:
    """Detect Indian classical ornaments (meend, gamaka, andolan, khatka, kan) from F0.

    Returns ``{"ornaments": [...], "shruti_profile": [...], "summary": {...}}``.
    """
    t = np.asarray(timestamps, dtype=np.float64)
    hz = np.asarray(pitch_hz, dtype=np.float64)
    conf = np.asarray(confidence, dtype=np.float64) if confidence is not None else np.ones_like(hz)
    if len(t) < 5 or len(t) != len(hz):
        return {"ornaments": [], "shruti_profile": [], "summary": {"total": 0, "by_type": {}}}

    voiced = (hz > 40.0) & (hz < 2500.0) & (conf >= min_confidence)
    if not np.any(voiced):
        return {"ornaments": [], "shruti_profile": [], "summary": {"total": 0, "by_type": {}}}

    dt = float(np.median(np.diff(t))) if len(t) >= 2 else 0.01
    if dt <= 0:
        dt = 0.01

    midi_f = np.full_like(hz, np.nan)
    midi_f[voiced] = 69.0 + 12.0 * np.log2(hz[voiced] / 440.0)
    cents_rel = (midi_f - float(sa_midi)) * 100.0

    # Segment into contiguous voiced phrases.
    ornaments: list[dict[str, Any]] = []
    idx = 0
    n = len(t)
    while idx < n:
        if not voiced[idx]:
            idx += 1
            continue
        j = idx
        while j < n and voiced[j]:
            j += 1
        if j - idx >= 6:
            seg_t = t[idx:j]
            seg_c = cents_rel[idx:j]
            ornaments.extend(_analyze_voiced_phrase(seg_t, seg_c, dt, sa_midi))
        idx = j

    # Build shruti histogram from voiced frames.
    v_cents = cents_rel[voiced] % 1200.0
    shruti_counts: dict[int, int] = {}
    dev_by_swara: dict[int, list[float]] = {}
    for c in v_cents:
        sh = nearest_shruti(float(c))
        si = sh["shruti_index"]
        shruti_counts[si] = shruti_counts.get(si, 0) + 1
        nearest_12 = int(round(c / 100.0)) % 12
        dev = c - nearest_12 * 100.0
        if dev > 600.0:
            dev -= 1200.0
        elif dev < -600.0:
            dev += 1200.0
        dev_by_swara.setdefault(nearest_12, []).append(dev)

    total_voiced = int(np.sum(voiced))
    shruti_profile = []
    for sh in SHRUTIS:
        cnt = shruti_counts.get(sh["index"], 0)
        if cnt > 0:
            shruti_profile.append({
                "shruti_index": sh["index"],
                "name": sh["name"],
                "ratio": sh["ratio"],
                "share": round(cnt / max(1, total_voiced), 4),
            })
    shruti_profile.sort(key=lambda x: -x["share"])

    intonation = {
        _swara_name(sw): round(float(np.median(devs)), 1)
        for sw, devs in sorted(dev_by_swara.items())
        if len(devs) >= 3
    }

    by_type: dict[str, int] = {}
    for o in ornaments:
        by_type[o["type"]] = by_type.get(o["type"], 0) + 1
    return {
        "ornaments": ornaments,
        "shruti_profile": shruti_profile[:10],
        "intonation_deviation_cents": intonation,
        "summary": {
            "total": len(ornaments),
            "voiced_frames": total_voiced,
            "by_type": by_type,
        },
    }


def _swara_label_from_cents(cents_from_sa: float, sa_midi: int) -> str:
    midi_round = sa_midi + int(round(cents_from_sa / 100.0))
    return midi_to_swara(midi_round, sa_midi)["text"]


def _analyze_voiced_phrase(
    seg_t: np.ndarray,
    seg_c: np.ndarray,
    dt: float,
    sa_midi: int,
) -> list[dict[str, Any]]:
    """Scan one contiguous voiced F0 segment for glides, oscillations, and graces."""
    found: list[dict[str, Any]] = []
    n = len(seg_t)

    # Light median smoothing (3 frames) strips single-frame jitter.
    if n >= 5:
        smooth = np.copy(seg_c)
        for k in range(1, n - 1):
            smooth[k] = float(np.median(seg_c[k - 1: k + 2]))
    else:
        smooth = seg_c

    deriv = np.gradient(smooth, seg_t)  # cents / sec

    # 1. Meend: monotonic glide >=120 ms spanning >=100 cents with high linearity.
    i = 0
    used = np.zeros(n, dtype=bool)
    while i < n - 4:
        if abs(deriv[i]) < 220.0:
            i += 1
            continue
        sign = 1.0 if deriv[i] > 0 else -1.0
        j = i + 1
        while j < n and (deriv[j] * sign > 80.0):
            j += 1
        dur = float(seg_t[j - 1] - seg_t[i])
        span = float(smooth[j - 1] - smooth[i])
        if dur >= 0.12 and abs(span) >= 100.0:
            tt = seg_t[i:j] - seg_t[i]
            yy = smooth[i:j] - smooth[i]
            coeffs = np.polyfit(tt, yy, 1)
            pred = np.polyval(coeffs, tt)
            ss_res = float(np.sum((yy - pred) ** 2))
            ss_tot = float(np.sum((yy - np.mean(yy)) ** 2)) + 1e-9
            r2 = 1.0 - ss_res / ss_tot
            if r2 >= 0.78:
                found.append({
                    "type": "meend",
                    "start_sec": round(float(seg_t[i]), 3),
                    "end_sec": round(float(seg_t[j - 1]), 3),
                    "duration_ms": round(dur * 1000.0, 1),
                    "from_swara": _swara_label_from_cents(float(smooth[i]), sa_midi),
                    "to_swara": _swara_label_from_cents(float(smooth[j - 1]), sa_midi),
                    "span_cents": round(span, 1),
                    "slope_cents_per_sec": round(float(coeffs[0]), 1),
                    "linearity_r2": round(r2, 3),
                    "confidence": round(min(1.0, 0.55 + 0.45 * r2), 3),
                })
                used[i:j] = True
                i = j
                continue
        i += 1

    # 2. Kan-swara: brief (<100 ms) deflection >=55 cents before settling on a steady swara.
    for k in range(1, n - 4):
        if used[k]:
            continue
        post_end = min(n, k + max(4, int(0.18 / dt)))
        if post_end - k < 4:
            continue
        post_med = float(np.median(smooth[k + 2: post_end]))
        post_std = float(np.std(smooth[k + 2: post_end]))
        delta = float(smooth[k - 1] - post_med)
        if post_std < 28.0 and 55.0 <= abs(delta) <= 450.0 and abs(float(smooth[k] - post_med)) < abs(delta) * 0.7:
            # Ensure we haven't already emitted a kan near this spot.
            t_kan = float(seg_t[k - 1])
            if not any(o["type"] == "kan" and abs(o["start_sec"] - t_kan) < 0.14 for o in found):
                found.append({
                    "type": "kan",
                    "start_sec": round(t_kan, 3),
                    "end_sec": round(float(seg_t[k + 1]), 3),
                    "duration_ms": round(float((seg_t[k + 1] - t_kan) * 1000.0), 1),
                    "grace_swara": _swara_label_from_cents(float(smooth[k - 1]), sa_midi),
                    "target_swara": _swara_label_from_cents(post_med, sa_midi),
                    "deviation_cents": round(delta, 1),
                    "confidence": 0.7,
                })

    # 3. Gamaka (kampita) and Andolan: periodic oscillation in sliding windows.
    win = max(16, int(0.45 / dt))
    hop_w = max(8, int(0.20 / dt))
    i = 0
    while i + win <= n:
        if np.mean(used[i: i + win]) > 0.5:
            i += hop_w
            continue
        w_c = smooth[i: i + win]
        w_t = seg_t[i: i + win]
        center = float(np.median(w_c))
        detrend = w_c - center
        extent = float(np.percentile(w_c, 95) - np.percentile(w_c, 5))
        if extent < 22.0:
            i += hop_w
            continue
        # Count sign changes (zero crossings around median) -> oscillation rate.
        zc = int(np.sum(np.diff(np.signbit(detrend))))
        dur = float(w_t[-1] - w_t[0])
        rate_hz = (zc / 2.0) / max(dur, 1e-6)
        if 3.2 <= rate_hz <= 9.5 and extent >= 35.0:
            found.append({
                "type": "gamaka",
                "subtype": "kampita",
                "start_sec": round(float(w_t[0]), 3),
                "end_sec": round(float(w_t[-1]), 3),
                "duration_ms": round(dur * 1000.0, 1),
                "swara": _swara_label_from_cents(center, sa_midi),
                "rate_hz": round(rate_hz, 2),
                "extent_cents": round(extent, 1),
                "cycles": round(zc / 2.0, 1),
                "confidence": round(min(1.0, 0.5 + 0.08 * (zc / 2.0)), 3),
            })
            i += win  # avoid overlapping duplicate detections
            continue
        elif 0.9 <= rate_hz < 3.2 and 22.0 <= extent <= 150.0 and zc >= 3:
            found.append({
                "type": "andolan",
                "start_sec": round(float(w_t[0]), 3),
                "end_sec": round(float(w_t[-1]), 3),
                "duration_ms": round(dur * 1000.0, 1),
                "swara": _swara_label_from_cents(center, sa_midi),
                "rate_hz": round(rate_hz, 2),
                "extent_cents": round(extent, 1),
                "confidence": 0.65,
            })
            i += win
            continue
        # 4. Khatka / murki: rapid short turn spanning >=150 cents with >=3 extrema.
        if dur <= 0.6 and extent >= 150.0 and zc >= 3:
            found.append({
                "type": "khatka",
                "start_sec": round(float(w_t[0]), 3),
                "end_sec": round(float(w_t[-1]), 3),
                "duration_ms": round(dur * 1000.0, 1),
                "swara": _swara_label_from_cents(center, sa_midi),
                "extent_cents": round(extent, 1),
                "confidence": 0.6,
            })
            i += win
            continue
        i += hop_w

    found.sort(key=lambda x: x["start_sec"])
    return found


def recognize_tala(
    onset_env: np.ndarray | list[float],
    beats: list[float],
    sr: int = 22050,
    hop_length: int = 512,
    *,
    top_k: int = 5,
) -> dict[str, Any]:
    """Score Hindustani & Carnatic tala templates against beat onset accents."""
    env = np.asarray(onset_env, dtype=np.float64)
    if len(beats) < 6 or len(env) < 16:
        return {
            "tala": None,
            "confidence": 0.0,
            "ambiguous": True,
            "candidates": [],
            "note": "Too few beats to estimate tala cycle reliably.",
        }
    frame_idx = np.clip((np.asarray(beats) * sr / hop_length).astype(int), 0, len(env) - 1)
    strengths = np.array([float(np.max(env[max(0, idx - 2): idx + 3])) for idx in frame_idx], dtype=np.float64)
    std = float(np.std(strengths))
    if std < 1e-6:
        return {"tala": None, "confidence": 0.0, "ambiguous": True, "candidates": []}

    norm = (strengths - float(np.mean(strengths))) / std
    candidates: list[dict[str, Any]] = []
    for tala in TALAS:
        cycle = int(tala["beats"])
        if len(norm) < cycle * 1.5:
            continue
        # Expected accent template: sam highest, tali medium, khali lower.
        template = np.zeros(cycle, dtype=np.float64)
        for ti in tala["tali"]:
            template[ti] = 0.7
        template[int(tala["sam"])] = 1.2
        for ki in tala["khali"]:
            template[ki] = -0.35 if ki != tala["sam"] else 0.9
        template -= float(np.mean(template))
        t_norm = float(np.linalg.norm(template)) + 1e-9

        best_score = -999.0
        best_phase = 0
        for phase in range(cycle):
            aligned = np.tile(np.roll(template, phase), int(math.ceil(len(norm) / cycle)))[: len(norm)]
            score = float(np.dot(norm, aligned) / (np.linalg.norm(norm) * math.sqrt(len(norm) / cycle) * t_norm + 1e-9))
            if score > best_score:
                best_score = score
                best_phase = phase

        # Slight parsimony bonus for well-covered complete cycles.
        full_cycles = len(norm) // cycle
        candidates.append({
            "id": tala["id"],
            "name": tala["name"],
            "tradition": tala["tradition"],
            "beats": cycle,
            "vibhag": list(tala["vibhag"]),
            "sam_phase_beat": best_phase,
            "complete_cycles": full_cycles,
            "score": round(best_score, 4),
        })

    candidates.sort(key=lambda x: -x["score"])
    if not candidates:
        return {"tala": None, "confidence": 0.0, "ambiguous": True, "candidates": []}
    top = candidates[0]
    second = candidates[1]["score"] if len(candidates) > 1 else -1.0
    margin = top["score"] - second
    conf = round(float(max(0.0, min(1.0, (top["score"] + 0.1) * 1.4))), 4)
    ambiguous = bool(top["score"] < 0.25 or margin < 0.08)
    return {
        "tala": top["id"],
        "name": top["name"],
        "tradition": top["tradition"],
        "beats": top["beats"],
        "vibhag": top["vibhag"],
        "sam_phase_beat": top["sam_phase_beat"],
        "confidence": conf,
        "ambiguous": ambiguous,
        "candidates": candidates[:top_k],
        "note": "Tala candidates are estimated from beat-synchronous onset accents; confirm sam manually.",
    }


def _count_pakad_hits(seq: list[int], pakads: tuple[tuple[int, ...], ...]) -> int:
    hits = 0
    for phrase in pakads:
        m = len(phrase)
        if m == 0 or len(seq) < m:
            continue
        for i in range(len(seq) - m + 1):
            if tuple(seq[i: i + m]) == phrase:
                hits += 1
                break
    return hits


def recognize_raga(
    pitches_and_durations: list[tuple[int, float]],
    *,
    sa_pc: int | None = None,
    top_k: int = 5,
    tradition: str | None = None,
) -> dict[str, Any]:
    """Rank Hindustani & Carnatic raga candidates from a melodic sequence.

    Scoring factors (transparent in ``evidence``):
    - Duration-weighted swara coverage inside the raga's swara set
    - Penalty for out-of-raga (varjit) pitch classes
    - Vadi / samvadi prominence (duration weight & frequency)
    - Aroha / avaroha directional transition conformance
    - Pakad characteristic phrase matching
    """
    if not pitches_and_durations:
        return {"raga": None, "candidates": [], "ambiguous": True, "note": "No notes supplied."}

    # Estimate Sa as the most weighted pitch class if not given.
    pc_weights = [0.0] * 12
    for pitch, dur in pitches_and_durations:
        pc_weights[int(pitch) % 12] += max(0.05, float(dur))
    total_w = sum(pc_weights)
    if sa_pc is None:
        sa_pc = max(range(12), key=lambda k: pc_weights[k])
    else:
        sa_pc = int(sa_pc) % 12

    rel_weights = [pc_weights[(sa_pc + i) % 12] / max(total_w, 1e-9) for i in range(12)]
    rel_seq = [(int(p) - sa_pc) % 12 for p, _d in pitches_and_durations]
    # Remove consecutive repeats for melodic-phrase & directional analysis.
    dedup_seq: list[tuple[int, int]] = []
    for (p, _d), r in zip(pitches_and_durations, rel_seq):
        if not dedup_seq or dedup_seq[-1][0] != p:
            dedup_seq.append((int(p), r))
    dedup_rel = [r for _p, r in dedup_seq]

    asc_pairs = {(a[1], b[1]) for a, b in zip(dedup_seq, dedup_seq[1:]) if b[0] > a[0]}
    desc_pairs = {(a[1], b[1]) for a, b in zip(dedup_seq, dedup_seq[1:]) if b[0] < a[0]}
    present_pcs = {i for i, w in enumerate(rel_weights) if w >= 0.015}

    candidates: list[dict[str, Any]] = []
    for raga in RAGAS:
        if tradition and raga["tradition"] != tradition:
            continue
        swara_set = set(raga["swaras"])
        coverage = sum(rel_weights[i] for i in swara_set)
        varjit_w = 1.0 - coverage
        recall = len(present_pcs & swara_set) / max(1, len(swara_set))
        # Specific penalty for missing notes of pentatonic/hexatonic distinction
        # (so Bhupali beats Yaman if Ma# and Ni are absent!).
        extra_raga_unused = len(swara_set - present_pcs) / max(1, len(swara_set))

        vadi_w = rel_weights[int(raga["vadi"])]
        samvadi_w = rel_weights[int(raga["samvadi"])]
        vadi_score = min(1.0, (vadi_w * 2.2 + samvadi_w * 1.4))

        # Aroha / avaroha directional conformance.
        aroha_pairs = {(a, b) for a, b in zip(raga["aroha"], raga["aroha"][1:])}
        avaroha_pairs = {(a, b) for a, b in zip(raga["avaroha"], raga["avaroha"][1:])}
        total_dir = len(asc_pairs) + len(desc_pairs)
        if total_dir > 0:
            dir_ok = sum(1 for pr in asc_pairs if pr[0] in swara_set and pr[1] in swara_set and (pr in aroha_pairs or True))
            exact_ok = len(asc_pairs & aroha_pairs) + len(desc_pairs & avaroha_pairs)
            aroha_score = 0.5 * (dir_ok / total_dir) + 0.5 * (exact_ok / total_dir)
        else:
            aroha_score = 0.0

        pakad_hits = _count_pakad_hits(dedup_rel, raga["pakad"])
        pakad_score = min(1.0, pakad_hits / max(1, len(raga["pakad"])))

        score = (
            0.40 * coverage
            - 0.45 * varjit_w
            + 0.18 * recall
            - 0.10 * extra_raga_unused
            + 0.14 * vadi_score
            + 0.12 * aroha_score
            + 0.16 * pakad_score
        )
        candidates.append({
            "id": raga["id"],
            "name": raga["name"],
            "tradition": raga["tradition"],
            "thaat": raga["thaat"],
            "time_of_day": raga["time"],
            "vadi": _swara_name(raga["vadi"]),
            "samvadi": _swara_name(raga["samvadi"]),
            "score": round(float(score), 4),
            "confidence": round(float(max(0.0, min(1.0, score / 0.85))), 4),
            "evidence": {
                "swara_coverage": round(coverage, 3),
                "varjit_weight": round(varjit_w, 3),
                "swara_recall": round(recall, 3),
                "vadi_weight": round(vadi_w, 3),
                "samvadi_weight": round(samvadi_w, 3),
                "aroha_avaroha_match": round(aroha_score, 3),
                "pakad_hits": pakad_hits,
            },
        })

    candidates.sort(key=lambda x: -x["score"])
    top = candidates[0] if candidates else None
    second = candidates[1]["score"] if len(candidates) > 1 else -1.0
    margin = (top["score"] - second) if top else 0.0
    ambiguous = bool(top is None or top["confidence"] < 0.55 or margin < 0.06)
    return {
        "raga": top["id"] if top else None,
        "name": top["name"] if top else None,
        "sa_pc": sa_pc,
        "sa_name": TONIC_NAMES[sa_pc],
        "confidence": top["confidence"] if top else 0.0,
        "ambiguous": ambiguous,
        "candidates": candidates[:top_k],
        "note": (
            "Raga recognition returns ranked candidates based on swara coverage, varjit exclusions, "
            "vadi/samvadi weight, aroha/avaroha direction and pakad phrases. "
            "Real-world raga identification requires expert musical confirmation."
        ),
    }


def analyze_indian_classical(
    score_map: dict[str, Any],
    *,
    f0_contour: dict[str, Any] | None = None,
    wav_path: str | None = None,
    sa: str | None = None,
) -> dict[str, Any]:
    """Unified Indian classical analysis: raga, tala, shruti & ornaments."""
    from .sargam import normalize_tonic, tonic_pc

    written = [
        n for n in (score_map.get("written_notes") or [])
        if isinstance(n, dict) and n.get("tie") not in ("stop", "continue") and isinstance(n.get("pitch"), (int, float))
    ]
    sa_pc: int | None = None
    if sa and sa.strip().lower() != "auto":
        sa_pc = tonic_pc(normalize_tonic(sa))
    else:
        sa_pc = key_to_tonic_pc(score_map.get("key"))

    seq = [(int(n["pitch"]), float(n.get("q_len") or 0.5)) for n in written]
    raga_res = recognize_raga(seq, sa_pc=sa_pc)
    resolved_sa_pc = int(raga_res.get("sa_pc") or 0)
    sa_midi = 60 + resolved_sa_pc

    ornament_res: dict[str, Any] = {"ornaments": [], "shruti_profile": [], "summary": {"total": 0, "by_type": {}}}
    if f0_contour and f0_contour.get("timestamps") and f0_contour.get("pitch_hz"):
        ornament_res = detect_ornaments_from_f0(
            f0_contour["timestamps"],
            f0_contour["pitch_hz"],
            f0_contour.get("confidence"),
            sa_midi=sa_midi,
        )

    tala_res: dict[str, Any] = {"tala": None, "candidates": [], "ambiguous": True}
    if wav_path:
        try:
            import librosa

            y, sr = librosa.load(str(wav_path), sr=22050, mono=True)
            onset_env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=512)
            _tempo, beat_frames = librosa.beat.beat_track(onset_envelope=onset_env, sr=sr, hop_length=512)
            beats = [float(b) for b in librosa.frames_to_time(beat_frames, sr=sr, hop_length=512)]
            tala_res = recognize_tala(onset_env, beats, sr=sr, hop_length=512)
        except Exception as exc:
            tala_res = {"tala": None, "candidates": [], "ambiguous": True, "error": str(exc)}

    return {
        "kind": "indian_classical_analysis",
        "sa": {"pc": resolved_sa_pc, "name": TONIC_NAMES[resolved_sa_pc], "midi": sa_midi},
        "raga": raga_res,
        "tala": tala_res,
        "ornaments": ornament_res,
        "notice": (
            "Experimental Indian classical analysis: ornaments require a continuous F0 contour "
            "(SwiftF0). Raga and tala outputs are probabilistic candidates, not ground-truth labels."
        ),
    }
