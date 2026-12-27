"""Generate simulated acoustic piano / microphone stress-test fixtures.

NOTE: These fixtures apply room reverb, microphone bandpass EQ, subtle room
noise (pink-ish), low-frequency rumble and slight detuning to clean piano
audio. They are *simulated acoustic stress tests*, NOT real microphone
recordings. Use ``sscribe validate-real`` with real ``.wav`` + ``.mid`` pairs
(or a MAESTRO CSV) to validate real acoustic piano and microphone accuracy.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import butter, fftconvolve, sosfilt


def _make_rir(sr: int, rt60: float = 0.9, seed: int = 42) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = max(1, int(rt60 * sr))
    t = np.arange(n, dtype=np.float64) / sr
    env = np.exp(-6.9078 * t / rt60)
    rir = rng.normal(0.0, 1.0, size=n) * env
    rir[0] = 1.0
    # Add two subtle early reflections (14 ms, 29 ms).
    for delay_ms, gain in ((14.0, 0.35), (29.0, 0.22)):
        idx = int(delay_ms * 0.001 * sr)
        if idx < n:
            rir[idx] += gain
    rir /= np.sqrt(np.sum(rir ** 2)) + 1e-12
    return rir.astype(np.float32)


def _pink_noise(n: int, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    white = rng.normal(0.0, 1.0, size=n)
    spec = np.fft.rfft(white)
    freqs = np.fft.rfftfreq(n)
    scale = 1.0 / np.maximum(np.sqrt(freqs * n + 1.0), 1.0)
    pink = np.fft.irfft(spec * scale, n=n)
    pink /= np.sqrt(np.mean(pink ** 2)) + 1e-12
    return pink.astype(np.float32)


def simulate_mic_room(
    y: np.ndarray,
    sr: int,
    *,
    rt60: float = 0.85,
    snr_db: float = 20.0,
    bandpass: tuple[float, float] = (85.0, 7500.0),
    rumble_gain: float = 0.006,
    seed: int = 42,
) -> np.ndarray:
    """Apply room reverb + mic coloration + pink room noise + gentle rumble."""
    rir = _make_rir(sr, rt60=rt60, seed=seed)
    wet = fftconvolve(y, rir, mode="full")[: len(y)].astype(np.float32)
    mixed = 0.65 * y + 0.35 * wet
    sos = butter(2, [bandpass[0] / (0.5 * sr), min(0.95, bandpass[1] / (0.5 * sr))], btype="band", output="sos")
    mic = sosfilt(sos, mixed).astype(np.float32)

    sig_rms = float(np.sqrt(np.mean(mic ** 2))) + 1e-12
    noise = _pink_noise(len(mic), seed=seed + 1)
    target_n_rms = sig_rms / (10.0 ** (snr_db / 20.0))
    noisy = mic + noise * target_n_rms
    if rumble_gain > 0:
        t = np.arange(len(mic), dtype=np.float32) / sr
        noisy += rumble_gain * np.sin(2.0 * np.pi * 38.0 * t)
    peak = float(np.max(np.abs(noisy)))
    if peak > 0.95:
        noisy = noisy * (0.92 / peak)
    return noisy.astype(np.float32)


def build_acoustic_eval(src_wav: Path, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    truth = json.loads(src_wav.with_suffix(".truth.json").read_text(encoding="utf-8"))
    y, sr = sf.read(str(src_wav), dtype="float32", always_2d=True)
    mono = y.mean(axis=1)

    scenarios = [
        ("room_reverb_phone_mic", {"rt60": 0.9, "snr_db": 22.0, "bandpass": (110.0, 6800.0), "rumble_gain": 0.005}),
        ("noisy_living_room", {"rt60": 0.6, "snr_db": 15.0, "bandpass": (75.0, 8200.0), "rumble_gain": 0.012}),
        ("close_condenser_dry", {"rt60": 0.35, "snr_db": 32.0, "bandpass": (50.0, 14000.0), "rumble_gain": 0.001}),
    ]
    manifest = {"note": "Simulated acoustic stress tests (NOT real microphone recordings).", "entries": []}
    for name, params in scenarios:
        proc = simulate_mic_room(mono, sr, **params)
        wav_out = out_dir / f"{src_wav.stem}_{name}.wav"
        truth_out = wav_out.with_suffix(".truth.json")
        sf.write(str(wav_out), proc, sr)
        t_copy = dict(truth)
        t_copy["is_real_recording"] = False
        t_copy["category"] = name
        t_copy["simulation"] = params
        truth_out.write_text(json.dumps(t_copy, indent=2), encoding="utf-8")
        manifest["entries"].append({
            "id": wav_out.stem,
            "wav": wav_out.name,
            "truth_json": truth_out.name,
            "stratum": name,
            "is_real_recording": False,
            "bpm": truth.get("bpm"),
            "meter": truth.get("meter"),
            "key": truth.get("key"),
        })
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "fixtures" / "eval" / "eval_01_minuet_c.wav"
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else root / "fixtures" / "acoustic-sim"
    build_acoustic_eval(src, dst)
    print(f"Wrote simulated acoustic suite to {dst}")
