"""Synthetic piano-like audio fixtures with exact ground truth.

These are controlled fixtures for reproducible testing, not evidence about
real piano recordings. The synthesis is additive: harmonic partials with
inharmonicity, per-partial decay, key-release envelopes and optional noise.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any

import numpy as np
import soundfile as sf


@dataclass
class SynthNote:
    pitch: int
    onset: float
    dur: float
    vel: float = 0.65

    @property
    def offset(self) -> float:
        return self.onset + self.dur


def synth_piano(
    notes: list[SynthNote],
    *,
    sr: int = 44100,
    duration: float | None = None,
    pedal: bool = False,
    noise_snr_db: float | None = None,
    seed: int = 0,
) -> np.ndarray:
    rng = np.random.default_rng(seed)
    total = duration if duration is not None else max((n.onset + n.dur for n in notes), default=1.0) + 1.8
    y = np.zeros(int(sr * total) + 1, dtype=np.float64)
    for n in notes:
        f0 = 440.0 * 2.0 ** ((n.pitch - 69) / 12.0)
        n_partials = max(1, min(12, int(9000.0 // f0)))
        ring = n.dur + (1.4 if pedal else 0.35)
        start = int(round(n.onset * sr))
        length = int(round(ring * sr))
        if start >= len(y):
            continue
        length = min(length, len(y) - start)
        tt = np.arange(length) / sr
        # Pitch-dependent decay: bass rings longer, treble shorter.
        tau = max(0.35, 2.2 * (1.0 - n.pitch / 180.0))
        attack = 0.003 + (0.008 if n.vel < 0.35 else 0.0)  # soft attacks are slower
        env = (1.0 - np.exp(-tt / attack)) * np.exp(-tt / tau)
        if not pedal:
            rel = int(round(n.dur * sr))
            if rel < length:
                env[rel:] *= np.exp(-np.arange(length - rel) / sr / 0.055)
        ypart = np.zeros(length)
        for h in range(1, n_partials + 1):
            inharm = 0.00035 * h * h
            fh = f0 * h * np.sqrt(1.0 + inharm)
            if fh > sr * 0.45:
                break
            detune = 1.0 + rng.uniform(-0.0008, 0.0008)
            amp = (1.0 / h ** 1.35) * (0.9 if h > 1 else 1.0)
            phase = rng.uniform(0, 2 * np.pi)
            ypart += amp * np.sin(2 * np.pi * fh * detune * tt + phase)
        ypart *= env * n.vel
        y[start:start + length] += ypart
    peak = np.max(np.abs(y)) if len(y) else 0.0
    if peak > 1e-9:
        y = y / peak * 0.85
    if noise_snr_db is not None:
        signal_power = float(np.mean(y ** 2)) + 1e-12
        noise_power = signal_power / (10.0 ** (noise_snr_db / 10.0))
        y = y + rng.normal(0.0, np.sqrt(noise_power), size=len(y))
        peak = np.max(np.abs(y))
        if peak > 0.98:
            y = y / peak * 0.98
    return y.astype(np.float32)


def write_fixture(
    wav_path: str,
    notes: list[SynthNote],
    *,
    sr: int = 44100,
    pedal: bool = False,
    noise_snr_db: float | None = None,
    seed: int = 0,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    y = synth_piano(notes, sr=sr, pedal=pedal, noise_snr_db=noise_snr_db, seed=seed)
    sf.write(wav_path, y, sr)
    truth = {
        "name": wav_path.replace("\\", "/").split("/")[-1].rsplit(".", 1)[0],
        "duration_sec": round(len(y) / sr, 3),
        "sample_rate": sr,
        "pedal": pedal,
        "noise_snr_db": noise_snr_db,
        "notes": [
            {"pitch": n.pitch, "onset": round(n.onset, 4), "offset": round(n.offset, 4), "velocity": round(n.vel, 3)}
            for n in sorted(notes, key=lambda x: (x.onset, x.pitch))
        ],
        "synthesis": "additive piano-like synth (controlled fixture, not a real piano recording)",
    }
    if meta:
        truth.update(meta)
    return truth


def truth_from_notes(notes: list[SynthNote], meta: dict[str, Any] | None = None) -> dict[str, Any]:
    data = {
        "notes": [
            {"pitch": n.pitch, "onset": round(n.onset, 4), "offset": round(n.offset, 4), "velocity": round(n.vel, 3)}
            for n in sorted(notes, key=lambda x: (x.onset, x.pitch))
        ]
    }
    if meta:
        data.update(meta)
    return data
