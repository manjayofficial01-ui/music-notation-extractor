from __future__ import annotations

import soundfile as sf

from sc_engine.schema import TranscriptionConfig
from sc_engine.synth import SynthNote, synth_piano
from sc_engine.transcribe import backend_status, resolve_backend_name, transcribe_audio


def test_config_accepts_indian_melody_and_auto_backend():
    cfg = TranscriptionConfig.from_dict({"mode": "indian_melody", "pitch_hold_ms": 120.0})
    assert cfg.backend == "basic_pitch"  # explicit default; mode drives auto selection
    assert cfg.mode == "indian_melody"
    assert cfg.pitch_hold_ms == 120.0
    assert TranscriptionConfig().pitch_hold_ms == 120.0
    auto = TranscriptionConfig.from_dict({"backend": "auto", "mode": "indian_melody"})
    assert resolve_backend_name(auto.backend, auto.mode) == "swift_f0"
    assert resolve_backend_name("auto", "solo_piano") == "basic_pitch"
    assert TranscriptionConfig.from_dict({"backend": "swift_f0"}).backend == "swift_f0"


def test_swift_f0_backend_detects_monophonic_melody(tmp_path):
    status = backend_status()
    assert "swift_f0" in status
    assert status["swift_f0"]["available"] is True

    # Four clean monophonic notes: C4 E4 G4 C5.
    notes = [
        SynthNote(60, 0.10, 0.45, 0.7),
        SynthNote(64, 0.60, 0.45, 0.7),
        SynthNote(67, 1.10, 0.45, 0.7),
        SynthNote(72, 1.60, 0.45, 0.7),
    ]
    wav = tmp_path / "melody.wav"
    sf.write(str(wav), synth_piano(notes, seed=5), 44100)
    cfg = TranscriptionConfig(backend="swift_f0", mode="indian_melody")
    res = transcribe_audio(wav, cfg)
    assert res.backend == "swift_f0"
    assert [e.pitch for e in res.events] == [60, 64, 67, 72]
    assert all(e.instrument == "melody" for e in res.events)
    assert all(e.confidence is not None and e.confidence > 0.5 for e in res.events)
    assert any("monophonic" in w for w in res.warnings)
    assert any("Indian melody mode is experimental" in w for w in res.warnings)
