from __future__ import annotations

import pytest

from sc_engine.schema import (
    BeatGrid,
    NoteEvent,
    SchemaError,
    ScoreSettings,
    TranscriptionConfig,
    event_document,
    load_event_document,
    validate_events,
)


def test_event_roundtrip_and_validation():
    ev = NoteEvent(id="ev-0001", pitch=60, onset=0.5, offset=1.0, confidence=0.7)
    assert ev.duration == pytest.approx(0.5)
    assert NoteEvent.from_dict(ev.to_dict()) == ev
    validate_events([ev])
    doc = event_document([ev], duration_sec=3.0, config=TranscriptionConfig(), source_file="a.wav")
    assert doc["schema_version"] == "1.0.0"
    assert doc["validated_scope"] == "solo_piano"
    events, meta = load_event_document(doc)
    assert events == [ev]
    assert meta["duration_sec"] == 3.0


@pytest.mark.parametrize(
    "kwargs, msg",
    [
        (dict(id="", pitch=60, onset=0, offset=1), "id"),
        (dict(id="a", pitch=128, onset=0, offset=1), "pitch"),
        (dict(id="a", pitch=60, onset=1, offset=1), "offset"),
        (dict(id="a", pitch=60, onset=-1, offset=1), "onset"),
        (dict(id="a", pitch=60, onset=0, offset=1, velocity=200), "velocity"),
    ],
)
def test_invalid_events_rejected(kwargs, msg):
    with pytest.raises(SchemaError, match=msg):
        validate_events([NoteEvent(**kwargs)])


def test_duplicate_event_ids_rejected():
    ev = NoteEvent(id="ev-1", pitch=60, onset=0, offset=1)
    with pytest.raises(SchemaError, match="Duplicate"):
        validate_events([ev, ev])


def test_unknown_values_stay_explicit_none():
    ev = NoteEvent(id="ev-1", pitch=60, onset=0, offset=1)
    d = ev.to_dict()
    assert d["velocity"] is None
    assert d["confidence"] is None
    assert d["instrument"] == "piano"


def test_config_validation():
    cfg = TranscriptionConfig.from_dict(None)
    assert cfg.backend == "basic_pitch" and cfg.mode == "solo_piano"
    with pytest.raises(SchemaError):
        TranscriptionConfig.from_dict({"backend": "magic"})
    with pytest.raises(SchemaError):
        TranscriptionConfig.from_dict({"nope": 1})
    s = ScoreSettings.from_dict(None)
    assert s.grid == 16 and s.emit_dynamics is False
    with pytest.raises(SchemaError):
        ScoreSettings.from_dict({"grid": 12})
    assert ScoreSettings.from_dict({"time_signature": "5/4"}).time_signature == "5/4"
    with pytest.raises(SchemaError):
        ScoreSettings.from_dict({"time_signature": "11/8"})
    with pytest.raises(SchemaError):
        ScoreSettings.from_dict({"key": "H major"})


def test_beat_grid_roundtrip():
    g = BeatGrid(method="librosa_dynamic_beat", bpm=96.0, beats=[0.5, 1.125], meter="4/4")
    assert BeatGrid.from_dict(g.to_dict()) == g
    with pytest.raises(SchemaError):
        BeatGrid.from_dict({"method": "x", "bpm": 96, "beats": [], "alien": 1})


def test_supported_keys_cover_30():
    from sc_engine.schema import SUPPORTED_KEYS
    from sc_engine.theory import key_fifths_strict

    assert len(SUPPORTED_KEYS) == 30
    assert len(set(SUPPORTED_KEYS)) == 30
    fifths_major = {key_fifths_strict(k) for k in SUPPORTED_KEYS if k.endswith("major")}
    fifths_minor = {key_fifths_strict(k) for k in SUPPORTED_KEYS if k.endswith("minor")}
    assert fifths_major == set(range(-7, 8))
    assert fifths_minor == set(range(-7, 8))
    assert "G major" in SUPPORTED_KEYS and "A minor" in SUPPORTED_KEYS
    for required in ("Gb major", "Cb major", "C# major", "Ab minor", "D# minor", "A# minor"):
        assert required in SUPPORTED_KEYS
