"""Generate small synthetic monophonic Indian-melody fixtures for validation.

These are controlled test signals (piano-like additive synthesis), not real
Indian recordings. They test SwiftF0 note tracking and Sargam mapping only.

Usage (from repo root, .venv active):
    python engine/scripts/make_indian_fixtures.py
"""

from __future__ import annotations

import json
from pathlib import Path

import soundfile as sf

from sc_engine.synth import SynthNote, synth_piano

OUT = Path(__file__).resolve().parents[1] / "fixtures" / "indian"
BPM = 96.0
BEAT = 60.0 / BPM
LEAD_IN = 0.18

FIXTURES = [
    {
        "name": "indian_01_sargam_bilawal_c",
        "label": "Bilawal (C major) ascending/descending Sargam",
        "key": "C major",
        "pitches": [60, 62, 64, 65, 67, 69, 71, 72, 71, 69, 67, 65, 64, 62, 60],
        "sargam": ["Sa", "Re", "Ga", "Ma", "Pa", "Dha", "Ni", "Sa'", "Ni", "Dha", "Pa", "Ma", "Ga", "Re", "Sa"],
    },
    {
        "name": "indian_02_bhairavi_phrase",
        "label": "Bhairavi-like komal phrase with Sa = C4",
        "key": "C minor",
        "pitches": [60, 61, 63, 65, 67, 68, 70, 72, 70, 68, 67, 65, 63, 61, 60],
        "sargam": ["Sa", "re", "ga", "Ma", "Pa", "dha", "ni", "Sa'", "ni", "dha", "Pa", "Ma", "ga", "re", "Sa"],
    },
]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for fixture in FIXTURES:
        notes = []
        truth_notes = []
        for i, pitch in enumerate(fixture["pitches"]):
            onset = LEAD_IN + i * BEAT
            dur = BEAT * 0.82
            notes.append(SynthNote(pitch, onset, dur, 0.72))
            truth_notes.append({
                "pitch": pitch,
                "onset": round(onset, 4),
                "offset": round(onset + dur, 4),
                "velocity": 0.72,
            })
        duration = round(LEAD_IN + len(notes) * BEAT + 0.35, 4)
        y = synth_piano(notes, duration=duration, seed=11)
        wav = OUT / f"{fixture['name']}.wav"
        sf.write(str(wav), y, 44100)
        truth = {
            "name": fixture["name"],
            "label": fixture["label"],
            "duration_sec": duration,
            "sample_rate": 44100,
            "pedal": False,
            "noise_snr_db": None,
            "bpm": BPM,
            "meter": "4/4",
            "key": fixture["key"],
            "sa": "C",
            "thaat": "bhairavi" if "bhairavi" in fixture["name"] else "bilawal",
            "sargam": fixture["sargam"],
            "notes": truth_notes,
        }
        wav.with_suffix(".truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")
        print(f"wrote {wav.name}: {len(truth_notes)} notes, {duration:.2f}s")


if __name__ == "__main__":
    main()
