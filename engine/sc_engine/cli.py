"""Command line interface for the music-notation-extractor engine.

Examples
--------
sscribe run input.mp3 --out data/jobs/demo
sscribe transcribe input.wav --out data/phase1 --backend basic_pitch
sscribe notate note_events.json --out data/score --grid 16
sscribe evaluate engine/fixtures/eval --out engine/fixtures/eval_report.json
sscribe backends
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from .export import write_pdf, write_performance_midi, write_score_midi, write_musicxml
from .evaluation import aggregate_reports, match_notes
from .importing import ScoreImportError, import_score_file
from .media import MediaError, extract_audio
from .notation import NotationError, build_score
from .pipeline import PipelineCancelled, reengrave_score, run_pipeline
from .schema import BeatGrid, SchemaError, ScoreSettings, TranscriptionConfig, load_event_document
from .timing import analyze_timing
from .transcribe import BackendUnavailable, backend_status, transcribe_audio


def _add_settings_args(p: argparse.ArgumentParser) -> None:
    from .theory import SUPPORTED_METERS

    p.add_argument("--grid", type=int, default=16, choices=[4, 8, 16, 32, 64], help="Quantization grid: divisions per whole note (default 16)")
    p.add_argument("--triplets", action="store_true", help="Allow triplet subdivisions")
    p.add_argument("--time-sig", default=None, help=f"Override time signature ({', '.join(SUPPORTED_METERS)})")
    p.add_argument("--key", default=None, help='Override key, e.g. "G major" (all 30 standard keys supported)')
    p.add_argument("--tempo", type=float, default=None, help="Override tempo in BPM (locks a constant beat grid)")
    p.add_argument("--pickup", type=float, default=None, help="Pickup length in beats; 0 disables pickup; default auto")
    p.add_argument("--min-confidence", type=float, default=0.35, help="Minimum uncalibrated model score (default 0.35)")
    p.add_argument("--no-bleed-filter", action="store_true", help="Disable harmonic-bleed filtering")
    p.add_argument("--emit-dynamics", action="store_true", help="Write dynamics from uncalibrated velocity (off by default)")
    p.add_argument("--no-chord-symbols", action="store_true", help="Do not write chord symbols above the staff")
    p.add_argument("--chord-override", action="append", default=[], metavar="MEASURE=SYMBOL", help="Override a chord symbol, e.g. 2=Am")
    p.add_argument("--meter-change", action="append", default=[], metavar="MEASURE=TS", help="Meter change, e.g. 2=3/4")
    p.add_argument("--beat-origin", type=float, default=None, help="Beat grid origin in seconds")
    p.add_argument("--title", default=None)


def _settings_from_args(args) -> ScoreSettings:
    meter_changes = []
    for item in getattr(args, "meter_change", []) or []:
        if "=" not in item:
            raise SystemExit(f"Invalid --meter-change '{item}', expected MEASURE=TS")
        m, ts = item.split("=", 1)
        try:
            measure_no = int(m)
        except ValueError:
            raise SystemExit(f"Invalid --meter-change '{item}', expected MEASURE=TS") from None
        meter_changes.append({"measure": measure_no, "time_signature": ts})
    chord_overrides: dict[str, str] = {}
    for item in getattr(args, "chord_override", []) or []:
        if "=" not in item:
            raise SystemExit(f"Invalid --chord-override '{item}', expected MEASURE=SYMBOL")
        m, symbol = item.split("=", 1)
        try:
            measure_no = int(m)
        except ValueError:
            raise SystemExit(f"Invalid --chord-override '{item}', expected MEASURE=SYMBOL") from None
        chord_overrides[str(measure_no)] = symbol.strip()
    try:
        return ScoreSettings.from_dict({
            "time_signature": args.time_sig,
            "key": args.key,
            "tempo_bpm": args.tempo,
            "grid": args.grid,
            "triplets": bool(args.triplets),
            "pickup_beats": args.pickup,
            "min_confidence": args.min_confidence,
            "reduce_harmonic_bleed": not args.no_bleed_filter,
            "meter_changes": meter_changes,
            "emit_dynamics": bool(args.emit_dynamics),
            "emit_chord_symbols": not bool(getattr(args, "no_chord_symbols", False)),
            "chord_overrides": chord_overrides,
            "beat_origin": args.beat_origin,
            "title": args.title,
        })
    except SchemaError as exc:
        raise SystemExit(str(exc)) from exc


def _config_from_args(args) -> TranscriptionConfig:
    return TranscriptionConfig(
        backend=args.backend,
        mode=args.mode,
        onset_threshold=args.onset_threshold,
        frame_threshold=args.frame_threshold,
        minimum_note_ms=args.min_note_ms,
        refine_offsets=not args.no_refine_offsets,
        detect_octaves=not getattr(args, "no_detect_octaves", False),
        detect_pedal=not getattr(args, "no_detect_pedal", False),
        denoise=getattr(args, "denoise", "auto"),
        pitch_hold_ms=getattr(args, "pitch_hold_ms", 120.0),
    )


def cmd_run(args) -> int:
    cfg = _config_from_args(args)
    settings = _settings_from_args(args)

    def cb(stage, pct, msg):
        print(f"[{stage}] {int(pct * 100):3d}% {msg}", file=sys.stderr)

    try:
        res = run_pipeline(args.input, args.out, config=cfg, settings=settings, progress_cb=cb, title=args.title)
    except (MediaError, BackendUnavailable, PipelineCancelled) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    rep = res["report"]
    print(json.dumps({
        "out_dir": res["out_dir"],
        "events": len(json.loads((Path(res["out_dir"]) / "note_events.json").read_text(encoding="utf-8"))["events"]),
        "timing": rep.get("timing"),
        "notation": rep.get("notation"),
        "exports": rep.get("exports"),
        "total_runtime_sec": rep.get("total_runtime_sec"),
        "warnings": rep.get("warnings"),
    }, indent=2, ensure_ascii=False))
    return 0


def cmd_import(args) -> int:
    """Import a MIDI or MusicXML score into a job folder."""
    settings = _settings_from_args(args)
    try:
        res = import_score_file(args.input, args.out, settings=settings, title=args.title)
    except ScoreImportError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    rep = res["report"]
    print(json.dumps({
        "out_dir": res["out_dir"],
        "events": rep["notation"]["written_notes"],
        "timing": rep["timing"],
        "notation": rep["notation"],
        "exports": rep["exports"],
        "total_runtime_sec": rep["total_runtime_sec"],
        "warnings": rep["warnings"],
    }, indent=2, ensure_ascii=False))
    return 0


def cmd_transcribe(args) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cfg = _config_from_args(args)
    try:
        wav = Path(extract_audio(args.input, out / "analysis.wav", 22050, 1))
        res = transcribe_audio(wav, cfg)
    except (MediaError, BackendUnavailable) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    events_doc = {
        "schema_version": "1.0.0",
        "validated_scope": "solo_piano",
        "kind": "note_events",
        "source_file": Path(args.input).name,
        "config": cfg.to_dict(),
        "events": [e.to_dict() for e in res.events],
        "original_offsets": res.original_offsets,
        "transcription": {
            "backend": res.backend, "model": res.model, "model_version": res.model_version,
            "runtime_sec": res.runtime_sec, "device": res.device, "warnings": res.warnings,
            "pedal_events": res.pedal_events,
            "refined_offset_count": len(res.original_offsets),
        },
    }
    (out / "note_events.json").write_text(json.dumps(events_doc, indent=2), encoding="utf-8")
    write_performance_midi(res.events, out / "performance.mid")
    print(json.dumps({"out": str(out), "notes": len(res.events), "runtime_sec": res.runtime_sec,
                      "backend": res.backend, "warnings": res.warnings}, indent=2))
    return 0


def cmd_notate(args) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    events, doc = load_event_document(json.loads(Path(args.events).read_text(encoding="utf-8")))
    if args.beat_grid:
        grid = BeatGrid.from_dict(json.loads(Path(args.beat_grid).read_text(encoding="utf-8")))
    else:
        bpm = args.tempo or 120.0
        n = 400
        grid = BeatGrid(method="constant_fallback", bpm=bpm, beats=[i * 60.0 / bpm for i in range(n)],
                        meter="4/4", meter_ambiguous=True, tempo_stability="unknown")
    settings = _settings_from_args(args)
    try:
        res = reengrave_score(events, grid, settings, out, title=args.title)
        write_performance_midi(events, out / "performance.mid")
    except NotationError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({
        "out": str(out),
        "measures": len(res["score_map"]["measures"]),
        "written_notes": len(res["score_map"]["written_notes"]),
        "removed_events": len(res["removed_events"]),
        "invariants": res["invariants"],
        "exports": {k: v.get("ok") for k, v in res["exports"].items()},
        "warnings": res["warnings"],
    }, indent=2))
    return 0


def _load_truth(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _timing_half_double_ok(est: float | None, ref: float | None, tol: float = 0.04) -> bool | None:
    import math

    if est is None or ref is None:
        return None
    if est <= 0 or ref <= 0:
        return False
    ratio = est / ref
    octaves = round(math.log2(ratio))
    return abs(ratio / (2 ** octaves) - 1.0) <= tol


def cmd_evaluate(args) -> int:
    data_dir = Path(args.dataset)
    wavs = sorted(data_dir.glob("*.wav"))
    if not wavs:
        print(f"ERROR: no .wav fixtures found in {data_dir}", file=sys.stderr)
        return 2
    cfg = TranscriptionConfig(
        backend=args.backend, onset_threshold=args.onset_threshold, frame_threshold=args.frame_threshold,
        minimum_note_ms=args.min_note_ms, refine_offsets=not args.no_refine_offsets,
        pitch_hold_ms=args.pitch_hold_ms,
    )
    settings = ScoreSettings(min_confidence=args.min_confidence, reduce_harmonic_bleed=not args.no_bleed_filter)
    reports = {}
    detected_reports = {}
    cleaned_reports = {}
    timing_rows = {}
    errors = {}
    from .notation import clean_events

    with tempfile.TemporaryDirectory() as td:
        for wav in wavs:
            truth_file = wav.with_suffix(".truth.json")
            if not truth_file.exists():
                continue
            truth = _load_truth(truth_file)
            t0 = time.perf_counter()
            try:
                analysis = extract_audio(wav, Path(td) / (wav.stem + ".wav"), 22050, 1)
                res = transcribe_audio(analysis, cfg)
            except Exception as exc:
                errors[wav.stem] = f"{type(exc).__name__}: {exc}"
                continue
            elapsed = round(time.perf_counter() - t0, 3)
            ref = truth["notes"]
            raw = [replace(e, offset=res.original_offsets.get(e.id, e.offset)) for e in res.events]
            reports[wav.stem] = match_notes(ref, raw, onset_tolerance=args.onset_tol, offset_tolerance=args.offset_tol)
            detected_reports[wav.stem] = match_notes(ref, res.events, onset_tolerance=args.onset_tol, offset_tolerance=args.offset_tol)
            kept, _removed = clean_events(res.events, settings)
            cleaned_reports[wav.stem] = match_notes(ref, kept, onset_tolerance=args.onset_tol, offset_tolerance=args.offset_tol)
            # Timing analysis (evaluated separately from note detection).
            grid = analyze_timing(analysis, duration_sec=truth.get("duration_sec"), events=res.events)
            ref_bpm = truth.get("bpm")
            timing_rows[wav.stem] = {
                "runtime_sec": elapsed,
                "duration_sec": truth.get("duration_sec"),
                "notes_est": len(res.events),
                "bpm_est": grid.bpm,
                "bpm_ref": ref_bpm,
                "bpm_octave_correct": _timing_half_double_ok(grid.bpm, ref_bpm),
                "meter_est": grid.meter,
                "meter_ref": truth.get("meter"),
                "meter_correct": (grid.meter == truth.get("meter")) if truth.get("meter") else None,
                "meter_ambiguous": grid.meter_ambiguous,
                "key_est": grid.key,
                "key_ref": truth.get("key"),
                "key_correct": (grid.key == truth.get("key")) if truth.get("key") else None,
                "key_ambiguous": grid.key_ambiguous,
                "tempo_stability": grid.tempo_stability,
                "tempo_cv": grid.tempo_cv,
            }
    raw_agg = aggregate_reports(reports)
    cleaned_agg = aggregate_reports(cleaned_reports)
    runtime_total = round(sum(r["runtime_sec"] for r in timing_rows.values()), 3)
    timing_summary = {
        "fixtures": len(timing_rows),
        "bpm_octave_correct": sum(1 for r in timing_rows.values() if r["bpm_octave_correct"] is True),
        "bpm_evaluated": sum(1 for r in timing_rows.values() if r["bpm_octave_correct"] is not None),
        "meter_correct": sum(1 for r in timing_rows.values() if r["meter_correct"] is True),
        "meter_evaluated": sum(1 for r in timing_rows.values() if r["meter_correct"] is not None),
        "key_correct": sum(1 for r in timing_rows.values() if r["key_correct"] is True),
        "key_evaluated": sum(1 for r in timing_rows.values() if r["key_correct"] is not None),
    }
    out = {
        "backend": args.backend,
        "dataset": str(data_dir),
        "config": cfg.to_dict(),
        "post_cleaning_settings": settings.to_dict(),
        "tolerances": {"onset_sec": args.onset_tol, "offset_sec": args.offset_tol, "mir_eval_style_offset_ratio": 0.2},
        "raw_model_output": raw_agg,
        "detected_events": aggregate_reports(detected_reports),
        "after_notation_cleaning": cleaned_agg,
        "timing": {"summary": timing_summary, "per_fixture": timing_rows},
        "errors": errors,
        "runtime_sec": runtime_total,
        "scope_note": (
            "Fixtures are synthetic additive piano-like audio with exact ground truth. "
            "These numbers do not establish accuracy on real piano recordings."
        ),
    }
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps({
        "backend": args.backend,
        "raw": raw_agg["micro"],
        "detected": out["detected_events"]["micro"],
        "cleaned": cleaned_agg["micro"],
        "timing": timing_summary,
        "per_fixture_raw": {
            k: {"tp": r.tp, "fp": r.fp, "fn": r.fn, "f1": round(r.f1, 3), "offset_f1": round(r.offset_f1, 3)}
            for k, r in reports.items()
        },
        "errors": errors,
    }, indent=2))
    return 0


MEDIA_EXTENSIONS = {".wav", ".mp3", ".flac", ".m4a", ".ogg", ".mp4", ".mov", ".mkv", ".webm"}


def _collect_batch_inputs(items: list[str]) -> tuple[list[Path], list[str]]:
    files: list[Path] = []
    missing: list[str] = []
    for item in items:
        p = Path(item)
        if p.is_dir():
            files.extend(sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in MEDIA_EXTENSIONS))
        elif p.is_file():
            files.append(p)
        else:
            missing.append(str(p))
    return files, missing


def cmd_batch(args) -> int:
    """Run the full pipeline over several files, one output folder per file."""
    files, missing = _collect_batch_inputs(args.inputs)
    if not files:
        print("ERROR: no media files found for batch processing", file=sys.stderr)
        return 2
    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    cfg = _config_from_args(args)
    settings = _settings_from_args(args)
    items: list[dict] = []
    used_folders: set[str] = set()
    for index, path in enumerate(files, start=1):
        base = path.stem
        stem = base
        suffix = 2
        while stem in used_folders:
            stem = f"{base}-{suffix}"
            suffix += 1
        used_folders.add(stem)
        item_out = out_root / stem
        print(f"[batch] {index}/{len(files)} {path.name}", file=sys.stderr)
        entry: dict = {"input": str(path), "name": path.name, "out_dir": str(item_out), "status": "error"}
        try:
            res = run_pipeline(path, item_out, config=cfg, settings=settings, title=args.title or path.stem)
            rep = res["report"]
            events_doc = json.loads((item_out / "note_events.json").read_text(encoding="utf-8"))
            entry.update({
                "status": "done",
                "events": len(events_doc.get("events", [])),
                "timing": rep.get("timing"),
                "notation": rep.get("notation"),
                "exports": rep.get("exports"),
                "total_runtime_sec": rep.get("total_runtime_sec"),
                "warnings": rep.get("warnings", []),
            })
        except Exception as exc:  # noqa: BLE001 - batch keeps going and reports each failure
            entry["error"] = f"{type(exc).__name__}: {exc}"
        items.append(entry)
    done = sum(1 for item in items if item["status"] == "done")
    summary = {
        "kind": "batch_summary",
        "total": len(files),
        "done": done,
        "failed": len(files) - done,
        "missing_inputs": missing,
        "total_runtime_sec": round(sum(float(i.get("total_runtime_sec") or 0) for i in items), 3),
        "items": items,
    }
    (out_root / "batch_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({
        "out": str(out_root),
        "total": summary["total"],
        "done": done,
        "failed": summary["failed"],
        "missing_inputs": missing,
        "items": [
            {"name": i["name"], "status": i["status"], **({"error": i["error"]} if i.get("error") else {})}
            for i in items
        ],
    }, indent=2, ensure_ascii=False))
    return 0 if done == len(files) and not missing else 2


def cmd_backends(args) -> int:
    if getattr(args, "download_piano", False):
        from .transcribe import ByteDancePianoBackend

        try:
            path = ByteDancePianoBackend().download()
        except Exception as exc:  # network, disk or digest mismatch
            print(f"Could not download the high-resolution piano checkpoint: {exc}", file=sys.stderr)
            return 2
        print(f"High-resolution piano checkpoint ready: {path}", file=sys.stderr)
    print(json.dumps(backend_status(), indent=2))
    return 0


def _read_mxl_text(path: Path) -> str:
    import zipfile
    import xml.etree.ElementTree as ET

    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        rootfile_path = None
        if "META-INF/container.xml" in names:
            container = ET.fromstring(zf.read("META-INF/container.xml"))
            for el in container.iter():
                if el.tag.split("}")[-1] == "rootfile" and el.get("full-path"):
                    rootfile_path = el.get("full-path")
                    break
        if not rootfile_path:
            candidates = [n for n in names if n.lower().endswith((".musicxml", ".xml")) and not n.startswith("META-INF/")]
            if not candidates:
                raise ValueError("Compressed MusicXML archive contains no score XML entry.")
            rootfile_path = candidates[0]
        return zf.read(rootfile_path).decode("utf-8")


def _load_theory_target(target: str) -> tuple[str, dict | str, Path | None]:
    """Return (format 'score_doc'|'musicxml', payload, in-place writable path or None)."""
    from .score_doc import normalize_score_doc
    from .score_ops import doc_from_score_map

    p = Path(target)
    if not p.exists():
        raise FileNotFoundError(f"Input path does not exist: {p}")
    if p.is_dir():
        doc_p = p / "score_doc.json"
        map_p = p / "score_map.json"
        xml_p = p / "score.musicxml"
        if doc_p.is_file():
            data = json.loads(doc_p.read_text(encoding="utf-8"))
            doc = data.get("score_doc") if isinstance(data, dict) and isinstance(data.get("score_doc"), dict) else data
            return "score_doc", doc, doc_p
        if map_p.is_file():
            smap = json.loads(map_p.read_text(encoding="utf-8"))
            return "score_doc", normalize_score_doc(doc_from_score_map(smap)), doc_p
        if xml_p.is_file():
            return "musicxml", xml_p.read_text(encoding="utf-8"), xml_p
        xmls = sorted(p.glob("*.musicxml")) + sorted(p.glob("*.xml"))
        if xmls:
            return "musicxml", xmls[0].read_text(encoding="utf-8"), xmls[0]
        raise ValueError(f"Folder {p} contains no score_doc.json, score_map.json or MusicXML file.")
    suffix = p.suffix.lower()
    if suffix == ".mxl":
        return "musicxml", _read_mxl_text(p), None
    if suffix in (".musicxml", ".xml"):
        return "musicxml", p.read_text(encoding="utf-8"), p
    if suffix == ".json":
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            if isinstance(data.get("score_doc"), dict):
                return "score_doc", data["score_doc"], p
            if isinstance(data.get("musicxml"), str):
                return "musicxml", data["musicxml"], None
            if data.get("kind") == "score_doc" or isinstance(data.get("parts"), list):
                return "score_doc", data, p
            if isinstance(data.get("written_notes"), list):
                return "score_doc", normalize_score_doc(doc_from_score_map(data)), None
        raise ValueError(f"JSON file {p} does not contain a score_doc object.")
    raise ValueError(f"Unsupported input extension {suffix!r}; expected .json, .musicxml, .xml, .mxl or a job folder.")


def cmd_theory_check(args) -> int:
    """Re-check (and optionally auto-fix) music theory rules on a score or MusicXML file."""
    from .score_doc import ScoreDocError, validate_score_doc
    from .score_xml import doc_to_musicxml
    from .theory_check import (
        TheoryCheckError,
        autofix_musicxml_theory,
        autofix_score_theory,
        check_musicxml_theory,
        check_score_theory,
    )

    try:
        fmt, payload, in_place_path = _load_theory_target(args.target)
    except (OSError, ValueError, json.JSONDecodeError, ScoreImportError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    codes = [c.strip() for c in args.codes.split(",") if c.strip()] if args.codes else None
    categories = [c.strip() for c in args.categories.split(",") if c.strip()] if args.categories else None
    out_path = Path(args.out) if args.out else None

    if out_path and out_path.suffix.lower() == ".mxl":
        print("ERROR: writing compressed .mxl output is not supported; use .musicxml or .json.", file=sys.stderr)
        return 2
    if args.in_place and out_path:
        print("ERROR: use either --out PATH or --in-place, not both.", file=sys.stderr)
        return 2
    if args.in_place and in_place_path is None:
        print("ERROR: this input (e.g. .mxl archive or score_map-only folder without score_doc.json) cannot be updated in place; pass --out PATH.", file=sys.stderr)
        return 2

    try:
        if args.fix:
            if fmt == "score_doc":
                res = autofix_score_theory(payload, codes=codes, categories=categories)
                if not res["contract_valid"]:
                    print(f"ERROR: auto-fix could not produce a valid score_doc: {res['contract_error']}", file=sys.stderr)
                    # Still print the diagnostic report to stdout for inspection.
                    print(json.dumps({**res["report"], "fix": {"changed": False, "changes": [], "contract_error": res["contract_error"]}}, indent=2, ensure_ascii=False))
                    return 2
                fixed_doc = res["score_doc"]
                validate_score_doc(fixed_doc)
                report = res["report"]
                # Re-check after normalizing IDs/ties so report matches what is written.
                report = check_score_theory(fixed_doc, codes=codes, categories=categories)
                write_bytes: bytes
                if out_path and out_path.suffix.lower() in (".musicxml", ".xml"):
                    write_bytes = doc_to_musicxml(fixed_doc).encode("utf-8")
                else:
                    write_bytes = (json.dumps(fixed_doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
                if out_path or args.in_place:
                    dest = out_path if out_path else in_place_path
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(write_bytes)
                    written_to = str(dest)
                else:
                    written_to = None
            else:
                res = autofix_musicxml_theory(payload, codes=codes, categories=categories)
                new_xml = res["musicxml"]
                report = check_musicxml_theory(new_xml, codes=codes, categories=categories)
                written_to = None
                if out_path or args.in_place:
                    dest = out_path if out_path else in_place_path
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(new_xml, encoding="utf-8")
                    written_to = str(dest)
        else:
            report = (
                check_score_theory(payload, codes=codes, categories=categories)
                if fmt == "score_doc"
                else check_musicxml_theory(payload, codes=codes, categories=categories)
            )
            written_to = None

        out = {
            **report,
            "target": str(args.target),
            "input_format": fmt,
            "fixed_applied": bool(args.fix),
            "written_to": written_to,
        }
        print(json.dumps(out, indent=2, ensure_ascii=False))
        if args.strict:
            return 0 if report["clean"] else 1
        return 0 if report["passed"] else 1
    except (TheoryCheckError, ScoreDocError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sscribe", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)

    def add_transcription_args(sp):
        sp.add_argument("--backend", default="basic_pitch", choices=["basic_pitch", "bytedance_piano", "swift_f0", "auto"])
        sp.add_argument("--mode", default="solo_piano", choices=["solo_piano", "indian_melody", "multi_instrument", "other_unvalidated"])
        sp.add_argument("--onset-threshold", type=float, default=0.6)
        sp.add_argument("--frame-threshold", type=float, default=0.75)
        sp.add_argument("--no-refine-offsets", action="store_true", help="Keep Basic Pitch's original piano release times")
        sp.add_argument("--no-detect-octaves", action="store_true", help="Disable Basic Pitch octave-doubling recovery")
        sp.add_argument("--no-detect-pedal", action="store_true", help="Disable acoustic proxy sustain-pedal detection")
        sp.add_argument("--denoise", default="auto", choices=["auto", "on", "off"], help="Noise reduction mode for noisy recordings")
        sp.add_argument("--min-note-ms", type=float, default=58.0)
        sp.add_argument("--pitch-hold-ms", type=float, default=120.0, help="SwiftF0 note-hold penalty in ms (higher = fewer, longer notes)")

    sp = sub.add_parser("run", help="Full pipeline: media -> note events -> timing -> score -> exports")
    sp.add_argument("input")
    sp.add_argument("--out", required=True)
    add_transcription_args(sp)
    _add_settings_args(sp)
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("import", help="Import a MIDI or MusicXML score into a job folder")
    sp.add_argument("input")
    sp.add_argument("--out", required=True)
    _add_settings_args(sp)
    sp.set_defaults(func=cmd_import)

    sp = sub.add_parser("transcribe", help="Phase 1 only: media -> note_events.json + performance.mid")
    sp.add_argument("input")
    sp.add_argument("--out", required=True)
    add_transcription_args(sp)
    sp.set_defaults(func=cmd_transcribe)

    sp = sub.add_parser("notate", help="Phase 2 only: note_events.json -> MusicXML/PDF/MIDI")
    sp.add_argument("events")
    sp.add_argument("--out", required=True)
    sp.add_argument("--beat-grid", default=None)
    _add_settings_args(sp)
    sp.set_defaults(func=cmd_notate)

    sp = sub.add_parser("batch", help="Run the full pipeline over several media files")
    sp.add_argument("inputs", nargs="+", help="Media files and/or folders")
    sp.add_argument("--out", required=True)
    add_transcription_args(sp)
    _add_settings_args(sp)
    sp.set_defaults(func=cmd_batch)

    sp = sub.add_parser("evaluate", help="Evaluate a detection backend on a fixture folder")
    sp.add_argument("dataset")
    sp.add_argument("--out", default=None)
    sp.add_argument("--backend", default="basic_pitch", choices=["basic_pitch", "bytedance_piano", "swift_f0", "auto"])
    sp.add_argument("--onset-threshold", type=float, default=0.6)
    sp.add_argument("--frame-threshold", type=float, default=0.75)
    sp.add_argument("--no-refine-offsets", action="store_true")
    sp.add_argument("--min-note-ms", type=float, default=58.0)
    sp.add_argument("--pitch-hold-ms", type=float, default=120.0)
    sp.add_argument("--min-confidence", type=float, default=0.35)
    sp.add_argument("--no-bleed-filter", action="store_true")
    sp.add_argument("--onset-tol", type=float, default=0.05)
    sp.add_argument("--offset-tol", type=float, default=0.05)
    sp.set_defaults(func=cmd_evaluate)

    sp = sub.add_parser("backends", help="Show transcription backend availability")
    sp.add_argument(
        "--download-piano",
        action="store_true",
        help="Download the high-resolution piano checkpoint (~172 MB) from its public mirror",
    )
    sp.set_defaults(func=cmd_backends)

    sp = sub.add_parser(
        "theory-check",
        help="Re-check musical notation against music theory and notation rules (and optionally safe auto-fix)",
    )
    sp.add_argument("target", help="score_doc .json, job folder, .musicxml/.xml or .mxl file")
    sp.add_argument("--fix", action="store_true", help="Apply safe deterministic theory repairs before reporting")
    sp.add_argument("--out", default=None, help="Write fixed score to PATH (.json or .musicxml) instead of only reporting")
    sp.add_argument("--in-place", action="store_true", help="Overwrite the input score_doc.json / MusicXML file with fixed output")
    sp.add_argument("--strict", action="store_true", help="Exit 0 only when there are zero findings of any severity (warnings/info included)")
    sp.add_argument("--codes", default=None, help="Comma-separated rule codes to check (e.g. pitch.spelling_midi_mismatch,tie.dangling_start)")
    sp.add_argument("--categories", default=None, help="Comma-separated categories to check (e.g. rhythm_grouping,ties)")
    sp.set_defaults(func=cmd_theory_check)

    def cmd_separate(a) -> int:
        from .separate import build_multipart_score_doc, transcribe_multi_instrument

        out_dir = Path(a.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        res = transcribe_multi_instrument(a.input, out_dir / "stems")
        doc = build_multipart_score_doc(res["events_by_stem"], title=Path(a.input).stem)
        (out_dir / "score_doc.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")
        (out_dir / "separation_report.json").write_text(json.dumps({
            "separation": res["separation"], "counts": res["counts"], "warnings": res["warnings"],
        }, indent=2), encoding="utf-8")
        print(json.dumps({"out_dir": str(out_dir), "counts": res["counts"], "separation": res["separation"]["method"], "warnings": res["warnings"]}, indent=2))
        return 0

    def cmd_harmony(a) -> int:
        from .harmony import analyze_harmony

        p = Path(a.target)
        doc_path = (p / "score_doc.json") if p.is_dir() else p
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        if "score_doc" in doc:
            doc = doc["score_doc"]
        rep = analyze_harmony(doc)
        if a.out:
            Path(a.out).write_text(json.dumps(rep, indent=2), encoding="utf-8")
        print(json.dumps(rep, indent=2))
        return 0

    def cmd_indian_analyze(a) -> int:
        from .indian_classical import analyze_indian_classical

        p = Path(a.target)
        smap = json.loads(((p / "score_map.json") if p.is_dir() else p).read_text(encoding="utf-8"))
        f0 = None
        wav_p = None
        if p.is_dir():
            if (p / "f0_contour.json").exists():
                f0 = json.loads((p / "f0_contour.json").read_text(encoding="utf-8"))
            if (p / "analysis.wav").exists():
                wav_p = str(p / "analysis.wav")
        rep = analyze_indian_classical(smap, f0_contour=f0, wav_path=wav_p, sa=a.sa)
        if a.out:
            Path(a.out).write_text(json.dumps(rep, indent=2), encoding="utf-8")
        print(json.dumps(rep, indent=2))
        return 0

    def cmd_validate_real(a) -> int:
        from .validation import run_validation_suite

        rep = run_validation_suite(a.manifest, max_items=a.max_items)
        if a.out:
            Path(a.out).write_text(json.dumps(rep, indent=2), encoding="utf-8")
        print(json.dumps(rep, indent=2))
        return 0

    def cmd_interop(a) -> int:
        from .interop import probe_external_editors, verify_score_interop

        p = Path(a.target)
        doc_path = (p / "score_doc.json") if p.is_dir() else p
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        if "score_doc" in doc:
            doc = doc["score_doc"]
        rep = verify_score_interop(doc, name=p.stem)
        rep["external_editors"] = probe_external_editors()
        if a.out:
            Path(a.out).write_text(json.dumps(rep, indent=2), encoding="utf-8")
        print(json.dumps(rep, indent=2))
        return 0 if rep.get("ok") else 1

    sp = sub.add_parser("separate", help="Separate a recording into stems and build a multi-part score_doc")
    sp.add_argument("input")
    sp.add_argument("--out", required=True)
    sp.set_defaults(func=cmd_separate)

    sp = sub.add_parser("harmony", help="Run extended harmonic, Roman-numeral, cadence, NCT and counterpoint analysis")
    sp.add_argument("target", help="score_doc .json or job folder")
    sp.add_argument("--out", default=None)
    sp.set_defaults(func=cmd_harmony)

    sp = sub.add_parser("indian-analyze", help="Analyze shruti, ornaments (meend/gamaka/andolan/kan), tala and raga candidates")
    sp.add_argument("target", help="score_map .json or job folder")
    sp.add_argument("--sa", default="auto")
    sp.add_argument("--out", default=None)
    sp.set_defaults(func=cmd_indian_analyze)

    sp = sub.add_parser("validate-real", help="Validate transcription against paired .wav+.mid folders or a MAESTRO CSV manifest")
    sp.add_argument("manifest", help="Directory, JSON manifest, or MAESTRO CSV")
    sp.add_argument("--max-items", type=int, default=None)
    sp.add_argument("--out", default=None)
    sp.set_defaults(func=cmd_validate_real)

    sp = sub.add_parser("interop", help="Run MusicXML/MXL/verovio/music21/external-editor interoperability checks")
    sp.add_argument("target", help="score_doc .json or job folder")
    sp.add_argument("--out", default=None)
    sp.set_defaults(func=cmd_interop)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
