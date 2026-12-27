"""Generate controlled piano-like fixtures with exact ground truth.

Dev fixtures are used to tune thresholds. Eval fixtures are held out and used
only for reporting. Run:  python engine/scripts/make_fixtures.py
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sc_engine.synth import SynthNote, write_fixture  # noqa: E402

FIX = ROOT / "fixtures"


def _write_set(folder: Path, fixtures: list[dict]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for fx in fixtures:
        wav = folder / f"{fx['name']}.wav"
        truth = write_fixture(
            str(wav), fx["notes"], pedal=fx.get("pedal", False),
            noise_snr_db=fx.get("noise"), seed=fx.get("seed", 1),
            meta={k: v for k, v in fx.items() if k in ("bpm", "meter", "key", "category", "description")},
        )
        (folder / f"{fx['name']}.truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")
        print(f"wrote {wav.name}: {len(fx['notes'])} notes, duration {truth['duration_sec']}s")


def dev_fixtures() -> list[dict]:
    fx: list[dict] = []
    q = 60.0 / 100.0  # 100 BPM

    notes = []
    chords = [(60, 64, 67), (65, 69, 72), (67, 71, 74), (60, 64, 67), (65, 69, 72), (67, 71, 74)]
    for i, ch in enumerate(chords):
        t = 0.3 + i * 2 * q
        for p in ch:
            notes.append(SynthNote(p, t, 0.9, 0.7))
    fx.append({"name": "dev_01_triad_chords", "notes": notes, "seed": 11, "bpm": 100, "meter": "4/4", "key": "C major",
               "category": "chords", "description": "Triads, 100 BPM, moderate velocity"})

    q = 60.0 / 96.0
    scale = [60, 62, 64, 65, 67, 69, 71, 72, 71, 69, 67, 65, 64, 62, 60]
    notes = [SynthNote(p, 0.3 + i * q, 0.45, 0.65) for i, p in enumerate(scale)]
    fx.append({"name": "dev_02_scale_96", "notes": notes, "seed": 12, "bpm": 96, "meter": "4/4", "key": "C major",
               "category": "single_line", "description": "C major scale up and down, quarter notes"})

    notes = [SynthNote(60, 0.3 + i * 0.45, 0.28, 0.68) for i in range(8)]
    notes += [SynthNote(67, 4.0 + i * 0.45, 0.28, 0.68) for i in range(6)]
    fx.append({"name": "dev_03_repeated_notes", "notes": notes, "seed": 13, "bpm": 133, "meter": "4/4", "key": "C major",
               "category": "repeated_notes", "description": "Repeated C4 and G4 attacks"})

    notes = []
    for i, p in enumerate([64, 67, 71, 76]):
        notes.append(SynthNote(p, 0.4 + i * 0.75, 1.4, 0.3))
    fx.append({"name": "dev_04_soft_sustained_noisy", "notes": notes, "seed": 14, "bpm": 80, "meter": "4/4", "key": "C major",
               "noise": 18.0, "category": "soft_noisy_sustained", "description": "Soft overlapping notes with 18 dB noise"})

    # Tempo drift 84 -> 112 BPM across two hands.
    notes = []
    t = 0.3
    melody = [60, 62, 64, 65, 67, 69, 71, 72]
    for i, p in enumerate(melody):
        bpm = 84 + i * 4
        step = 60.0 / bpm
        notes.append(SynthNote(p, t, step * 0.8, 0.68))
        if i % 2 == 0:
            notes.append(SynthNote(48 if i < 4 else 55, t, step * 1.6, 0.6))
        t += step
    fx.append({"name": "dev_05_tempo_drift", "notes": notes, "seed": 15, "bpm": None, "meter": "4/4", "key": "C major",
               "category": "tempo_variation", "description": "Melody and bass with tempo drift 84->112 BPM"})

    q = 60.0 / 100.0
    notes = []
    for i, (lo, hi) in enumerate([(60, 72), (62, 74), (64, 76), (65, 77)]):
        notes.append(SynthNote(lo, 0.3 + i * q, 0.8, 0.72))
        notes.append(SynthNote(hi, 0.3 + i * q, 0.8, 0.72))
    fx.append({"name": "dev_06_octaves", "notes": notes, "seed": 16, "bpm": 100, "meter": "4/4", "key": "C major",
               "category": "octaves", "description": "RH melody in octaves (real octave doublings)"})
    return fx


def _humanize(rng, t: float, jitter: float = 0.005) -> float:
    return round(max(0.05, t + rng.uniform(-jitter, jitter)), 4)


def eval_fixtures() -> list[dict]:
    rng = np.random.default_rng(2026)
    fx: list[dict] = []

    # eval_01: two-hand minuet in C major, 4/4, 96 BPM, 8 bars.
    q = 60.0 / 96.0
    e = q / 2.0
    notes = []
    melody_bars = [
        [(0, 64, 1), (1, 67, 1), (2, 72, 1.5), (3.5, 71, 0.5)],
        [(0, 69, 1), (1, 67, 1), (2, 65, 1), (3, 62, 1)],
        [(0, 60, 1), (1, 62, 0.5), (1.5, 64, 0.5), (2, 65, 1), (3, 67, 1)],
        [(0, 69, 2), (2, 64, 1), (3, 64, 1)],
        [(0, 67, 0.5), (0.5, 69, 0.5), (1, 71, 1), (2, 72, 2)],
        [(0, 71, 1), (1, 69, 1), (2, 67, 1), (3, 65, 1)],
        [(0, 64, 1), (1, 65, 1), (2, 67, 2)],
        [(0, 64, 2), (2, 60, 2)],
    ]
    bass = [48, 53, 55, 48, 48, 53, 55, 48]
    for bar, bar_notes in enumerate(melody_bars):
        t0 = 0.4 + bar * 4 * q
        for beat, pitch, durb in bar_notes:
            on = _humanize(rng, t0 + beat * q)
            notes.append(SynthNote(pitch, on, durb * q * 0.88, float(rng.uniform(0.55, 0.82))))
        # LH broken chords in eighths: bass, fifth, tenth, fifth
        root = bass[bar]
        pattern = [root, root + 7, root + 12, root + 7]
        for k in range(8):
            p = pattern[k % 4]
            if p > 60:
                p -= 12
            notes.append(SynthNote(p, _humanize(rng, t0 + k * e), e * 0.8, float(rng.uniform(0.42, 0.62))))
    fx.append({"name": "eval_01_minuet_c", "notes": notes, "seed": 101, "bpm": 96, "meter": "4/4", "key": "C major",
               "category": "two_hand_piece", "description": "8-bar two-hand minuet, RH melody, LH broken chords"})

    # eval_02: waltz in G major, 3/4, 108 BPM, 8 bars.
    q = 60.0 / 108.0
    notes = []
    waltz_rh = [
        [(0, 71, 2), (2, 74, 1)],
        [(0, 76, 1), (1, 74, 1), (2, 71, 1)],
        [(0, 69, 2), (2, 67, 1)],
        [(0, 66, 1), (1, 67, 1), (2, 69, 1)],
        [(0, 71, 1), (1, 71, 0.5), (1.5, 74, 0.5), (2, 76, 1)],
        [(0, 78, 1), (1, 76, 1), (2, 74, 1)],
        [(0, 71, 2), (2, 67, 1)],
        [(0, 66, 1), (1, 71, 1), (2, 67, 1)],
    ]
    roots = [43, 47, 48, 43, 43, 47, 48, 43]  # G2 B2 C3 ...
    for bar, bar_notes in enumerate(waltz_rh):
        t0 = 0.4 + bar * 3 * q
        for beat, pitch, dur in bar_notes:
            notes.append(SynthNote(pitch, _humanize(rng, t0 + beat * q), dur * q * 0.9, float(rng.uniform(0.55, 0.85))))
        r = roots[bar]
        notes.append(SynthNote(r, _humanize(rng, t0), q * 0.85, 0.72))
        for beat in (1, 2):
            for p in (r + 12, r + 16, r + 19):
                notes.append(SynthNote(p, _humanize(rng, t0 + beat * q), q * 0.55, 0.5))
    fx.append({"name": "eval_02_waltz_g", "notes": notes, "seed": 102, "bpm": 108, "meter": "3/4", "key": "G major",
               "category": "waltz", "description": "8-bar G major waltz with bass-chord accompaniment"})

    # eval_03: repeated staccato chords and repeated notes.
    q = 60.0 / 92.0
    notes = []
    for i in range(8):
        for p in (55, 60, 64):
            notes.append(SynthNote(p, 0.3 + i * 0.5, 0.22, 0.7))
    for i in range(8):
        notes.append(SynthNote(67, 4.9 + i * 0.33, 0.2, 0.66))
    fx.append({"name": "eval_03_repeated_chords", "notes": notes, "seed": 103, "bpm": 92, "meter": "4/4", "key": "C major",
               "category": "repeated_chords", "description": "Repeated staccato chords then repeated G4 notes"})

    # eval_04: rubato with sustains.
    melody = [(0.5, 67, 1.6), (2.3, 69, 1.2), (3.7, 71, 1.8), (5.7, 72, 2.2), (8.1, 71, 1.1), (9.4, 69, 1.6), (11.2, 67, 2.4)]
    notes = [SynthNote(p, t, d, 0.68) for t, p, d in melody]
    for t0, p, d in [(0.5, 48, 3.0), (3.7, 43, 3.2), (7.0, 48, 2.8), (10.0, 43, 3.0)]:
        notes.append(SynthNote(p, t0, d, 0.55))
    fx.append({"name": "eval_04_rubato_sustain", "notes": notes, "seed": 104, "bpm": None, "meter": "4/4", "key": "C major",
               "category": "rubato", "description": "Expressive melody with sustained bass; no fixed tempo"})

    # eval_05: soft chords and melody with noise (20 dB).
    q = 60.0 / 84.0
    notes = []
    for bar in range(4):
        t0 = 0.4 + bar * 4 * q
        for p in (60, 64, 67) if bar % 2 == 0 else (65, 69, 72):
            notes.append(SynthNote(p, _humanize(rng, t0), 2 * q, 0.33))
        for beat, p in [(0, 76), (1, 74), (2, 72), (3, 71)]:
            notes.append(SynthNote(p, _humanize(rng, t0 + beat * q), q * 0.85, 0.36))
    fx.append({"name": "eval_05_soft_noisy", "notes": notes, "seed": 105, "bpm": 84, "meter": "4/4", "key": "C major",
               "noise": 20.0, "category": "soft_noisy", "description": "Soft chords and melody with 20 dB noise"})

    # eval_06: octave passages.
    q = 60.0 / 100.0
    notes = []
    octs = [60, 62, 64, 65, 67, 65, 64, 62]
    for i, p in enumerate(octs):
        t = 0.3 + i * q
        notes.append(SynthNote(p, t, q * 0.85, 0.72))
        notes.append(SynthNote(p + 12, t, q * 0.85, 0.72))
        if i % 2 == 0:
            lo = 48 if i < 4 else 55
            notes.append(SynthNote(lo, t, q * 1.7, 0.62))
            notes.append(SynthNote(lo + 12, t, q * 1.7, 0.62))
    fx.append({"name": "eval_06_octaves", "notes": notes, "seed": 106, "bpm": 100, "meter": "4/4", "key": "C major",
               "category": "octaves", "description": "RH octave melody with LH bass octaves"})
    return fx


def main() -> None:
    _write_set(FIX / "dev", dev_fixtures())
    _write_set(FIX / "eval", eval_fixtures())
    print("Fixtures written under", FIX)


if __name__ == "__main__":
    main()
