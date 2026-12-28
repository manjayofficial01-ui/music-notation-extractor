"""Regression tests for music-theory timing, anacrusis, voice and playback-clock fidelity.

Covers the defects found in the 2026-12-28 notation-vs-recording audit:
- beat tracker starting on half-phase beats or skipping opening beats -> false pickups
  and bar-1 lattice positions at negative recording times;
- tracked pulse length (quarter vs dotted quarter vs half note) mapped to quarter BPM;
- overlapping sustained notes truncated into zero-length notes that vanish from the score;
- music21 MIDI export realizing ``ChordSymbol`` objects as extra pitched chord notes;
- playback timeline and score MIDI starting at t=0 with one constant BPM instead of
  the recording's bar-1 offset and local tempo map (breaking Original vs synth parity,
  cursor, loops, metronome, note seeks, and exported ``score.mid``).
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from sc_engine import score_ops
from sc_engine.export import write_score_midi
from sc_engine.notation import BeatMap, build_score_map
from sc_engine.schema import BeatGrid, NoteEvent, ScoreSettings
from sc_engine.score_doc import build_timeline, score_map_from_doc, write_score_doc_midi
from sc_engine.timing import _beat_unit_for_meter, bar_starts, refine_beats


def _ev(i: int, pitch: int, onset: float, dur: float, conf: float = 0.9) -> NoteEvent:
    return NoteEvent(id=f"ev-{i:04d}", pitch=pitch, onset=round(onset, 5), offset=round(onset + dur, 5), confidence=conf)


def _settings(**kw) -> ScoreSettings:
    base = dict(min_confidence=0.0, reduce_harmonic_bleed=False, time_signature="4/4", key="C major")
    base.update(kw)
    return ScoreSettings(**base)


# ---------------------------------------------------------------------------
# Beat refinement: snapping, backward extension, leading cleanup, noise rescue
# ---------------------------------------------------------------------------


def test_refine_beats_extends_three_beat_grid_back_to_opening_downbeat():
    # librosa tracked only beats 2..4 at ~0.6 s spacing; music starts at 0.30 s.
    raw = [0.9288, 1.5325, 2.1362]
    events = []
    idx = 0
    for k, t in enumerate([0.3, 0.9, 1.5, 2.1]):
        events.append(_ev(idx, 60 + k, t - 0.02, 0.8)); idx += 1
        events.append(_ev(idx, 72 + k, t + 0.01, 0.8)); idx += 1
    out = refine_beats(raw, np.ones(200), events=events)
    assert len(out) >= 4
    assert out[0] == pytest.approx(0.3, abs=0.025)
    assert min(out) >= 0.0
    diffs = np.diff(out)
    assert np.median(diffs[:4]) == pytest.approx(0.6, abs=0.025)


def test_refine_beats_drops_half_phase_leading_beats_and_walks_back_over_drift():
    raw = [0.6037, 1.161, 1.7183, 2.3684, 2.9954, 3.5991, 4.1796, 4.7369]
    true_beats = [0.3019, 1.0101, 1.7067, 2.3349, 2.9734, 3.5772, 4.1473, 4.6814]
    events = [_ev(i, 60 + i, t, 0.5) for i, t in enumerate(true_beats)]
    out = refine_beats(raw, np.ones(200), events=events)
    assert min(out) >= 0.0
    # Spurious half-phase points 0.6037 / 1.161 are gone; first beat is the first attack.
    assert all(abs(b - 0.6037) > 0.05 and abs(b - 1.161) > 0.05 for b in out)
    assert out[0] == pytest.approx(true_beats[0], abs=0.01)
    for got, want in zip(out[:len(true_beats)], true_beats):
        assert got == pytest.approx(want, abs=0.02)


def test_refine_beats_attack_grid_rescue_for_noisy_slow_pulse():
    raw = [0.0697, 0.6037, 1.1842, 1.6718, 2.1827, 2.6935]
    true_onsets = [0.3947, 1.1494, 1.904, 2.6367]
    events = [_ev(i, 64 + i * 3, t, 1.1) for i, t in enumerate(true_onsets)]
    out = refine_beats(raw, np.ones(200), events=events)
    assert out[0] == pytest.approx(true_onsets[0], abs=0.01)
    assert np.median(np.diff(out[:4])) == pytest.approx(0.75, abs=0.03)
    assert all(b >= 0.0 for b in out)


def test_refine_beats_keeps_tracker_grid_when_events_absent():
    raw = [0.4, 0.9, 1.4, 1.9]
    assert refine_beats(raw, np.ones(100), events=None) == raw


# ---------------------------------------------------------------------------
# Beat unit (quarter vs dotted-quarter vs half-note pulse)
# ---------------------------------------------------------------------------


def test_beat_unit_mapping_and_compound_beat_map():
    assert _beat_unit_for_meter("6/8", 60.0) == 1.5
    assert _beat_unit_for_meter("6/8", 180.0) == 0.5
    assert _beat_unit_for_meter("6/8", 110.0) == 1.0
    assert _beat_unit_for_meter("4/4", 50.0) == 2.0  # 50 tracked half notes/min = 100 quarter notes/min
    assert _beat_unit_for_meter("4/4", 60.0) == 2.0  # 60 half notes/min = 120 quarter notes/min
    assert _beat_unit_for_meter("4/4", 90.0) == 1.0
    assert _beat_unit_for_meter("4/4", 76.0) == 1.0  # >= 74 BPM tracked pulse stays quarter unit

    # 6/8 with dotted-quarter tracked pulse: bar = 3 quarters = 2 tracked beats.
    starts = bar_starts([0.0, 0.4, 0.8, 1.2, 1.6, 2.0], "6/8", phase=0, beat_unit_q=1.5)
    assert starts == pytest.approx([0.0, 0.8, 1.6])

    bm = BeatMap(beats=[0.0, 0.4, 0.8, 1.2, 1.6], bpm=75.0, constant=False, beat_unit_q=1.5)
    assert bm.sec_to_q(0.4) == pytest.approx(1.5)
    assert bm.q_to_sec(3.0) == pytest.approx(0.8)
    for t in (0.2, 0.9, 1.45):
        assert bm.q_to_sec(bm.sec_to_q(t)) == pytest.approx(t, abs=1e-6)


# ---------------------------------------------------------------------------
# Barline lattice: anacrusis vs full bar, non-negative bar 1 audio time
# ---------------------------------------------------------------------------


def test_true_anacrusis_bar2_starts_on_downbeat():
    # Quarter beats every 0.5 s starting at 0.5 s; downbeats 0.5, 2.5, 4.5 ...
    beats = [round(0.5 + 0.5 * k, 4) for k in range(12)]
    grid = BeatGrid(
        method="librosa_dynamic_beat", bpm=120.0, beats=beats,
        downbeats=[0.5, 2.5, 4.5, 6.5], meter="4/4", meter_ambiguous=False,
    )
    # First note on beat index 3 (t=2.0, pos=3q into the 4/4 bar): a 1-beat pickup.
    events = [_ev(i, 60 + i, 2.0 + 0.5 * i, 0.45) for i in range(9)]
    sm = build_score_map(events, grid, _settings())
    m = sm.score_map["measures"]
    assert m[0]["is_pickup"] is True
    assert m[0]["length_q"] == pytest.approx(1.0)
    assert m[1]["is_pickup"] is False and m[1]["length_q"] == pytest.approx(4.0)
    # Bar 2 downbeat coincides with audio downbeat 2.5 s, and timeline agrees.
    assert m[1]["start_sec"] == pytest.approx(2.5, abs=1e-3)
    assert sm.score_map["invariants"]["violations"] == []


def test_slight_lateness_after_downbeat_is_full_bar_not_pickup():
    beats = [round(0.5 + 0.5 * k, 4) for k in range(12)]
    grid = BeatGrid(
        method="librosa_dynamic_beat", bpm=120.0, beats=beats,
        downbeats=[0.5, 2.5, 4.5, 6.5], meter="4/4", meter_ambiguous=False,
    )
    events = [_ev(0, 60, 0.65, 0.4)] + [_ev(i + 1, 62 + i, 1.0 + 0.5 * i, 0.4) for i in range(6)]
    sm = build_score_map(events, grid, _settings())
    m = sm.score_map["measures"]
    assert m[0]["is_pickup"] is False
    assert m[0]["length_q"] == pytest.approx(4.0)
    assert m[0]["start_q"] == pytest.approx(0.0)
    assert m[0]["start_sec"] == pytest.approx(0.5, abs=1e-3)


def test_bar1_never_starts_before_recording_start_and_clock_matches_timeline():
    beats = [0.3, 0.8, 1.3, 1.8, 2.3, 2.8, 3.3, 3.8, 4.3, 4.8]
    # Downbeat slightly inside beat 0 so an unguarded bar_floor maps below t=0.
    grid = BeatGrid(
        method="librosa_dynamic_beat", bpm=120.0, beats=beats,
        downbeats=[0.38], meter="4/4", meter_ambiguous=True,
    )
    events = [_ev(i, 60 + i, 0.3 + 0.5 * i, 0.45) for i in range(8)]
    sm = build_score_map(events, grid, _settings())
    m0 = sm.score_map["measures"][0]
    assert m0["start_sec"] >= 0.0
    assert min(w["q_on"] for w in sm.score_map["written_notes"]) >= m0["start_q"] - 1e-3

    doc = score_ops.doc_from_score_map(sm.score_map)
    tl = build_timeline(doc)
    assert doc["source"]["timing"]["start_offset_sec"] == pytest.approx(m0["start_sec"], abs=1e-4)
    assert tl["measures"][0]["start_sec"] == pytest.approx(m0["start_sec"], abs=1e-4)
    for note in tl["notes"]:
        assert note["onset_sec"] >= -1e-4


# ---------------------------------------------------------------------------
# Voice assignment without note loss
# ---------------------------------------------------------------------------


def test_overlapping_sustained_notes_overflow_voices_without_loss():
    # Four staggered sustained notes overlap pairwise for >2 beats: needs >= 3 voices.
    events = [
        _ev(1, 60, 0.5, 3.2),
        _ev(2, 67, 1.0, 2.4),
        _ev(3, 74, 1.5, 1.8),
        _ev(4, 79, 2.0, 1.2),
    ]
    grid = BeatGrid(method="constant_fallback", bpm=120.0, beats=[0.5 + 0.5 * k for k in range(10)], meter="4/4")
    sm = build_score_map(events, grid, _settings(grid=8))
    assert sm.score_map["invariants"]["violations"] == []
    src_ids = {w["source_event_id"] for w in sm.score_map["written_notes"]}
    assert {e.id for e in events}.issubset(src_ids)
    assert max(w["voice"] for w in sm.score_map["written_notes"]) >= 3
    # Every source event keeps a positive first written attack and is not truncated to zero.
    for e in events:
        own = [w for w in sm.score_map["written_notes"] if w["source_event_id"] == e.id]
        assert own and all(w["q_len"] > 0 for w in own)
        assert own[0]["q_on"] == pytest.approx((e.onset - 0.5) * 2.0, abs=0.26)

    # The editable document and timeline must also validate and include all four attacks.
    doc = score_ops.doc_from_score_map(sm.score_map)
    tl = build_timeline(doc)
    assert len({n["pitch"] for n in tl["notes"]}) == 4


# ---------------------------------------------------------------------------
# Clean MIDI (no ChordSymbol realization) and audio-clock anchored tempo maps
# ---------------------------------------------------------------------------


def _midi_notes_seconds(path, start_offset_sec):
    import pretty_midi

    pm = pretty_midi.PrettyMIDI(str(path))
    out = []
    for inst in pm.instruments:
        for n in inst.notes:
            out.append((round(n.start + start_offset_sec, 3), round(n.end + start_offset_sec, 3), n.pitch))
    return sorted(out)


def test_score_midi_excludes_chord_symbols_and_matches_timeline(tmp_path):
    # Homophonic chords that reliably trigger chord symbol estimation (C, G, C).
    events = []
    idx = 0
    for k, ch in enumerate([(60, 64, 67), (55, 62, 67), (60, 64, 67), (53, 60, 65)] * 2):
        for p in ch:
            events.append(_ev(idx, p, 0.5 + k * 0.5, 0.45))
            idx += 1
    grid = BeatGrid(method="librosa_dynamic_beat", bpm=120.0, beats=[0.5 + 0.5 * k for k in range(20)], downbeats=[0.5, 2.5, 4.5], meter="4/4")
    sm = build_score_map(events, grid, _settings())
    assert sm.score_map["chord_symbols"], "expected chord symbols to be estimated"

    doc = score_ops.doc_from_score_map(sm.score_map)
    tl = build_timeline(doc, expand_repeats=False)

    # Pipeline path: export.write_score_midi (previously music21 score.write("midi")).
    mid_path = tmp_path / "score.mid"
    write_score_midi(SimpleNamespace(score_map=sm.score_map), mid_path)
    start_offset = doc["source"]["timing"]["start_offset_sec"]
    midi_notes = _midi_notes_seconds(mid_path, start_offset)
    tl_notes = sorted((round(n["onset_sec"], 3), round(n["offset_sec"], 3), n["pitch"]) for n in tl["notes"])

    assert len(midi_notes) == len(tl_notes) == len(events)
    # Same pitches and onset seconds (within 10 ms) in timeline and exported MIDI.
    for m_n, t_n in zip(midi_notes, tl_notes):
        assert m_n[2] == t_n[2]
        assert m_n[0] == pytest.approx(t_n[0], abs=0.01)


def test_tempo_map_and_lead_in_clock_align_playback_with_recording():
    # Bar 1 at 80 BPM (0.75 s/beat) from t=0.5, bar 2 at 120 BPM (0.5 s/beat) from t=3.5.
    beat_times = [0.5, 1.25, 2.0, 2.75, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0]
    grid = BeatGrid(
        method="librosa_dynamic_beat", bpm=96.0, beats=beat_times,
        downbeats=[0.5, 3.5], meter="4/4", meter_ambiguous=False, tempo_stability="variable",
    )
    events = [_ev(i, 60 + i, t, 0.45) for i, t in enumerate(beat_times[:9])]
    sm = build_score_map(events, grid, _settings())

    doc = score_ops.doc_from_score_map(sm.score_map)
    assert doc["source"]["timing"]["start_offset_sec"] == pytest.approx(0.5, abs=1e-3)
    # Bar 1 and bar 2 must carry distinct local tempo markings (80 and ~120 BPM).
    # normalize_score_doc promotes bar-1 beat-0 tempo into doc["tempo"].
    assert doc["tempo"] == pytest.approx(80.0, abs=0.5)
    m2_tempos = doc["parts"][0]["measures"][1]["tempo_changes"]
    assert m2_tempos and m2_tempos[0]["beat"] == 0.0
    assert m2_tempos[0]["bpm"] > doc["tempo"] + 20.0

    tl = build_timeline(doc, expand_repeats=False)
    assert tl["measures"][0]["start_sec"] == pytest.approx(0.5, abs=1e-3)
    assert tl["measures"][1]["start_sec"] == pytest.approx(3.5, abs=1e-3)

    played = sorted(tl["notes"], key=lambda n: (n["onset_sec"], n["pitch"]))
    # One note per beat onset (first 9 quarter attacks) plays within 25 ms of true times.
    for got, want in zip(played, events):
        assert got["pitch"] == want.pitch
        assert got["onset_sec"] == pytest.approx(want.onset, abs=0.025)

    # Round-trip through score_map_from_doc keeps musical start_q and audio start_sec.
    back = score_map_from_doc(doc, previous=sm.score_map)
    assert back["measures"][0]["start_q"] == pytest.approx(sm.score_map["measures"][0]["start_q"])
    assert back["measures"][0]["start_sec"] == pytest.approx(0.5, abs=1e-3)
    assert len(back["written_notes"]) == len(sm.score_map["written_notes"])


# ---------------------------------------------------------------------------
# Triplet auto-detection consistency between notes and rests
# ---------------------------------------------------------------------------


def test_triplet_autodetect_and_rest_consistency():
    beats = [round(0.5 + 0.5 * k, 4) for k in range(20)]
    grid = BeatGrid(method="librosa_dynamic_beat", bpm=120.0, beats=beats, downbeats=[0.5, 2.5, 4.5, 6.5], meter="4/4")

    # Straight 16th passage: no triplets.
    straight = [_ev(i, 60 + (i % 4), 0.5 + 0.25 * i, 0.2) for i in range(16)]
    sm_straight = build_score_map(straight, grid, _settings(grid=16))
    assert sm_straight.score_map["triplets"] is False
    assert sm_straight.score_map["invariants"]["violations"] == []

    # Triplet eighths (1/3, 2/3 fractions of each beat) across 3 bars.
    trip = []
    idx = 0
    for q in range(12):
        for sub in (0.0, 1.0 / 3.0, 2.0 / 3.0):
            trip.append(_ev(idx, 60 + (idx % 5), 0.5 + (q + sub) * 0.5, 0.12))
            idx += 1
    sm_trip = build_score_map(trip, grid, _settings(grid=16))
    assert sm_trip.score_map["triplets"] is True
    assert sm_trip.score_map["invariants"]["violations"] == []
    doc = score_ops.doc_from_score_map(sm_trip.score_map)
    build_timeline(doc)  # must build cleanly with triplet rest/note pieces
