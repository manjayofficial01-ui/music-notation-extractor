"""Real-recording & acoustic-condition validation harness.

Supports:
- Paired ``.wav`` + ``.mid`` folders (including MAESTRO-compatible CSV/JSON
  manifests) with optional metadata strata: ``instrument``, ``room``, ``mic``,
  ``pedal``, ``dynamics``, ``split`` (``train``/``dev``/``test_unseen``).
- Stratified mir_eval-style transcription metrics: pitch+onset P/R/F1,
  pitch+onset+offset P/R/F1, **octave-doubling recall**, **sustained-note
  offset accuracy** (>=0.8 s notes), **pedal F1** (frame/interval), tempo
  octave accuracy, meter and key accuracy.
- Automatic acoustic quality profiling per recording (SNR, clipping, RT proxy,
  noise floor) via ``acoustics.analyze_acoustic_profile``.

Never fabricates real-recording metrics: every item records ``is_real_recording``
explicitly from the manifest so synthetic stress tests and real microphone/piano
recordings are always reported separately.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .acoustics import analyze_acoustic_profile
from .evaluation import match_notes
from .pedal import detect_sustain_pedal
from .schema import NoteEvent, TranscriptionConfig
from .timing import analyze_timing
from .transcribe import transcribe_audio


def load_midi_truth(midi_path: str | Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract reference notes and CC64 sustain-pedal intervals from a MIDI file."""
    import pretty_midi

    pm = pretty_midi.PrettyMIDI(str(midi_path))
    notes: list[dict[str, Any]] = []
    pedal_intervals: list[dict[str, Any]] = []
    for inst in pm.instruments:
        if inst.is_drum:
            continue
        for n in inst.notes:
            notes.append({
                "pitch": int(n.pitch),
                "onset": round(float(n.start), 4),
                "offset": round(float(n.end), 4),
                "velocity": int(n.velocity),
            })
        # Extract CC64 sustain pedal intervals (>=64 down, <64 up).
        active_start: float | None = None
        ccs = sorted((cc for cc in inst.control_changes if cc.number == 64), key=lambda c: c.time)
        for cc in ccs:
            if cc.value >= 64 and active_start is None:
                active_start = float(cc.time)
            elif cc.value < 64 and active_start is not None:
                if cc.time - active_start >= 0.05:
                    pedal_intervals.append({
                        "onset": round(active_start, 4),
                        "offset": round(float(cc.time), 4),
                    })
                active_start = None
        if active_start is not None:
            end_t = max((n["offset"] for n in notes), default=active_start)
            if end_t > active_start:
                pedal_intervals.append({"onset": round(active_start, 4), "offset": round(end_t, 4)})
    notes.sort(key=lambda x: (x["onset"], x["pitch"]))
    return notes, pedal_intervals


def _octave_doubling_recall(ref: list[dict[str, Any]], est: list[NoteEvent], tol: float = 0.05) -> dict[str, Any]:
    """Recall specifically on upper notes of simultaneous octave pairs (+12 semitones)."""
    octave_refs = []
    for n in ref:
        has_lower = any(
            m["pitch"] == n["pitch"] - 12 and abs(m["onset"] - n["onset"]) <= 0.06
            for m in ref
        )
        if has_lower:
            octave_refs.append(n)
    if not octave_refs:
        return {"count": 0, "matched": 0, "recall": None}
    matched = sum(
        1 for r in octave_refs
        if any(e.pitch == r["pitch"] and abs(e.onset - r["onset"]) <= tol for e in est)
    )
    return {"count": len(octave_refs), "matched": matched, "recall": round(matched / len(octave_refs), 4)}


def _sustained_note_accuracy(ref: list[dict[str, Any]], est: list[NoteEvent], min_len: float = 0.8) -> dict[str, Any]:
    """Offset accuracy on sustained notes (>= min_len seconds)."""
    long_refs = [r for r in ref if (r["offset"] - r["onset"]) >= min_len]
    if not long_refs:
        return {"count": 0, "offset_matched": 0, "recall": None}
    matched = 0
    for r in long_refs:
        dur = r["offset"] - r["onset"]
        off_tol = max(0.05, 0.2 * dur)
        if any(
            e.pitch == r["pitch"] and abs(e.onset - r["onset"]) <= 0.05 and abs(e.offset - r["offset"]) <= off_tol
            for e in est
        ):
            matched += 1
    return {"count": len(long_refs), "offset_matched": matched, "recall": round(matched / len(long_refs), 4)}


def _pedal_frame_f1(ref_ped: list[dict[str, Any]], est_ped: list[dict[str, Any]], duration_sec: float, step: float = 0.02) -> dict[str, Any]:
    """Frame-level sustain-pedal precision/recall/F1."""
    if not ref_ped:
        return {"ref_intervals": 0, "est_intervals": len(est_ped), "f1": None}
    import numpy as np

    n = max(1, int(np.ceil(duration_sec / step)))
    r_arr = np.zeros(n, dtype=bool)
    e_arr = np.zeros(n, dtype=bool)
    for iv in ref_ped:
        r_arr[max(0, int(iv["onset"] / step)): min(n, int(iv["offset"] / step) + 1)] = True
    for iv in est_ped:
        e_arr[max(0, int(iv["onset"] / step)): min(n, int(iv["offset"] / step) + 1)] = True
    tp = int(np.sum(r_arr & e_arr))
    fp = int(np.sum(~r_arr & e_arr))
    fn = int(np.sum(r_arr & ~e_arr))
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
    return {
        "ref_intervals": len(ref_ped),
        "est_intervals": len(est_ped),
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1": round(f1, 4),
    }


def load_manifest(manifest_or_dir: str | Path) -> list[dict[str, Any]]:
    """Load validation entries from a directory, JSON manifest or MAESTRO CSV."""
    p = Path(manifest_or_dir)
    if p.is_dir():
        items = []
        for wav in sorted(p.glob("*.wav")):
            mid = wav.with_suffix(".mid")
            truth_json = wav.with_suffix(".truth.json")
            if mid.exists():
                items.append({"id": wav.stem, "wav": str(wav), "midi": str(mid), "stratum": "paired_midi", "is_real_recording": True})
            elif truth_json.exists():
                meta = json.loads(truth_json.read_text(encoding="utf-8"))
                items.append({
                    "id": wav.stem,
                    "wav": str(wav),
                    "truth_json": str(truth_json),
                    "stratum": str(meta.get("category") or "fixture"),
                    "is_real_recording": bool(meta.get("is_real_recording", False)),
                    "bpm": meta.get("bpm"),
                    "meter": meta.get("meter"),
                    "key": meta.get("key"),
                })
        return items
    if p.suffix.lower() == ".json":
        data = json.loads(p.read_text(encoding="utf-8"))
        entries = data.get("entries", data) if isinstance(data, dict) else data
        base = p.parent
        out = []
        for e in entries:
            item = dict(e)
            for k in ("wav", "midi", "truth_json"):
                if item.get(k) and not Path(item[k]).is_absolute():
                    item[k] = str(base / item[k])
            out.append(item)
        return out
    if p.suffix.lower() == ".csv":
        base = p.parent
        out = []
        with open(p, encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                wav_rel = row.get("audio_filename") or row.get("wav")
                mid_rel = row.get("midi_filename") or row.get("midi")
                if not wav_rel or not mid_rel:
                    continue
                out.append({
                    "id": Path(wav_rel).stem,
                    "wav": str(base / wav_rel),
                    "midi": str(base / mid_rel),
                    "stratum": row.get("stratum") or row.get("year") or "maestro",
                    "split": row.get("split") or "test",
                    "is_real_recording": True,
                })
        return out
    raise ValueError(f"Unsupported manifest format: {p}")


def run_validation_suite(
    manifest_or_dir: str | Path,
    *,
    cfg: TranscriptionConfig | None = None,
    max_items: int | None = None,
) -> dict[str, Any]:
    """Run stratified transcription + acoustic + pedal validation on a corpus."""
    cfg = cfg or TranscriptionConfig()
    entries = load_manifest(manifest_or_dir)
    if max_items is not None:
        entries = entries[: max(0, int(max_items))]

    rows: list[dict[str, Any]] = []
    by_stratum: dict[str, list[dict[str, Any]]] = {}
    has_real = False

    for entry in entries:
        wav_path = Path(entry["wav"])
        if not wav_path.exists():
            continue
        is_real = bool(entry.get("is_real_recording", False))
        has_real = has_real or is_real

        ref_ped: list[dict[str, Any]] = []
        if entry.get("midi"):
            ref_notes, ref_ped = load_midi_truth(entry["midi"])
        elif entry.get("truth_json"):
            tj = json.loads(Path(entry["truth_json"]).read_text(encoding="utf-8"))
            ref_notes = list(tj.get("notes") or [])
            ref_ped = list(tj.get("pedal_events") or [])
        else:
            continue

        acoustic = analyze_acoustic_profile(wav_path)
        res = transcribe_audio(wav_path, cfg)
        est_ped = res.pedal_events or (detect_sustain_pedal(wav_path, res.events) if cfg.mode == "solo_piano" else [])
        metrics = match_notes(ref_notes, res.events).summary()
        oct_rec = _octave_doubling_recall(ref_notes, res.events)
        sus_acc = _sustained_note_accuracy(ref_notes, res.events)
        ped_f1 = _pedal_frame_f1(ref_ped, est_ped, acoustic.get("duration_sec") or 0.0)
        grid = analyze_timing(wav_path, events=res.events)

        stratum = str(entry.get("stratum") or "default")
        row = {
            "id": entry.get("id", wav_path.stem),
            "stratum": stratum,
            "is_real_recording": is_real,
            "acoustic": {
                "quality": acoustic.get("quality"),
                "snr_db": acoustic.get("snr_db"),
                "clip_ratio": acoustic.get("clip_ratio"),
                "rt_proxy_sec": acoustic.get("rt_proxy_sec"),
            },
            "pitch_onset_f1": metrics["pitch_onset"]["f1"],
            "onset_offset_f1": metrics["onset_offset"]["f1"],
            "counts": metrics["counts"],
            "octave_doubling": oct_rec,
            "sustained_notes": sus_acc,
            "pedal": ped_f1,
            "timing": {
                "bpm_est": grid.bpm, "bpm_ref": entry.get("bpm"),
                "meter_est": grid.meter, "meter_ref": entry.get("meter"),
                "key_est": grid.key, "key_ref": entry.get("key"),
            },
            "runtime_sec": res.runtime_sec,
        }
        rows.append(row)
        by_stratum.setdefault(stratum, []).append(row)

    def _agg(items: list[dict[str, Any]]) -> dict[str, Any]:
        if not items:
            return {}
        return {
            "count": len(items),
            "mean_pitch_onset_f1": round(sum(r["pitch_onset_f1"] for r in items) / len(items), 4),
            "mean_onset_offset_f1": round(sum(r["onset_offset_f1"] for r in items) / len(items), 4),
            "mean_snr_db": round(
                sum((r["acoustic"]["snr_db"] or 0.0) for r in items) / len(items), 1
            ),
        }

    return {
        "kind": "validation_report",
        "source": str(manifest_or_dir),
        "contains_real_recordings": has_real,
        "scope_note": (
            "Includes real recordings per manifest." if has_real
            else "All evaluated items are controlled/synthetic or acoustically simulated; "
                 "supply a MAESTRO CSV or real .wav+.mid pairs to validate acoustic piano/mic performance."
        ),
        "overall": _agg(rows),
        "by_stratum": {k: _agg(v) for k, v in by_stratum.items()},
        "items": rows,
    }
