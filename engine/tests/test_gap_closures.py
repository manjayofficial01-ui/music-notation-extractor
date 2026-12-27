"""Focused tests covering all 9 gap-closure modules and upgrades."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from sc_engine.acoustics import analyze_acoustic_profile, denoise_audio
from sc_engine.export import write_performance_midi
from sc_engine.harmony import analyze_harmony, chord_to_roman, detect_extended_chord, validate_counterpoint
from sc_engine.indian_classical import (
    detect_ornaments_from_f0,
    nearest_shruti,
    recognize_raga,
    recognize_tala,
)
from sc_engine.interop import lint_musicxml_for_editors, probe_external_editors, verify_score_interop
from sc_engine.musicxml_doc import musicxml_to_score_doc
from sc_engine.pedal import detect_sustain_pedal, pedal_events_to_measure_marks
from sc_engine.schema import BeatGrid, NoteEvent, TranscriptionConfig
from sc_engine.score_ops import template_doc
from sc_engine.score_xml import doc_to_musicxml
from sc_engine.separate import build_multipart_score_doc, detect_drum_events, separate_stems
from sc_engine.timing import estimate_key_ensemble, estimate_meter_candidates
from sc_engine.validation import run_validation_suite


# ---------------------------------------------------------------------------
# Gap 1: Acoustic diagnostics & validation harness
# ---------------------------------------------------------------------------

def test_acoustic_profile_detects_noise_and_clean(tmp_path: Path):
    sr = 22050
    t = np.arange(sr * 2) / sr
    clean = 0.4 * np.sin(2 * np.pi * 440 * t)
    clean_p = tmp_path / "clean.wav"
    sf.write(str(clean_p), clean.astype(np.float32), sr)
    p_clean = analyze_acoustic_profile(clean_p)
    assert p_clean["quality"] == "good"
    assert p_clean["snr_db"] >= 40.0

    rng = np.random.default_rng(1)
    noisy = (0.15 * np.sin(2 * np.pi * 440 * t) + 0.08 * rng.normal(0, 1, size=len(t))).astype(np.float32)
    noisy_p = tmp_path / "noisy.wav"
    sf.write(str(noisy_p), noisy, sr)
    p_noisy = analyze_acoustic_profile(noisy_p)
    assert "noisy" in p_noisy["issues"]
    assert p_noisy["snr_db"] < 20.0

    den_p = tmp_path / "denoised.wav"
    denoise_audio(noisy_p, den_p)
    assert den_p.exists() and den_p.stat().st_size > 0


def test_validation_harness_on_eval_fixture_subset():
    repo_root = Path(__file__).resolve().parents[1]
    rep = run_validation_suite(repo_root / "fixtures" / "eval", max_items=1)
    assert rep["contains_real_recordings"] is False
    assert rep["overall"]["count"] == 1
    assert "mean_pitch_onset_f1" in rep["overall"]


# ---------------------------------------------------------------------------
# Gap 2: Schema fields for octaves/pedal/denoise
# ---------------------------------------------------------------------------

def test_transcription_config_new_fields_and_backwards_compat():
    cfg = TranscriptionConfig.from_dict({"mode": "multi_instrument", "denoise": "on", "detect_octaves": False})
    assert cfg.mode == "multi_instrument"
    assert cfg.denoise == "on"
    assert cfg.detect_octaves is False
    assert cfg.detect_pedal is True
    with pytest.raises(ValueError):
        TranscriptionConfig.from_dict({"denoise": "turbo"})


# ---------------------------------------------------------------------------
# Gap 3: Compound & asymmetric meter classification
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "meter,pattern",
    [
        ("6/8", [1.0, 0.1, 0.1, 0.7, 0.1, 0.1]),
        ("5/8", [1.0, 0.1, 0.7, 0.1, 0.1]),
        ("7/8", [1.0, 0.1, 0.65, 0.1, 0.7, 0.1, 0.1]),
    ],
)
def test_meter_candidates_recognize_compound_and_asymmetric(meter: str, pattern: list[float]):
    # Build synthetic onset envelope at 2 sub-beats per beat (8th notes every 0.25s).
    sr, hop = 22050, 512
    fps = sr / hop
    # 48 eighth notes = 12 s
    eighths = np.arange(48) * 0.25
    env = np.zeros(int(13.0 * fps), dtype=np.float64)
    for i, t in enumerate(eighths):
        idx = int(round(t * fps))
        if idx < len(env):
            env[idx] = pattern[i % len(pattern)]
    # Quarter beats every 0.5 s -> 24 beats
    beats = list(np.arange(24) * 0.5)
    est, conf, amb, grp, cands = estimate_meter_candidates(env, beats, sr=sr, hop_length=hop)
    assert est == meter, f"expected {meter}, got {est}, top={cands[:3]}"
    assert conf is not None and conf > 0.4
    assert len(cands) >= 3


# ---------------------------------------------------------------------------
# Gap 4: Ensemble key estimation
# ---------------------------------------------------------------------------

def test_ensemble_key_estimation_major_and_minor():
    # C major triad + diatonic weights
    c_maj = np.array([3.0, 0.0, 1.0, 0.0, 2.0, 1.2, 0.0, 2.5, 0.0, 0.8, 0.0, 0.7])
    key, conf, amb, cands = estimate_key_ensemble(c_maj)
    assert key == "C major"
    assert not amb
    assert len(cands) == 3

    # A minor with raised leading tone G#
    a_min = np.array([1.2, 0.0, 1.0, 0.0, 2.2, 1.0, 0.0, 0.2, 1.1, 3.2, 0.0, 1.0])
    key_m, _c, _a, _cs = estimate_key_ensemble(a_min)
    assert key_m == "A minor"


# ---------------------------------------------------------------------------
# Gap 5: Sustain-pedal detection & MusicXML/MIDI round-trip
# ---------------------------------------------------------------------------

def test_sustain_pedal_detection_and_midi_export(tmp_path: Path):
    sr = 22050
    t = np.arange(int(sr * 2.5)) / sr
    # C4 (261.63) + E4 (329.63) sustained gently across 0.1..1.8 s while detected notes end at 0.6 s.
    sig = 0.25 * np.exp(-0.4 * np.maximum(0.0, t - 0.1)) * (
        np.sin(2 * np.pi * 261.63 * t) + np.sin(2 * np.pi * 329.63 * t)
    )
    sig[t < 0.1] = 0.0
    sig[t > 1.8] *= np.exp(-30.0 * (t[t > 1.8] - 1.8))
    wav = tmp_path / "ped.wav"
    sf.write(str(wav), sig.astype(np.float32), sr)

    events = [
        NoteEvent(id="ev-1", pitch=60, onset=0.1, offset=0.6, confidence=0.9),
        NoteEvent(id="ev-2", pitch=64, onset=0.1, offset=0.6, confidence=0.9),
    ]
    pedals = detect_sustain_pedal(wav, events)
    assert len(pedals) >= 1
    assert pedals[0]["source"] == "acoustic_proxy"

    mid_out = tmp_path / "perf.mid"
    write_performance_midi(events, mid_out, pedal_events=pedals)
    import pretty_midi

    pm = pretty_midi.PrettyMIDI(str(mid_out))
    cc64 = [cc for cc in pm.instruments[0].control_changes if cc.number == 64]
    assert len(cc64) >= 2

    # Round-trip <pedal> through MusicXML
    doc = template_doc("blank_piano", title="Pedal Test", measures=2)
    doc["parts"][0]["measures"][0]["pedals"] = [
        {"beat": 0.0, "type": "start", "staff": 0, "source": "acoustic_proxy"},
        {"beat": 2.0, "type": "stop", "staff": 0, "source": "acoustic_proxy"},
    ]
    xml = doc_to_musicxml(doc)
    assert '<pedal type="start"' in xml and '<pedal type="stop"' in xml
    xml_p = tmp_path / "ped.musicxml"
    xml_p.write_text(xml, encoding="utf-8")
    rt_doc, _w = musicxml_to_score_doc(xml)
    rt_peds = rt_doc["parts"][0]["measures"][0].get("pedals") or []
    assert [p["type"] for p in rt_peds] == ["start", "stop"]


# ---------------------------------------------------------------------------
# Gap 6: Multi-instrument DSP separation & multi-part score_doc
# ---------------------------------------------------------------------------

def test_multi_instrument_separation_and_score_doc(tmp_path: Path):
    sr = 22050
    dur = 2.0
    t = np.arange(int(sr * dur)) / sr
    # Mix a bass tone (110 Hz), chord pad (261/329/392), high lead (587 Hz) and click drums.
    rng = np.random.default_rng(0)
    mix = (
        0.25 * np.sin(2 * np.pi * 110.0 * t)
        + 0.15 * (np.sin(2 * np.pi * 261.63 * t) + np.sin(2 * np.pi * 329.63 * t))
        + 0.18 * np.sin(2 * np.pi * 587.33 * t) * (t > 0.4)
    ).astype(np.float32)
    for hit_t in (0.0, 0.5, 1.0, 1.5):
        i0 = int(hit_t * sr)
        n = int(0.03 * sr)
        mix[i0:i0 + n] += 0.35 * rng.normal(0, 1, size=n).astype(np.float32) * np.exp(-np.arange(n) / 180.0)
    wav = tmp_path / "mix.wav"
    sf.write(str(wav), np.clip(mix, -1, 1), sr)

    sep = separate_stems(wav, tmp_path / "stems", sr=sr)
    assert set(sep["stems"].keys()) == {"bass", "harmony", "melody", "percussion"}
    for p in sep["stems"].values():
        assert Path(p).exists()

    drums = detect_drum_events(sep["stems"]["percussion"])
    assert len(drums) >= 2
    assert all(e.instrument == "percussion" for e in drums)

    doc = build_multipart_score_doc(
        {
            "melody": [NoteEvent(id="m1", pitch=74, onset=0.4, offset=1.2, instrument="voice")],
            "harmony": [NoteEvent(id="h1", pitch=60, onset=0.0, offset=1.0, instrument="piano")],
            "bass": [NoteEvent(id="b1", pitch=45, onset=0.0, offset=1.5, instrument="bass")],
            "percussion": drums,
        },
        bpm=120.0, meter="4/4", key="C major",
    )
    assert len(doc["parts"]) == 4
    assert doc["parts"][-1]["instrument"] == "percussion"
    # Verify actual notes survived into canonical measure["voices"] (not dropped to rests!).
    non_rest_total = sum(
        1 for p in doc["parts"] for m in p["measures"] for v in m["voices"] for n in v["notes"] if not n.get("rest")
    )
    assert non_rest_total >= 4


# ---------------------------------------------------------------------------
# Gap 7: Extended harmony, Roman numerals, cadences & counterpoint
# ---------------------------------------------------------------------------

def test_extended_chords_roman_cadences_and_counterpoint():
    # G9 chord (G-B-D-F-A -> pcs 7, 11, 2, 5, 9)
    w = [0.0] * 12
    for pc in (7, 11, 2, 5, 9):
        w[pc] = 1.0
    ch = detect_extended_chord(w, bass_pc=7, key_name="C major")
    assert ch is not None and ch["symbol"] == "G9"
    rn = chord_to_roman(ch, "C major")
    assert rn["function"] == "dominant"

    # Secondary dominant D7 -> G in C major
    w_d7 = [0.0] * 12
    for pc in (2, 6, 9, 0):
        w_d7[pc] = 1.0
    d7 = detect_extended_chord(w_d7, bass_pc=2, key_name="C major")
    assert chord_to_roman(d7, "C major")["roman"] == "V7/V"

    # SATB parallel fifths detection across outer voices (C3+G3 -> D3+A3)
    doc = template_doc("satb_choir", title="CP Test", measures=2)
    # Build simple 2-part score with explicit parallel fifths: C4+G4 -> D4+A4
    cp_doc = {
        "schema_version": "1.0.0",
        "title": "Parallel 5ths",
        "tempo_bpm": 120.0,
        "parts": [
            {
                "id": "p1", "name": "Soprano", "instrument": "voice",
                "measures": [{
                    "number": 1, "meter": "4/4", "key": "C major",
                    "staves": [{"number": 1, "clef": "treble", "voices": [{"number": 1, "notes": [
                        {"id": "s1", "onset_q": 0.0, "dur_q": 2.0, "pitch": 67, "spelled": "G4", "rest": False},
                        {"id": "s2", "onset_q": 2.0, "dur_q": 2.0, "pitch": 69, "spelled": "A4", "rest": False},
                    ]}]}],
                }],
            },
            {
                "id": "p2", "name": "Bass", "instrument": "bass",
                "measures": [{
                    "number": 1, "meter": "4/4", "key": "C major",
                    "staves": [{"number": 1, "clef": "bass", "voices": [{"number": 1, "notes": [
                        {"id": "b1", "onset_q": 0.0, "dur_q": 2.0, "pitch": 60, "spelled": "C4", "rest": False},
                        {"id": "b2", "onset_q": 2.0, "dur_q": 2.0, "pitch": 62, "spelled": "D4", "rest": False},
                    ]}]}],
                }],
            },
        ],
    }
    cp = validate_counterpoint(cp_doc)
    assert any(f["rule"] == "parallel_fifths" for f in cp)

    analysis = analyze_harmony(doc)
    assert analysis["summary"]["measures_analyzed"] >= 1


# ---------------------------------------------------------------------------
# Gap 8: Indian shruti, ornaments, tala & raga recognition
# ---------------------------------------------------------------------------

def test_indian_shruti_ornaments_tala_and_raga():
    # Just major 3rd ~386.3 cents -> Shuddha Ga
    sh = nearest_shruti(386.3)
    assert "Shuddha Ga" in sh["shruti_name"]

    # Synthetic F0 contour: 0.3s steady Sa, 0.35s meend Sa -> Ga (400 cents), 0.8s kampita gamaka around Pa (700 cents)
    dt = 0.01
    t = np.arange(0, 1.5, dt)
    cents = np.zeros_like(t)
    # Meend: t in [0.3, 0.65] -> 0 to 400 cents
    m_mask = (t >= 0.3) & (t < 0.65)
    cents[m_mask] = 400.0 * (t[m_mask] - 0.3) / 0.35
    # Gamaka: t >= 0.65 -> 700 + 60 * sin(2*pi*5.5*t)
    g_mask = t >= 0.65
    cents[g_mask] = 700.0 + 60.0 * np.sin(2.0 * np.pi * 5.5 * t[g_mask])
    hz = 261.63 * (2.0 ** (cents / 1200.0))
    orn = detect_ornaments_from_f0(t, hz, sa_midi=60)
    types = {o["type"] for o in orn["ornaments"]}
    assert "meend" in types
    assert "gamaka" in types

    # Teental 16-beat accent pattern
    sr, hop = 22050, 512
    fps = sr / hop
    beats = list(np.arange(32) * 0.4)
    env = np.zeros(int(13.5 * fps))
    for i, bt in enumerate(beats):
        idx = int(round(bt * fps))
        if idx < len(env):
            b = i % 16
            env[idx] = 1.0 if b == 0 else (0.7 if b in (4, 12) else (0.2 if b == 8 else 0.4))
    tala_res = recognize_tala(env, beats, sr=sr, hop_length=hop)
    assert tala_res["tala"] is not None
    assert len(tala_res["candidates"]) >= 3

    # Bhupali pentatonic phrase in C (Sa Re Ga Pa Dha Sa, no Ma/Ni!)
    seq = [(60, 1.0), (62, 0.5), (64, 1.5), (67, 1.0), (69, 1.0), (67, 0.5), (64, 1.0), (62, 0.5), (60, 1.5)]
    raga_res = recognize_raga(seq, sa_pc=0)
    top_ids = [c["id"] for c in raga_res["candidates"][:3]]
    assert "bhupali" in top_ids or "mohanam" in top_ids


# ---------------------------------------------------------------------------
# Gap 9: External notation-editor interoperability suite
# ---------------------------------------------------------------------------

def test_interop_suite_and_editor_linter():
    doc = template_doc("lead_sheet", title="Interop Check", measures=4)
    rep = verify_score_interop(doc, name="lead_sheet")
    assert rep["ok"] is True
    assert rep["engines"]["sc_musicxml_roundtrip"]["ok"] is True
    assert rep["engines"]["mxl_roundtrip"]["ok"] is True
    assert rep["engines"]["music21"]["ok"] is True
    assert rep["engines"]["verovio"]["ok"] is True

    ext = probe_external_editors()
    assert "musescore" in ext and "lilypond" in ext

    # Detect broken MusicXML (mismatched part IDs)
    bad = '<score-partwise><part-list><score-part id="P1"><part-name>X</part-name></score-part></part-list><part id="P2"><measure number="1"/></part></score-partwise>'
    lint = lint_musicxml_for_editors(bad)
    assert lint["ok"] is False
    assert lint["errors"] >= 1
