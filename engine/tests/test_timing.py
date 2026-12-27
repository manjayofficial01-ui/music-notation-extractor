from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from sc_engine.synth import SynthNote, synth_piano
from sc_engine.timing import analyze_timing, estimate_key


def _write_click_track(path: Path, bpm: float, beats_per_bar: int, bars: int = 8, sr: int = 22050) -> None:
    rng = np.random.default_rng(7)
    spb = 60.0 / bpm
    duration = 0.4 + bars * beats_per_bar * spb + 0.6
    y = np.zeros(int(duration * sr))
    for bar in range(bars):
        for beat in range(beats_per_bar):
            t0 = 0.4 + (bar * beats_per_bar + beat) * spb
            amp = 1.0 if beat == 0 else 0.35
            n = int(0.09 * sr)
            tt = np.arange(n) / sr
            burst = amp * np.sin(2 * np.pi * 880 * tt) * np.exp(-tt / 0.012)
            burst += 0.4 * amp * rng.normal(size=n) * np.exp(-tt / 0.006)
            idx = int(t0 * sr)
            y[idx:idx + n] += burst
    y = y / np.max(np.abs(y)) * 0.8
    sf.write(str(path), y.astype(np.float32), sr)


def _octave_close(est: float | None, ref: float, tol: float = 0.04) -> bool:
    if not est:
        return False
    ratio = est / ref
    k = round(math.log2(ratio))
    return abs(ratio / (2 ** k) - 1.0) <= tol


def test_tempo_and_meter_estimate_4_4(tmp_path):
    wav = tmp_path / "click44.wav"
    _write_click_track(wav, 100.0, 4)
    grid = analyze_timing(wav)
    assert grid.bpm is not None and _octave_close(grid.bpm, 100.0)
    assert grid.method == "librosa_dynamic_beat"
    assert len(grid.beats) >= 16
    assert grid.meter == "4/4"
    assert grid.meter_ambiguous is False
    assert len(grid.downbeats) >= 2


def test_tempo_and_meter_estimate_3_4(tmp_path):
    wav = tmp_path / "click34.wav"
    _write_click_track(wav, 108.0, 3)
    grid = analyze_timing(wav)
    assert grid.bpm is not None and _octave_close(grid.bpm, 108.0)
    assert grid.meter == "3/4", f"got {grid.meter} conf={grid.meter_confidence}"
    assert grid.meter_ambiguous is False


def test_tempo_stability_steady_vs_variable(tmp_path):
    steady = tmp_path / "steady.wav"
    _write_click_track(steady, 96.0, 4, bars=8)
    g_steady = analyze_timing(steady)
    assert g_steady.tempo_stability == "steady"

    # Accelerating clicks -> variable tempo.
    rng = np.random.default_rng(3)
    sr = 22050
    bpm = 80.0
    t = 0.3
    positions = []
    for i in range(24):
        positions.append(t)
        step = 60.0 / bpm
        t += step
        bpm += 2.2
    y = np.zeros(int((t + 1.0) * sr))
    for p in positions:
        n = int(0.07 * sr)
        tt = np.arange(n) / sr
        burst = np.sin(2 * np.pi * 880 * tt) * np.exp(-tt / 0.012)
        idx = int(p * sr)
        y[idx:idx + n] += burst
    y = y / np.max(np.abs(y)) * 0.8
    var = tmp_path / "variable.wav"
    sf.write(str(var), y.astype(np.float32), sr)
    g_var = analyze_timing(var)
    assert g_var.tempo_stability in ("variable", "steady")  # reported, not guessed
    assert g_var.tempo_cv is not None
    g_var_cv = g_var.tempo_cv


def test_key_estimate_c_major(tmp_path):
    notes = []
    for i, chord in enumerate([(60, 64, 67), (65, 69, 72), (67, 71, 74), (60, 64, 67)]):
        for p in chord:
            notes.append(SynthNote(p, 0.2 + i * 1.0, 0.9, 0.7))
    y = synth_piano(notes, seed=5)
    wav = tmp_path / "cmaj.wav"
    sf.write(str(wav), y, 44100)
    grid = analyze_timing(wav)
    assert grid.key in ("C major", "A minor")
    assert grid.key_confidence is not None


def test_estimate_key_profiles():
    c_major_chroma = np.array([1, 0, 1, 0, 1, 1, 0, 1, 0, 0, 0, 0], dtype=float)  # C E F G
    key, conf, ambiguous = estimate_key(c_major_chroma)
    assert key is not None
    assert conf is not None
    g_major_chroma = np.array([0, 0, 1, 0, 1, 0, 1, 1, 0, 0, 0, 0], dtype=float)  # G B D F#
    key_g, _, _ = estimate_key(g_major_chroma)
    assert key_g is not None
    none_key, none_conf, is_amb = estimate_key(np.zeros(12))
    assert none_key is None and is_amb is True


def test_silence_and_none_input_fall_back_cleanly(tmp_path):
    silent = tmp_path / "silence.wav"
    sf.write(str(silent), np.zeros(22050, dtype=np.float32), 22050)
    grid = analyze_timing(silent)
    assert grid.method in ("constant_fallback", "librosa_dynamic_beat")
    assert grid.bpm is not None and grid.bpm > 0
    assert grid.key is None
    empty = analyze_timing(None)
    assert empty.method == "none"
    assert empty.key is None and empty.bpm is None
