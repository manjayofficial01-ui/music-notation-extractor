"""Shared music-theory foundations for notation, spelling, meter and accidentals.

Pure standard-library module (no imports from other ``sc_engine`` modules), so
every layer — Phase 2 notation (``notation.py``), the Studio score document
(``score_doc.py`` / ``score_ops.py``), the MusicXML serializer (``score_xml.py``),
score import (``importing.py``) and the theory validator (``theory_check.py``) —
shares one set of musical rules:

- All 30 standard major/minor keys (key signatures from 7 flats to 7 sharps).
- Diatonic, melodic-minor and tertian chord-aware pitch spelling with exact MIDI
  round-trip guarantees (spelling a MIDI pitch never changes its pitch class).
- Metric hierarchy for simple, compound and common asymmetric meters, metric-
  position-aware note/rest decomposition and Gould-style half-bar / syncopation
  rules.
- Measure accidental state machine (key signature + per ``(staff, step, octave)``
  state + tied-note rules from Gould's *Behind Bars*).
- Canonical MusicXML ``<transpose>`` decomposition (W3C MusicXML 4.0 normative
  semantics: ``diatonic`` and ``octave-change`` are added separately).
- Circle-of-fifths key-signature transposition and interval-preserving pitch
  transposition helpers.

References
----------
- Gould, E. (2011). *Behind Bars: The Definitive Guide to Music Notation*.
- Read, G. (1979). *Music Notation* (2nd ed.).
- Kostka, S., Payne, D., & Almén, B. *Tonal Harmony*.
- W3C MusicXML 4.0 Reference: ``<accidental>``, ``<alter>``, ``<transpose>``,
  ``<diatonic>``, ``<octave-change>``, ``<rest measure="yes"/>``.
"""

from __future__ import annotations

import math
import re
from fractions import Fraction
from functools import lru_cache
from typing import Any, Iterable

EPS = 1e-5

LETTERS: list[str] = ["C", "D", "E", "F", "G", "A", "B"]
LETTER_SEMITONES: dict[str, int] = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
SHARP_ORDER: list[str] = ["F", "C", "G", "D", "A", "E", "B"]
FLAT_ORDER: list[str] = ["B", "E", "A", "D", "G", "C", "F"]

MAJOR_KEYS_BY_FIFTHS: dict[int, str] = {
    -7: "Cb major", -6: "Gb major", -5: "Db major", -4: "Ab major", -3: "Eb major", -2: "Bb major",
    -1: "F major", 0: "C major", 1: "G major", 2: "D major", 3: "A major", 4: "E major",
    5: "B major", 6: "F# major", 7: "C# major",
}
MINOR_KEYS_BY_FIFTHS: dict[int, str] = {
    -7: "Ab minor", -6: "Eb minor", -5: "Bb minor", -4: "F minor", -3: "C minor", -2: "G minor",
    -1: "D minor", 0: "A minor", 1: "E minor", 2: "B minor", 3: "F# minor", 4: "C# minor",
    5: "G# minor", 6: "D# minor", 7: "A# minor",
}
FIFTHS_BY_MAJOR: dict[str, int] = {v: k for k, v in MAJOR_KEYS_BY_FIFTHS.items()}
FIFTHS_BY_MINOR: dict[str, int] = {v: k for k, v in MINOR_KEYS_BY_FIFTHS.items()}

# Original 24 keys keep their familiar positions; the six missing standard keys
# (Cb/Gb/C# major and Ab/D#/A# minor) complete the circle of fifths (-7..+7).
SUPPORTED_KEYS: tuple[str, ...] = (
    "C major", "Db major", "D major", "Eb major", "E major", "F major",
    "F# major", "G major", "Ab major", "A major", "Bb major", "B major",
    "C minor", "C# minor", "D minor", "Eb minor", "E minor", "F minor",
    "F# minor", "G minor", "G# minor", "A minor", "Bb minor", "B minor",
    "Gb major", "Cb major", "C# major", "Ab minor", "D# minor", "A# minor",
)

# Common simple, compound and asymmetric meters available in settings/dropdowns.
# score_doc.parse_meter also accepts any 1..24 / 1,2,4,8,16,32 for imported files.
SUPPORTED_METERS: tuple[str, ...] = (
    "2/4", "3/4", "4/4", "6/8",
    "3/8", "5/8", "7/8", "9/8", "12/8", "2/2", "3/2", "5/4", "6/4", "7/4",
)

SPELLED_RE = re.compile(r"^\s*([A-Ga-g])(#{1,2}|b{1,2}|x)?\s*(-?\d+)\s*$")

# Explicit MusicXML <accidental> glyph names (MusicXML 4.0 accidental-value tokens).
ACCIDENTAL_NAME_BY_ALTER: dict[int, str] = {
    2: "double-sharp", 1: "sharp", 0: "natural", -1: "flat", -2: "flat-flat",
}
ACCIDENTAL_ALTER_BY_NAME: dict[str, int] = {
    "sharp": 1, "flat": -1, "natural": 0,
    "double-sharp": 2, "double-flat": -2, "flat-flat": -2,
}

# Explicit user spellings only used when their alter agrees with the note's spelled pitch.


class TheoryError(ValueError):
    """Raised for invalid keys, meters or pitch names in theory helpers."""


# ---------------------------------------------------------------------------
# Keys and key signatures
# ---------------------------------------------------------------------------

def normalize_key_text(key_name: str) -> str:
    text = str(key_name or "").strip().replace("♭", "b").replace("♯", "#")
    parts = text.split()
    if len(parts) != 2:
        raise TheoryError(f"Unknown key '{key_name}'")
    root = parts[0].replace("-", "b")
    tonic = root[0].upper() + root[1:]
    mode_word = parts[1].lower()
    if mode_word.startswith("maj"):
        mode = "major"
    elif mode_word.startswith("min") or mode_word in ("m", "mi"):
        mode = "minor"
    else:
        raise TheoryError(f"Unknown key mode in '{key_name}'")
    return f"{tonic} {mode}"


def key_fifths_strict(key_name: str) -> int:
    """Key signature fifths in [-7, 7] for one of the 30 standard keys."""
    norm = normalize_key_text(key_name)
    if norm in FIFTHS_BY_MAJOR:
        return FIFTHS_BY_MAJOR[norm]
    if norm in FIFTHS_BY_MINOR:
        return FIFTHS_BY_MINOR[norm]
    raise TheoryError(f"Key '{key_name}' is not one of the 30 standard keys (fifths -7..+7)")


def key_from_fifths(fifths: int, mode: str = "major") -> str:
    f = int(fifths)
    if not -7 <= f <= 7:
        raise TheoryError(f"Key signature fifths must be in [-7, 7], got {fifths}")
    table = MINOR_KEYS_BY_FIFTHS if str(mode).lower().startswith("min") else MAJOR_KEYS_BY_FIFTHS
    return table[f]


def key_is_minor(key_name: str) -> bool:
    text = str(key_name or "").lower()
    return "min" in text


def key_signature_alters(fifths: int) -> dict[str, int]:
    """Step -> default alter from key signature, valid for any integer fifths.

    Uses exact circle-of-fifths arithmetic: ``(fifths - i + 6) // 7`` where ``i``
    is the letter's position in ``SHARP_ORDER``. Works for double sharps/flats
    (``|fifths| > 7``) during transposition math as well as standard -7..+7.
    """
    f = int(fifths)
    return {letter: (f - SHARP_ORDER.index(letter) + 6) // 7 for letter in LETTERS}


def key_alters_for_name(key_name: str) -> dict[str, int]:
    try:
        fifths = key_fifths_strict(key_name)
    except TheoryError:
        # Fall back to tonic/mode construction for unusual imported key names.
        norm = normalize_key_text(key_name)
        root = norm.split()[0]
        letter = root[0]
        alter = root.count("#") - root.count("b")
        tonic_pc = (LETTER_SEMITONES[letter] + alter) % 12
        if norm.endswith("minor"):
            tonic_pc = (tonic_pc + 3) % 12  # relative major is a minor third up
        fifths = round((tonic_pc * 7) % 12)
        if fifths > 6:
            fifths -= 12
    return key_signature_alters(fifths)


def key_tonic_parts(key_name: str) -> tuple[str, int, int]:
    """Return (tonic_letter, tonic_alter, tonic_pc) for a key name."""
    norm = normalize_key_text(key_name)
    root = norm.split()[0]
    letter = root[0].upper()
    alter = root[1:].count("#") - root[1:].count("b")
    pc = (LETTER_SEMITONES[letter] + alter) % 12
    return letter, alter, pc


def key_tonic_pc(key_name: str) -> int:
    return key_tonic_parts(key_name)[2]


# ---------------------------------------------------------------------------
# Pitch spelling (always MIDI-exact)
# ---------------------------------------------------------------------------

@lru_cache(maxsize=256)
def _spelling_map_cached(norm: str) -> tuple[tuple[str, int], ...]:
    """Pitch-class -> (letter, alter) map that is 100% MIDI-consistent.

    Every one of the 12 pitch classes maps to a letter/alter pair whose natural
    semitone + alter equals that pitch class modulo 12 — never a placeholder.
    Diatonic degrees follow the key signature; chromatic notes in sharp keys
    prefer raised scale degrees (secondary leading tones), in flat keys prefer
    lowered degrees, and minor keys raise the 7th degree (leading tone, e.g. G#
    in A minor, E# in F# minor).
    """
    fifths = key_fifths_strict(norm)
    alters = key_signature_alters(fifths)
    mapping: dict[int, tuple[str, int]] = {}
    # 1. Diatonic scale degrees always win their pitch class.
    for letter in LETTERS:
        pc = (LETTER_SEMITONES[letter] + alters[letter]) % 12
        mapping[pc] = (letter, alters[letter])
    # 2. Chromatic pitch classes: naturals of signature-altered notes first
    #    (e.g. F natural in G major, B natural in F major), then raised/lowered
    #    degrees according to sharp/flat orientation.
    if fifths > 0:
        for letter in SHARP_ORDER[: min(fifths, 7)]:
            mapping.setdefault(LETTER_SEMITONES[letter] % 12, (letter, 0))
        for letter in _raised_letter_order():
            pc = (LETTER_SEMITONES[letter] + alters[letter] + 1) % 12
            mapping.setdefault(pc, (letter, alters[letter] + 1))
    elif fifths < 0:
        for letter in FLAT_ORDER[: min(-fifths, 7)]:
            mapping.setdefault(LETTER_SEMITONES[letter] % 12, (letter, 0))
        for letter in _lowered_letter_order():
            pc = (LETTER_SEMITONES[letter] + alters[letter] - 1) % 12
            mapping.setdefault(pc, (letter, alters[letter] - 1))
    else:
        for pc, sp in ((1, ("C", 1)), (3, ("E", -1)), (6, ("F", 1)), (8, ("A", -1)), (10, ("B", -1))):
            mapping.setdefault(pc, sp)
        # Guarantee all chromatic pcs are assigned with MIDI-correct alters.
        for letter in LETTERS:
            for d in (1, -1):
                pc = (LETTER_SEMITONES[letter] + d) % 12
                mapping.setdefault(pc, (letter, d))
    # 3. Harmonic minor leading tone (scale degree 7 raised by a semitone).
    if key_is_minor(norm):
        _tl, _ta, tonic_pc = key_tonic_parts(norm)
        leading_pc = (tonic_pc + 11) % 12
        tonic_idx = LETTERS.index(norm.split()[0][0])
        seventh_letter = LETTERS[(tonic_idx + 6) % 7]
        mapping[leading_pc] = spell_pc_on_letter(leading_pc, seventh_letter)
    # 4. Final exhaustive guarantee — never fall back to an unrelated letter.
    for pc in range(12):
        if pc not in mapping:
            for letter in LETTERS:
                alt = spell_pc_on_letter(pc, letter)[1]
                if abs(alt) <= 1:
                    mapping[pc] = (letter, alt)
                    break
    # Verify MIDI consistency invariant across all 12 classes.
    for pc in range(12):
        if pc not in mapping:
            raise TheoryError(f"Missing pitch class {pc} in key '{norm}'")
        letter, alter = mapping[pc]
        if (LETTER_SEMITONES[letter] + alter) % 12 != pc:
            raise TheoryError(f"Internal spelling map mismatch for {norm}: pc {pc} -> {letter}{alter}")
    return tuple(mapping[pc] for pc in range(12))


def spelling_map_for_key(key_name: str) -> dict[int, tuple[str, int]]:
    """Pitch-class -> (letter, alter) dict for a standard key (cached)."""
    norm = normalize_key_text(key_name)
    cached = _spelling_map_cached(norm)
    return {pc: cached[pc] for pc in range(12)}


def _LETTER_SEMITONES_PC(letter: str) -> int:
    return LETTER_SEMITONES[letter]


def _raised_letter_order() -> list[str]:
    # Prefer raised 4th (leading tone to dominant) and raised 1st/5th before others.
    return ["C", "F", "G", "D", "A", "E", "B"]


def _lowered_letter_order() -> list[str]:
    return ["B", "E", "A", "D", "G", "C", "F"]


def spell_pc_on_letter(pc: int, step: str) -> tuple[str, int]:
    """(step, alter) so that natural_pc(step) + alter == pc (mod 12), |alter|<=2."""
    step_u = step.upper()
    if step_u not in LETTER_SEMITONES:
        raise TheoryError(f"Invalid pitch letter '{step}'")
    base = LETTER_SEMITONES[step_u]
    for alter in (0, 1, -1, 2, -2):
        if (base + alter) % 12 == pc % 12:
            return step_u, alter
    # A specified letter can require more than two accidentals.
    raise TheoryError(f"Pitch class {pc} cannot be spelled on {step} within double accidentals")


def spell_midi_on_letter(midi: int, step: str, alter: int | None = None) -> str:
    """Exact spelled string for MIDI ``midi`` on letter ``step`` (and optional alter)."""
    m = int(midi)
    s = step.upper()
    base = LETTER_SEMITONES[s]
    if alter is None:
        # Choose octave and alter together.
        for cand_alter in (0, 1, -1, 2, -2):
            if (base + cand_alter - m) % 12 == 0:
                alter = cand_alter
                break
        else:  # pragma: no cover - defensive
            alter = 0
    # Find octave so (octave+1)*12 + base + alter == midi exactly.
    octave = (m - base - int(alter)) // 12 - 1
    return spelled_from_parts(s, int(alter), octave)


def spelled_from_parts(step: str, alter: int, octave: int) -> str:
    acc = "#" * alter if alter > 0 else ("b" * (-alter))
    return f"{step.upper()}{acc}{octave}"


def spelled_to_parts(spelled: str) -> tuple[str, int, int, int]:
    match = SPELLED_RE.match(str(spelled or ""))
    if not match:
        raise TheoryError(f"Invalid spelled pitch '{spelled}'")
    step = match.group(1).upper()
    token = match.group(2) or ""
    octave = int(match.group(3))
    if token == "x":
        alter = 2
    elif token.startswith("#"):
        alter = len(token)
    elif token.startswith("b"):
        alter = -len(token)
    else:
        alter = 0
    midi = (octave + 1) * 12 + LETTER_SEMITONES[step] + alter
    return step, alter, octave, midi


def spell_midi(midi: int, key_name: str = "C major") -> str:
    """Spell a MIDI pitch in a key; always preserves the exact MIDI pitch."""
    m = int(midi)
    letter, alter = _spelling_map_cached(normalize_key_text(key_name))[m % 12]
    return spell_midi_on_letter(m, letter, alter)


def spell_midi_contextual(
    midi: int,
    key_name: str = "C major",
    *,
    prev_midi: int | None = None,
    next_midi: int | None = None,
    chord_midis: Iterable[int] = (),
) -> str:
    """Context-aware spelling within a key (melodic minor 6th & chord thirds).

    - Melodic minor: raised 6th degree (e.g. F# in A minor) when approached from
      below/stepwise and moving toward the leading tone, or in a rising line
      between scale degree 5 and 7.
    - Chord context: when simultaneous chord tones form a tertian stack, spell
      on stacked letter thirds from the chord root (e.g. Ab-C-Eb never G#-C-D#).
    - Otherwise falls back to key-signature spelling (``spell_midi``).
    """
    m = int(midi)
    pc = m % 12
    norm = normalize_key_text(key_name)
    is_minor = key_is_minor(norm)
    _tl, _ta, tonic_pc = key_tonic_parts(norm)

    # 1. Chord-tone tertian spelling if this note belongs to a clear tertian chord.
    chord_pcs = sorted({int(p) % 12 for p in chord_midis if p is not None})
    if len(chord_pcs) >= 3 and pc in chord_pcs:
        sp = _tertian_spelling_for_pc(pc, chord_pcs, m, norm)
        if sp is not None:
            return sp

    # 2. Melodic minor raised sixth degree in ascending leading-tone motion.
    if is_minor:
        sixth_letter = LETTERS[(LETTERS.index(norm.split()[0][0]) + 5) % 7]
        sixth_nat_pc = (LETTER_SEMITONES[sixth_letter] + key_alters_for_name(norm)[sixth_letter]) % 12
        raised_sixth_pc = (sixth_nat_pc + 1) % 12
        leading_pc = (tonic_pc + 11) % 12
        dominant_pc = (tonic_pc + 7) % 12
        if pc == raised_sixth_pc:
            rising_to_leading = (
                (next_midi is not None and next_midi % 12 == leading_pc and m < next_midi)
                or (prev_midi is not None and prev_midi % 12 in (dominant_pc, sixth_nat_pc) and next_midi is not None and next_midi > m)
            )
            if rising_to_leading:
                return spell_midi_on_letter(m, sixth_letter, spell_pc_on_letter(pc, sixth_letter)[1])
    return spell_midi(m, norm)


# Tertian chord templates: semitone offsets from root -> quality kind.
_TERTIAN_TEMPLATES: list[tuple[tuple[int, ...], str]] = [
    ((0, 4, 7, 11), "maj7"),
    ((0, 3, 7, 10), "min7"),
    ((0, 4, 7, 10), "dom7"),
    ((0, 3, 6, 10), "halfdim7"),
    ((0, 3, 6, 9), "dim7"),
    ((0, 4, 8), "aug"),
    ((0, 3, 6), "dim"),
    ((0, 4, 7), "maj"),
    ((0, 3, 7), "min"),
]


def _tertian_spelling_for_pc(pc: int, chord_pcs: list[int], midi: int, key_name: str) -> str | None:
    """If chord_pcs matches a tertian chord, spell pc on the proper stacked-third letter."""
    for root_pc in chord_pcs:
        for intervals, _q in _TERTIAN_TEMPLATES:
            if {(root_pc + i) % 12 for i in intervals} != set(chord_pcs):
                continue
            # Root letter: prefer diatonic root in key, else conventional sharp/flat root.
            root_spelling = _best_root_spelling(root_pc, intervals, key_name)
            if root_spelling is None:
                continue
            root_letter, root_alter = root_spelling
            root_idx = LETTERS.index(root_letter)
            # Stack in thirds: offsets 0, 2, 4, 6 letter steps for root, 3rd, 5th, 7th.
            letter_step_offsets = [0, 2, 4, 6][: len(intervals)]
            rel_semi = (pc - root_pc) % 12
            if rel_semi not in intervals:
                continue
            pos = intervals.index(rel_semi)
            target_letter = LETTERS[(root_idx + letter_step_offsets[pos]) % 7]
            cand = spell_midi_on_letter(midi, target_letter)
            try:
                _c_step, c_alter, _c_oct, c_midi = spelled_to_parts(cand)
            except TheoryError:
                return None
            if c_midi != midi or abs(c_alter) > 2:
                return None
            return cand
    return None


def _best_root_spelling(root_pc: int, intervals: tuple[int, ...], key_name: str) -> tuple[str, int] | None:
    """Pick a root letter whose third/fifth alters stay within double accidentals."""
    alters = key_alters_for_name(key_name)
    candidates: list[tuple[float, str, int]] = []
    for letter in LETTERS:
        for alt in (alters[letter], 0, 1, -1, 2, -2):
            if (LETTER_SEMITONES[letter] + alt) % 12 != root_pc:
                continue
            ok = True
            penalty = abs(alt - alters[letter]) + (0.0 if alt == alters[letter] else 0.6)
            r_idx = LETTERS.index(letter)
            for pos, semi in enumerate(intervals):
                l_step = [0, 2, 4, 6][pos]
                t_letter = LETTERS[(r_idx + l_step) % 7]
                target_pitch_pc = (root_pc + semi) % 12
                # Find t_alter near target pitch class with natural octave placement.
                try:
                    _tl, t_alter = spell_pc_on_letter(target_pitch_pc, t_letter)
                except TheoryError:  # This root would require a triple accidental.
                    ok = False
                    break
                penalty += 0.25 * max(0, abs(t_alter) - 1) + (0.1 if t_alter != 0 and alters.get(t_letter, 0) != t_alter else 0.0)
            if ok:
                candidates.append((penalty, letter, alt))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], LETTERS.index(item[1])))
    _score, letter, alt = candidates[0]
    return letter, alt


# ---------------------------------------------------------------------------
# Meter and metric hierarchy
# ---------------------------------------------------------------------------

def parse_meter_ratio(meter: str) -> tuple[int, int]:
    try:
        num_s, den_s = str(meter).split("/", 1)
        num, den = int(num_s), int(den_s)
    except Exception as exc:  # noqa: BLE001
        raise TheoryError(f"Invalid time signature '{meter}'") from exc
    if not (1 <= num <= 64) or den not in (1, 2, 4, 8, 16, 32) or num % 1:
        raise TheoryError(f"Unsupported time signature '{meter}'")
    return num, den


def meter_quarters(meter: str) -> float:
    num, den = parse_meter_ratio(meter)
    return round(num * 4.0 / den, 6)


def is_compound_meter(meter: str) -> bool:
    """Compound meter: 6, 9, 12 beats of eighth/quarter units grouped in 3s.

    6/8, 9/8, 12/8 and 6/4, 9/4, 12/4 are compound (dotted beat); 3/8 is
    conventionally a single compound beat as well.
    """
    num, den = parse_meter_ratio(meter)
    if num == 3 and den in (8, 16):
        return True
    return num % 3 == 0 and num >= 6 and den in (4, 8, 16)


def meter_beat_q(meter: str) -> float:
    """Conductor's beat duration in quarter notes (dotted quarter = 1.5 in 6/8)."""
    num, den = parse_meter_ratio(meter)
    unit_q = 4.0 / den
    if is_compound_meter(meter):
        return round(unit_q * 3.0, 6)
    return round(unit_q, 6)


# Editorial defaults shared with music21's default 5/8 and 7/8 beams.
ASYMMETRIC_GROUPS = {'5/8': (2, 3), '7/8': (2, 2, 3)}


@lru_cache(maxsize=128)
def pulse_starts_q(meter: str) -> tuple[float, ...]:
    """Full-bar conducting pulses in quarters; bar end excluded."""
    if meter in ASYMMETRIC_GROUPS:
        groups = ASYMMETRIC_GROUPS[meter]
        return tuple(sum(groups[:i]) / 2 for i in range(len(groups)))
    beat = meter_beat_q(meter)
    return tuple(i * beat for i in range(round(meter_quarters(meter) / beat)))


def measure_pulses(meter: str, length_q: float, pickup: bool) -> list[float]:
    shift = meter_quarters(meter) - length_q if pickup else 0
    return [p - shift for p in pulse_starts_q(meter) if shift <= p < shift + length_q - EPS]


def meter_half_bar_q(meter: str | None) -> float:
    """Half-bar metric level in quarter notes (0 if meter has no half-bar split)."""
    if meter is None:
        return 0.0
    try:
        num, den = parse_meter_ratio(meter)
    except TheoryError:
        return 0.0
    length_q = num * 4.0 / den
    if is_compound_meter(meter):
        beat = meter_beat_q(meter)
        n_beats = length_q / beat
        if abs(n_beats - round(n_beats)) < 1e-6 and int(round(n_beats)) % 2 == 0 and int(round(n_beats)) >= 4:
            return round(length_q / 2.0, 6)
        return 0.0
    # Simple meters: 4/4, 4/2, 4/8 split in 2+2 beats; cut time 2/2 splits into two half-note beats.
    if num in (4, 8) and not is_compound_meter(meter):
        return round(length_q / 2.0, 6)
    if num == 2 and den == 2:
        return round(length_q / 2.0, 6)
    return 0.0


def metric_units_q(meter: str) -> list[float]:
    """Metric hierarchy levels (strongest first) in quarter notes.

    Simple meter (e.g. 4/4): bar (4), half-bar (2), beat (1), half-beat (0.5)...
    Compound meter (e.g. 6/8): bar (3), compound beat (1.5), eighth (0.5),
    sixteenth (0.25)... — never 0.75, because dotted beats divide into three.
    Triplet subdivision levels (1/3 of beat, etc.) are also included so triplet
    positions receive their correct metric level.
    """
    length_q = meter_quarters(meter)
    beat_q = meter_beat_q(meter)
    half_bar = meter_half_bar_q(meter)
    vals: set[float] = {round(length_q, 6), round(beat_q, 6)}
    if half_bar > 0 and half_bar < length_q - EPS:
        vals.add(round(half_bar, 6))
    if is_compound_meter(meter):
        unit = beat_q / 3.0  # eighth in 6/8, quarter in 6/4
        v = unit
        while v >= 1.0 / 48.0 - 1e-9:
            vals.add(round(v, 6))
            v /= 2.0
    else:
        v = beat_q / 2.0
        while v >= 1.0 / 64.0 - 1e-9:
            vals.add(round(v, 6))
            v /= 2.0
        # Triplet grid subdivisions of the beat (1/3 of a beat and its halves).
        t = beat_q / 3.0
        while t >= 1.0 / 48.0 - 1e-9:
            vals.add(round(t, 6))
            t /= 2.0
    return sorted((v for v in vals if v > 1e-6), reverse=True)


def _is_int_multiple(x: float, unit: float) -> bool:
    r = x / unit
    return abs(r - round(r)) < 1e-4


def metric_level(pos_q: float, meter: str) -> float:
    """Largest metric unit that evenly divides ``pos_q`` (0 has bar level)."""
    p = float(pos_q)
    length_q = meter_quarters(meter)
    if abs(p % length_q) < 1e-4 or abs(p % length_q - length_q) < 1e-4:
        return round(length_q, 6)
    for u in metric_units_q(meter):
        if _is_int_multiple(p, u):
            return u
    return 0.0


# Values usable as a single note/rest glyph without ties (at most one dot in
# automatic decomposition, plus 3:2 tuplets when requested). Exact rationals
# prevent cumulative float drift on triplet grids.
_SIMPLE_NOTE_FRACS: tuple[Fraction, ...] = tuple(
    Fraction(*p)
    for p in (
        (4, 1), (3, 1), (2, 1), (3, 2), (1, 1), (3, 4), (1, 2), (3, 8),
        (1, 4), (3, 16), (1, 8), (3, 32), (1, 16), (3, 64), (1, 32), (1, 64),
    )
)
_TRIPLET_FRACS: tuple[Fraction, ...] = (
    Fraction(8, 3), Fraction(4, 3), Fraction(2, 3), Fraction(1, 3), Fraction(1, 6), Fraction(1, 12),
)
_SIMPLE_NOTE_VALUES: tuple[float, ...] = tuple(float(v) for v in _SIMPLE_NOTE_FRACS)
_TRIPLET_VALUES: tuple[float, ...] = tuple(float(v) for v in _TRIPLET_FRACS)


@lru_cache(maxsize=16384)
def _to_frac_cached(xf: float) -> Fraction:
    for den in (1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64):
        num = round(xf * den)
        if abs(num / den - xf) <= 1e-5:
            return Fraction(num, den)
    return Fraction(str(round(xf, 6))).limit_denominator(192)


def _to_frac(x: float | int | Fraction) -> Fraction:
    """Exact musical rational for notation durations/onsets (snaps grid within 1e-5)."""
    if isinstance(x, Fraction):
        return x
    return _to_frac_cached(float(x))


@lru_cache(maxsize=256)
def _meter_params_cached(meter: str) -> tuple[Fraction, Fraction, Fraction, bool, tuple[Fraction, ...]]:
    meter_len_f = _to_frac(meter_quarters(meter))
    half_bar_q = meter_half_bar_q(meter)
    half_bar_f = _to_frac(half_bar_q) if half_bar_q > 0 else Fraction(0)
    beat_f = _to_frac(meter_beat_q(meter))
    compound = is_compound_meter(meter)
    units_f = tuple(sorted({_to_frac(u) for u in metric_units_q(meter) if u > 1e-9}, reverse=True))
    return meter_len_f, half_bar_f, beat_f, compound, units_f


def _units_frac_for_meter(meter: str) -> list[Fraction]:
    return list(_meter_params_cached(meter)[4])


def _round_q(v: float) -> float:
    return round(float(v), 6)


def is_standard_note_value(dur_q: float, *, allow_double_dots: bool = False, allow_triplets: bool = True) -> bool:
    """True when ``dur_q`` corresponds to one notehead value (no tie needed)."""
    d = float(dur_q)
    for base in (4.0, 2.0, 1.0, 0.5, 0.25, 0.125, 0.0625):
        factors = (1.0, 1.5, 1.75) if allow_double_dots else (1.0, 1.5)
        for f in factors:
            if abs(base * f - d) <= 1e-4:
                return True
            if allow_triplets and abs(base * f * 2.0 / 3.0 - d) <= 1e-4 and f != 1.75:
                return True
    return False


def _span_units(pos: Fraction, dur: Fraction, beat: Fraction, units: tuple[Fraction, ...]) -> tuple[Fraction, ...]:
    # Straight subdivisions cannot be split at a triplet boundary and vice versa.
    # Both the cleanliness test and the recursive split must use this same grid.
    if (pos * 64).denominator == 1 and (dur * 64).denominator == 1:
        return tuple(u for u in units if 64 % u.denominator == 0)
    return tuple(u for u in units if (u / beat * 3).denominator == 1)


def is_metric_clean(
    onset_q: float,
    dur_q: float,
    meter: str,
    *,
    pickup: bool = False,
    measure_length_q: float | None = None,
    for_rest: bool = False,
) -> bool:
    """True if a note/rest starting at ``onset_q`` of length ``dur_q`` respects meter.

    Applies classic notation rules (Gould, *Behind Bars*, ch. 2 "Beaming and
    grouping"; Read, *Music Notation*, rhythm chapter):

    1. Whole-measure rests and full-bar sustained notes are clean.
    2. A note/rest must not obscure a stronger metric pulse:
       - every internal boundary ``b`` must have ``level(b) < dur_q`` (the note's
         value dominates the division it spans), and
       - the starting metric position must be at least as strong as internal
         boundaries (``level(pos) >= level(b)``), so a note never starts on a
         weak subdivision and swallows a stronger beat or half-bar.
    3. Idiomatic syncopation exceptions (notes only, never rests):
       - **Offbeat quarter syncopation**: a quarter note starting on an eighth
         offbeat within a half-bar (not crossing the half-bar itself) is standard
         in simple x/4 meters.
       - **Dotted-quarter syncopation**: a dotted quarter starting on an eighth
         offbeat and not crossing the half-bar (e.g. ``♪ ♩. ♩`` in 4/4) is standard.
    4. Compound-meter beat integrity: a span may not cross a dotted-beat boundary
       and stop inside the next dotted beat (e.g. a half note ``0..2`` in 6/8 is
       written dotted-quarter tied to eighth ``1.5 + 0.5``). Spans aligned to whole
       dotted beats (e.g. dotted half ``0..3`` in 12/8 or full-bar ``0..3`` in 6/8)
       remain clean.
    5. Pickup measures align to the metric grid of the parent bar's tail (e.g. a
       1-beat pickup in 4/4 starts on beat 4, metric position 3.0).
    """
    d = _to_frac(dur_q)
    o = _to_frac(onset_q)
    if d <= 0:
        return True
    try:
        meter_len_f, half_bar_f, beat_f, compound, units_f = _meter_params_cached(meter)
    except TheoryError:
        return False
    bar_len_f = _to_frac(measure_length_q) if measure_length_q is not None else meter_len_f
    if o < 0 or o + d > bar_len_f:
        return False

    # Metric position relative to a full bar's start (pickup sits at bar tail).
    metric_off = (meter_len_f - bar_len_f) if pickup else Fraction(0)
    pos = metric_off + o
    end = pos + d

    # Full-measure rest (or full-bar note in compound/simple meters).
    if not pickup and o == 0 and d == bar_len_f and bar_len_f == meter_len_f:
        return True

    if meter in ASYMMETRIC_GROUPS and any(pos < b < end for b in pulse_starts_q(meter)):
        return False

    bar_f = meter_len_f
    # On triplet grids, binary mid-beat subdivisions (1/2 beat, 1/4 beat...) do not
    # subdivide the triplet pulse; only bar/beat levels and triplet subdivisions apply.
    units_eff = _span_units(pos, d, beat_f, units_f)
    max_internal_level = Fraction(0)
    for u in units_eff:
        k = (pos // u) + 1
        b = k * u
        if b < end:
            max_internal_level = u
            break

    half_bar_crossed = False
    if half_bar_f > 0:
        hb = ((pos // half_bar_f) + 1) * half_bar_f
        if pos < hb < end and hb % bar_f != 0:
            half_bar_crossed = True

    if max_internal_level == 0:
        return True

    # Exact position metric level on fractions:
    pos_level_f = bar_f if pos % bar_f == 0 else Fraction(0)
    if pos_level_f == 0:
        for u in units_eff:
            if pos % u == 0:
                pos_level_f = u
                break

    rule_a = max_internal_level < d
    rule_b = pos_level_f >= max_internal_level

    if rule_a and rule_b and not (compound and half_bar_crossed and pos_level_f < half_bar_f):
        if compound:
            starts_on_beat = pos % beat_f == 0
            length_whole_beats = d % beat_f == 0
            if not (starts_on_beat and length_whole_beats):
                # Reject spans crossing a dotted-beat boundary into the next beat.
                bb = ((pos // beat_f) + 1) * beat_f
                if pos < bb < end:
                    return False
        return True

    # Syncopation exceptions (notes only).
    if not for_rest and not compound:
        bar_or_half = half_bar_f if half_bar_f > 0 else bar_f
        # Offbeat quarter syncopation inside a half-bar (simple meters).
        if (
            d == beat_f
            and (pos / beat_f) % 1 == Fraction(1, 2)
            and max_internal_level < bar_or_half
        ):
            return True
        # Dotted-quarter syncopation in simple quarter-beat meters (eighth - dotted quarter - eighth).
        if (
            beat_f == 1
            and d == Fraction(3, 2)
            and pos % 1 == Fraction(1, 2)
            and max_internal_level < bar_or_half
        ):
            return True
    return False


def decompose_metric(
    onset_q: float,
    dur_q: float,
    meter: str,
    *,
    pickup: bool = False,
    measure_length_q: float | None = None,
    for_rest: bool = False,
    allow_triplets: bool = True,
) -> list[float]:
    """Split ``dur_q`` starting at ``onset_q`` into metric-clean notatable pieces.

    Idempotent: decomposing an already clean piece returns ``[piece]`` unchanged.
    Ties must be applied by the caller between consecutive returned pieces for
    pitched notes (rests never tie). Uses exact rational arithmetic so triplet
    thirds never accumulate floating-point drift.
    """
    o_f = _to_frac(onset_q)
    d_f = _to_frac(dur_q)
    if d_f <= 0:
        return []
    try:
        meter_len_f = _to_frac(meter_quarters(meter))
        bar_len_f = _to_frac(measure_length_q) if measure_length_q is not None else meter_len_f
    except TheoryError:
        meter_len_f = Fraction(4)
        bar_len_f = Fraction(4)

    clean_kw = dict(pickup=pickup, measure_length_q=bar_len_f, for_rest=for_rest)
    if for_rest and not pickup and o_f == 0 and d_f == bar_len_f:
        return [float(d_f)]
    allow_trip = allow_triplets
    pieces = _split_recursive(o_f, d_f, meter, clean_kw, allow_trip, bar_len_f, depth=0)

    # Guarantee exact sum with original dur_q (float precision, exact on all grids).
    floats = [float(v) for v in pieces]
    diff = float(dur_q) - sum(floats)
    if floats and abs(diff) > 1e-9:
        floats[-1] = round(floats[-1] + diff, 9)
    return floats


def _strongest_internal_split(pos: Fraction, end: Fraction, units_f: tuple[Fraction, ...], meter_len_f: Fraction, bar_f: Fraction, metric_off: Fraction) -> Fraction | None:
    """First multiple of the strongest metric unit strictly inside (pos, end)."""
    for u in units_f:
        # Only search boundaries inside the bar's metric span.
        k = (pos // u) + 1
        b = k * u
        if b < end:
            return b
    return None


def _split_recursive(
    o_f: Fraction,
    d_f: Fraction,
    meter: str,
    clean_kw: dict[str, Any],
    allow_trip: bool,
    bar_len_f: Fraction,
    *,
    depth: int,
) -> list[Fraction]:
    if d_f <= 0:
        return []
    if is_metric_clean(o_f, d_f, meter, **clean_kw):
        # Clean span: emit directly if it is a single notehead value OR an exact
        # clean duration that the caller's notehead mapper supports; otherwise
        # fall through to standard-value decomposition below.
        if d_f in _SIMPLE_NOTE_FRACS or (allow_trip and d_f in _TRIPLET_FRACS):
            return [d_f]

    meter_len_f, _hb, _bf, _comp, units_f = _meter_params_cached(meter)
    metric_off = (meter_len_f - bar_len_f) if clean_kw.get("pickup") else Fraction(0)
    pos_g = metric_off + o_f
    end_g = pos_g + d_f
    units_f = _span_units(pos_g, d_f, _bf, units_f)

    # 1. Prefer splitting at the strongest metric boundary inside the span.
    b_split = None
    if meter in ASYMMETRIC_GROUPS:
        b_split = next((Fraction(b) for b in pulse_starts_q(meter) if pos_g < b < end_g), None)
    if b_split is None:
        b_split = _strongest_internal_split(pos_g, end_g, units_f, meter_len_f, bar_len_f, metric_off)
    if b_split is not None and depth < 64:
        o_left = o_f
        d_left = (b_split - metric_off) - o_f
        o_right = b_split - metric_off
        d_right = d_f - d_left
        left_parts = _split_recursive(o_left, d_left, meter, clean_kw, allow_trip, bar_len_f, depth=depth + 1)
        right_parts = _split_recursive(o_right, d_right, meter, clean_kw, allow_trip, bar_len_f, depth=depth + 1)
        return left_parts + right_parts

    # 2. Greedy largest clean standard value (handles non-grid / tiny residuals).
    allowed = sorted(set(_SIMPLE_NOTE_FRACS) | (set(_TRIPLET_FRACS) if allow_trip else set()), reverse=True)
    out: list[Fraction] = []
    cursor = o_f
    remaining = d_f
    guard = 0
    while remaining > 0:
        guard += 1
        if guard > 128:
            if out:
                out[-1] += remaining
            else:
                out.append(remaining)
            break
        picked: Fraction | None = None
        for v in allowed:
            if v <= remaining and is_metric_clean(cursor, v, meter, **clean_kw):
                picked = v
                break
        if picked is None:
            # Advance to next fine metric grid point (guaranteed clean sub-quantum).
            step = min(remaining, max(Fraction(1, 16), _next_grid_step(cursor, allow_trip)))
            picked = step
        out.append(picked)
        cursor += picked
        remaining -= picked
    return out


def _next_grid_step(cursor: Fraction, allow_trip: bool) -> Fraction:
    unit = Fraction(1, 24) if allow_trip else Fraction(1, 16)
    nxt = ((cursor // unit) + 1) * unit
    return nxt - cursor


def _on_binary_64_grid(x: float) -> bool:
    v = float(x) * 64.0
    return abs(v - round(v)) < 1e-3


# ---------------------------------------------------------------------------
# Measure accidental state machine
# ---------------------------------------------------------------------------

def accidental_xml_name(value: str) -> str:
    """Normalize a score_doc accidental name to a MusicXML 4.0 token."""
    if value == "double-flat":
        return "flat-flat"
    if value in ("sharp", "flat", "natural", "double-sharp", "flat-flat"):
        return value
    return value


def compute_measure_accidentals(
    voices_notes: Iterable[Any],
    fifths: int,
    *,
    honor_explicit: bool = True,
) -> dict[str, str]:
    """Return ``{note_id: musicxml_accidental}`` for notes that need a glyph.

    Simulates the measure in chronological order per ``(staff, step, octave)``
    across all voices (since MusicXML ``<backup>`` shares staff state between
    voices). Starts from the key signature ``fifths``.

    Rules (W3C MusicXML 4.0 + Gould *Behind Bars*):
    - ``<alter>`` encodes sounding/written pitch alteration; ``<accidental>`` is
      the printed glyph. A non-key-signature ``alter`` MUST get an ``<accidental>``
      glyph or the renderer draws a natural/wrong note (empty ``<g class="accid">``).
    - A note whose ``alter`` differs from the current bar state for its
      ``(staff, step, octave)`` gets ``<accidental>`` and updates that state.
    - Tied continuations (``tie`` containing ``stop``) carry no accidental glyph,
      and per Gould an accidental on a note tied across a barline applies only to
      that tied note — it does not alter the prevailing bar state for subsequent
      fresh attacks later in the bar.
    - Explicit user accidental overrides (``note["accidental"]``) are honored on
      fresh attacks when consistent with the spelled pitch's alter.
    """
    state: dict[tuple[int, str, int], int] = {}
    sig_alters = key_signature_alters(int(fifths))
    pending: list[tuple[float, int, int, dict[str, Any]]] = []
    for v_idx, item in enumerate(voices_notes):
        # Accept either (staff, notes_iterable) pairs or plain notes iterables.
        staff_default = 0
        notes_iter = item
        if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], int):
            staff_default = item[0]
            notes_iter = item[1]
        for n in notes_iter:
            if n.get("rest") or not n.get("id"):
                continue
            try:
                staff = int(n.get("_staff", staff_default))
            except Exception:  # noqa: BLE001
                staff = staff_default
            onset = float(n.get("onset_q", 0.0))
            pitch = int(n.get("pitch") or 0)
            pending.append((round(onset, 5), staff, pitch, n))
    pending.sort(key=lambda item: (item[0], item[1], item[2], str(item[3].get("id"))))

    out: dict[str, str] = {}
    for _onset, staff, _pitch, note in pending:
        try:
            step, alter, octave, _midi = spelled_to_parts(str(note.get("spelled") or ""))
        except TheoryError:
            continue
        key = (staff, step, octave)
        current = state.get(key, sig_alters.get(step, 0))
        tie = note.get("tie")
        tied_in = tie in ("stop", "continue")
        explicit = note.get("accidental") if honor_explicit else None
        if tied_in:
            # Tied continuation: no glyph, do not change prevailing bar state.
            continue
        glyph: str | None = None
        if explicit:
            exp_alter = ACCIDENTAL_ALTER_BY_NAME.get(str(explicit))
            if exp_alter is None or exp_alter == alter:
                glyph = accidental_xml_name(str(explicit))
            elif alter != current:
                glyph = ACCIDENTAL_NAME_BY_ALTER.get(alter)
        elif alter != current:
            glyph = ACCIDENTAL_NAME_BY_ALTER.get(alter)
        if glyph:
            out[str(note["id"])] = glyph
        # Fresh attack establishes the accidental state for this (staff, step, octave).
        if alter != current or explicit:
            state[key] = alter
    return out


# ---------------------------------------------------------------------------
# Transposition (keys, pitches, circle of fifths, MusicXML <transpose>)
# ---------------------------------------------------------------------------

def fifths_delta_for_semitones(semitones: int) -> int:
    """Circle-of-fifths shift ``d`` in [-6, 6] with ``7*d ≡ semitones (mod 12)``."""
    d = (7 * int(semitones)) % 12
    if d > 6:
        d -= 12
    return d


# Canonical simple-interval diatonic steps for chromatic remainders in (-12, 12).
_DIATONIC_FOR_REMAINDER = {0: 0, 1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 6: 3, 7: 4, 8: 5, 9: 5, 10: 6, 11: 6}


def musicxml_transpose_parts(semitones: int) -> tuple[int, int, int | None] | None:
    """Return ``(diatonic, chromatic, octave_change)`` for MusicXML ``<transpose>``.

    W3C MusicXML 4.0 normative semantics: sounding = written + diatonic steps +
    chromatic semitones + octave-change octaves. ``<octave-change>`` is omitted
    for intervals of less than an octave (``abs(semitones) < 12``), and ``diatonic``
    never uses 0 except for pure octave/unison transpositions (avoiding the
    ``dd1``/``AA1`` enharmonic trap when ``diatonic=0, chromatic=-2``).
    """
    c = int(semitones)
    if c == 0:
        return None
    # Truncate toward zero so the remainder stays in (-12, 12).
    oc = math.trunc(c / 12.0)
    rem = int(c - 12 * oc)
    d = _DIATONIC_FOR_REMAINDER[abs(rem)] * (1 if rem >= 0 else -1)
    return d, rem, (oc if oc != 0 else None)


# Diatonic letter-step offsets for simple intervals (m2/M2, m3/M3, ..., m7/M7).
_INTERVAL_LETTER_STEPS = [0, 1, 1, 2, 2, 3, 3, 4, 5, 5, 6, 6]


def transpose_spelled_interval(spelled: str, semitones: int) -> str | None:
    """Transpose a spelled pitch by ``semitones`` preserving interval letter steps.

    Returns None when the resulting spelling would need more than a double
    sharp/flat (caller can fall back to key-based spelling).
    """
    try:
        step, _alter, _oct, midi = spelled_to_parts(spelled)
    except TheoryError:
        return None
    s = int(semitones)
    if s == 0:
        return spelled
    target_midi = midi + s
    if not 0 <= target_midi <= 127:
        return None
    sign = 1 if s > 0 else -1
    mag = abs(s)
    octaves, rem = divmod(mag, 12)
    letter_steps = sign * (octaves * 7 + _INTERVAL_LETTER_STEPS[rem])
    target_step = LETTERS[(LETTERS.index(step) + letter_steps) % 7]
    target_base_pc = LETTER_SEMITONES[target_step]
    # Natural pitch of target_step in octave ``target_midi`` region:
    nat_midi = (target_midi // 12) * 12 + target_base_pc
    best: tuple[int, int] | None = None
    for octave_shift in (0, -1, 1):
        cand_nat = (target_midi // 12 + octave_shift) * 12 + target_base_pc
        alter = target_midi - cand_nat
        if abs(alter) <= 2:
            penalty = abs(alter)
            if best is None or penalty < best[0]:
                best = (penalty, alter)
    if best is None:
        return None
    octave = (target_midi - target_base_pc - best[1]) // 12 - 1
    return spelled_from_parts(target_step, best[1], octave)


def transpose_key_name(key_name: str, semitones: int) -> str:
    """Transpose a key signature (major/minor) by ``semitones`` using fifths math.

    Keeps the result inside the 30 standard keys (-7..+7 fifths) by picking the
    enharmonic spelling closest to the ideal circle-of-fifths shift.
    """
    norm = normalize_key_text(key_name)
    is_minor = key_is_minor(norm)
    _tl, _ta, old_tonic_pc = key_tonic_parts(norm)
    old_fifths = key_fifths_strict(norm)
    s = int(semitones)
    if s == 0:
        return norm
    new_tonic_pc = (old_tonic_pc + s) % 12
    ideal_fifths = old_fifths + fifths_delta_for_semitones(s)
    table = MINOR_KEYS_BY_FIFTHS if is_minor else MAJOR_KEYS_BY_FIFTHS
    candidates: list[tuple[int, int, str]] = []
    for fifths, name in table.items():
        if key_tonic_pc(name) != new_tonic_pc:
            continue
        score = (abs(fifths - ideal_fifths), abs(fifths))
        candidates.append((score[0], score[1], name))
    if candidates:
        candidates.sort()
        return candidates[0][2]
    # Fallback for unusual semitone shifts: spell tonic via interval and use
    # fifths congruence modulo 12 nearest zero.
    tbl = MINOR_KEYS_BY_FIFTHS if is_minor else MAJOR_KEYS_BY_FIFTHS
    f = ideal_fifths
    while f > 7:
        f -= 12
    while f < -7:
        f += 12
    # Verify tonic pitch class matches f*7 (+9 for minor).
    expected_pc = ((7 * f) % 12 + (9 if is_minor else 0)) % 12
    if expected_pc != new_tonic_pc:
        for fifths, name in tbl.items():
            if key_tonic_pc(name) == new_tonic_pc:
                return name
    return tbl[f]


def written_key_for_concert(concert_key: str, part_transpose: int) -> str:
    """Written key signature name for a part whose transpose is ``part_transpose``.

    ``part_transpose`` is added to written pitch to get sounding pitch, so a
    B♭ clarinet (transpose=-2) playing concert C major reads written D major.
    """
    t = int(part_transpose)
    if t == 0:
        return normalize_key_text(concert_key)
    return transpose_key_name(concert_key, -t)


def concert_key_for_written(written_key: str, part_transpose: int) -> str:
    t = int(part_transpose)
    if t == 0:
        return normalize_key_text(written_key)
    return transpose_key_name(written_key, t)


def transpose_chord_symbol(symbol: str, semitones: int) -> str:
    """Transpose a chord symbol root and optional slash bass by ``semitones``."""
    text = str(symbol or "").strip()
    if not text or semitones == 0 or text.upper() in ("N.C.", "NC", "NONE", "-"):
        return text
    m = re.match(r"^\s*([A-Ga-g])(#{1,2}|b{1,2})?(.*)$", text)
    if not m:
        return text
    root_letter, root_acc, rest = m.group(1).upper(), m.group(2) or "", m.group(3)
    root_spelled = f"{root_letter}{root_acc}4"
    try:
        _s, _a, _o, root_midi = spelled_to_parts(root_spelled)
    except TheoryError:
        return text
    new_root_pc = (root_midi + semitones) % 12
    prefer_flat = "b" in root_acc
    prefer_sharp = "#" in root_acc
    new_root = pc_to_name(new_root_pc, prefer_flat=prefer_flat, prefer_sharp=prefer_sharp)
    suffix = rest
    new_bass: str | None = None
    if "/" in rest:
        before_slash, bass_text = rest.rsplit("/", 1)
        bm = re.match(r"^\s*([A-Ga-g])(#{1,2}|b{1,2})?\s*$", bass_text)
        if bm:
            b_spelled = f"{bm.group(1).upper()}{bm.group(2) or ''}4"
            try:
                _bs, _ba, _bo, b_midi = spelled_to_parts(b_spelled)
                b_pc = (b_midi + semitones) % 12
                new_bass = pc_to_name(b_pc, prefer_flat=bm.group(2) == "b", prefer_sharp=bm.group(2) == "#")
                suffix = before_slash
            except TheoryError:
                pass
    return f"{new_root}{suffix}" + (f"/{new_bass}" if new_bass is not None else "")


def pc_to_name(pc: int, *, prefer_flat: bool = False, prefer_sharp: bool = False) -> str:
    sharp_names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    flat_names = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
    if prefer_flat and not prefer_sharp:
        return flat_names[pc % 12]
    if prefer_sharp and not prefer_flat:
        return sharp_names[pc % 12]
    # Default conventional spelling (C# minor/D major friendly mixture).
    default = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
    return default[pc % 12]
