"""Music-theory re-check (validation) and safe auto-fix for scores and MusicXML.

This module is the programmatic expression of music notation rules from
Gould's *Behind Bars* (2011), Read's *Music Notation* (1979), Kostka–Payne's
*Tonal Harmony* and the W3C MusicXML 4.0 specification.  It checks a Studio
``score_doc`` (or an arbitrary MusicXML document) against explicit, named
rules and returns structured findings with severity, location and the musical
principle behind each rule so the Studio UI, CLI and API all speak one language.

Safety policy for auto-fix (``autofix_score_theory`` / ``autofix_musicxml_theory``)
----------------------------------------------------------------------------------
* Only deterministic, reversible-in-meaning repairs are applied automatically:
  respelling to a MIDI-consistent spelling, syncing ``fifths`` to the key name,
  aligning concert keys of transposing parts, re-decomposing durations that are
  un-notatable or obscure metric beats into metric-clean tied pieces, repairing
  tie chains and tie spelling consistency, removing dangling slur references,
  and in MusicXML inserting missing ``<accidental>`` glyphs or canonical
  ``<transpose>`` fields, inserting/repairing missing ``<divisions>``, and
  removing unmatched ``<slur>`` and dangling ``<tie>/<tied>`` markers (without
  touching pitches or durations).
* Subjective or style-dependent rules (parallel fifths/octaves, unnecessary
  tie merges, courtesy accidentals, unparseable free-text chord labels) are
  reported as ``info``/``warning`` with ``fixable=False`` and are NEVER silently
  rewritten.
* Auto-fix preserves existing note/rest IDs wherever a note is not split, keeps
  provenance fields (``source_event_id``, ``source``, ``edited``), validates the
  result with ``validate_score_doc`` and is idempotent (running it twice on a
  fixed score makes zero further changes).
"""

from __future__ import annotations

import copy
import json
import math
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

from . import theory as _theory
from .chords import parse_chord_symbol
from .score_doc import (
    ACCIDENTALS,
    ARTICULATIONS,
    DYNAMICS,
    MAX_MEASURES,
    MAX_NOTES,
    MAX_PARTS,
    TIES,
    TRANSPOSE_LIMIT,
    TYPE_TO_Q,
    ScoreDocError,
    infer_duration_notation,
    key_from_fifths,
    key_fifths,
    key_is_minor,
    meter_quarters,
    normalize_meter,
    normalize_score_doc,
    parse_meter,
    part_transposition,
    spelled_to_parts,
    validate_score_doc,
)

THEORY_CHECK_VERSION = "1.0.0"
EPS = 1e-5

CATEGORY_LABELS: dict[str, str] = {
    "pitch_spelling": "Pitch & enharmonic spelling",
    "meter_barline": "Meter & barline structure",
    "rhythm_grouping": "Rhythm & note/rest grouping",
    "ties": "Ties (sustain ties)",
    "slurs": "Slurs & phrase marks",
    "accidentals_key": "Key signatures & accidentals",
    "harmony_chords": "Chord symbols & harmony",
    "transposition": "Transposing instruments",
    "expression_marks": "Tempo, dynamics & directions",
    "voice_leading": "Voice leading (advisory)",
}

_GOULD = "Gould, Behind Bars (2011)"
_READ = "Read, Music Notation (2nd ed., 1979)"
_KOSTKA = "Kostka, Payne & Almén, Tonal Harmony"
_MXML = "W3C MusicXML 4.0 Reference (https://www.w3.org/2021/06/musicxml40/)"

# code -> (category, default_severity, title, principle, reference, default_fixable)
_RULE_TABLE: dict[str, tuple[str, str, str, str, str, bool]] = {
    "pitch.invalid_midi": (
        "pitch_spelling", "error", "MIDI pitch outside [0, 127]",
        "MIDI note numbers are integers from 0 to 127; a pitch outside that range cannot be sounded or encoded.", _MXML, False,
    ),
    "pitch.rest_has_pitch": (
        "pitch_spelling", "error", "Rest carries a pitch",
        "A rest represents silence and must have <rest/> without a <pitch> element.", _MXML, True,
    ),
    "pitch.spelling_midi_mismatch": (
        "pitch_spelling", "error", "Spelled pitch does not match MIDI pitch",
        "The written step/accidental/octave (<pitch><step>+<alter>+<octave>) must sound the exact MIDI pitch (e.g. C#4 = 61, Db4 = 61; B#3 = 60).",
        f"{_MXML}; {_GOULD}, accidentals & enharmonic spelling.", True,
    ),
    "meter.invalid_meter": (
        "meter_barline", "error", "Unparseable or unsupported time signature",
        "Time signatures need positive integer beats over a power-of-two denominator (e.g. 4/4, 6/8, 7/8).", _MXML, True,
    ),
    "meter.length_mismatch": (
        "meter_barline", "warning", "Bar length disagrees with time signature",
        "A complete bar's total duration must equal its meter's measure length in quarter notes unless marked as an incomplete (pickup/final) bar.",
        f"{_GOULD}, irregular and incomplete bars.", True,
    ),
    "meter.pickup_flag_invalid": (
        "meter_barline", "warning", "Invalid pickup/anacrusis flag",
        "An anacrusis (pickup) is a shortened first bar (measure 0 in MusicXML) whose length is less than a full bar; later bars are never pickups.",
        f"{_GOULD}, pickup (anacrusis) notation.", True,
    ),
    "meter.voice_tiling": (
        "meter_barline", "error", "Voice does not tile its measure",
        "Within each voice on each staff, notes and rests must fill the bar from beat 1 to the barline without gaps, overlaps or notes crossing barlines.",
        f"{_GOULD}; {_MXML} (<backup> voice alignment).", True,
    ),
    "meter.barline_sync": (
        "meter_barline", "error", "Part barlines/meters not aligned across ensemble",
        "Simultaneous parts in a score must share barlines and time signatures at each measure so vertical alignment on the system is exact.", _MXML, True,
    ),
    "meter.measure_count_mismatch": (
        "meter_barline", "error", "Parts have different measure counts",
        "All parts of a score-partwise document span the same number of bar positions.", _MXML, True,
    ),
    "rhythm.unnotatable_duration": (
        "rhythm_grouping", "warning", "Duration has no single notehead value",
        "A single notehead can only represent simple, dotted/double-dotted or standard tuplet values (e.g. quarter, dotted quarter, eighth triplet); other durations must be written as tied notes.",
        f"{_GOULD}, note values and ties.", True,
    ),
    "rhythm.unmetric_note": (
        "rhythm_grouping", "warning", "Note grouping obscures the metric beat",
        "Notes must not cross the half-bar or obscure main beats in ways that hide the metre (e.g. a 3-beat note starting on beat 2 of 4/4 is written quarter tied to half; offbeat syncopations within a half-bar are idiomatic).",
        f"{_GOULD}, ch. 2 grouping and beaming; {_READ}.", True,
    ),
    "rhythm.rest_grouping": (
        "rhythm_grouping", "warning", "Rest grouping obscures the metre",
        "Rests are split rather than tied, so rest values must be grouped to reveal beat and half-bar boundaries (a full-bar rest uses a whole-measure rest symbol).",
        f"{_GOULD}, rests and grouping.", True,
    ),
    "rhythm.tuplet_metadata_mismatch": (
        "rhythm_grouping", "warning", "Stored note type/tuplets disagree with duration",
        "<type>, <dot/> and <time-modification> must encode the same duration as <duration> so MusicXML importers compute the correct sounding length.",
        _MXML, True,
    ),
    "tie.invalid_value": (
        "ties", "error", "Unknown tie value",
        "Tie types are limited to start, stop or continue (or none).", _MXML, True,
    ),
    "tie.rest_tie": (
        "ties", "error", "Tie attached to a rest",
        "Ties only connect two notes of identical pitch; rests are never tied (use a longer rest value instead).",
        f"{_GOULD}; {_MXML}.", True,
    ),
    "tie.dangling_start": (
        "ties", "warning", "Tie start has no continuation",
        "Every tie <start> must connect to a contiguous next note of the same pitch carrying a matching <stop> (possibly across a barline).",
        f"{_GOULD}, ties across barlines; {_MXML} <tie>/<tied>.", True,
    ),
    "tie.dangling_stop": (
        "ties", "warning", "Tie stop has no preceding tied note",
        "Every tie <stop> must be preceded immediately (same lane, no intervening rest) by a note of the same pitch carrying a tie <start>.",
        f"{_GOULD}; {_MXML} <tie>/<tied>.", True,
    ),
    "tie.spelling_mismatch": (
        "ties", "error", "Tied segments spelled differently",
        "A tie connects two notes of the identical written pitch (same letter and accidental). Enharmonic equivalents such as C# and Db must be re-spelled to match or articulated with a new attack, never tied.",
        f"{_GOULD}, ties and enharmonic notation.", True,
    ),
    "tie.unnecessary_merge": (
        "ties", "info", "Tied notes could merge into one note value",
        "Two tied noteheads whose sum is a single metrically clean note value (and that carry no separate lyric syllable) are clearer as one notehead without a tie.",
        f"{_GOULD}, ties vs single note values.", False,
    ),
    "key.invalid_key": (
        "accidentals_key", "warning", "Non-standard key name",
        "Standard key signatures cover 15 major keys (-7 to +7 fifths, e.g. Cb/Gb/Db...B/C# major) and their 15 relative minors.",
        _MXML, True,
    ),
    "key.fifths_mismatch": (
        "accidentals_key", "error", "Key name and fifths signature disagree",
        "The key name (e.g. G major = 1 sharp) and <key><fifths> must agree; otherwise the staff signature and accidental state contradict the declared key.",
        _MXML, True,
    ),
    "key.cross_part_concert_mismatch": (
        "accidentals_key", "error", "Concert key differs between parts",
        "Transposing instruments read a transposed written key so all parts sound in the same concert key (e.g. concert C major = written D major for Bb clarinet).",
        f"{_GOULD}, transposing instruments; {_KOSTKA}.", True,
    ),
    "accidental.field_alter_mismatch": (
        "accidentals_key", "warning", "Stale accidental override metadata",
        "An explicit accidental label on a note must agree with the alter encoded in its spelled pitch (sharp=+1, natural=0, flat=-1).",
        _MXML, True,
    ),
    "chord.invalid_symbol": (
        "harmony_chords", "warning", "Chord symbol cannot be parsed or rendered",
        "Chord symbols need a root letter A-G with optional #/b and a standard quality suffix (maj, m, dim, aug, 7, maj7, m7b5, sus4, etc.), optionally followed by /bass. Unparseable labels are dropped from MusicXML <harmony>.",
        f"{_MXML} <harmony>; standard lead-sheet notation.", False,
    ),
    "chord.beat_out_of_range": (
        "harmony_chords", "error", "Chord symbol position outside measure",
        "Harmony offsets must fall within the bar (0 <= beat offset < measure length in quarters).", _MXML, True,
    ),
    "slur.missing_endpoint": (
        "slurs", "error", "Slur endpoint missing or invalid",
        "A slur must connect two existing pitched notes in the same part (never a rest or a missing note ID).",
        f"{_MXML} <slur>; {_GOULD} slurs.", True,
    ),
    "slur.self_reference": (
        "slurs", "error", "Slur starts and ends on the same note",
        "A slur spans at least two notes; a single-note phrase must use articulation (e.g. tenuto), not a self-looping slur.", _GOULD, True,
    ),
    "slur.reversed_endpoints": (
        "slurs", "warning", "Slur endpoints in reverse chronological order",
        "Slur start ('from') must occur before slur end ('to') in musical time.", f"{_GOULD}; {_MXML}.", True,
    ),
    "transpose.out_of_range": (
        "transposition", "error", "Part transposition offset out of range",
        f"Part transpose offsets are integer semitones in [-{TRANSPOSE_LIMIT}, {TRANSPOSE_LIMIT}] added to written pitch to get sounding pitch.",
        _MXML, True,
    ),
    "transpose.sounding_out_of_range": (
        "transposition", "warning", "Transposition pushes sounding pitch beyond MIDI range",
        "Sounding pitch = written pitch + transpose; when outside MIDI 0-127 playback clamps to 0/127 and distorts the interval.",
        _MXML, False,
    ),
    "mark.beat_out_of_range": (
        "expression_marks", "error", "Direction/dynamic/tempo mark outside measure",
        "Measure-attached directions and dynamics need a beat offset in [0, measure_length_q) so MusicXML <offset> positions them inside the bar.",
        _MXML, True,
    ),
    "mark.invalid_tempo": (
        "expression_marks", "warning", "Tempo outside playable range (20-400 BPM)",
        "Tempo values in ScoreScribe must lie in [20, 400] BPM to remain playable and renderable.", _MXML, True,
    ),
    "mark.invalid_dynamic": (
        "expression_marks", "warning", "Unsupported dynamic mark",
        f"Supported dynamic marks are {', '.join(DYNAMICS)}; other marks are not written to <dynamics> and are lost on save.", _MXML, False,
    ),
    "voice.parallel_fifths_octaves": (
        "voice_leading", "info", "Parallel perfect fifths or octaves in outer voices",
        "In common-practice tonal voice leading, consecutive perfect fifths or octaves approached in parallel motion between the same pair of outer voices are avoided because they blur independent voice leading (styles such as folk, pop or power-chord doubling intentionally use parallels).",
        f"{_KOSTKA}, voice leading in four-part harmony.", False,
    ),
    "structure.invalid_document": (
        "meter_barline", "error", "Score document structure is not a valid score_doc",
        "A score_doc must be an object with a non-empty parts list conforming to schema_version 1.0.0.", _MXML, False,
    ),
}

# Additional codes emitted by the MusicXML-specific checker.
_MXML_RULE_TABLE: dict[str, tuple[str, str, str, str, str, bool]] = {
    "musicxml.well_formed": (
        "meter_barline", "error", "MusicXML is not well-formed or not score-partwise",
        "MusicXML interchange requires a well-formed XML document with a <score-partwise> root element.", _MXML, False,
    ),
    "musicxml.missing_divisions": (
        "meter_barline", "error", "Missing or invalid <divisions>",
        "<divisions> (ticks per quarter note) must be a positive integer before notes are timed so <duration> converts to quarter notes.",
        _MXML, True,
    ),
    "musicxml.missing_accidental_glyph": (
        "accidentals_key", "error", "Missing <accidental> glyph in MusicXML",
        "<pitch><alter> changes pitch encoding only; the engraved accidental symbol comes from <accidental>. A note whose alter differs from the prevailing bar/key state must carry <accidental> or a renderer prints the wrong pitch.",
        f"{_MXML} <accidental> vs <alter>; {_GOULD} accidentals.", True,
    ),
    "musicxml.accidental_alter_conflict": (
        "accidentals_key", "error", "<accidental> glyph contradicts <pitch><alter>",
        "When an <accidental> glyph is drawn, its alteration must equal the pitch's <alter> (e.g. a sharp glyph on a flat pitch draws the wrong notehead accident).",
        f"{_MXML} <accidental>; {_GOULD}.", True,
    ),
    "musicxml.courtesy_accidental": (
        "accidentals_key", "info", "Extra/courtesy <accidental> glyph",
        "An <accidental> glyph not required by current bar state is a courtesy reminder (commonly parenthesized); courtesy accidentals are legal and preserved.",
        f"{_GOULD}, courtesy accidentals.", False,
    ),
    "musicxml.transpose_noncanonical": (
        "transposition", "error", "Non-canonical <transpose> decomposition",
        "MusicXML <diatonic> is in diatonic steps and <octave-change> is added separately by importers (music21 adds 7*octave_change to diatonic). Writing <diatonic>0</diatonic><chromatic>-2</chromatic> produces a doubly-diminished unison (dd1) instead of a minor second; Bb clarinet must be diatonic=-1, chromatic=-2.",
        f"{_MXML} <transpose>; music21 xmlTransposeToInterval.", True,
    ),
    "musicxml.duration_mismatch": (
        "rhythm_grouping", "warning", "<duration> disagrees with <type>/<dot>/<time-modification>",
        "In MusicXML <type>, dots and <time-modification> (actual-notes/normal-notes) must encode the same quarter-note length as <duration> divided by <divisions>.",
        _MXML, False,
    ),
    "musicxml.nonpositive_duration": (
        "rhythm_grouping", "error", "Non-positive <duration>",
        "Every note (except grace notes, which omit duration) needs a positive duration in divisions.", _MXML, False,
    ),
    "musicxml.voice_overlap": (
        "meter_barline", "error", "Overlapping notes inside one MusicXML voice",
        "Two notes in the same voice on the same staff may not overlap in time; polyphony requires separate <voice> numbers and <backup>.",
        _MXML, False,
    ),
    "musicxml.overfull_bar": (
        "meter_barline", "warning", "Voice extends beyond bar duration",
        "Non-pickup notes and rests should fit inside the time-signature bar length (except documented final partial bars).",
        f"{_MXML}; {_GOULD}.", False,
    ),
    "musicxml.unmatched_slur_stop": (
        "slurs", "warning", "MusicXML <slur type='stop'> without open start",
        "Every slur stop number must match an open slur start number in the same part.", _MXML, True,
    ),
    "musicxml.unclosed_slur_start": (
        "slurs", "warning", "Unclosed MusicXML <slur type='start'>",
        "Every slur start in a part must eventually be closed by a matching slur stop.", _MXML, True,
    ),
}

RULE_CATALOG: dict[str, dict[str, Any]] = {}
for _tbl in (_RULE_TABLE, _MXML_RULE_TABLE):
    for _code, (_cat, _sev, _title, _prin, _ref, _fix) in _tbl.items():
        RULE_CATALOG[_code] = {
            "code": _code,
            "category": _cat,
            "default_severity": _sev,
            "title": _title,
            "principle": _prin,
            "reference": _ref,
            "fixable": _fix,
        }


class TheoryCheckError(ValueError):
    """Raised when theory check or auto-fix is asked to process an unusable input."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _num(v: Any, default: float = 0.0) -> float:
    if isinstance(v, (int, float)) and not isinstance(v, bool) and not math.isnan(float(v)):
        return float(v)
    return float(default)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _rule_allowed(code: str, codes: set[str] | None, categories: set[str] | None) -> bool:
    meta = RULE_CATALOG.get(code, {})
    if codes is not None and code not in codes:
        return False
    if categories is not None and meta.get("category") not in categories:
        return False
    return True


def _make_finding(
    code: str,
    message: str,
    *,
    severity: str | None = None,
    fixable: bool | None = None,
    part: str | None = None,
    part_index: int | None = None,
    measure: int | None = None,
    staff: int | None = None,
    voice: int | None = None,
    note_id: str | None = None,
    note_ids: list[str] | None = None,
    onset_q: float | None = None,
    meter: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    meta = RULE_CATALOG[code]
    beat: float | None = None
    if onset_q is not None and meter:
        try:
            bq = _theory.meter_beat_q(meter)
            if bq > 0:
                beat = round(onset_q / bq + 1.0, 3)
        except Exception:
            beat = round(onset_q + 1.0, 3)
    item: dict[str, Any] = {
        "code": code,
        "category": meta["category"],
        "severity": severity or meta["default_severity"],
        "title": meta["title"],
        "message": message,
        "principle": meta["principle"],
        "reference": meta["reference"],
        "part": part,
        "part_index": part_index,
        "measure": measure,
        "staff": staff,
        "voice": voice,
        "note_id": note_id,
        "onset_q": round(float(onset_q), 5) if onset_q is not None else None,
        "beat": beat,
        "fixable": meta["fixable"] if fixable is None else bool(fixable),
    }
    if note_ids:
        item["note_ids"] = list(note_ids)
    if extra:
        item.update(extra)
    return item


def _build_report(
    findings: list[dict[str, Any]],
    *,
    source: str,
    parts_checked: int = 0,
    measures_checked: int = 0,
    notes_checked: int = 0,
    codes: Iterable[str] | None = None,
    categories: Iterable[str] | None = None,
) -> dict[str, Any]:
    codes_set = set(codes) if codes is not None else None
    cats_set = set(categories) if categories is not None else None
    filtered = [f for f in findings if _rule_allowed(f["code"], codes_set, cats_set)]
    filtered.sort(key=lambda f: (
        {"error": 0, "warning": 1, "info": 2}.get(f["severity"], 3),
        f.get("part_index") if f.get("part_index") is not None else -1,
        f.get("measure") if f.get("measure") is not None else -1,
        f.get("onset_q") if f.get("onset_q") is not None else -1.0,
        f["code"],
    ))
    counts = {
        "error": sum(1 for f in filtered if f["severity"] == "error"),
        "warning": sum(1 for f in filtered if f["severity"] == "warning"),
        "info": sum(1 for f in filtered if f["severity"] == "info"),
    }
    counts["total"] = len(filtered)
    counts["fixable"] = sum(1 for f in filtered if f.get("fixable"))
    by_cat: dict[str, dict[str, int]] = {}
    for cat, label in CATEGORY_LABELS.items():
        cf = [f for f in filtered if f["category"] == cat]
        if cf:
            by_cat[cat] = {
                "label": label,
                "error": sum(1 for f in cf if f["severity"] == "error"),
                "warning": sum(1 for f in cf if f["severity"] == "warning"),
                "info": sum(1 for f in cf if f["severity"] == "info"),
                "total": len(cf),
            }
    used_codes = sorted({f["code"] for f in filtered})
    return {
        "kind": "theory_report",
        "version": THEORY_CHECK_VERSION,
        "source": source,
        "checked_utc": _utc_now(),
        "passed": counts["error"] == 0,
        "clean": len(filtered) == 0,
        "counts": counts,
        "by_category": by_cat,
        "parts_checked": parts_checked,
        "measures_checked": measures_checked,
        "notes_checked": notes_checked,
        "finding_codes": used_codes,
        "findings": filtered,
        "rule_info": {c: RULE_CATALOG[c] for c in used_codes if c in RULE_CATALOG},
        "categories": CATEGORY_LABELS,
    }


# ---------------------------------------------------------------------------
# Shared tie-graph analysis
# ---------------------------------------------------------------------------

def _analyze_ties_in_voices(
    voices_with_global_offsets: list[tuple[int, int, list[tuple[float, dict[str, Any]]]]],
) -> tuple[set[str], set[str], list[tuple[dict[str, Any], dict[str, Any]]]]:
    """Return (broken_out_ids, broken_in_ids, valid_links).

    ``voices_with_global_offsets`` entries are ``(staff, voice, [(abs_onset, note), ...])``.
    Links require contiguous same-pitch segments in the same (staff, voice, pitch)
    lane with matching outgoing/incoming tie claims. Rests never form links.
    """
    lanes: dict[tuple[int, int, int], list[tuple[float, float, dict[str, Any]]]] = {}
    for staff, voice, entries in voices_with_global_offsets:
        for abs_on, n in entries:
            if n.get("rest"):
                continue
            p = n.get("pitch")
            if not _is_int(p):
                continue
            onset = float(abs_on)
            end = onset + _num(n.get("dur_q"))
            key = (int(staff), int(voice), int(p))
            lanes.setdefault(key, []).append((onset, end, n))
    broken_out: set[str] = set()
    broken_in: set[str] = set()
    links: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for lane in lanes.values():
        lane.sort(key=lambda item: (item[0], item[1]))
        count = len(lane)
        link_flags = [False] * max(0, count - 1)
        for i in range(count - 1):
            n1, n2 = lane[i][2], lane[i + 1][2]
            link_flags[i] = (
                n1.get("tie") in ("start", "continue")
                and n2.get("tie") in ("stop", "continue")
                and abs(lane[i + 1][0] - lane[i][1]) <= 1e-4
            )
        for i, (_o, _e, n) in enumerate(lane):
            nid = str(n.get("id") or "")
            has_in = i > 0 and link_flags[i - 1]
            has_out = i < count - 1 and link_flags[i]
            t = n.get("tie")
            if t in ("start", "continue") and not has_out:
                broken_out.add(nid)
            if t in ("stop", "continue") and not has_in:
                broken_in.add(nid)
            if has_out and i + 1 < count:
                links.append((n, lane[i + 1][2]))
    return broken_out, broken_in, links


# ---------------------------------------------------------------------------
# score_doc theory checker
# ---------------------------------------------------------------------------

def _voice_tiling_ok(notes: list[dict[str, Any]], length_q: float) -> bool:
    # Group chord members by (onset, dur) and check that time slices tile [0, length_q).
    slices: dict[float, float] = {}
    for n in notes:
        if not isinstance(n, dict):
            return False
        o = n.get("onset_q")
        d = n.get("dur_q")
        if not isinstance(o, (int, float)) or isinstance(o, bool) or not isinstance(d, (int, float)) or isinstance(d, bool):
            return False
        if o < -EPS or d <= EPS or o + d > length_q + 1e-4:
            return False
        key = round(float(o), 4)
        slices[key] = max(slices.get(key, 0.0), float(d))
    cursor = 0.0
    for on in sorted(slices):
        if abs(on - cursor) > 1e-4:
            return False
        cursor = round(on + slices[on], 6)
    return abs(cursor - length_q) <= 1e-4


def _is_percussion_part(part: dict[str, Any]) -> bool:
    from .score_doc import INSTRUMENTS
    meta = INSTRUMENTS.get(str(part.get("instrument") or ""), {})
    return meta.get("family") == "percussion"


def _measure_concert_key_name(m: dict[str, Any], part_t: int) -> str:
    key_text = str(m.get("key") or "C major")
    try:
        f = key_fifths(key_text)
    except ScoreDocError:
        f = _num(m.get("fifths"), 0.0)
    f = max(-7, min(7, int(round(f))))
    mode = "minor" if key_is_minor(key_text) else "major"
    wk = _theory.key_from_fifths(f, mode)
    return _theory.concert_key_for_written(wk, part_t)


def _check_part_concert_key(
    m: dict[str, Any], part_t: int
) -> str | None:
    key_text = str(m.get("key") or "")
    try:
        kf = key_fifths(key_text)
        if isinstance(m.get("fifths"), int) and int(m["fifths"]) != kf:
            # Use fifths when key and fifths disagree so this rule reflects written signature.
            pass
    except ScoreDocError:
        kf = None
    fifths = int(m["fifths"]) if isinstance(m.get("fifths"), int) and not isinstance(m.get("fifths"), bool) else (kf if kf is not None else 0)
    mode = "minor" if key_is_minor(key_text) else "major"
    wk = _theory.key_from_fifths(fifths, mode)
    return _theory.concert_key_for_written(wk, part_t)


def check_score_theory(
    doc: dict[str, Any],
    *,
    codes: Iterable[str] | None = None,
    categories: Iterable[str] | None = None,
    include_advisory: bool = True,
) -> dict[str, Any]:
    """Re-check a ``score_doc`` against music-theory and notation rules.

    Never raises on malformed note fields: findings describe what is wrong and
    where. ``passed`` is True when there are zero ``error``-severity findings
    (warnings and info advisories are reported but do not fail ``passed``).
    """
    if not isinstance(doc, dict):
        f = _make_finding("structure.invalid_document", "Score document is not a JSON object.")
        return _build_report([f], source="score_doc", codes=codes, categories=categories)
    raw_parts = doc.get("parts")
    if not isinstance(raw_parts, list) or not raw_parts:
        f = _make_finding("structure.invalid_document", "Score document needs a non-empty 'parts' list.")
        return _build_report([f], source="score_doc", codes=codes, categories=categories)

    codes_set = set(codes) if codes is not None else None
    cats_set = set(categories) if categories is not None else None
    findings: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    note_total = 0
    measure_total = 0

    default_meter = str(doc.get("time_signature") or "4/4")
    try:
        default_meter = normalize_meter(default_meter)
    except ScoreDocError:
        default_meter = "4/4"

    # Duplicate / non-string IDs anywhere in notes, chords, marks or slurs.
    parts = [p for p in raw_parts if isinstance(p, dict)][:MAX_PARTS]
    first_measures = parts[0].get("measures") if parts and isinstance(parts[0].get("measures"), list) else []
    first_measure_count = len(first_measures)

    doc_tempo = doc.get("tempo")
    if not isinstance(doc_tempo, (int, float)) or isinstance(doc_tempo, bool) or not 20.0 <= float(doc_tempo) <= 400.0:
        findings.append(_make_finding(
            "mark.invalid_tempo", f"Score tempo {doc_tempo!r} BPM is outside 20–400 BPM.",
            measure=None,
        ))

    # Precompute absolute measure start offsets per part for cross-barline tie checks.
    part_measure_starts: list[list[float]] = []
    for p in parts:
        cursor = 0.0
        starts = []
        for m in (p.get("measures") if isinstance(p.get("measures"), list) else []):
            starts.append(cursor)
            cursor += max(0.0, _num(m.get("length_q") if isinstance(m, dict) else 0.0))
        part_measure_starts.append(starts)

    first_concert_keys: list[str] = []
    first_lengths: list[float] = []
    first_meters: list[str] = []
    if isinstance(parts[0].get("measures"), list):
        t0 = part_transposition(parts[0])
        for m in parts[0]["measures"]:
            if isinstance(m, dict):
                first_lengths.append(_num(m.get("length_q")))
                first_meters.append(str(m.get("meter") or ""))
                try:
                    first_concert_keys.append(_check_part_concert_key(m, t0))
                except Exception:
                    first_concert_keys.append("C major")

    for p_idx, part in enumerate(parts):
        pid = str(part.get("id") or f"P{p_idx + 1}")
        p_t_raw = part.get("transpose")
        if not _is_int(p_t_raw) or not -TRANSPOSE_LIMIT <= int(p_t_raw) <= TRANSPOSE_LIMIT:
            findings.append(_make_finding(
                "transpose.out_of_range",
                f"Part {pid} transpose offset {p_t_raw!r} is outside [-{TRANSPOSE_LIMIT}, {TRANSPOSE_LIMIT}] semitones.",
                fixable=True, part=pid, part_index=p_idx,
            ))
        t_part = part_transposition(part)
        staves_in = part.get("staves") if isinstance(part.get("staves"), list) else []
        n_staves = max(1, len(staves_in))
        raw_measures = part.get("measures") if isinstance(part.get("measures"), list) else []
        if not raw_measures:
            findings.append(_make_finding(
                "structure.invalid_document", f"Part {pid} has no measures.", part=pid, part_index=p_idx,
            ))
            continue
        if p_idx > 0 and len(raw_measures) != first_measure_count:
            findings.append(_make_finding(
                "meter.measure_count_mismatch",
                f"Part {pid} has {len(raw_measures)} measures while part 1 has {first_measure_count}.",
                fixable=True, part=pid, part_index=p_idx,
            ))
        is_perc = _is_percussion_part(part)
        tie_entries_by_lane_group: list[tuple[int, int, list[tuple[float, dict[str, Any]]]]] = []
        lane_buckets: dict[tuple[int, int], list[tuple[float, dict[str, Any]]]] = {}

        for m_idx, m in enumerate(raw_measures):
            measure_no = m_idx + 1
            if not isinstance(m, dict):
                findings.append(_make_finding(
                    "meter.voice_tiling", f"Measure {measure_no} in part {pid} is not an object.",
                    part=pid, part_index=p_idx, measure=measure_no,
                ))
                continue
            measure_total += 1
            base_q = part_measure_starts[p_idx][m_idx] if m_idx < len(part_measure_starts[p_idx]) else 0.0
            meter_txt = str(m.get("meter") or "")
            meter_ok = True
            try:
                meter_norm = normalize_meter(meter_txt)
                m_len_from_meter = meter_quarters(meter_norm)
            except ScoreDocError:
                meter_ok = False
                meter_norm = default_meter
                m_len_from_meter = meter_quarters(meter_norm)
                findings.append(_make_finding(
                    "meter.invalid_meter", f"Measure {measure_no} has invalid meter {meter_txt!r}; expected e.g. {default_meter}.",
                    part=pid, part_index=p_idx, measure=measure_no,
                ))
            length_q = _num(m.get("length_q"), m_len_from_meter)
            pickup = bool(m.get("pickup", False))
            if not pickup and meter_ok and abs(length_q - m_len_from_meter) > 1e-4:
                notes_fit = all(
                    _num(n.get("onset_q")) + _num(n.get("dur_q")) <= m_len_from_meter + 1e-4
                    for v in (m.get("voices") or []) if isinstance(v, dict)
                    for n in (v.get("notes") or []) if isinstance(n, dict) and not n.get("rest")
                )
                findings.append(_make_finding(
                    "meter.length_mismatch",
                    f"Measure {measure_no} in part {pid} has length_q={length_q:g} but meter {meter_norm} spans {m_len_from_meter:g} quarter notes.",
                    fixable=notes_fit, part=pid, part_index=p_idx, measure=measure_no, meter=meter_norm,
                ))
            if pickup and (m_idx != 0 or length_q >= m_len_from_meter - 1e-4):
                findings.append(_make_finding(
                    "meter.pickup_flag_invalid",
                    f"Measure {measure_no} in part {pid} is flagged pickup but is not a shortened first bar (length {length_q:g} of {m_len_from_meter:g}).",
                    fixable=True, part=pid, part_index=p_idx, measure=measure_no, meter=meter_norm,
                ))

            # Key and fifths consistency.
            m_key = str(m.get("key") or doc.get("key") or default_meter)
            try:
                k_fifths = key_fifths(m_key)
                key_valid = True
            except ScoreDocError:
                k_fifths = -7
                key_valid = False
                try:
                    norm_k = _theory.normalize_key_text(m_key)
                    key_valid = norm_k in _theory.SUPPORTED_KEYS
                    if key_valid:
                        m_key = norm_k
                        k_fifths = key_fifths(m_key)
                except Exception:
                    key_valid = False
                findings.append(_make_finding(
                    "key.invalid_key", f"Measure {measure_no} in part {pid} has non-standard key {m.get('key')!r}.",
                    fixable=True, part=pid, part_index=p_idx, measure=measure_no, meter=meter_norm,
                ))
            fifths_val = m.get("fifths")
            if key_valid and (_not_int_fifths(fifths_val) or int(fifths_val) != k_fifths):
                findings.append(_make_finding(
                    "key.fifths_mismatch",
                    f"Measure {measure_no} in part {pid} declares key '{m_key}' ({k_fifths:+d} fifths) but fifths={fifths_val!r}; MusicXML signature would render wrong.",
                    fixable=True, part=pid, part_index=p_idx, measure=measure_no, meter=meter_norm,
                ))

            # Cross-part barline and concert-key consistency (vs part 1).
            if p_idx > 0:
                if m_idx < len(first_lengths) and abs(length_q - first_lengths[m_idx]) > 1e-4 or m_idx < len(first_meters) and meter_norm != first_meters[m_idx]:
                    exp_m = first_meters[m_idx] if m_idx < len(first_meters) else default_meter
                    exp_l = first_lengths[m_idx] if m_idx < len(first_lengths) else m_len_from_meter
                    findings.append(_make_finding(
                        "meter.barline_sync",
                        f"Part {pid} measure {measure_no} has bar length {length_q:g}/{meter_norm}, while part 1 has {exp_l:g}/{exp_m}.",
                        fixable=True, part=pid, part_index=p_idx, measure=measure_no, meter=meter_norm,
                    ))
                if not is_perc and m_idx < len(first_concert_keys) and first_concert_keys[m_idx]:
                    try:
                        ck_here = _check_part_concert_key(m, t_part)
                        if _theory.key_tonic_pc(ck_here) != _theory.key_tonic_pc(first_concert_keys[m_idx]):
                            findings.append(_make_finding(
                                "key.cross_part_concert_mismatch",
                                f"Part {pid} measure {measure_no} sounds in concert {ck_here}, while part 1 sounds in concert {first_concert_keys[m_idx]}.",
                                fixable=True, part=pid, part_index=p_idx, measure=measure_no, meter=meter_norm,
                            ))
                    except Exception:
                        pass

            # Marks: chords, dynamics, directions, tempo changes.
            for key_name, label in (("chords", "Chord symbol"), ("dynamics", "Dynamic"), ("directions", "Direction"), ("tempo_changes", "Tempo change")):
                items = m.get(key_name) if isinstance(m.get(key_name), list) else []
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    b = item.get("beat")
                    staff_idx = item.get("staff", 0)
                    bad_beat = not isinstance(b, (int, float)) or isinstance(b, bool) or float(b) < -EPS or float(b) >= length_q - EPS
                    bad_staff = key_name in ("dynamics", "directions") and (
                        not isinstance(staff_idx, int) or isinstance(staff_idx, bool) or not 0 <= int(staff_idx) < n_staves
                    )
                    if bad_beat or bad_staff:
                        code = "chord.beat_out_of_range" if key_name == "chords" else "mark.beat_out_of_range"
                        findings.append(_make_finding(
                            code, f"{label} in part {pid} measure {measure_no} has invalid position beat={b!r}" + (f", staff={staff_idx!r}" if bad_staff else "") + f" (measure length {length_q:g}).",
                            part=pid, part_index=p_idx, measure=measure_no, staff=int(staff_idx) if isinstance(staff_idx, int) else 0, meter=meter_norm,
                        ))
                    if key_name == "chords":
                        sym = str(item.get("symbol") or "")
                        if parse_chord_symbol(sym) is None:
                            findings.append(_make_finding(
                                "chord.invalid_symbol",
                                f"Chord symbol {sym!r} at measure {measure_no} offset {b:g} quarters cannot be parsed and is omitted from MusicXML <harmony>.",
                                part=pid, part_index=p_idx, measure=measure_no, onset_q=_num(b) if isinstance(b, (int, float)) else 0.0, meter=meter_norm,
                            ))
                    elif key_name == "dynamics" and item.get("mark") not in DYNAMICS:
                        findings.append(_make_finding(
                            "mark.invalid_dynamic",
                            f"Dynamic {item.get('mark')!r} in part {pid} measure {measure_no} is not a standard supported dynamic ({', '.join(DYNAMICS)}).",
                            part=pid, part_index=p_idx, measure=measure_no, staff=int(staff_idx) if isinstance(staff_idx, int) else 0, meter=meter_norm,
                        ))
                    elif key_name == "tempo_changes":
                        bpm_v = item.get("bpm")
                        if not isinstance(bpm_v, (int, float)) or isinstance(bpm_v, bool) or not 20.0 <= float(bpm_v) <= 400.0:
                            findings.append(_make_finding(
                                "mark.invalid_tempo",
                                f"Tempo change {bpm_v!r} BPM in measure {measure_no} is outside 20–400 BPM.",
                                part=pid, part_index=p_idx, measure=measure_no, onset_q=_num(b) if isinstance(b, (int, float)) else 0.0, meter=meter_norm,
                            ))

            # Voices and notes.
            voices = m.get("voices") if isinstance(m.get("voices"), list) else []
            for voice in voices:
                if not isinstance(voice, dict):
                    continue
                staff_idx = voice.get("staff", 0)
                voice_num = voice.get("voice", 1)
                staff_v = int(staff_idx) if _is_int(staff_idx) else 0
                vnum_v = int(voice_num) if _is_int(voice_num) else 1
                notes = voice.get("notes") if isinstance(voice.get("notes"), list) else []
                if not _voice_tiling_ok(notes, length_q):
                    findings.append(_make_finding(
                        "meter.voice_tiling",
                        f"Voice {vnum_v} on staff {staff_v + 1} of measure {measure_no} (part {pid}) has a gap, overlap or note crossing a barline.",
                        part=pid, part_index=p_idx, measure=measure_no, staff=staff_v, voice=vnum_v, meter=meter_norm,
                    ))
                lane_bucket = lane_buckets.setdefault((staff_v, vnum_v), [])
                for n in notes:
                    if not isinstance(n, dict):
                        continue
                    note_total += 1
                    nid = str(n.get("id") or "")
                    if nid:
                        seen_ids.add(nid)
                    o_q = _num(n.get("onset_q"))
                    d_q = _num(n.get("dur_q"), 0.0)
                    tie = n.get("tie")
                    is_rest = bool(n.get("rest"))
                    if is_rest:
                        if n.get("pitch") is not None:
                            findings.append(_make_finding(
                                "pitch.rest_has_pitch", f"Rest {nid} in measure {measure_no} unexpectedly carries pitch {n.get('pitch')!r}.",
                                part=pid, part_index=p_idx, measure=measure_no, staff=staff_v, voice=vnum_v, note_id=nid or None, onset_q=o_q, meter=meter_norm,
                            ))
                        if tie is not None:
                            findings.append(_make_finding(
                                "tie.rest_tie", f"Rest {nid} in measure {measure_no} carries tie={tie!r}; rests are never tied.",
                                part=pid, part_index=p_idx, measure=measure_no, staff=staff_v, voice=vnum_v, note_id=nid or None, onset_q=o_q, meter=meter_norm,
                            ))
                    else:
                        pitch = n.get("pitch")
                        if not _is_int(pitch) or not 0 <= int(pitch) <= 127:
                            findings.append(_make_finding(
                                "pitch.invalid_midi", f"Note {nid} in measure {measure_no} has pitch {pitch!r} outside MIDI 0–127.",
                                part=pid, part_index=p_idx, measure=measure_no, staff=staff_v, voice=vnum_v, note_id=nid or None, onset_q=o_q, meter=meter_norm,
                            ))
                        else:
                            p_int = int(pitch)
                            sp = str(n.get("spelled") or "")
                            sp_midi = None
                            try:
                                sp_midi = spelled_to_parts(sp)[3]
                            except Exception:
                                sp_midi = None
                            if sp_midi != p_int:
                                findings.append(_make_finding(
                                    "pitch.spelling_midi_mismatch",
                                    f"Note {nid} (MIDI {p_int}) has spelled pitch '{sp or '(empty)'}' which corresponds to MIDI {sp_midi!r}; it would render a different pitch than playback.",
                                    part=pid, part_index=p_idx, measure=measure_no, staff=staff_v, voice=vnum_v, note_id=nid or None, onset_q=o_q, meter=meter_norm,
                                ))
                            acc = n.get("accidental")
                            if acc is not None and not is_rest:
                                if acc not in ACCIDENTALS:
                                    findings.append(_make_finding(
                                        "accidental.field_alter_mismatch",
                                        f"Note {nid} has unsupported accidental field {acc!r}.",
                                        fixable=True, part=pid, part_index=p_idx, measure=measure_no, staff=staff_v, voice=vnum_v, note_id=nid or None, onset_q=o_q, meter=meter_norm,
                                    ))
                                else:
                                    alt = _theory.ACCIDENTAL_ALTER_BY_NAME.get(acc)
                                    try:
                                        note_alt = spelled_to_parts(sp)[1]
                                    except Exception:
                                        note_alt = None
                                    if note_alt is not None and alt is not None and alt != note_alt:
                                        findings.append(_make_finding(
                                            "accidental.field_alter_mismatch",
                                            f"Note {nid} has accidental='{acc}' (alter {alt:+d}) but spelled pitch '{sp}' has alter {note_alt:+d}.",
                                            part=pid, part_index=p_idx, measure=measure_no, staff=staff_v, voice=vnum_v, note_id=nid or None, onset_q=o_q, meter=meter_norm,
                                        ))
                            # Written MIDI and sounding range after transposition.
                            if not is_perc and _is_int(pitch) and not (0 <= p_int + t_part <= 127):
                                findings.append(_make_finding(
                                    "transpose.sounding_out_of_range",
                                    f"Note {nid} written MIDI {p_int} in transposing part {pid} (transpose {t_part:+d}) sounds at {p_int + t_part} semitones (outside MIDI 0–127).",
                                    part=pid, part_index=p_idx, measure=measure_no, staff=staff_v, voice=vnum_v, note_id=nid or None, onset_q=o_q, meter=meter_norm,
                                ))
                        if tie is not None and tie not in TIES:
                            findings.append(_make_finding(
                                "tie.invalid_value", f"Note {nid} has invalid tie value {tie!r}.",
                                part=pid, part_index=p_idx, measure=measure_no, staff=staff_v, voice=vnum_v, note_id=nid or None, onset_q=o_q, meter=meter_norm,
                            ))
                        if d_q > EPS:
                            try:
                                infer_duration_notation(d_q, n)
                            except ScoreDocError:
                                findings.append(_make_finding(
                                    "rhythm.unnotatable_duration",
                                    f"Note {nid} duration {d_q:g} quarter notes is not a single notehead value (standard, dotted or triplet) and must be tied.",
                                    part=pid, part_index=p_idx, measure=measure_no, staff=staff_v, voice=vnum_v, note_id=nid or None, onset_q=o_q, meter=meter_norm,
                                ))
                            if meter_ok and 0 <= o_q and o_q + d_q <= length_q + 1e-4:
                                if not _theory.is_metric_clean(o_q, d_q, meter_norm, pickup=pickup, measure_length_q=length_q, for_rest=False):
                                    findings.append(_make_finding(
                                        "rhythm.unmetric_note",
                                        f"Note {nid} (onset {o_q:g}, length {d_q:g}) crosses a metric beat/half-bar in {meter_norm}; split it with a tie to reveal the beat.",
                                        part=pid, part_index=p_idx, measure=measure_no, staff=staff_v, voice=vnum_v, note_id=nid or None, onset_q=o_q, meter=meter_norm,
                                    ))
                        # Advisory: adjacent tied pair that merges into one clean notehead.
                        # (Evaluated after tie links are known so we only check valid links.)
                    # Rest grouping and rest-value notatability:
                    if d_q > EPS and is_rest and meter_ok and 0 <= o_q and o_q + d_q <= length_q + 1e-4:
                            is_full_bar = (not pickup and abs(o_q) <= EPS and abs(d_q - length_q) <= 1e-4 and abs(length_q - meter_quarters(meter_norm)) <= 1e-4)
                            if not is_full_bar and (
                                not _theory.is_metric_clean(o_q, d_q, meter_norm, pickup=pickup, measure_length_q=length_q, for_rest=True)
                                or not _duration_notatable_simple(d_q, n)
                            ):
                                findings.append(_make_finding(
                                    "rhythm.rest_grouping",
                                    f"Rest {nid} (onset {o_q:g}, length {d_q:g}) obscures the metric grouping in {meter_norm} or uses an un-notatable rest value.",
                                    part=pid, part_index=p_idx, measure=measure_no, staff=staff_v, voice=vnum_v, note_id=nid or None, onset_q=o_q, meter=meter_norm,
                                ))
                    lane_bucket.append((base_q + o_q, n))

        # Slurs: validate against known pitched notes of this part and chronological order.
        part_notes: dict[str, tuple[int, float, dict[str, Any]]] = {}
        for m_idx, m in enumerate(raw_measures):
            if not isinstance(m, dict):
                continue
            for v in (m.get("voices") or []):
                if not isinstance(v, dict):
                    continue
                for n in (v.get("notes") or []):
                    if isinstance(n, dict) and not n.get("rest") and n.get("id"):
                        part_notes[str(n["id"])] = (m_idx, _num(n.get("onset_q")), n)
        if isinstance(raw_measures, list) and p_idx < len(parts):
            for slur in doc.get("slurs") or []:
                if not isinstance(slur, dict):
                    continue
                if str(slur.get("part") or pid) not in (pid, str(part.get("id") or pid)):
                    continue
                sid = str(slur.get("id") or "")
                frm, to = str(slur.get("from") or ""), str(slur.get("to") or "")
                if not frm or not to or frm not in part_notes or to not in part_notes:
                    findings.append(_make_finding(
                        "slur.missing_endpoint",
                        f"Slur {sid or '(no id)'} references missing notes or rests (from={frm!r}, to={to!r}).",
                        part=pid, part_index=p_idx, measure=None,
                    ))
                elif frm == to:
                    findings.append(_make_finding(
                        "slur.self_reference", f"Slur {sid or '(no id)'} starts and ends on the same note {frm}.",
                        part=pid, part_index=p_idx, measure=part_notes[frm][0] + 1, note_id=frm, onset_q=part_notes[frm][1], meter=None,
                    ))
                else:
                    m1, o1, _ = part_notes[frm]
                    m2, o2, _ = part_notes[to]
                    if (m2, o2) < (m1, o1) or (m1 == m2 and abs(o2 - o1) <= EPS):
                        findings.append(_make_finding(
                            "slur.reversed_endpoints",
                            f"Slur {sid or '(no id)'} end (measure {m2 + 1}, q={o2:g}) is not after its start (measure {m1 + 1}, q={o1:g}).",
                            part=pid, part_index=p_idx, measure=m2 + 1, note_id=frm, onset_q=o2, meter=None,
                        ))

        # Ties across the part's (staff, voice) lanes.
        for (staff_v, vnum_v), entries in lane_buckets.items():
            tie_entries_by_lane_group.append((staff_v, vnum_v, entries))
        broken_out, broken_in, links = _analyze_ties_in_voices(tie_entries_by_lane_group)
        note_loc: dict[str, tuple[int, float, int, int, dict[str, Any]]] = {}
        for m_idx, m in enumerate(raw_measures):
            if not isinstance(m, dict):
                continue
            for v in (m.get("voices") or []):
                if not isinstance(v, dict):
                    continue
                for n in (v.get("notes") or []):
                    if isinstance(n, dict) and n.get("id"):
                        note_loc[str(n["id"])] = (
                            m_idx, _num(n.get("onset_q")), int(v.get("staff", 0) or 0), int(v.get("voice", 1) or 1), n,
                        )

        def _emit_tie(code: str, n: dict[str, Any], msg: str, fixable: bool = True, extra: dict[str, Any] | None = None) -> None:
            nid = str(n.get("id") or "")
            loc = note_loc.get(nid)
            m_i, o_i, st_i, vn_i = (loc[0], loc[1], loc[2], loc[3]) if loc else (None, None, None, None)
            m_dict = raw_measures[m_i] if m_i is not None and m_i < len(raw_measures) else {}
            m_str = str(m_dict.get("meter") or default_meter) if isinstance(m_dict, dict) else default_meter
            findings.append(_make_finding(
                code, msg, fixable=fixable, part=pid, part_index=p_idx,
                measure=(m_i + 1) if m_i is not None else None,
                staff=st_i, voice=vn_i, note_id=nid or None, onset_q=o_i, meter=m_str, extra=extra,
            ))

        for m_idx, m in enumerate(raw_measures):
            if not isinstance(m, dict):
                continue
            for v in (m.get("voices") or []):
                if not isinstance(v, dict):
                    continue
                for n in (v.get("notes") or []):
                    if not isinstance(n, dict) or n.get("rest"):
                        continue
                    nid = str(n.get("id") or "")
                    if nid in broken_out:
                        _emit_tie("tie.dangling_start", n, f"Tie on note {nid} ({n.get('spelled') or n.get('pitch')}) claims an outgoing tie but has no contiguous tied continuation of the same pitch.")
                    elif nid in broken_in:
                        _emit_tie("tie.dangling_stop", n, f"Tie on note {nid} ({n.get('spelled') or n.get('pitch')}) claims an incoming tie but has no contiguous tied predecessor of the same pitch.")
        for n1, n2 in links:
            if str(n1.get("spelled")) != str(n2.get("spelled")):
                _emit_tie(
                    "tie.spelling_mismatch", n2,
                    f"Tied continuation {n2.get('id')} is spelled '{n2.get('spelled')}' but its tied start segment is spelled '{n1.get('spelled')}' (same MIDI pitch, different written letter/accidental).",
                )
            # Advisory merge check within one bar, no lyric syllable change, one clean value.
            if abs(float(n2.get("onset_q") or 0) - (float(n1.get("onset_q") or 0) + float(n1.get("dur_q") or 0))) <= 1e-4 and str(n1.get("spelled")) == str(n2.get("spelled")):
                m_i1 = note_loc.get(str(n1.get("id")), (None,))[0]
                m_i2 = note_loc.get(str(n2.get("id")), (None,))[0]
                if m_i1 is not None and m_i1 == m_i2 and not str(n1.get("lyric") or "").strip() and not str(n2.get("lyric") or "").strip():
                    combined = _num(n1.get("dur_q")) + _num(n2.get("dur_q"))
                    o_local = _num(n1.get("onset_q"))
                    m_dict = raw_measures[m_i1]
                    m_str = str(m_dict.get("meter") or default_meter)
                    try:
                        pk = bool(m_dict.get("pickup"))
                        lq = _num(m_dict.get("length_q"))
                        if (
                            _duration_notatable_simple(combined, {})
                            and _theory.is_metric_clean(o_local, combined, m_str, pickup=pk, measure_length_q=lq, for_rest=False)
                            and n1.get("tie") in ("start",)
                            and n2.get("tie") in ("stop",)
                        ):
                            _emit_tie(
                                "tie.unnecessary_merge", n1,
                                f"Notes {n1.get('id')} and {n2.get('id')} are tied for {combined:g} quarter notes which can be written as one metric-clean note value (unless a separate articulation is intended).",
                                fixable=False,
                            )
                    except Exception:
                        pass

        # Voice-leading advisory (parallel fifths/octaves in outer voices, non-percussion).
        if include_advisory and not is_perc:
            findings.extend(_parallel_motion_findings(part, pid, p_idx))

    # Global structural rule from validate_score_doc (e.g. invalid articulations, staff indices).
    try:
        validate_score_doc(doc)
    except ScoreDocError as exc:
        msg = str(exc)
        # Only emit generic structure finding if we didn't already capture the exact specific cause.
        if "spelled" not in msg and "differs from part 1" not in msg and "concert key" not in msg:
            findings.append(_make_finding(
                "structure.invalid_document", f"Score document contract check failed: {msg}", fixable=False,
            ))

    measures_checked = max((len(p.get("measures") or []) for p in parts if isinstance(p.get("measures"), list)), default=0)
    report = _build_report(
        findings, source="score_doc", parts_checked=len(parts),
        measures_checked=measures_checked, notes_checked=note_total,
        codes=codes_set, categories=cats_set,
    )
    return report


def _not_int_fifths(v: Any) -> bool:
    return not _is_int(v) or not -7 <= int(v) <= 7


def _duration_notatable_simple(dur_q: float, probe: dict[str, Any]) -> bool:
    try:
        infer_duration_notation(dur_q, probe)
        return True
    except ScoreDocError:
        return False


def _explicit_dur_matches(d_q: float, n: dict[str, Any], inf_t: str, inf_d: int, inf_tup: Any) -> bool:
    """If explicit type/dots/tuplet disagree with dur_q, report via side channel.

    Returns True when consistent; when explicit metadata is ignored by
    ``infer_duration_notation`` we append a finding through a mutable list set
    on the call context? Better: return bool and let caller check helper result.
    Kept pure: checks whether explicit fields contradict inferred fields.
    """
    t_name = n.get("type")
    if t_name is None and n.get("tuplet") is None and n.get("dots") is None:
        return True
    if isinstance(t_name, str) and t_name in TYPE_TO_Q:
        base = TYPE_TO_Q[t_name] * (2.0 - 0.5 ** int(n.get("dots") or 0))
        tup = n.get("tuplet")
        if isinstance(tup, dict) and isinstance(tup.get("actual"), int) and isinstance(tup.get("normal"), int) and tup["actual"] > 0:
            base *= tup["normal"] / tup["actual"]
        if abs(base - d_q) <= 1e-4:
            return True
    return False


def _parallel_motion_findings(part: dict[str, Any], pid: str, p_idx: int, limit: int = 20) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    measures = part.get("measures") or []
    cursor = 0.0
    events: list[tuple[float, float, int, str, int, float, str]] = []  # start, end, pitch, note_id, measure_no, local_onset, meter
    for m in measures:
        if not isinstance(m, dict):
            continue
        lq = _num(m.get("length_q"))
        m_str = str(m.get("meter") or "4/4")
        for v in (m.get("voices") or []):
            if not isinstance(v, dict):
                continue
            for n in (v.get("notes") or []):
                if not isinstance(n, dict) or n.get("rest") or not _is_int(n.get("pitch")):
                    continue
                st = cursor + _num(n.get("onset_q"))
                en = st + _num(n.get("dur_q"))
                if en > st:
                    events.append((st, en, int(n["pitch"]), str(n.get("id") or ""), int(m.get("number") or 1), _num(n.get("onset_q")), m_str))
        cursor += lq
    if not events:
        return out
    onsets = sorted({round(ev[0], 5) for ev in events})
    slices: list[tuple[float, int, int, str, int, float, str]] = []
    for t in onsets:
        active = [ev for ev in events if ev[0] <= t + EPS and ev[1] > t + EPS]
        if len({ev[2] for ev in active}) < 2:
            continue
        lo_ev = min(active, key=lambda ev: (ev[2], ev[3]))
        hi_ev = max(active, key=lambda ev: (ev[2], ev[3]))
        if hi_ev[2] - lo_ev[2] < 5:  # only consider meaningful outer-voice spans
            continue
        slices.append((t, lo_ev[2], hi_ev[2], f"{lo_ev[3]}|{hi_ev[3]}", hi_ev[4], hi_ev[5], hi_ev[6]))
    count = 0
    for i in range(len(slices) - 1):
        t1, lo1, hi1, ids1, _m1, _o1, _mt1 = slices[i]
        t2, lo2, hi2, ids2, m2, o2, mt2 = slices[i + 1]
        d_lo, d_hi = lo2 - lo1, hi2 - hi1
        if d_lo == 0 or d_hi == 0 or (d_lo > 0) != (d_hi > 0):
            continue
        int1 = (hi1 - lo1) % 12
        int2 = (hi2 - lo2) % 12
        kind: str | None = None
        if int1 == 7 and int2 == 7 and (hi1 - lo1) >= 7 and (hi2 - lo2) >= 7:
            kind = "perfect fifths"
        elif int1 == 0 and int2 == 0 and (hi1 - lo1) > 0 and (hi2 - lo2) > 0:
            kind = "octaves"
        if kind:
            ids = ids2.split("|")
            out.append(_make_finding(
                "voice.parallel_fifths_octaves",
                f"Outer voices move in parallel {kind} (interval {hi1 - lo1} -> {hi2 - lo2} semitones, e.g. notes {ids2.replace('|', ' and ')}) from offset {t1:g} to {t2:g} quarters.",
                fixable=False, part=pid, part_index=p_idx, measure=m2, onset_q=o2, meter=mt2,
                note_id=ids[1] if len(ids) > 1 else ids[0], extra={"note_ids": ids},
            ))
            count += 1
            if count >= limit:
                break
    return out


# Fix the explicit-metadata rule wiring by checking notes directly inside a small post-pass
# so metadata mismatches get their own specific code instead of being missed.
def _collect_tuplet_metadata_findings(doc: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(doc, dict):
        return out
    parts = doc.get("parts") or []
    for p_idx, part in enumerate(parts if isinstance(parts, list) else []):
        if not isinstance(part, dict):
            continue
        pid = str(part.get("id") or f"P{p_idx + 1}")
        for m_idx, m in enumerate(part.get("measures") or []):
            if not isinstance(m, dict):
                continue
            meter_txt = str(m.get("meter") or "4/4")
            for v in (m.get("voices") or []):
                if not isinstance(v, dict):
                    continue
                for n in (v.get("notes") or []):
                    if not isinstance(n, dict) or n.get("rest"):
                        continue
                    if n.get("type") is None and n.get("dots") is None and n.get("tuplet") is None:
                        continue
                    d_q = _num(n.get("dur_q"))
                    if d_q <= EPS:
                        continue
                    if not _explicit_dur_matches(d_q, n, "", 0, None):
                        out.append(_make_finding(
                            "rhythm.tuplet_metadata_mismatch",
                            f"Note {n.get('id')} has stored type/dots/tuplet metadata (type={n.get('type')!r}, dots={n.get('dots')!r}, tuplet={n.get('tuplet')!r}) that does not encode its duration {d_q:g}.",
                            part=pid, part_index=p_idx, measure=m_idx + 1,
                            staff=int(v.get("staff") or 0), voice=int(v.get("voice") or 1),
                            note_id=str(n.get("id") or "") or None, onset_q=_num(n.get("onset_q")), meter=meter_txt,
                        ))
    return out


# Patch into public checker via wrapper so logic stays readable.
_check_score_theory_impl = check_score_theory


def check_score_theory(  # noqa: F811 - deliberate wrapper adding metadata check
    doc: dict[str, Any],
    *,
    codes: Iterable[str] | None = None,
    categories: Iterable[str] | None = None,
    include_advisory: bool = True,
) -> dict[str, Any]:
    report = _check_score_theory_impl(
        doc, codes=codes, categories=categories, include_advisory=include_advisory,
    )
    extra = _collect_tuplet_metadata_findings(doc)
    if extra:
        # Merge and re-run the report assembly so sorting/counts stay exact.
        findings = list(report["findings"]) + [
            f for f in extra if _rule_allowed(f["code"], set(codes) if codes is not None else None, set(categories) if categories is not None else None)
        ]
        # Avoid double-counting rule_info; _build_report handles filtering again.
        report = _build_report(
            findings, source=report["source"], parts_checked=report["parts_checked"],
            measures_checked=report["measures_checked"], notes_checked=report["notes_checked"],
            codes=codes, categories=categories,
        )
    return report


# ---------------------------------------------------------------------------
# Safe score_doc auto-fix
# ---------------------------------------------------------------------------

def _set_field(target: dict[str, Any], key: str, value: Any, changes: list[dict[str, Any]], reason: str, **loc: Any) -> None:
    old = target.get(key)
    if old != value:
        target[key] = value
        changes.append({"type": "field", "field": key, "from": old, "to": value, "reason": reason, **loc})


def _autofix_pre_pass(
    work: dict[str, Any],
    enabled: Callable[[str], bool],
    changes: list[dict[str, Any]],
) -> None:
    from .score_doc import IdAllocator, collect_ids

    # Doc-level tempo.
    tempo_v = work.get("tempo")
    if enabled("mark.invalid_tempo") and (not isinstance(tempo_v, (int, float)) or isinstance(tempo_v, bool) or not 20.0 <= float(tempo_v) <= 400.0):
        _set_field(work, "tempo", 96.0, changes, "Reset score tempo to valid 20-400 BPM range")

    parts = [p for p in (work.get("parts") or []) if isinstance(p, dict)]
    if not parts:
        return
    p0_measures = parts[0].get("measures") if isinstance(parts[0].get("measures"), list) else []

    # Align part transpose offsets first (they affect sounding key and MIDI math).
    for p_idx, part in enumerate(parts):
        pid = str(part.get("id") or f"P{p_idx + 1}")
        t_raw = part.get("transpose")
        if enabled("transpose.out_of_range") and (not _is_int(t_raw) or not -TRANSPOSE_LIMIT <= int(t_raw) <= TRANSPOSE_LIMIT):
            t_clamped = 0
            if isinstance(t_raw, (int, float)) and not isinstance(t_raw, bool):
                t_clamped = max(-TRANSPOSE_LIMIT, min(TRANSPOSE_LIMIT, int(round(t_raw))))
            _set_field(part, "transpose", t_clamped, changes, "Clamped part transposition to [-24, 24] semitones", part=pid)

    # Meter, barline and measure count alignment across parts.
    for p_idx, part in enumerate(parts):
        pid = str(part.get("id") or f"P{p_idx + 1}")
        t_part = part_transposition(part)
        measures = part.get("measures") if isinstance(part.get("measures"), list) else []
        if p_idx > 0 and enabled("meter.measure_count_mismatch") and p0_measures and len(measures) != len(p0_measures):
            # Only pad shorter parts with clean full-measure rests so we never delete music.
            if len(measures) < len(p0_measures):
                import copy as _copy
                template_base = measures[-1] if measures else None
                added = 0
                for m_i in range(len(measures), len(p0_measures)):
                    ref = p0_measures[m_i]
                    ref_m = str(ref.get("meter") or "4/4")
                    try:
                        ref_l = meter_quarters(ref_m)
                    except ScoreDocError:
                        ref_m, ref_l = "4/4", 4.0
                    new_m = {
                        "number": m_i + 1, "length_q": ref_l, "pickup": False, "meter": ref_m,
                        "key": str(ref.get("key") or "C major"), "fifths": int(ref.get("fifths") or 0) if _is_int(ref.get("fifths")) else 0,
                        "clef_changes": [], "tempo_changes": [], "repeat_start": False, "repeat_end": 0,
                        "chords": [], "dynamics": [], "directions": [],
                        "voices": [{"staff": s_i, "voice": 1, "notes": [{"id": f"af-rest-{pid}-{m_i}-{s_i}", "rest": True, "onset_q": 0.0, "dur_q": ref_l, "pitch": None, "spelled": None, "tie": None, "accidental": None, "articulations": [], "lyric": "", "velocity": None, "source": "autofix", "source_event_id": None, "edited": True}]} for s_i in range(max(1, len(part.get("staves") or [])))],
                    }
                    measures.append(new_m)
                    added += 1
                part["measures"] = measures
                if added:
                    changes.append({"type": "pad_measures", "part": pid, "count": added, "reason": "Padded missing trailing bars with full-bar rests to align part lengths"})

        n_staves = max(1, len(part.get("staves") or []))
        is_perc = _is_percussion_part(part)
        for m_idx, m in enumerate(measures):
            if not isinstance(m, dict):
                continue
            loc = {"part": pid, "measure": m_idx + 1}
            meter_txt = str(m.get("meter") or "")
            meter_ok = True
            try:
                meter_norm = normalize_meter(meter_txt)
            except ScoreDocError:
                meter_ok = False
                meter_norm = str(parts[0]["measures"][m_idx].get("meter") or work.get("time_signature") or "4/4") if p_idx > 0 and m_idx < len(p0_measures) else "4/4"
                try:
                    meter_norm = normalize_meter(meter_norm)
                except ScoreDocError:
                    meter_norm = "4/4"
            m_len_meter = meter_quarters(meter_norm)

            if enabled("meter.invalid_meter") and not meter_ok:
                _set_field(m, "meter", meter_norm, changes, f"Replaced invalid meter {meter_txt!r} with {meter_norm}", **loc)

            if enabled("meter.pickup_flag_invalid"):
                length_q = _num(m.get("length_q"), m_len_meter)
                if m.get("pickup") and (m_idx != 0 or length_q >= m_len_meter - 1e-4):
                    _set_field(m, "pickup", False, changes, "Cleared pickup flag on non-pickup measure", **loc)

            length_q = _num(m.get("length_q"), m_len_meter)
            if enabled("meter.length_mismatch"):
                notes_fit = all(
                    _num(n.get("onset_q")) + _num(n.get("dur_q")) <= m_len_meter + 1e-4
                    for v in (m.get("voices") or []) if isinstance(v, dict)
                    for n in (v.get("notes") or []) if isinstance(n, dict) and not n.get("rest")
                )
                pickup_now = bool(m.get("pickup"))
                if not pickup_now and abs(length_q - m_len_meter) > 1e-4 and notes_fit:
                    # Safe when notes fit inside meter; for length < meter this
                    # also never exceeds meter length (validate_score_doc rule).
                    _set_field(m, "length_q", m_len_meter, changes, f"Aligned bar length with meter {meter_norm}", **loc)

            if enabled("meter.barline_sync") and p_idx > 0 and m_idx < len(p0_measures):
                ref_m = p0_measures[m_idx]
                ref_meter = str(ref_m.get("meter") or meter_norm)
                ref_len = _num(ref_m.get("length_q"), length_q)
                # Only sync meter/length when the part's notes still fit and length <= meter cap.
                try:
                    ref_meter_q = meter_quarters(ref_meter)
                except ScoreDocError:
                    ref_meter, ref_meter_q = meter_norm, m_len_meter
                notes_fit_ref = all(
                    _num(n.get("onset_q")) + _num(n.get("dur_q")) <= ref_len + 1e-4
                    for v in (m.get("voices") or []) if isinstance(v, dict)
                    for n in (v.get("notes") or []) if isinstance(n, dict) and not n.get("rest")
                )
                if notes_fit_ref and ref_len <= ref_meter_q + 1e-4 and ref_len <= 16.0 + EPS:
                    _set_field(m, "meter", ref_meter, changes, "Synchronized meter with part 1 barline", **loc)
                    _set_field(m, "length_q", ref_len, changes, "Synchronized bar length with part 1 barline", **loc)
                    if m_idx > 0 and m.get("pickup"):
                        _set_field(m, "pickup", False, changes, "Cleared pickup flag after barline sync", **loc)

            # Key / fifths consistency.
            m_key = str(m.get("key") or work.get("key") or "C major")
            key_valid = True
            try:
                norm_k = _theory.normalize_key_text(m_key)
                k_fifths = key_fifths(norm_k)
                if norm_k not in _theory.SUPPORTED_KEYS:
                    raise ScoreDocError("unsupported key")
            except Exception:
                key_valid = False
                norm_k = "C major"
                k_fifths = 0
            if enabled("key.invalid_key") and (not key_valid or str(m.get("key") or "") != norm_k and not key_valid):
                if not key_valid:
                    # Prefer part 1's key at the same measure index before falling back to C major.
                    cand = None
                    if m_idx < len(p0_measures) and isinstance(p0_measures[m_idx], dict):
                        cand = str(p0_measures[m_idx].get("key") or "") or None
                    if cand:
                        try:
                            key_fifths(cand)
                            norm_k = cand
                            k_fifths = key_fifths(cand)
                        except Exception:
                            norm_k, k_fifths = "C major", 0
                    _set_field(m, "key", norm_k, changes, "Replaced non-standard key name with standard key", **loc)
                    m_key = norm_k
                    key_valid = True
            elif key_valid and str(m.get("key")) != m_key and not key_valid:
                _set_field(m, "key", norm_k, changes, "Normalized key name", **loc)
            if key_valid and enabled("key.fifths_mismatch"):
                cur_f = m.get("fifths")
                if not _is_int(cur_f) or int(cur_f) != k_fifths:
                    _set_field(m, "fifths", k_fifths, changes, f"Synced fifths signature to key '{norm_k}'", **loc)

        # Cross-part concert key alignment (after local key/fifths are valid).
        if enabled("key.cross_part_concert_mismatch") and p_idx > 0:
            for m_idx, m in enumerate(measures):
                if not isinstance(m, dict) or m_idx >= len(p0_measures):
                    continue
                ref_m = p0_measures[m_idx]
                if not isinstance(ref_m, dict):
                    continue
                ref_ck = _check_part_concert_key(ref_m, part_transposition(parts[0]))
                here_ck = _check_part_concert_key(m, part_transposition(part))
                if ref_ck and here_ck and _theory.key_tonic_pc(ref_ck) != _theory.key_tonic_pc(here_ck):
                    wk = _theory.written_key_for_concert(ref_ck, part_transposition(part))
                    _set_field(m, "key", wk, changes, f"Set written key to match concert key {ref_ck}", part=pid, measure=m_idx + 1)
                    try:
                        _set_field(m, "fifths", key_fifths(wk), changes, "Synced fifths to written concert-aligned key", part=pid, measure=m_idx + 1)
                    except ScoreDocError:
                        pass

        # Notes and measure-attached marks.
        for m_idx, m in enumerate(measures):
            if not isinstance(m, dict):
                continue
            loc_m = {"part": pid, "measure": m_idx + 1}
            m_key = str(m.get("key") or "C major")
            try:
                key_fifths(m_key)
            except ScoreDocError:
                m_key = "C major"
            length_q = max(_num(m.get("length_q"), 4.0), 0.1)

            # Marks: clamp beats into [0, length_q - 0.001] and staff indices.
            for key_name in ("chords", "dynamics", "directions", "tempo_changes"):
                items = m.get(key_name) if isinstance(m.get(key_name), list) else []
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    if enabled("chord.beat_out_of_range") if key_name == "chords" else enabled("mark.beat_out_of_range"):
                        b = item.get("beat")
                        bad_b = not isinstance(b, (int, float)) or isinstance(b, bool) or float(b) < -EPS or float(b) >= length_q - EPS
                        if bad_b:
                            nb = 0.0 if not isinstance(b, (int, float)) or isinstance(b, bool) else max(0.0, min(max(0.0, length_q - 0.05), float(b)))
                            _set_field(item, "beat", nb, changes, "Clamped mark position inside bar", **loc_m)
                    if key_name in ("dynamics", "directions"):
                        st_v = item.get("staff", 0)
                        if enabled("mark.beat_out_of_range") and (not _is_int(st_v) or not 0 <= int(st_v) < n_staves):
                            ns = int(st_v) if _is_int(st_v) else 0
                            _set_field(item, "staff", max(0, min(n_staves - 1, ns)), changes, "Clamped staff index into valid range", **loc_m)
                    if key_name == "tempo_changes" and enabled("mark.invalid_tempo"):
                        bpm_v = item.get("bpm")
                        if not isinstance(bpm_v, (int, float)) or isinstance(bpm_v, bool) or not 20.0 <= float(bpm_v) <= 400.0:
                            nbpm = 96.0 if not isinstance(bpm_v, (int, float)) or isinstance(bpm_v, bool) else max(20.0, min(400.0, float(bpm_v)))
                            _set_field(item, "bpm", round(nbpm, 2), changes, "Clamped tempo change BPM to [20, 400]", **loc_m)

            for voice in m.get("voices") or []:
                if not isinstance(voice, dict):
                    continue
                for n in voice.get("notes") or []:
                    if not isinstance(n, dict):
                        continue
                    nid = str(n.get("id") or "")
                    nloc = {**loc_m, "note_id": nid}
                    if n.get("rest"):
                        if enabled("pitch.rest_has_pitch") and n.get("pitch") is not None:
                            _set_field(n, "pitch", None, changes, "Removed pitch from rest", **nloc)
                            _set_field(n, "spelled", None, changes, "Removed spelling from rest", **nloc)
                        if enabled("tie.rest_tie") and n.get("tie") is not None:
                            _set_field(n, "tie", None, changes, "Removed tie from rest", **nloc)
                    else:
                        p_int = n.get("pitch")
                        if enabled("pitch.spelling_midi_mismatch") and _is_int(p_int) and 0 <= int(p_int) <= 127:
                            sp = str(n.get("spelled") or "")
                            try:
                                ok_sp = spelled_to_parts(sp)[3] == int(p_int)
                            except Exception:
                                ok_sp = False
                            if not ok_sp:
                                new_sp = _theory.spell_midi(int(p_int), m_key)
                                _set_field(n, "spelled", new_sp, changes, f"Respelled pitch to match MIDI {p_int} in key {m_key}", **nloc)
                                if n.get("accidental") is not None:
                                    _set_field(n, "accidental", None, changes, "Cleared stale accidental override after respelling", **nloc)
                        if enabled("accidental.field_alter_mismatch") and n.get("accidental") is not None:
                            acc = n.get("accidental")
                            bad_acc = acc not in ACCIDENTALS
                            if not bad_acc:
                                try:
                                    bad_acc = _theory.ACCIDENTAL_ALTER_BY_NAME.get(str(acc)) != spelled_to_parts(str(n.get("spelled") or ""))[1]
                                except Exception:
                                    bad_acc = True
                            if bad_acc:
                                _set_field(n, "accidental", None, changes, "Removed accidental label inconsistent with spelled pitch", **nloc)
                        if enabled("tie.invalid_value") and n.get("tie") is not None and n.get("tie") not in TIES:
                            _set_field(n, "tie", None, changes, "Removed invalid tie value", **nloc)
                    if enabled("rhythm.tuplet_metadata_mismatch") and d_positive(n) and not _explicit_dur_matches(_num(n.get("dur_q")), n, "", 0, None):
                        had_meta = any(k in n for k in ("type", "dots", "tuplet"))
                        for k in ("type", "dots", "tuplet"):
                            n.pop(k, None)
                        if had_meta:
                            changes.append({"type": "clear_duration_metadata", "reason": "Cleared stale type/dots/tuplet metadata; duration inferred from dur_q", **nloc})

    # Slurs: drop missing/self/simultaneous, swap reversed, deduplicate IDs.
    if isinstance(work.get("slurs"), list):
        allocator = IdAllocator(collect_ids(work))
        used_slur_ids: set[str] = set()
        clean_slurs: list[dict[str, Any]] = []
        for slur in work["slurs"]:
            if not isinstance(slur, dict):
                continue
            sl_copy = dict(slur)
            sid = str(sl_copy.get("id") or "")
            if not sid or sid in used_slur_ids:
                new_sid = allocator.new("sl")
                changes.append({"type": "slur_id", "from": sid, "to": new_sid, "reason": "Assigned unique slur ID"})
                sl_copy["id"] = new_sid
                sid = new_sid
            used_slur_ids.add(sid)
            clean_slurs.append(sl_copy)
        work["slurs"] = clean_slurs

        # Build note position index per part to evaluate slur endpoints before normalization.
        positions: dict[str, dict[str, tuple[int, float, bool]]] = {}
        for p in parts:
            pid = str(p.get("id") or "")
            pmap: dict[str, tuple[int, float, bool]] = {}
            for m_i, m in enumerate(p.get("measures") or []):
                if not isinstance(m, dict):
                    continue
                for v in m.get("voices") or []:
                    for n in (v.get("notes") or []) if isinstance(v, dict) else []:
                        if isinstance(n, dict) and n.get("id") and not n.get("rest"):
                            pmap[str(n["id"])] = (m_i, _num(n.get("onset_q")), True)
            positions[pid] = pmap

        kept_slurs: list[dict[str, Any]] = []
        for sl_copy in clean_slurs:
            pid = str(sl_copy.get("part") or parts[0].get("id"))
            pmap = positions.get(pid, {})
            frm, to = str(sl_copy.get("from") or ""), str(sl_copy.get("to") or "")
            p0_map = next(iter(positions.values()), {})
            exists = (frm in pmap and to in pmap) if pmap else (frm in p0_map and to in p0_map)
            if not exists or frm == to:
                # normalize_score_doc also drops these; only count a change when non-trivial.
                if exists and frm == to:
                    changes.append({"type": "drop_slur", "id": sid, "reason": "Removed self-referencing slur", "part": pid})
                continue
            eff_map = pmap or p0_map
            m1, o1, _ = eff_map[frm]
            m2, o2, _ = eff_map[to]
            if (m2, o2) <= (m1, o1):
                if m1 == m2 and abs(o1 - o2) <= EPS:
                    changes.append({"type": "drop_slur", "id": sid, "reason": "Removed zero-span slur between simultaneous notes", "part": pid})
                    continue
                if enabled("slur.reversed_endpoints"):
                    sl_copy["from"], sl_copy["to"] = to, frm
                    changes.append({"type": "swap_slur_endpoints", "id": sid, "reason": "Ordered slur endpoints in chronological order", "part": pid})
                else:
                    continue
            kept_slurs.append(sl_copy)
        # Note: slurs dropped solely because notes are missing are also handled by
        # normalize_score_doc; record them here for transparency.
        kept_ids = {s["id"] for s in kept_slurs}
        for sl in clean_slurs:
            if sl["id"] not in kept_ids and not any(c.get("id") == sl["id"] and c["type"] == "drop_slur" for c in changes):
                changes.append({"type": "drop_slur", "id": sl["id"], "reason": "Removed slur referencing missing notes or rests"})
        work["slurs"] = kept_slurs


def d_positive(n: dict[str, Any]) -> bool:
    return _num(n.get("dur_q")) > EPS and not n.get("rest")


def _autofix_post_pass(work: dict[str, Any], enabled: Callable[[str], bool], changes: list[dict[str, Any]]) -> None:
    """Post-normalization tie graph cleanup and enharmonic tie harmonization."""
    if not work.get("parts"):
        return
    for part in work["parts"]:
        if not isinstance(part, dict):
            continue
        pid = str(part.get("id") or "")
        # Propagate chain head spelling along valid tie links (fixes enharmonic ties).
        starts = []
        cur = 0.0
        for m in part.get("measures") or []:
            starts.append(cur)
            cur += _num(m.get("length_q"))
        lane_entries: list[tuple[int, int, list[tuple[float, dict[str, Any]]]]] = []
        buckets: dict[tuple[int, int], list[tuple[float, dict[str, Any]]]] = {}
        for m_i, m in enumerate(part.get("measures") or []):
            for v in m.get("voices") or []:
                b = buckets.setdefault((int(v.get("staff") or 0), int(v.get("voice") or 1)), [])
                for n in v.get("notes") or []:
                    b.append((starts[m_i] + _num(n.get("onset_q")), n))
        for (st, vn), ent in buckets.items():
            lane_entries.append((st, vn, ent))
        broken_out, broken_in, links = _analyze_ties_in_voices(lane_entries)
        note_by_id = {str(n.get("id")): n for _s, _v, ent in lane_entries for _o, n in ent if n.get("id")}

        if enabled("tie.spelling_mismatch"):
            for n1, n2 in links:
                if str(n1.get("spelled")) != str(n2.get("spelled")):
                    old = n2.get("spelled")
                    n2["spelled"] = n1.get("spelled")
                    n2["accidental"] = None
                    changes.append({"type": "tie_spelling", "note_id": n2.get("id"), "from": old, "to": n1.get("spelled"), "reason": "Unified enharmonic spelling along sustain tie chain", "part": pid})

        # Clear remaining dangling tie claims that survived normalization.
        if enabled("tie.dangling_start") or enabled("tie.dangling_stop"):
            bo, bi = broken_out, broken_in
            for m in part.get("measures") or []:
                for v in m.get("voices") or []:
                    for n in v.get("notes") or []:
                        if n.get("rest") or not n.get("tie"):
                            continue
                        nid = str(n.get("id") or "")
                        clear_out = enabled("tie.dangling_start") and nid in bo
                        clear_in = enabled("tie.dangling_stop") and nid in bi
                        if not (clear_out or clear_in):
                            continue
                        t = n.get("tie")
                        new_t = t
                        if clear_out and clear_in:
                            new_t = None
                        elif clear_out and t in ("start", "continue"):
                            new_t = "stop" if (t == "continue" and not clear_in) else None
                        elif clear_in and t in ("stop", "continue"):
                            new_t = "start" if (t == "continue" and not clear_out) else None
                        # Recompute next lane state via full pass after this sweep.
                        if new_t != t:
                            n["tie"] = new_t
                            changes.append({"type": "clear_dangling_tie", "note_id": nid, "from": t, "to": new_t, "reason": "Removed tie claim without a contiguous same-pitch partner", "part": pid})
            # Re-run lane tie cleanup so broken `continue` -> `stop` transitions don't dangle.
            for _ in range(4):
                lane_entries2 = []
                for (st, vn), ent in buckets.items():
                    lane_entries2.append((st, vn, [(o, n) for o, n in ent]))
                bo2, bi2, _ = _analyze_ties_in_voices(lane_entries2)
                dirty = False
                for nid in bo2 | bi2:
                    n = note_by_id.get(nid)
                    if n is None or n.get("tie") is None:
                        continue
                    t = n["tie"]
                    want_out = t in ("start", "continue") and nid not in bo2
                    want_in = t in ("stop", "continue") and nid not in bi2
                    if want_out and want_in:
                        nt = "continue"
                    elif want_out:
                        nt = "start"
                    elif want_in:
                        nt = "stop"
                    else:
                        nt = None
                    if nt != t:
                        n["tie"] = nt
                        dirty = True
                if not dirty:
                    break


def _voice_signature(m: dict[str, Any]) -> list[tuple]:
    out = []
    for v in m.get("voices") or []:
        for n in v.get("notes") or []:
            out.append((
                v.get("staff"), v.get("voice"), round(_num(n.get("onset_q")), 5), round(_num(n.get("dur_q")), 5),
                None if n.get("rest") else n.get("pitch"), n.get("tie"), n.get("spelled"),
            ))
    return sorted(out, key=lambda x: (x[0] or 0, x[1] or 0, x[2], x[4] or 0))


def autofix_score_theory(
    doc: dict[str, Any],
    *,
    codes: Iterable[str] | None = None,
    categories: Iterable[str] | None = None,
    max_passes: int = 3,
) -> dict[str, Any]:
    """Apply safe, deterministic music-theory repairs and return the fixed score.

    Never returns an invalid score document as the primary output: if repairs
    cannot produce a document passing ``validate_score_doc`` (for example when
    unfixable ``pitch.invalid_midi`` errors remain), ``contract_valid`` is False
    and ``score_doc`` is the original input unchanged.
    """
    codes_set = set(codes) if codes is not None else None
    cats_set = set(categories) if categories is not None else None

    def enabled(code: str) -> bool:
        meta = RULE_CATALOG.get(code, {})
        if not meta.get("fixable", False):
            return False
        return _rule_allowed(code, codes_set, cats_set)

    before_report = check_score_theory(doc, codes=codes, categories=categories)
    if not isinstance(doc, dict) or not isinstance(doc.get("parts"), list) or not doc.get("parts"):
        return {
            "score_doc": doc, "before": before_report, "report": before_report,
            "changes": [], "changed": False, "passes": 0,
            "contract_valid": False, "contract_error": "Score document needs a non-empty 'parts' list.",
        }

    clean: dict[str, Any] = copy.deepcopy(doc)
    passes = 0
    for pass_idx in range(max(1, max_passes)):
        passes = pass_idx + 1
        work = copy.deepcopy(clean)
        scratch: list[dict[str, Any]] = []
        _autofix_pre_pass(work, enabled, scratch)
        try:
            normalized = normalize_score_doc(work)
            _autofix_post_pass(normalized, enabled, [])
        except (ScoreDocError, ValueError, TypeError, KeyError) as exc:
            return {
                "score_doc": doc, "before": before_report,
                "report": before_report,
                "changes": [], "changed": False, "passes": passes,
                "contract_valid": False, "contract_error": str(exc),
            }
        changed_this_pass = normalized != clean
        clean = normalized
        if not changed_this_pass:
            break

    try:
        validate_score_doc(clean)
        contract_valid = True
        contract_error = None
    except ScoreDocError as exc:
        contract_valid = False
        contract_error = str(exc)

    final_doc = clean if contract_valid else doc
    changes = _diff_score_docs(doc, final_doc)
    after_report = check_score_theory(final_doc, codes=codes, categories=categories)
    return {
        "score_doc": final_doc,
        "before": before_report,
        "report": after_report,
        "changes": changes,
        "changed": bool(changes),
        "passes": passes,
        "contract_valid": contract_valid,
        "contract_error": contract_error,
    }


def _diff_score_docs(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    """Build an exact, deduplicated change list from before vs after score_doc.

    Because it compares final values only, calling ``autofix_score_theory`` on an
    already-fixed document produces ``changes == []`` (strict idempotence).
    """
    if before == after:
        return []
    changes: list[dict[str, Any]] = []
    for k in ("tempo", "key", "time_signature"):
        if before.get(k) != after.get(k):
            changes.append({"type": "field", "field": k, "from": before.get(k), "to": after.get(k), "reason": f"Updated score {k}"})

    def by_part_id(doc_in: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {str(p.get("id")): p for p in (doc_in.get("parts") or []) if isinstance(p, dict) and p.get("id") is not None}

    b_parts = by_part_id(before)
    a_parts = by_part_id(after)
    for pid, a_p in a_parts.items():
        b_p = b_parts.get(pid)
        if b_p is None:
            changes.append({"type": "add_part", "part": pid, "reason": "Added missing part"})
            continue
        if b_p.get("transpose") != a_p.get("transpose"):
            changes.append({"type": "field", "field": "transpose", "part": pid, "from": b_p.get("transpose"), "to": a_p.get("transpose"), "reason": "Adjusted part transposition offset"})
        b_ms = b_p.get("measures") or []
        a_ms = a_p.get("measures") or []
        if len(b_ms) != len(a_ms):
            changes.append({"type": "measure_count", "part": pid, "from": len(b_ms), "to": len(a_ms), "reason": "Aligned measure count across parts"})
        for m_idx, a_m in enumerate(a_ms):
            if not isinstance(a_m, dict):
                continue
            m_loc = {"part": pid, "measure": m_idx + 1}
            b_m = b_ms[m_idx] if m_idx < len(b_ms) and isinstance(b_ms[m_idx], dict) else {}
            for f in ("meter", "length_q", "pickup", "key", "fifths"):
                if b_m.get(f) != a_m.get(f):
                    changes.append({"type": "field", "field": f, "from": b_m.get(f), "to": a_m.get(f), "reason": f"Corrected measure {f}", **m_loc})
            b_sig = _voice_signature(b_m) if b_ms and m_idx < len(b_ms) else []
            a_sig = _voice_signature(a_m)
            if b_sig != a_sig or b_m.get("voices") is None:
                changes.append({"type": "regroup_voice", **m_loc, "reason": "Re-grouped/respelled/split voice notes into metric-clean, contract-valid notation"})
            for mk in ("chords", "dynamics", "directions", "tempo_changes"):
                if (b_m.get(mk) or []) != (a_m.get(mk) or []):
                    changes.append({"type": "marks", "mark_type": mk, "reason": f"Sanitized {mk} positions/values", **m_loc})
    if (before.get("slurs") or []) != (after.get("slurs") or []):
        changes.append({"type": "slurs", "from_count": len(before.get("slurs") or []), "to_count": len(after.get("slurs") or []), "reason": "Removed or reordered invalid slurs"})
    return changes


# ---------------------------------------------------------------------------
# MusicXML theory checker
# ---------------------------------------------------------------------------

_XML_ACC_TOKEN_TO_ALTER: dict[str, int] = {
    "sharp": 1, "flat": -1, "natural": 0,
    "double-sharp": 2, "sharp-sharp": 2, "flat-flat": -2,
    "double-flat": -2,
}
_XML_ALTER_TO_ACC_TOKEN: dict[int, str] = {
    2: "double-sharp", 1: "sharp", 0: "natural", -1: "flat", -2: "flat-flat",
}
_XML_TYPE_TO_Q: dict[str, float] = {
    "long": 16.0, "breve": 8.0, "whole": 4.0, "half": 2.0, "quarter": 1.0,
    "eighth": 0.5, "16th": 0.25, "32nd": 0.125, "64th": 0.0625, "128th": 0.03125,
}


def _local(tag: Any) -> str:
    return str(tag).split("}")[-1]


def _children(el: ET.Element, name: str) -> list[ET.Element]:
    return [ch for ch in el if _local(ch.tag) == name]


def _child(el: ET.Element, name: str) -> ET.Element | None:
    for ch in el:
        if _local(ch.tag) == name:
            return ch
    return None


def _descendants(el: ET.Element, name: str) -> list[ET.Element]:
    return [d for d in el.iter() if _local(d.tag) == name]


def _child_text(el: ET.Element | None, name: str, default: str = "") -> str:
    if el is None:
        return default
    c = _child(el, name)
    if c is None or c.text is None:
        return default
    return c.text.strip()


def check_musicxml_theory(
    xml_text: str,
    *,
    codes: Iterable[str] | None = None,
    categories: Iterable[str] | None = None,
    include_advisory: bool = True,
) -> dict[str, Any]:
    """Re-check a MusicXML string for engraving and timing rule violations.

    Never raises on malformed XML; malformed XML yields a single
    ``musicxml.well_formed`` error finding so callers can render it cleanly.
    """
    codes_set = set(codes) if codes is not None else None
    cats_set = set(categories) if categories is not None else None
    if not isinstance(xml_text, str) or not xml_text.strip():
        f = _make_finding("musicxml.well_formed", "MusicXML input is empty.")
        return _build_report([f], source="musicxml", codes=codes, categories=categories)
    try:
        root = ET.fromstring(xml_text.encode("utf-8"))
    except (ET.ParseError, UnicodeEncodeError, ValueError) as exc:
        f = _make_finding("musicxml.well_formed", f"XML parse error: {exc}")
        return _build_report([f], source="musicxml", codes=codes, categories=categories)
    if _local(root.tag) != "score-partwise":
        f = _make_finding("musicxml.well_formed", f"Expected <score-partwise> root element, found <{_local(root.tag)}>.")
        return _build_report([f], source="musicxml", codes=codes, categories=categories)

    findings: list[dict[str, Any]] = []
    part_elements = _children(root, "part")
    note_total = 0
    measure_total = 0

    for p_idx, p_el in enumerate(part_elements):
        pid = str(p_el.get("id") or f"P{p_idx + 1}")
        divisions: float = 0.0
        fifths = 0
        meter_str = "4/4"
        meter_len_q = 4.0
        tie_lanes: dict[tuple[int, int], list[tuple[float, dict[str, Any]]]] = {}
        open_slurs: set[str] = set()
        abs_bar_cursor: list[float] = [0.0]
        measures = _children(p_el, "measure")
        part_note_idx = 0
        part_notes_for_tie: list[dict[str, Any]] = []

        for m_idx, m_el in enumerate(measures):
            measure_total += 1
            m_num_txt = m_el.get("number") or str(m_idx + 1)
            try:
                m_no = int(m_num_txt)
            except ValueError:
                m_no = m_idx + 1
            implicit = str(m_el.get("implicit") or "").lower() == "yes"

            attr = _child(m_el, "attributes")
            if attr is not None:
                div_txt = _child_text(attr, "divisions")
                if div_txt:
                    try:
                        dv = float(div_txt)
                        if dv > 0:
                            divisions = dv
                    except ValueError:
                        pass
                key_el = _child(attr, "key")
                if key_el is not None:
                    f_txt = _child_text(key_el, "fifths")
                    try:
                        fifths = max(-7, min(7, int(f_txt)))
                    except (ValueError, TypeError):
                        pass
                time_el = _child(attr, "time")
                if time_el is not None:
                    beats_txt = _child_text(time_el, "beats")
                    bt_txt = _child_text(time_el, "beat-type", "4")
                    try:
                        b_i, bt_i = int(beats_txt.split()[0]), int(bt_txt.split()[0])
                        if b_i > 0 and bt_i in (1, 2, 4, 8, 16, 32):
                            meter_str = f"{b_i}/{bt_i}"
                            meter_len_q = b_i * 4.0 / bt_i
                    except (ValueError, IndexError):
                        pass
                # Transposition check in attributes.
                tr_el = _child(attr, "transpose")
                if tr_el is not None:
                    ch_t = _child_text(tr_el, "chromatic", "0")
                    di_t = _child_text(tr_el, "diatonic", "0")
                    oc_t = _child_text(tr_el, "octave-change", "0")
                    try:
                        ch_v, di_v, oc_v = int(float(ch_t)), int(float(di_t)), int(float(oc_t))
                        canon = _theory.musicxml_transpose_parts(ch_v)
                        exp_d, exp_ch, exp_oc = (0, 0, 0) if canon is None else (canon[0], canon[1], canon[2] or 0)
                        if (di_v, ch_v, oc_v) != (exp_d, exp_ch, exp_oc):
                            findings.append(_make_finding(
                                "musicxml.transpose_noncanonical",
                                f"Part {pid} measure {m_idx + 1} has <transpose> diatonic={di_v}, chromatic={ch_v}, octave-change={oc_v}; canonical decomposition for {ch_v if oc_v == 0 else ch_v} semitones is diatonic={exp_d}, chromatic={exp_ch}" + (f", octave-change={exp_oc}." if exp_oc else "."),
                                fixable=True, part=pid, part_index=p_idx, measure=m_idx + 1, meter=meter_str,
                                extra={"chromatic": ch_v},
                            ))
                    except ValueError:
                        pass

            if divisions <= 0:
                # Check if any non-grace notes need divisions here.
                if any(_child(n, "grace") is None for n in _children(m_el, "note")):
                    findings.append(_make_finding(
                        "musicxml.missing_divisions",
                        f"Part {pid} measure {m_idx + 1} contains notes before a valid positive <divisions> value.",
                        fixable=True, part=pid, part_index=p_idx, measure=m_no, meter=meter_str,
                        extra={"measure_index": m_idx},
                    ))
            div_use = divisions if divisions > 0 else 1.0

            base_q = m_idx * meter_len_q  # refined after measuring actual bar content below
            pos_q = 0.0
            prev_note_onset_q = 0.0
            voice_ends: dict[tuple[int, int], float] = {}
            staff_voice_intervals: dict[tuple[int, int], list[tuple[float, float]]] = {}
            staff_notes: dict[int, list[tuple[dict[str, Any], int, str | None, str | None, int]]] = {}
            note_children = _children(m_el, "note")
            local_tie_notes: list[dict[str, Any]] = []

            # Pre-pass: compute true musical positions per note honoring
            # <backup>, <forward>, <chord/> and <grace> in document order.
            note_onsets: dict[int, float] = {}
            ord_counter = 0
            pos_cursor = 0.0
            prev_onset_cursor = 0.0
            for ch_el in m_el:
                ctag = _local(ch_el.tag)
                if ctag == "backup":
                    bt = _child_text(ch_el, "duration")
                    try:
                        pos_cursor = max(0.0, pos_cursor - float(bt) / div_use)
                    except ValueError:
                        pass
                elif ctag == "forward":
                    ft = _child_text(ch_el, "duration")
                    try:
                        pos_cursor += max(0.0, float(ft)) / div_use
                    except ValueError:
                        pass
                elif ctag == "note":
                    cur_ord = ord_counter
                    ord_counter += 1
                    ch_grace = _child(ch_el, "grace") is not None
                    ch_chord = _child(ch_el, "chord") is not None
                    dur_ch = _child(ch_el, "duration")
                    dticks = 0.0
                    try:
                        dticks = float(dur_ch.text) if dur_ch is not None and dur_ch.text else 0.0
                    except ValueError:
                        dticks = 0.0
                    dq = dticks / div_use
                    on_c = prev_onset_cursor if ch_chord else pos_cursor
                    note_onsets[cur_ord] = on_c
                    if not ch_grace and not ch_chord:
                        vt = _child_text(ch_el, "voice", "1")
                        stt = _child_text(ch_el, "staff", "1")
                        try:
                            vn_c = int(vt)
                        except ValueError:
                            vn_c = 1
                        try:
                            st_c = max(1, int(stt)) - 1
                        except ValueError:
                            st_c = 0
                        prev_end_c = voice_ends.get((st_c, vn_c), 0.0)
                        if on_c < prev_end_c - 1e-4 and dticks > 0:
                            findings.append(_make_finding(
                                "musicxml.voice_overlap",
                                f"Note #{cur_ord} (voice {vn_c}, staff {st_c + 1}) in part {pid} measure {m_idx + 1} starts at {on_c:g} before previous voice end {prev_end_c:g}.",
                                part=pid, part_index=p_idx, measure=m_no, staff=st_c, voice=vn_c, onset_q=on_c, meter=meter_str,
                            ))
                        voice_ends[(st_c, vn_c)] = max(prev_end_c, on_c + dq)
                        pos_cursor = on_c + dq
                        prev_onset_cursor = on_c

            for ord_idx, n_el in enumerate(note_children):
                is_chord = _child(n_el, "chord") is not None
                is_grace = _child(n_el, "grace") is not None
                is_rest = _child(n_el, "rest") is not None
                dur_el = _child(n_el, "duration")
                dur_ticks = 0.0
                if dur_el is not None and dur_el.text:
                    try:
                        dur_ticks = float(dur_el.text)
                    except ValueError:
                        dur_ticks = 0.0
                dur_q = dur_ticks / div_use

                voice_txt = _child_text(n_el, "voice", "1")
                try:
                    v_num = int(voice_txt)
                except ValueError:
                    v_num = 1
                staff_txt = _child_text(n_el, "staff", "1")
                try:
                    staff_num = max(1, int(staff_txt))  # MusicXML 1-based staff
                except ValueError:
                    staff_num = 1
                st0 = staff_num - 1

                on_local = note_onsets.get(ord_idx, pos_q)

                if not is_grace:
                    if dur_ticks <= 0:
                        findings.append(_make_finding(
                            "musicxml.nonpositive_duration",
                            f"Note #{ord_idx} in part {pid} measure {m_idx + 1} has non-positive or missing <duration> ({dur_ticks:g}).",
                            part=pid, part_index=p_idx, measure=m_no, staff=st0, voice=v_num, onset_q=on_local, meter=meter_str,
                        ))
                    else:
                        # <type> + <dot/> + <time-modification> vs duration.
                        type_txt = _child_text(n_el, "type")
                        if type_txt:
                            base_q_val = _XML_TYPE_TO_Q.get(type_txt)
                            if base_q_val is not None:
                                n_dots = len(_children(n_el, "dot"))
                                val = base_q_val * (2.0 - 0.5 ** n_dots)
                                tm = _child(n_el, "time-modification")
                                if tm is not None:
                                    try:
                                        an = int(_child_text(tm, "actual-notes", "1"))
                                        nn = int(_child_text(tm, "normal-notes", "1"))
                                        if an > 0:
                                            val *= nn / an
                                    except ValueError:
                                        pass
                                if abs(val - dur_q) > max(1e-3, dur_q * 1e-3):
                                    findings.append(_make_finding(
                                        "musicxml.duration_mismatch",
                                        f"Note #{ord_idx} in part {pid} measure {m_idx + 1}: <type>{type_txt}</type> ({n_dots} dot(s)) with <time-modification> encodes {val:g} quarter notes, but <duration> is {dur_q:g}.",
                                        part=pid, part_index=p_idx, measure=m_no, staff=st0, voice=v_num, onset_q=on_local, meter=meter_str,
                                    ))

                    if not is_chord and not is_grace and dur_ticks > 0:
                        staff_voice_intervals.setdefault((st0, v_num), []).append((on_local, on_local + dur_q))

                # Build pitch/tie info for accidentals and tie graph.
                tie_val: str | None = None
                has_start = any(t.get("type") == "start" for t in _children(n_el, "tie"))
                has_stop = any(t.get("type") == "stop" for t in _children(n_el, "tie"))
                if not has_start or not has_stop:
                    notations = _child(n_el, "notations")
                    if notations is not None:
                        tied_types = [t.get("type") for t in _children(notations, "tied")]
                        has_start = has_start or "start" in tied_types
                        has_stop = has_stop or "stop" in tied_types
                if has_start and has_stop:
                    tie_val = "continue"
                elif has_start:
                    tie_val = "start"
                elif has_stop:
                    tie_val = "stop"

                acc_el = _child(n_el, "accidental")
                acc_token = (acc_el.text or "").strip() if acc_el is not None and acc_el.text else None
                acc_cautionary = bool(acc_el is not None and acc_el.get("cautionary") in ("yes", "true"))

                p_el_note = _child(n_el, "pitch")
                if p_el_note is not None and not is_rest and not is_grace:
                    step = _child_text(p_el_note, "step", "C")
                    alt_txt = _child_text(p_el_note, "alter", "0")
                    oct_txt = _child_text(p_el_note, "octave", "4")
                    try:
                        alt = int(float(alt_txt))
                        octv = int(oct_txt)
                        semis = _theory.LETTER_SEMITONES.get(step, 0)
                        midi = (octv + 1) * 12 + semis + alt
                        spelled = _theory.spelled_from_parts(step, alt, octv)
                    except Exception:
                        alt, midi, spelled = 0, 60, "C4"
                    note_total += 1
                    n_id = f"{pid}-m{m_idx}-n{ord_idx}"
                    nd = {
                        "id": n_id, "pitch": midi, "dur_q": dur_q, "onset_q": on_local,
                        "rest": False, "tie": tie_val, "spelled": spelled,
                        "_st0": st0, "_vn": v_num, "_ord_idx": ord_idx, "_m_idx": m_idx,
                    }
                    local_tie_notes.append(nd)
                    part_notes_for_tie.append(nd)
                    staff_notes.setdefault(st0, []).append((nd, ord_idx, acc_token, acc_cautionary, midi))

                # Slurs in <notations>.
                notations = _child(n_el, "notations")
                if notations is not None:
                    for sl_el in _children(notations, "slur"):
                        st_type = sl_el.get("type")
                        sl_num = str(sl_el.get("number") or "1")
                        if st_type == "start":
                            open_slurs.add(sl_num)
                        elif st_type == "stop":
                            if sl_num in open_slurs:
                                open_slurs.discard(sl_num)
                            else:
                                findings.append(_make_finding(
                                    "musicxml.unmatched_slur_stop",
                                    f"Part {pid} measure {m_idx + 1} has <slur type='stop' number='{sl_num}'> with no open slur start.",
                                    fixable=True, part=pid, part_index=p_idx, measure=m_no, staff=st0, meter=meter_str,
                                ))

            # Accidental state machine per staff in this measure (all voices share bar state).
            if staff_notes:
                required = _theory.compute_measure_accidentals(
                    [(st0, [item[0] for item in lst]) for st0, lst in staff_notes.items()],
                    fifths,
                    honor_explicit=False,
                )
                for st0, lst in staff_notes.items():
                    for nd, ord_idx, acc_token, acc_caut, _midi in lst:
                        nd_id = nd["id"]
                        try:
                            _step_p, alt_p, _oct, _m = _theory.spelled_to_parts(nd["spelled"])
                        except Exception:
                            alt_p = 0
                        if acc_token is not None:
                            acc_alter = _XML_ACC_TOKEN_TO_ALTER.get(acc_token)
                            if acc_alter is not None and acc_alter != alt_p:
                                exp_tok = _XML_ALTER_TO_ACC_TOKEN.get(alt_p, "natural")
                                findings.append(_make_finding(
                                    "musicxml.accidental_alter_conflict",
                                    f"Note #{ord_idx} in part {pid} measure {m_idx + 1} has <accidental>{acc_token}</accidental> (alter {acc_alter:+d}) but <pitch><alter> is {alt_p:+d} ({nd['spelled']}).",
                                    part=pid, part_index=p_idx, measure=m_no, staff=st0, note_id=nd_id, onset_q=nd["onset_q"], meter=meter_str,
                                    extra={"note_ordinal": ord_idx, "measure_index": m_idx, "expected_glyph": exp_tok},
                                ))
                        if nd_id in required:
                            if acc_token is None:
                                findings.append(_make_finding(
                                    "musicxml.missing_accidental_glyph",
                                    f"Note {nd['spelled']} (#{ord_idx}) in part {pid} measure {m_idx + 1} needs a '{required[nd_id]}' glyph but has no <accidental> element; renderers will draw the key/bar default instead.",
                                    part=pid, part_index=p_idx, measure=m_no, staff=st0, note_id=nd_id, onset_q=nd["onset_q"], meter=meter_str,
                                    extra={"note_ordinal": ord_idx, "measure_index": m_idx, "expected_glyph": _theory.accidental_xml_name(required[nd_id])},
                                ))
                        elif acc_token is not None and not acc_caut and include_advisory and nd["tie"] not in ("stop", "continue"):
                            acc_alter = _XML_ACC_TOKEN_TO_ALTER.get(acc_token)
                            if acc_alter is not None and acc_alter == alt_p:
                                findings.append(_make_finding(
                                    "musicxml.courtesy_accidental",
                                    f"Note {nd['spelled']} (#{ord_idx}) in part {pid} measure {m_idx + 1} has an extra <accidental>{acc_token}</accidental> not required by the current key/bar state (treated as courtesy reminder).",
                                    fixable=False, part=pid, part_index=p_idx, measure=m_no, staff=st0, note_id=nd_id, onset_q=nd["onset_q"], meter=meter_str,
                                ))

            # Overfull bar check per voice (skip implicit pickup/final bars).
            if not implicit and meter_len_q > 0:
                for (st0, v_num), end_v in voice_ends.items():
                    if end_v > meter_len_q + 1e-3:
                        findings.append(_make_finding(
                            "musicxml.overfull_bar",
                            f"Voice {v_num} on staff {st0 + 1} in part {pid} measure {m_num_txt} extends to {end_v:g} quarter notes, exceeding meter {meter_str} ({meter_len_q:g}).",
                            part=pid, part_index=p_idx, measure=m_no, staff=st0, voice=v_num, meter=meter_str,
                        ))

            # Group tie-tracked notes per (staff0, voice) and place on global timeline.
            per_voice_notes: dict[tuple[int, int], list[dict[str, Any]]] = {}
            for nd in local_tie_notes:
                st_v = int(nd.get("_st0", 0))
                vn_v = int(nd.get("_vn", 1))
                per_voice_notes.setdefault((st_v, vn_v), []).append(nd)
            bar_stride = max(voice_ends.values(), default=0.0)
            if bar_stride <= 0 or (not implicit and bar_stride < meter_len_q - 1e-3):
                bar_stride = meter_len_q
            abs_base = abs_bar_cursor[0]
            abs_bar_cursor[0] = abs_base + bar_stride
            for (st0, vn), lst in per_voice_notes.items():
                bucket = tie_lanes.setdefault((st0, vn), [])
                for nd in lst:
                    bucket.append((abs_base + float(nd["onset_q"]), nd))

        if open_slurs:
            for num in sorted(open_slurs):
                findings.append(_make_finding(
                    "musicxml.unclosed_slur_start",
                    f"Part {pid} has unclosed <slur type='start' number='{num}'> with no matching stop before the end of the part.",
                    fixable=True, part=pid, part_index=p_idx,
                ))

        bo, bi, links = _analyze_ties_in_voices([
            (st, vn, ent) for (st, vn), ent in tie_lanes.items()
        ])
        # Map ids to notes for reporting.
        all_tie_notes = {str(n["id"]): n for (_s, _v), ent in tie_lanes.items() for _o, n in ent}
        for nid in sorted(bo):
            n = all_tie_notes.get(nid)
            if n is not None:
                findings.append(_make_finding(
                    "tie.dangling_start", f"Tied note {n['spelled']} has an outgoing tie with no contiguous same-pitch continuation in the same voice.",
                    fixable=True, part=pid, part_index=p_idx, note_id=nid, onset_q=float(n["onset_q"]), meter=meter_str,
                    extra={"note_ordinal": int(n["_ord_idx"]), "measure_index": int(n["_m_idx"]), "tie_direction": "start"},
                ))
        for nid in sorted(bi):
            n = all_tie_notes.get(nid)
            if n is not None:
                findings.append(_make_finding(
                    "tie.dangling_stop", f"Tied note {n['spelled']} has an incoming tie with no contiguous same-pitch predecessor in the same voice.",
                    fixable=True, part=pid, part_index=p_idx, note_id=nid, onset_q=float(n["onset_q"]), meter=meter_str,
                    extra={"note_ordinal": int(n["_ord_idx"]), "measure_index": int(n["_m_idx"]), "tie_direction": "stop"},
                ))
        for n1, n2 in links:
            if str(n1.get("spelled")) != str(n2.get("spelled")):
                findings.append(_make_finding(
                    "tie.spelling_mismatch",
                    f"Tied note {n2.get('spelled')} is enharmonically respelled from its tie start {n1.get('spelled')}; sustain ties require identical written pitch.",
                    fixable=False, part=pid, part_index=p_idx, note_id=str(n2.get("id")), onset_q=float(n2["onset_q"]), meter=meter_str,
                ))

    measures_checked = max((len(_children(p, "measure")) for p in part_elements), default=0)
    return _build_report(
        findings, source="musicxml", parts_checked=len(part_elements),
        measures_checked=measures_checked, notes_checked=note_total,
        codes=codes_set, categories=cats_set,
    )


def autofix_musicxml_theory(
    xml_text: str,
    *,
    codes: Iterable[str] | None = None,
    categories: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Apply safe MusicXML repairs: canonical <transpose>, required <accidental> glyphs,
    correction of <accidental> tokens that contradict <pitch><alter>, missing/invalid
    <divisions> insertion, and cleanup of dangling slur/tie markers.

    Returns original ``xml_text`` unchanged when there is nothing to fix (strict
    idempotence).
    """
    import re

    before_report = check_musicxml_theory(xml_text, codes=codes, categories=categories)
    try:
        root = ET.fromstring(xml_text.encode("utf-8"))
    except Exception as exc:
        return {
            "musicxml": xml_text, "before": before_report, "report": before_report,
            "changes": [], "changed": False, "error": str(exc),
        }
    if _local(root.tag) != "score-partwise":
        return {
            "musicxml": xml_text, "before": before_report, "report": before_report,
            "changes": [], "changed": False, "error": "Root element is not score-partwise.",
        }

    changes: list[dict[str, Any]] = []
    findings = before_report["findings"]
    tr_by_part: set[str] = set()
    acc_targets: list[dict[str, Any]] = []
    div_targets: set[tuple[int, int]] = set()
    tie_targets: list[tuple[int, int, int, str, str | None]] = []
    slur_parts: set[int] = set()
    for f in findings:
        pid = str(f.get("part") or "")
        if f["code"] == "musicxml.transpose_noncanonical" and f.get("fixable"):
            tr_by_part.add(pid)
        elif f["code"] in ("musicxml.missing_accidental_glyph", "musicxml.accidental_alter_conflict") and f.get("fixable"):
            if f.get("note_ordinal") is not None and f.get("measure_index") is not None:
                acc_targets.append(f)
        elif f["code"] == "musicxml.missing_divisions" and f.get("fixable"):
            if f.get("part_index") is not None and f.get("measure_index") is not None:
                div_targets.add((int(f["part_index"]), int(f["measure_index"])))
        elif f["code"] in ("tie.dangling_start", "tie.dangling_stop") and f.get("fixable"):
            if f.get("note_ordinal") is not None and f.get("measure_index") is not None:
                direction = "start" if f["code"] == "tie.dangling_start" else "stop"
                tie_targets.append((int(f["part_index"]), int(f["measure_index"]), int(f["note_ordinal"]), direction, f.get("part")))
        elif f["code"] in ("musicxml.unmatched_slur_stop", "musicxml.unclosed_slur_start") and f.get("fixable"):
            if f.get("part_index") is not None:
                slur_parts.add(int(f["part_index"]))

    # Findings above carry measure index in `measure` (bar number) but we also
    # store exact 0-based measure index below via direct walk for robustness.
    part_els = _children(root, "part")
    for p_idx, p_el in enumerate(part_els):
        pid = str(p_el.get("id") or f"P{p_idx + 1}")
        if pid in tr_by_part:
            for m_idx, m_el in enumerate(_children(p_el, "measure")):
                attr = _child(m_el, "attributes")
                tr_el = _child(attr, "transpose") if attr is not None else None
                if tr_el is None:
                    continue
                try:
                    ch_v = int(float(_child_text(tr_el, "chromatic", "0")))
                except ValueError:
                    continue
                canon = _theory.musicxml_transpose_parts(ch_v)
                exp_d, exp_ch, exp_oc = (0, 0, 0) if canon is None else (canon[0], canon[1], canon[2] or 0)
                di_el = _child(tr_el, "diatonic")
                if di_el is None:
                    di_el = ET.SubElement(tr_el, "diatonic")
                ch_el = _child(tr_el, "chromatic")
                if ch_el is None:
                    ch_el = ET.SubElement(tr_el, "chromatic")
                oc_el = _child(tr_el, "octave-change")
                old_d, old_ch, old_oc = di_el.text, ch_el.text, (oc_el.text if oc_el is not None else None)
                di_el.text = str(exp_d)
                ch_el.text = str(exp_ch)
                if exp_oc != 0:
                    if oc_el is None:
                        # Insert octave-change right after chromatic.
                        idx_ch = list(tr_el).index(ch_el)
                        oc_el = ET.Element("octave-change")
                        tr_el.insert(idx_ch + 1, oc_el)
                    oc_el.text = str(exp_oc)
                elif oc_el is not None:
                    tr_el.remove(oc_el)
                changes.append({
                    "type": "transpose", "part": pid, "measure": m_idx + 1,
                    "from": {"diatonic": old_d, "chromatic": old_ch, "octave-change": old_oc},
                    "to": {"diatonic": exp_d, "chromatic": exp_ch, "octave-change": exp_oc or None},
                    "reason": "Canonicalized <transpose> diatonic/chromatic/octave-change decomposition",
                })

    # Group accidental fixes by (part_index, exact 0-based measure_index).
    by_part_m: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for f in acc_targets:
        p_i = f.get("part_index")
        m_i = f.get("measure_index")
        if p_i is None or m_i is None or not (0 <= int(p_i) < len(part_els)):
            continue
        m_candidates = _children(part_els[int(p_i)], "measure")
        if not (0 <= int(m_i) < len(m_candidates)):
            continue
        by_part_m.setdefault((int(p_i), int(m_i)), []).append(f)

    for (p_i, m_i), flist in by_part_m.items():
        p_el = part_els[p_i]
        m_el = _children(p_el, "measure")[m_i]
        notes = _children(m_el, "note")
        for f in flist:
            ord_i = int(f["note_ordinal"])
            if ord_i >= len(notes):
                continue
            n_el = notes[ord_i]
            glyph = str(f.get("expected_glyph") or "")
            if not glyph:
                continue
            acc_el = _child(n_el, "accidental")
            old_val = acc_el.text if acc_el is not None else None
            if acc_el is not None:
                if old_val != glyph:
                    acc_el.text = glyph
                    changes.append({"type": "accidental_text", "part": f.get("part"), "measure": m_i + 1, "note_ordinal": ord_i, "from": old_val, "to": glyph, "reason": "Corrected <accidental> glyph to match pitch alter"})
            else:
                # Insert <accidental> immediately after <type> and any <dot/> elements.
                children = list(n_el)
                insert_at = len(children)
                type_idx = None
                for idx_c, ch in enumerate(children):
                    if _local(ch.tag) == "type":
                        type_idx = idx_c
                        break
                if type_idx is not None:
                    insert_at = type_idx + 1
                    while insert_at < len(children) and _local(children[insert_at].tag) == "dot":
                        insert_at += 1
                else:
                    for pref in ("time-modification", "stem", "notehead", "staff", "beam", "notations", "lyric"):
                        found_i = next((idx_c for idx_c, ch in enumerate(children) if _local(ch.tag) == pref), None)
                        if found_i is not None:
                            insert_at = found_i
                            break
                acc_new = ET.Element("accidental")
                acc_new.text = glyph
                n_el.insert(insert_at, acc_new)
                changes.append({"type": "insert_accidental", "part": f.get("part"), "measure": m_i + 1, "note_ordinal": ord_i, "to": glyph, "reason": "Inserted required <accidental> glyph after <type>/<dot>"})

    # 1. Missing or invalid <divisions> repair (per part, tracking inherited divisions).
    div_parts = {p_i for (p_i, _m_i) in div_targets}
    for p_i in sorted(div_parts):
        if not (0 <= p_i < len(part_els)):
            continue
        p_el = part_els[p_i]
        m_list = _children(p_el, "measure")
        # Inherited divisions arriving into this part's measures (0 before first).
        cur_div = 0.0
        last_valid_div = 0.0
        for m_idx, m_el in enumerate(m_list):
            attr = _child(m_el, "attributes")
            div_el = _child(attr, "divisions") if attr is not None else None
            if div_el is not None and div_el.text:
                try:
                    dv = float(div_el.text)
                    if dv > 0:
                        cur_div = dv
                        last_valid_div = dv
                except ValueError:
                    pass
            if (p_i, m_idx) not in div_targets:
                continue
            rep_val = int(last_valid_div) if last_valid_div > 0 else 48
            if attr is None:
                attr = ET.Element("attributes")
                # MusicXML measure order: footnote, level, attributes, then content.
                insert_m = 0
                while insert_m < len(m_el) and _local(m_el[insert_m].tag) in ("footnote", "level"):
                    insert_m += 1
                m_el.insert(insert_m, attr)
            div_el = _child(attr, "divisions")
            if div_el is not None:
                old_d = div_el.text
                div_el.text = str(rep_val)
                changes.append({
                    "type": "fix_divisions", "part": p_el.get("id") or f"P{p_i + 1}",
                    "measure": m_idx + 1, "from": old_d, "to": rep_val,
                    "reason": f"Replaced non-positive/invalid <divisions> with {rep_val}",
                })
            else:
                div_new = ET.Element("divisions")
                div_new.text = str(rep_val)
                # MusicXML attributes order: footnote, level, divisions, key, time, ...
                insert_a = 0
                while insert_a < len(attr) and _local(attr[insert_a].tag) in ("footnote", "level"):
                    insert_a += 1
                attr.insert(insert_a, div_new)
                changes.append({
                    "type": "insert_divisions", "part": p_el.get("id") or f"P{p_i + 1}",
                    "measure": m_idx + 1, "to": rep_val,
                    "reason": f"Inserted missing <divisions>{rep_val}</divisions> in <attributes>",
                })
            cur_div = float(rep_val)
            last_valid_div = cur_div

    # 2. Dangling <tie>/<tied> cleanup (remove only the broken direction's tie markers).
    for p_i, m_i, ord_i, direction, pid_t in tie_targets:
        if not (0 <= p_i < len(part_els)):
            continue
        m_candidates = _children(part_els[p_i], "measure")
        if not (0 <= m_i < len(m_candidates)):
            continue
        notes = _children(m_candidates[m_i], "note")
        if not (0 <= ord_i < len(notes)):
            continue
        n_el = notes[ord_i]
        removed = 0
        for t_el in list(_children(n_el, "tie")):
            if t_el.get("type") == direction:
                n_el.remove(t_el)
                removed += 1
        notations = _child(n_el, "notations")
        if notations is not None:
            for td_el in list(_children(notations, "tied")):
                if td_el.get("type") == direction:
                    notations.remove(td_el)
                    removed += 1
            if removed and len(list(notations)) == 0 and not (notations.text or "").strip():
                n_el.remove(notations)
        if removed:
            changes.append({
                "type": "remove_dangling_tie", "part": pid_t or part_els[p_i].get("id") or f"P{p_i + 1}",
                "measure": m_i + 1, "note_ordinal": ord_i, "direction": direction,
                "from": direction, "to": None,
                "reason": f"Removed dangling tie type='{direction}' with no contiguous same-pitch partner",
            })

    # 3. Unmatched slur stop and unclosed slur start cleanup per affected part.
    for p_i in sorted(slur_parts):
        if not (0 <= p_i < len(part_els)):
            continue
        p_el = part_els[p_i]
        open_s: set[str] = set()
        starts_by_num: dict[str, list[tuple[ET.Element, ET.Element, int]]] = {}
        to_remove: list[tuple[ET.Element, ET.Element, str, int]] = []
        for m_idx, m_el in enumerate(_children(p_el, "measure")):
            for n_el in _children(m_el, "note"):
                notations = _child(n_el, "notations")
                if notations is None:
                    continue
                for sl_el in _children(notations, "slur"):
                    st_type = sl_el.get("type")
                    sl_num = str(sl_el.get("number") or "1")
                    if st_type == "start":
                        open_s.add(sl_num)
                        starts_by_num.setdefault(sl_num, []).append((notations, sl_el, m_idx))
                    elif st_type == "stop":
                        if sl_num in open_s:
                            open_s.discard(sl_num)
                        else:
                            to_remove.append((notations, sl_el, "stop", m_idx))
        for num in sorted(open_s):
            entries = starts_by_num.get(num) or []
            if entries:
                to_remove.append((entries[-1][0], entries[-1][1], "start", entries[-1][2]))
        for parent_not, sl_el, st_type, m_idx in to_remove:
            parent_not.remove(sl_el)
            changes.append({
                "type": "remove_dangling_slur", "part": p_el.get("id") or f"P{p_i + 1}",
                "measure": m_idx + 1, "slur_type": st_type, "number": sl_el.get("number") or "1",
                "from": st_type, "to": None,
                "reason": f"Removed unmatched <slur type='{st_type}'> with no matching partner in part",
            })
        # Prune <notations> elements left completely empty.
        for m_el in _children(p_el, "measure"):
            for n_el in _children(m_el, "note"):
                not_el = _child(n_el, "notations")
                if not_el is not None and len(list(not_el)) == 0 and not (not_el.text or "").strip():
                    n_el.remove(not_el)

    if not changes:
        return {
            "musicxml": xml_text, "before": before_report, "report": before_report,
            "changes": [], "changed": False,
        }

    body = ET.tostring(root, encoding="unicode")
    m_doc = re.search(r"<!DOCTYPE[^>]*>", xml_text)
    header = '<?xml version="1.0" encoding="UTF-8"?>\n'
    if m_doc:
        header += m_doc.group(0) + "\n"
    new_xml = header + body
    after_report = check_musicxml_theory(new_xml, codes=codes, categories=categories)
    return {
        "musicxml": new_xml, "before": before_report, "report": after_report,
        "changes": changes, "changed": True,
    }
