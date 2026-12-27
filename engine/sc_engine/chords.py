"""Chord-symbol inference from detected notes.

This is a light-weight harmonic labeler for the notation layer: it matches
pitch-class duration weights in each measure against common tertian/suspended
templates. It does not claim to replace a full harmonic analyzer; confidence
is reported so uncertain labels can be reviewed or overridden.
"""

from __future__ import annotations

import re
from typing import Any

ROOT_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]

# Ordered from simplest/most common to more specific so ties prefer triads.
# m21_kind uses standard MusicXML <kind> values (major, minor, minor-seventh,
# ...) so exported <harmony> elements render correctly in other notation apps.
CHORD_TEMPLATES: list[dict[str, Any]] = [
    {"quality": "major", "suffix": "", "intervals": (0, 4, 7), "m21_kind": "major"},
    {"quality": "minor", "suffix": "m", "intervals": (0, 3, 7), "m21_kind": "minor"},
    {"quality": "dominant7", "suffix": "7", "intervals": (0, 4, 7, 10), "m21_kind": "dominant"},
    {"quality": "minor7", "suffix": "m7", "intervals": (0, 3, 7, 10), "m21_kind": "minor-seventh"},
    {"quality": "major7", "suffix": "maj7", "intervals": (0, 4, 7, 11), "m21_kind": "major-seventh"},
    {"quality": "diminished", "suffix": "dim", "intervals": (0, 3, 6), "m21_kind": "diminished"},
    {"quality": "diminished7", "suffix": "dim7", "intervals": (0, 3, 6, 9), "m21_kind": "diminished-seventh"},
    {"quality": "half_diminished7", "suffix": "m7b5", "intervals": (0, 3, 6, 10), "m21_kind": "half-diminished"},
    {"quality": "augmented", "suffix": "aug", "intervals": (0, 4, 8), "m21_kind": "augmented"},
    {"quality": "sus4", "suffix": "sus4", "intervals": (0, 5, 7), "m21_kind": "suspended-fourth"},
    {"quality": "sus2", "suffix": "sus2", "intervals": (0, 2, 7), "m21_kind": "suspended-second"},
]

_QUALITY_BY_SUFFIX = {t["suffix"]: t for t in CHORD_TEMPLATES}
_QUALITY_BY_ID = {t["quality"]: t for t in CHORD_TEMPLATES}
_SYMBOL_RE = re.compile(r"^\s*([A-Ga-g][#b]?)\s*(.*?)\s*$")
_BASS_RE = re.compile(r"^\s*([A-Ga-g])([#b]?)\s*$")
_LETTER_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def _parse_root_name(token: str) -> tuple[str, int] | None:
    """Preserve exact root spelling (Db stays Db, C# stays C#) and compute its pitch class."""
    t = token.strip()
    if not t or t[0].upper() not in _LETTER_PC:
        return None
    letter = t[0].upper()
    acc = t[1:].replace("B", "b") if t[1:] else ""
    if acc not in ("", "b", "#"):
        return None
    alter = 1 if acc == "#" else (-1 if acc == "b" else 0)
    return f"{letter}{acc}", (_LETTER_PC[letter] + alter) % 12


def _m21_root(root_name: str) -> str:
    # music21 uses '-' for flats in pitch names.
    return root_name.replace("b", "-")


def chord_symbol(root_pc: int, quality: str) -> str:
    template = _QUALITY_BY_ID.get(quality, _QUALITY_BY_ID["major"])
    return f"{ROOT_NAMES[root_pc % 12]}{template['suffix']}"


def chord_from_weights(weights: list[float]) -> dict[str, Any] | None:
    """Pick the best chord template for 12 pitch-class duration weights."""
    if len(weights) != 12:
        return None
    clamped = [max(0.0, float(w)) for w in weights]
    total = float(sum(clamped))
    if total <= 1e-9:
        return None
    # A single sounding pitch class (even doubled at the octave) is a melody
    # note, not evidence of a chord.
    if sum(1 for w in clamped if w > 1e-9) < 2:
        return None
    best: dict[str, Any] | None = None
    best_score = -1.0
    best_rank = len(CHORD_TEMPLATES) + 1
    for root_pc in range(12):
        for rank, template in enumerate(CHORD_TEMPLATES):
            intervals = template["intervals"]
            present = [clamped[(root_pc + i) % 12] for i in intervals]
            tp = float(sum(present))
            if tp <= 1e-9:
                continue
            coverage = tp / total
            matched = sum(1 for w in present if w > 1e-9) / len(intervals)
            # Prefer templates whose chord tones are actually present and that
            # explain more of the sounding pitch-class weight. Compare raw
            # scores, and break exact ties by template order (simpler first).
            score = coverage * (0.72 + 0.28 * matched) - 0.015 * max(0, len(intervals) - 3)
            if score > best_score + 1e-9 or (abs(score - best_score) <= 1e-9 and rank < best_rank):
                best_score = score
                best_rank = rank
                best = {
                    "root_pc": root_pc,
                    "root": ROOT_NAMES[root_pc],
                    "quality": template["quality"],
                    "m21_kind": template["m21_kind"],
                    "symbol": f"{ROOT_NAMES[root_pc]}{template['suffix']}",
                    "score": round(float(score), 4),
                    "confidence": round(float(max(0.0, min(1.0, score))), 4),
                }
    return best


def parse_chord_symbol(symbol: str) -> dict[str, Any] | None:
    """Parse a user-entered symbol such as 'Am7' or 'Bb' into chord metadata."""
    text = str(symbol or "").strip()
    if not text or text.upper() in ("N.C.", "NC", "NONE", "-"):
        return None
    match = _SYMBOL_RE.match(text)
    if not match:
        return None
    root_token, raw_suffix = match.group(1), match.group(2)
    # Optional slash bass (e.g. C/E, G7/Bb): never mistakes quality extensions for bass.
    bass_info: tuple[str, int] | None = None
    suffix_clean = raw_suffix.replace(" ", "")
    if "/" in raw_suffix:
        before_slash, bass_part = raw_suffix.rsplit("/", 1)
        bm = _BASS_RE.match(bass_part)
        if bm:
            bass_info = _parse_root_name(bm.group(1) + bm.group(2))
            if bass_info is None:
                return None
            suffix_clean = before_slash.replace(" ", "")
        else:
            return None
    # Normalize aliases.
    alias = {
        "": "", "maj": "", "M": "", "min": "m", "mi": "m", "m": "m",
        "dom7": "7", "7": "7", "m7": "m7", "min7": "m7", "maj7": "maj7",
        "M7": "maj7", "dim": "dim", "o": "dim", "dim7": "dim7",
        "m7b5": "m7b5", "aug": "aug", "+": "aug", "sus4": "sus4", "sus2": "sus2",
    }
    suffix_norm = alias.get(suffix_clean)
    if suffix_norm is None:
        return None
    template = _QUALITY_BY_SUFFIX[suffix_norm]
    parsed_root = _parse_root_name(root_token)
    if parsed_root is None:
        return None
    canonical_root, root_pc = parsed_root
    result = {
        "root_pc": root_pc,
        "root": canonical_root,
        "m21_root": _m21_root(canonical_root),
        "quality": template["quality"],
        "m21_kind": template["m21_kind"],
        "symbol": f"{canonical_root}{template['suffix']}",
        "confidence": 1.0,
    }
    if bass_info is not None:
        b_name, b_pc = bass_info
        result["bass"] = b_name
        result["bass_pc"] = b_pc
        result["bass_alter"] = b_name[1:].count("#") - b_name[1:].count("b")
        result["symbol"] = f"{result['symbol']}/{b_name}"
        result["m21_bass"] = _m21_root(b_name)
    return result
