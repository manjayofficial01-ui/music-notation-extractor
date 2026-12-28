"""The hosted timing stage (``web_backend.librosa_port``) must reproduce librosa.

librosa is deliberately not installed on Vercel (numba JIT-compiles on every cold
start), so its routines were ported to plain NumPy/SciPy. These tests pin the port to
librosa on real analysis signals — STFT and beat tracking bit-identical, onset
strength, HPSS and chroma within float tolerance — and check that the hosted timing
stage mirrors ``sc_engine.timing.analyze_timing``. Requires the dev environment
(``engine/pyproject.toml`` deps) with librosa installed.
"""

from __future__ import annotations

import sys
from pathlib import Path

import librosa
import numpy as np
import pytest
import soundfile as sf

ENGINE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ENGINE_ROOT.parent
for p in (str(REPO_ROOT), str(ENGINE_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from sc_engine.timing import analyze_timing  # noqa: E402
from web_backend import librosa_port as port  # noqa: E402
from web_backend.timing_web import analyze_timing_web  # noqa: E402

FIXTURES = sorted((ENGINE_ROOT / "fixtures" / "eval").glob("*.wav"))[:3]


@pytest.fixture(scope="module", params=FIXTURES, ids=lambda p: p.stem)
def wav(request) -> Path:
    return request.param


@pytest.fixture(scope="module")
def signal(wav) -> tuple[np.ndarray, int]:
    y, sr = librosa.load(str(wav), sr=22050, mono=True)
    return y, int(sr)


def test_stft_is_bit_identical(signal):
    y, _ = signal
    ours, ref = port.stft(y), librosa.stft(y, n_fft=2048, hop_length=512)
    assert ours.shape == ref.shape and ours.dtype == ref.dtype
    np.testing.assert_array_equal(ours, ref)


def test_istft_matches_librosa(signal):
    y, _ = signal
    ours = port.istft(port.stft(y), length=len(y))
    ref = librosa.istft(librosa.stft(y, n_fft=2048, hop_length=512), length=len(y))
    np.testing.assert_array_equal(ours, ref)


def test_onset_strength_matches(signal):
    y, sr = signal
    ref = librosa.onset.onset_strength(y=y, sr=sr, hop_length=512)
    np.testing.assert_allclose(port.onset_strength(y), ref, rtol=1e-6, atol=1e-6 * np.max(np.abs(ref)))


def test_tempo_and_beats_match(signal):
    y, sr = signal
    ref_env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=512)
    ref_bpm = float(librosa.feature.tempo(onset_envelope=ref_env, sr=sr, hop_length=512)[0])
    ref_bt, ref_beats = librosa.beat.beat_track(onset_envelope=ref_env, sr=sr, hop_length=512)
    env = port.onset_strength(y)
    assert float(port.tempo(env)) == ref_bpm
    bpm, beats = port.beat_track(env)
    assert float(bpm) == float(np.atleast_1d(ref_bt)[0])
    assert list(map(int, beats)) == list(map(int, ref_beats))


def test_harmonic_matches(signal):
    y, _ = signal
    ref = librosa.effects.harmonic(y)
    np.testing.assert_allclose(port.harmonic(y), ref, rtol=0, atol=1e-6 * (np.max(np.abs(ref)) + 1e-12))


def test_chroma_cqt_matches(signal):
    y, sr = signal
    ref = librosa.feature.chroma_cqt(y=y, sr=sr)
    # Per-frame values differ by float32 accumulation noise in the CQT (<= 2e-5);
    # the time-averaged chroma the key estimate uses matches to 5e-6.
    np.testing.assert_allclose(port.chroma_cqt(y, sr=sr), ref, rtol=0, atol=5e-5)
    np.testing.assert_allclose(port.chroma_cqt(y, sr=sr).mean(axis=1), ref.mean(axis=1), rtol=0, atol=1e-5)


def test_timing_stage_mirrors_the_desktop(wav):
    """Same signal in, same beat grid out, as ``sc_engine.timing.analyze_timing``."""
    duration = round(sf.info(str(wav)).duration, 4)
    ref = analyze_timing(wav, duration_sec=duration).to_dict()
    ours = analyze_timing_web(wav, duration).to_dict()
    assert ours == ref
