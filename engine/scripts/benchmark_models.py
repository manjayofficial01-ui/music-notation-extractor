"""Benchmark candidate transcription backends on the dev and eval fixtures.

Reports raw and post-cleaning pitch+onset / onset+offset metrics, runtime and
timing estimates. Never writes benchmark numbers that were not measured.
"""

from __future__ import annotations

import json
import platform
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sc_engine.evaluation import aggregate_reports, match_notes  # noqa: E402
from sc_engine.media import extract_audio  # noqa: E402
from dataclasses import replace
from sc_engine.notation import clean_events  # noqa: E402
from sc_engine.schema import ScoreSettings, TranscriptionConfig  # noqa: E402
from sc_engine.timing import analyze_timing  # noqa: E402
from sc_engine.transcribe import BackendUnavailable, transcribe_audio  # noqa: E402


def eval_set(dataset_dir: Path, backend: str, cfg: TranscriptionConfig, settings: ScoreSettings) -> dict:
    reports_raw, reports_clean, rows, errors = {}, {}, {}, {}
    detected = {}
    with tempfile.TemporaryDirectory() as td:
        for wav in sorted(dataset_dir.glob("*.wav")):
            truth_path = wav.with_suffix(".truth.json")
            if not truth_path.exists():
                continue
            truth = json.loads(truth_path.read_text(encoding="utf-8"))
            wav_path = Path(extract_audio(wav, Path(td) / (wav.stem + ".wav"), 22050, 1))
            t0 = time.perf_counter()
            try:
                res = transcribe_audio(wav_path, cfg)
            except BackendUnavailable as exc:
                errors[wav.stem] = str(exc)
                continue
            elapsed = time.perf_counter() - t0
            ref = truth["notes"]
            reports_raw[wav.stem] = match_notes(ref, [replace(e, offset=res.original_offsets.get(e.id, e.offset)) for e in res.events])
            detected[wav.stem] = match_notes(ref, res.events)
            kept, _ = clean_events(res.events, settings)
            reports_clean[wav.stem] = match_notes(ref, kept)
            grid = analyze_timing(wav_path, duration_sec=truth.get("duration_sec"), events=res.events)
            rows[wav.stem] = {
                "runtime_sec": round(elapsed, 3),
                "audio_duration_sec": truth.get("duration_sec"),
                "ref_notes": len(ref),
                "est_notes_raw": len(res.events),
                "est_notes_clean": len(kept),
                "bpm_est": grid.bpm,
                "bpm_ref": truth.get("bpm"),
                "meter_est": grid.meter,
                "meter_ref": truth.get("meter"),
                "key_est": grid.key,
                "key_ref": truth.get("key"),
            }
    out = {
        "backend": backend,
        "raw": aggregate_reports(reports_raw),
        "detected_events": aggregate_reports(detected),
        "after_cleaning": aggregate_reports(reports_clean),
        "per_fixture": rows,
        "errors": errors,
    }
    return out


def main() -> int:
    fixtures = ROOT / "fixtures"
    dev, ev = fixtures / "dev", fixtures / "eval"
    cfg = TranscriptionConfig(backend="basic_pitch")
    settings = ScoreSettings()
    result = {
        "date": "2026-12-17",
        "machine": {
            "platform": platform.platform(),
            "processor": platform.processor(),
            "python": platform.python_version(),
            "cpu_count": __import__("os").cpu_count(),
        },
        "config": cfg.to_dict(),
        "post_cleaning_settings": settings.to_dict(),
        "candidates": {},
    }
    for backend in ("basic_pitch", "bytedance_piano"):
        c = TranscriptionConfig(backend=backend)
        print("Evaluating", backend, "on dev ...")
        dev_res = eval_set(dev, backend, c, settings)
        print("Evaluating", backend, "on eval ...")
        eval_res = eval_set(ev, backend, c, settings)
        result["candidates"][backend] = {"dev": dev_res, "eval": eval_res}
        if dev_res["errors"] or eval_res["errors"]:
            err = next(iter({**dev_res["errors"], **eval_res["errors"]}.values()))
            print(f"  {backend}: unavailable / error: {err.splitlines()[0]}")
        else:
            for split, res in (("dev", dev_res), ("eval", eval_res)):
                m = res["raw"]["micro"]
                mc = res["after_cleaning"]["micro"]
                print(f"  {split:4s} raw  F1={m['pitch_onset_f1']:.3f} (P={m['pitch_onset_precision']:.3f} R={m['pitch_onset_recall']:.3f}) "
                      f"offset-F1={m['onset_offset_f1']:.3f}")
                print(f"  {split:4s} clean F1={mc['pitch_onset_f1']:.3f} (P={mc['pitch_onset_precision']:.3f} R={mc['pitch_onset_recall']:.3f}) "
                      f"offset-F1={mc['onset_offset_f1']:.3f}")
    out_path = ROOT / "fixtures" / "benchmark_report.json"
    out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("Wrote", out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
