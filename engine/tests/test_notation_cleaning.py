from __future__ import annotations

import pytest

from conftest import base_settings, constant_grid, make_event
from sc_engine.notation import build_score, clean_events, _decompose, _snap, BeatMap


def test_micro_notes_removed_but_edited_kept():
    events = [
        make_event("short", 60, 0, 0.05),        # 25 ms at 120 BPM
        make_event("ok", 62, 1, 1),
        make_event("edited_short", 64, 2, 0.05, edited=True),
    ]
    kept, removed = clean_events(events, base_settings(min_note_ms=50.0))
    ids = {e.id for e in kept}
    assert "short" not in ids and "ok" in ids and "edited_short" in ids
    assert any(r["event_id"] == "short" and r["reason"] == "micro_note" for r in removed)


def test_confidence_threshold_and_edited_exemption():
    events = [
        make_event("weak", 60, 0, 1, conf=0.2),
        make_event("strong", 64, 1, 1, conf=0.7),
        make_event("weak_edited", 67, 2, 1, edited=True),
    ]
    kept, removed = clean_events(events, base_settings(min_confidence=0.35))
    ids = {e.id for e in kept}
    assert ids == {"strong", "weak_edited"}
    assert any(r["event_id"] == "weak" and r["reason"] == "below_confidence_threshold" for r in removed)


def test_harmonic_ghost_removed_real_octave_kept():
    events = [
        make_event("low", 60, 0, 1.5, conf=0.8),
        make_event("ghost_oct", 72, 0, 1.2, conf=0.35),     # +12, much weaker -> bleed
        make_event("ghost_12th", 79, 0, 1.0, conf=0.30),    # +19, weaker -> bleed
        make_event("real_oct", 48, 2, 1.0, conf=0.8),
        make_event("oct_double", 60, 2, 1.0, conf=0.78),    # +12, similar confidence -> real
    ]
    kept, removed = clean_events(events, base_settings(reduce_harmonic_bleed=True, min_confidence=0.0))
    ids = {e.id for e in kept}
    assert "ghost_oct" not in ids and "ghost_12th" not in ids
    assert "real_oct" in ids and "oct_double" in ids
    reasons = {r["event_id"]: r["reason"] for r in removed}
    assert reasons["ghost_oct"] == "harmonic_bleed"
    assert reasons["ghost_12th"] == "harmonic_bleed"


def test_dedupe_same_pitch_near_simultaneous():
    events = [
        make_event("a", 60, 0, 1, conf=0.4),
        make_event("b", 60, 0.02, 1, conf=0.8),  # 10 ms later, 0.02 quarter = 0.01 s
    ]
    kept, removed = clean_events(events, base_settings(reduce_harmonic_bleed=False))
    assert [e.id for e in kept] == ["b"]
    assert any(r["event_id"] == "a" and r["reason"] == "duplicate" for r in removed)


def test_quantization_snaps_jitter_to_grid():
    # 120 BPM, 16th grid -> grid step in seconds = 0.125 s.
    candidates = [0.25]
    assert _snap(0.24, candidates) == pytest.approx(0.25)
    assert _snap(0.38, candidates) == pytest.approx(0.5)  # 0.38 closer to 0.5 (err 0.12) than 0.25 (err 0.13)
    assert _snap(0.06, candidates) == pytest.approx(0.0)
    triplets = [0.25, 1 / 6]
    assert _snap(0.33, triplets) == pytest.approx(1 / 3, abs=1e-4)
    assert _snap(0.17, triplets) == pytest.approx(1 / 6, abs=1e-4)


def test_jittered_events_are_quantized_before_scoring():
    bpm = 120.0
    base = base_settings(grid=16, tempo_bpm=bpm)
    events = []
    for i in range(4):
        q = i * 1.0
        spb = 60.0 / bpm
        shifted = 0.5 + 0.06 * (-1 if i % 2 else 1)  # ~±30 ms jitter
        events.append(make_event(f"j{i}", 60 + i, q * 2, 2.0, bpm=bpm))
        events[-1].onset = round(events[-1].onset + shifted - 0.5, 4)
        events[-1].offset = round(events[-1].offset + shifted - 0.5, 4)
    result = build_score(events, constant_grid(bpm=bpm), base)
    assert result.valid
    for w in result.score_map["written_notes"]:
        assert abs(w["q_on"] - round(w["q_on"])) < 1e-6  # integer beats
        assert w["q_len"] == pytest.approx(2.0, abs=1e-6)


def test_decompose_durations_and_triplets():
    assert _decompose(4.0, 16, False) == [4.0]
    assert _decompose(2.5, 16, False) == [2.0, 0.5]
    assert _decompose(0.75, 16, False) == [0.75]
    assert _decompose(0.25, 16, False) == [0.25]
    trip = _decompose(1 / 3, 16, True)
    assert trip == pytest.approx([1 / 3], abs=1e-3)
    mixed = _decompose(5 / 6, 16, True)
    assert sum(mixed) == pytest.approx(5 / 6, abs=1e-3)
    assert mixed == pytest.approx([2 / 3, 1 / 6], abs=1e-3)


def test_hand_split_uses_continuity_not_fixed_middle_c():
    # Melody dips below middle C (C4); continuity should keep it in one hand.
    events = [
        make_event("n1", 48, 0, 1),   # C3 bass -> LH
        make_event("n2", 60, 1, 1),   # C4
        make_event("n3", 57, 2, 1),   # A3 (below middle C)
        make_event("n4", 55, 3, 1),   # G3
    ]
    result = build_score(events, constant_grid(), base_settings())
    assert result.valid
    hand = {w["source_event_id"]: w["staff"] for w in result.score_map["written_notes"]}
    assert hand["n1"] == "LH"
    assert hand["n2"] == "RH"
    # A3/G3 continue the melodic line after C4 -> RH by continuity.
    assert hand["n3"] == "RH"
    assert hand["n4"] == "RH"


def test_beatmap_piecewise_mapping_roundtrip():
    bm = BeatMap([0.5, 1.0, 1.6, 2.1], bpm=100.0, constant=False)
    for t in (0.5, 0.75, 1.0, 1.3, 1.6, 2.1, 2.5):
        assert bm.q_to_sec(bm.sec_to_q(t)) == pytest.approx(t, abs=1e-6)
    assert bm.sec_to_q(1.6) == pytest.approx(2.0, abs=1e-6)
    cm = BeatMap([], bpm=120.0, origin=0.5, constant=True)
    assert cm.sec_to_q(1.5) == pytest.approx(2.0)
    assert cm.q_to_sec(2.0) == pytest.approx(1.5)
