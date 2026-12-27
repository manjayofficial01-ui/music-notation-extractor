from __future__ import annotations

import pytest

from sc_engine.evaluation import aggregate_reports, match_notes
from sc_engine.schema import NoteEvent


def test_matching_metrics_basic():
    ref = [
        {"pitch": 60, "onset": 1.0, "offset": 1.5},
        {"pitch": 64, "onset": 2.0, "offset": 2.5},
    ]
    est = [
        NoteEvent(id="e1", pitch=60, onset=1.02, offset=1.52),
        NoteEvent(id="e2", pitch=64, onset=2.40, offset=2.90),  # mistimed onset
        NoteEvent(id="e3", pitch=67, onset=3.0, offset=3.4),     # extra
    ]
    rep = match_notes(ref, est)
    assert rep.tp == 1 and rep.fp == 2 and rep.fn == 1
    assert rep.precision == pytest.approx(1 / 3)
    assert rep.recall == pytest.approx(0.5)
    assert rep.f1 == pytest.approx(2 * (1 / 3) * 0.5 / (1 / 3 + 0.5))
    assert rep.offset_tp == 1
    assert rep.offset_precision == pytest.approx(1 / 3)
    assert rep.offset_fp == 2
    assert len(rep.extra) == 2
    assert len(rep.missed) == 1
    assert rep.onset_errors[0] == pytest.approx(0.02)


def test_offset_tolerance_marks_mistimed_notes():
    ref = [{"pitch": 60, "onset": 0.0, "offset": 1.0}]
    est = [NoteEvent(id="e", pitch=60, onset=0.01, offset=1.5)]
    rep = match_notes(ref, est)
    assert rep.tp == 1
    assert rep.offset_tp == 0 and rep.offset_fp == 1
    assert rep.offset_f1 == 0.0
    assert len(rep.mistimed) == 1
    s = rep.summary()
    assert s["onset_offset"]["offset_mistimed"] == 1


def test_wrong_pitch_same_onset_is_extra_and_missed():
    ref = [{"pitch": 60, "onset": 1.0, "offset": 1.5}]
    est = [NoteEvent(id="e", pitch=61, onset=1.0, offset=1.5)]
    rep = match_notes(ref, est)
    assert rep.tp == 0 and rep.fp == 1 and rep.fn == 1


def test_aggregate_micro_scores():
    ref = [{"pitch": 60, "onset": 1.0, "offset": 1.5}, {"pitch": 62, "onset": 2.0, "offset": 2.5}]
    r1 = match_notes(ref, [NoteEvent(id="a", pitch=60, onset=1.0, offset=1.5)])
    r2 = match_notes(ref, [NoteEvent(id="b", pitch=62, onset=2.01, offset=2.51), NoteEvent(id="c", pitch=64, onset=3, offset=3.5)])
    agg = aggregate_reports({"f1": r1, "f2": r2})
    micro = agg["micro"]
    assert micro["tp"] == 2 and micro["fp"] == 1 and micro["fn"] == 2
    assert micro["pitch_onset_precision"] == pytest.approx(2 / 3, abs=1e-4)
    assert micro["pitch_onset_recall"] == pytest.approx(0.5, abs=1e-4)
    assert micro["onset_offset_offset_accuracy"] == pytest.approx(1.0, abs=1e-4)
    assert micro["onset_offset_precision"] == pytest.approx(2 / 3, abs=1e-4)
    assert micro["onset_offset_f1"] == pytest.approx(4 / 7, abs=1e-4)


def test_repeated_notes_need_independent_maximum_matchings():
    ref = [(0, .3, 60), (.06, .7, 60)]
    assert match_notes(ref, [(.04, .3, 60), (.09, .7, 60)]).tp == 2
    report = match_notes(ref, [(.02, .7, 60), (.04, .3, 60)])
    assert report.tp == report.offset_tp == 2
    assert report.offset_f1 == 1
    assert not report.mistimed
    assert match_notes([(1, 1.2, 60)], [(1.05, 1.25, 60)]).offset_tp == 1
