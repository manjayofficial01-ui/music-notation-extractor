"""End-to-end parity check: local job API vs. the hosted (Vercel) app on the same inputs.

Both real entrypoints run in one process:

* local  — ``backend/app/main.py`` with its on-disk job manager (FFmpeg decode,
  TensorFlow Basic Pitch, librosa timing, music21 notation), driven exactly like
  the desktop UI drives it;
* hosted — the root ``app.py`` (the same FFmpeg, ONNX Basic Pitch, the NumPy port
  of librosa timing, the same ``run_pipeline`` / ``import_score_file``), driven
  exactly like ``frontend/src/webApi.ts`` drives it.

For audio fixtures (``--mode transcribe``, the default) each file's ground truth
scores both pipelines, and everything the UI can load is diffed between the two:
score document, score map, timeline, beat grid, note events, the MusicXML the
sheet is drawn from, both MIDI files, the PDF, the engraved pages, the theory
and warning views and the job's own report and settings. ``--mode import`` does
the same for MIDI / MusicXML / MXL files. Requires the local development
environment (``.venv`` with both stacks); run:

    .venv/Scripts/python.exe scripts/test_web_parity.py [--mode transcribe|import|all] [--only NAME] [--json OUT]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import os
import re
import sys
import tempfile
import time
import warnings
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "engine"), str(ROOT / "backend")):
    if p not in sys.path:
        sys.path.insert(0, p)
os.environ.setdefault("SC_DATA_DIR", tempfile.mkdtemp(prefix="mne-parity-data-"))
warnings.filterwarnings("ignore")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app as local_app  # noqa: E402  (backend/app package)

from sc_engine.evaluation import match_notes  # noqa: E402


def _load_hosted_app():
    """The root app.py shares its module name with the backend ``app`` package."""
    spec = importlib.util.spec_from_file_location("mne_vercel_app", ROOT / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module.app


VOLATILE = ("edited_utc", "created_utc", "updated_utc", "runtime_sec", "total_runtime_sec", "timings_sec", "stages", "python", "checked_utc")

# Values that legitimately differ between the two runtimes: the model's float
# amplitude (TensorFlow vs ONNX Runtime on the same weights). They never change a
# musical decision; a drift beyond these tolerances is reported as a real difference.
NUMERIC_TOLERANCE = {
    "confidence": 0.05,          # Basic Pitch amplitude, TF vs ONNX
    "key_confidence": 0.05,
    "raw_correlation": 0.05,
    "score": 0.05,               # key/meter candidate scores
    "correlation": 0.05,
    "pulse_times": 0.002,        # seconds; beat phase is frame-quantised
    "start_sec": 0.002,
    "end_sec": 0.002,
}

VIEW_KEYS = ("score_doc", "score_map", "timeline", "engraving_style", "preflight", "warnings", "score_warnings", "theory")
JOB_KEYS = ("title", "settings", "config", "artifacts", "report", "source_kind")


def _strip_volatile(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _strip_volatile(v) for k, v in value.items() if k not in VOLATILE and k != "job_id"}
    if isinstance(value, list):
        return [_strip_volatile(v) for v in value]
    return value


def _diff(a: Any, b: Any, path: str = "", out: list[str] | None = None, limit: int = 12, drift: list[str] | None = None) -> list[str]:
    """Differences between two JSON structures (``out``); tolerated numeric drift goes to ``drift``."""
    if out is None:
        out = []
    if len(out) >= limit:
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append(f"{path}.{k}: only in {'local' if k in a else 'hosted'}")
            else:
                _diff(a[k], b[k], f"{path}.{k}", out, limit, drift)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: length {len(a)} vs {len(b)}")
        for i, (x, y) in enumerate(zip(a, b)):
            _diff(x, y, f"{path}[{i}]", out, limit, drift)
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        leaf = path.rsplit(".", 1)[-1].split("[")[0]
        tol = NUMERIC_TOLERANCE.get(leaf)
        if abs(a - b) > 1e-9:
            if tol is not None and abs(a - b) <= tol:
                if drift is not None:
                    drift.append(f"{path}: {a} vs {b}")
            else:
                out.append(f"{path}: {a} vs {b}")
    elif a != b:
        out.append(f"{path}: {_short(a)} vs {_short(b)}")
    return out


def _short(value: Any, width: int = 60) -> str:
    text = repr(value)
    return text if len(text) <= width else text[:width] + f"… ({len(value)} items)"


def _f1(ref: list[dict], est: list[dict]) -> dict:
    s = match_notes(ref, est).summary()
    return {"pitch_onset_f1": s["pitch_onset"]["f1"], "onset_offset_f1": s["onset_offset"]["f1"],
            "tp": s["counts"]["tp"], "fp": s["counts"]["fp"], "fn": s["counts"]["fn"]}


# ---- what the two UIs can load for one finished job --------------------------------


_PDF_OBJ = re.compile(rb"(\d+)\s+0\s+obj(.*?)endobj", re.S)
_PDF_STREAM = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
_PDF_FONT_REF = re.compile(rb"/(F\d+)\s+(\d+)\s+0\s+R")
_PDF_CONTENTS = re.compile(rb"/Contents\s*(?:\[(.*?)\]|(\d+)\s+0\s+R)", re.S)


def _pdf_pages(data: bytes) -> list[bytes]:
    """Decompressed page content streams, with font resources resolved to their base fonts.

    PDF bytes are not comparable (timestamps, object order, font numbering), but
    the drawing operators of each page are the rendered result itself."""
    import zlib

    objects = {int(m.group(1)): m.group(2) for m in _PDF_OBJ.finditer(data)}
    streams: dict[int, bytes] = {}
    for num, body in objects.items():
        found = _PDF_STREAM.search(body)
        if found and b"FlateDecode" in body:
            try:
                streams[num] = zlib.decompress(found.group(1))
            except Exception:  # noqa: BLE001 - leave unusual encodings as they are
                streams[num] = found.group(1)
    base_fonts = {num: m.group(1) for num, body in objects.items()
                  if b"/Font" in body for m in [re.search(rb"/BaseFont\s*/([^\s/\]]+)", body)] if m}
    pages = []
    for num in sorted(objects):
        body = objects[num]
        if not re.search(rb"/Type\s*/Page\b[^s]", body):
            continue
        resources = body
        res_ref = re.search(rb"/Resources\s+(\d+)\s+0\s+R", body)
        if res_ref:
            resources = objects.get(int(res_ref.group(1)), body)
        fonts = {name: base_fonts.get(int(ref), name) for name, ref in _PDF_FONT_REF.findall(resources)}
        found = _PDF_CONTENTS.search(body)
        ids = [int(x) for x in re.findall(rb"(\d+)\s+0\s+R", found.group(1) or found.group(2) or b"")] if found else []
        stream = b"\n".join(streams.get(i, b"") for i in ids)
        pages.append(re.sub(rb"/F\d+", lambda m: b"/" + fonts.get(m.group(0)[1:], m.group(0)[1:]), stream))
    return pages


def _pdf_fingerprint(data: bytes | None) -> dict[str, Any]:
    if not data or data[:5] != b"%PDF-":
        return {"ok": bool(data)}
    return {"ok": True, "pages": [hashlib.sha1(page).hexdigest() for page in _pdf_pages(data)]}


def _fingerprints(files: dict[str, bytes | None]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, data in files.items():
        if name == "pdf":
            out["pdf"] = _pdf_fingerprint(data)
        elif data is None:
            out[name] = None
        else:
            out[name] = hashlib.sha1(data).hexdigest()
    return out


# music21 gives every part a random id and Verovio every element a random id;
# both change from one build or render to the next on the same machine.
_M21_PART_ID = re.compile(r'id="P[0-9a-f]{32}"')
_SVG_ROOT_ID = re.compile(r'<svg\b[^>]*?\bid="([A-Za-z0-9]+)"')
_SVG_REF = re.compile(r'(id="|xlink:href="#)([A-Za-z][A-Za-z0-9_-]*)(")')
_SVG_CLASS = re.compile(r'class="([^"]*)"')
# Verovio's random element ids: 6-8 base-36 characters with a digit inside. Real class
# names are words (systemMilestoneEnd, pageMilestone, tie, ...), so this tells them apart.
_SVG_RANDOM_ID = re.compile(r"[a-z][a-z0-9]{5,7}")


def _normalize_svg_ids(pages: list[str]) -> list[str]:
    """Remove Verovio's random ids: the document id (repeated in its CSS and milestone
    classes) and every element id, the latter by order of first appearance.

    The map is shared across the pages of one document, because the end milestones
    of the last page can name elements that started on an earlier page."""
    order: dict[str, str] = {}

    def mapped(token: str) -> str:
        if token in order:
            return order[token]
        if _SVG_RANDOM_ID.fullmatch(token) and any(ch.isdigit() for ch in token):
            order.setdefault(token, f"ID{len(order)}")
            return order[token]
        return token

    out = []
    for svg in pages:
        root = _SVG_ROOT_ID.search(svg)
        if root:
            svg = svg.replace(root.group(1), "ROOTID")
        for found in re.finditer(r'\bid="([A-Za-z][A-Za-z0-9_-]*)"', svg):
            order.setdefault(found.group(1), f"ID{len(order)}")

        def rename(match: re.Match[str]) -> str:
            return f"{match.group(1)}{order.get(match.group(2), match.group(2))}{match.group(3)}"

        # Milestone ends and ties name other elements inside their class attribute
        # ("systemMilestoneEnd x1abc", "tie id-x1abc spanning").
        def rename_class(match: re.Match[str]) -> str:
            tokens = []
            for token in match.group(1).split():
                prefix, _, target = token.partition("-")
                tokens.append(prefix + "-" + mapped(target) if target and _ in token else mapped(token))
            return 'class="' + " ".join(tokens) + '"'

        out.append(_SVG_CLASS.sub(rename_class, _SVG_REF.sub(rename, svg)))
    return out


def _engraved_view(payload: dict[str, Any]) -> dict[str, Any]:
    """Engraved pages without Verovio's random per-render element ids."""
    pages = _normalize_svg_ids(list(payload.get("pages") or []))
    return {
        **{k: payload.get(k) for k in ("page_count", "page_size", "orientation", "engraving_style", "preflight")},
        "pages": pages,
    }


def _lf(data: bytes | str | None) -> str | None:
    """Text as the server reads it: the desktop job dir holds CRLF files on Windows, LF on Linux."""
    if data is None:
        return None
    text = data.decode("utf-8") if isinstance(data, bytes) else data
    return text.replace("\r\n", "\n")


def _musicxml_text(data: bytes | str | None) -> str | None:
    """MusicXML with line endings and music21's random part id normalized."""
    text = _lf(data)
    return None if text is None else _M21_PART_ID.sub('id="PARTID"', text)


def _local_job(client: TestClient, job_id: str) -> dict[str, Any]:
    job = client.get(f"/api/jobs/{job_id}").json()
    score = client.get(f"/api/jobs/{job_id}/score").json()

    def get(kind: str) -> bytes | None:
        resp = client.get(f"/api/jobs/{job_id}/files/{kind}")
        return resp.content if resp.status_code == 200 else None

    return {
        "job": {k: job.get(k) for k in JOB_KEYS},
        "view": {k: score.get(k) for k in VIEW_KEYS},
        "events_doc": client.get(f"/api/jobs/{job_id}/events").json(),
        "beat_grid": json.loads(get("beat_grid")),
        "musicxml": _musicxml_text(get("musicxml")),
        "files": _fingerprints({"score_midi": get("score_midi"), "performance_midi": get("performance_midi"),
                                "timing_csv": (_lf(get("timing_csv")).encode("utf-8") if get("timing_csv") is not None else None),
                                "pdf": get("pdf")}),
        "engraved": _engraved_view(client.get(f"/api/jobs/{job_id}/engraved").json()),
    }


def _hosted_job(client: TestClient, bundle: dict[str, Any], source_kind: str | None) -> dict[str, Any]:
    def b64(key: str) -> bytes | None:
        return base64.b64decode(bundle[key]) if bundle.get(key) else None

    engraved = client.post("/api/compute/engraved", json={"score_doc": bundle["score_doc"]}).json()
    # The client prints the MusicXML it was handed when that is the pipeline's own file.
    pdf_payload: dict[str, Any] = {"score_doc": bundle["score_doc"]}
    if bundle.get("musicxml_source") == "pipeline":
        pdf_payload["musicxml"] = bundle["musicxml"]
    resp = client.post("/api/compute/pdf", json=pdf_payload)
    return {
        "job": {
            "title": bundle["score_doc"]["title"],
            "settings": bundle["settings"],
            "config": bundle.get("config") or bundle["report"].get("config") or {},
            "artifacts": bundle["report"].get("artifacts"),
            "report": bundle["report"],
            "source_kind": source_kind,
        },
        "view": {k: bundle.get(k) for k in VIEW_KEYS},
        "events_doc": bundle["events_doc"],
        "beat_grid": bundle["beat_grid"],
        "musicxml": _musicxml_text(bundle["musicxml"]),
        "files": _fingerprints({"score_midi": b64("score_midi_b64"), "performance_midi": b64("performance_midi_b64"),
                                "timing_csv": (_lf(bundle["timing_csv"]).encode("utf-8") if bundle.get("timing_csv") else None),
                                "pdf": resp.content if resp.status_code == 200 else None}),
        "engraved": _engraved_view(engraved),
    }


def compare(loc: dict[str, Any], web: dict[str, Any], *, with_events: bool = True) -> tuple[dict[str, list[str]], int]:
    """Diff everything the UI loads; returns (differences, tolerated numeric drifts)."""
    drift: dict[str, list[str]] = {}
    parts = {
        "score_map": (_strip_volatile(loc["view"]["score_map"]), _strip_volatile(web["view"]["score_map"])),
        "score_doc": (_strip_volatile(loc["view"]["score_doc"]), _strip_volatile(web["view"]["score_doc"])),
        "timeline": (_strip_volatile(loc["view"]["timeline"]), _strip_volatile(web["view"]["timeline"])),
        "theory": (_strip_volatile(loc["view"]["theory"]), _strip_volatile(web["view"]["theory"])),
        "warnings": (loc["view"]["warnings"], web["view"]["warnings"]),
        "score_warnings": (_strip_volatile(loc["view"]["score_warnings"]), _strip_volatile(web["view"]["score_warnings"])),
        "engraving_style": (loc["view"]["engraving_style"], web["view"]["engraving_style"]),
        "preflight": (_strip_volatile(loc["view"]["preflight"]), _strip_volatile(web["view"]["preflight"])),
        "beat_grid": (loc["beat_grid"], web["beat_grid"]),
        "job.settings": (loc["job"]["settings"], web["job"]["settings"]),
        "job.config": (loc["job"]["config"], web["job"]["config"]),
        "job.artifacts": (loc["job"]["artifacts"], web["job"]["artifacts"]),
        "job.report": (_strip_volatile(loc["job"]["report"]), _strip_volatile(web["job"]["report"])),
        "musicxml": (loc["musicxml"], web["musicxml"]),
        "files": (loc["files"], web["files"]),
        "engraved": (_strip_volatile(loc["engraved"]), _strip_volatile(web["engraved"])),
    }
    if with_events:
        parts["events"] = (loc["events_doc"]["events"], web["events_doc"]["events"])
    return {name: _diff(a, b, drift=drift.setdefault(name, [])) for name, (a, b) in parts.items()}, sum(len(v) for v in drift.values())


# ---- audio fixtures -----------------------------------------------------------------


def run_local(client: TestClient, wav: Path, form: dict[str, str]) -> dict[str, Any]:
    with wav.open("rb") as fh:
        resp = client.post("/api/jobs", files={"file": (wav.name, fh, "audio/wav")}, data=form)
    resp.raise_for_status()
    job_id = resp.json()["id"]
    deadline = time.time() + 600
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("done", "error", "cancelled"):
            break
        time.sleep(0.25)
    if job["status"] != "done":
        raise RuntimeError(f"local job failed: {job.get('error')}")
    return _local_job(client, job_id)


def run_hosted(client: TestClient, wav: Path, form: dict[str, str]) -> dict[str, Any]:
    with wav.open("rb") as fh:
        resp = client.post("/api/compute/transcribe", files={"file": (wav.name, fh, "audio/wav")}, data=form)
    if resp.status_code != 200:
        raise RuntimeError(f"hosted transcribe failed ({resp.status_code}): {resp.text[:300]}")
    return _hosted_job(client, resp.json(), None)


# ---- score import fixtures ------------------------------------------------------------


def _import_fixtures(tmp: Path, extra_dir: Path | None) -> list[Path]:
    """Score files built from the engine's own templates plus a hand-written music21 score.

    Deterministic, so the import check does not depend on files left by earlier jobs.
    ``extra_dir`` adds ``score.musicxml`` / ``score.mid`` / ``performance.mid`` from
    finished local jobs when present."""
    from music21 import chord, converter, key, meter, note, stream, tempo

    from sc_engine.export import write_performance_midi
    from sc_engine.score_doc import events_from_doc, write_score_doc_midi
    from sc_engine.score_ops import template_doc
    from sc_engine.score_xml import doc_to_musicxml
    from sc_engine.schema import NoteEvent

    tmp.mkdir(parents=True, exist_ok=True)
    for template_id in ("piano_sketch", "satb_choir", "string_quartet", "rock_band", "practice_scales", "meter_study", "lead_sheet"):
        doc = template_doc(template_id)
        (tmp / f"{template_id}.musicxml").write_text(doc_to_musicxml(doc), encoding="utf-8")
        write_score_doc_midi(doc, tmp / f"{template_id}.mid")
        events = [NoteEvent.from_dict(e) for e in events_from_doc(doc, source="import")]
        write_performance_midi(events, tmp / f"{template_id}_performance.mid", bpm=96.0)

    score = stream.Score()
    part = stream.Part()
    measure = stream.Measure(number=1)
    measure.insert(0, meter.TimeSignature("3/4"))
    measure.insert(0, tempo.MetronomeMark(number=90))
    measure.insert(0, key.Key("G"))
    measure.append(note.Note("G4", quarterLength=1))
    measure.append(chord.Chord(["B4", "D5"], quarterLength=2))
    part.append(measure)
    second = stream.Measure(number=2)
    second.append(note.Note("E5", quarterLength=1.5))
    second.append(note.Note("D5", quarterLength=0.5))
    second.append(note.Note("B4", quarterLength=1))
    part.append(second)
    score.append(part)
    score.write("musicxml", fp=str(tmp / "hand_written.musicxml"))
    score.write("midi", fp=str(tmp / "hand_written.mid"))
    score.write("mxl", fp=str(tmp / "hand_written.mxl"))

    files = sorted(p for p in tmp.iterdir() if p.suffix in {".mid", ".musicxml", ".mxl"})
    if extra_dir and extra_dir.is_dir():
        for job_dir in sorted(extra_dir.iterdir()):
            files += [job_dir / n for n in ("score.musicxml", "score.mid", "performance.mid") if (job_dir / n).exists()]
    return files


def run_local_import(client: TestClient, path: Path) -> dict[str, Any]:
    with path.open("rb") as fh:
        resp = client.post("/api/jobs/import", files={"file": (path.name, fh, "application/octet-stream")})
    if resp.status_code != 201:
        raise RuntimeError(f"local import failed ({resp.status_code}): {resp.text[:300]}")
    return _local_job(client, resp.json()["id"])


def run_hosted_import(client: TestClient, path: Path) -> dict[str, Any]:
    with path.open("rb") as fh:
        resp = client.post("/api/compute/import", files={"file": (path.name, fh, "application/octet-stream")})
    if resp.status_code != 200:
        raise RuntimeError(f"hosted import failed ({resp.status_code}): {resp.text[:300]}")
    return _hosted_job(client, resp.json(), "import")


# ---- reporting ------------------------------------------------------------------------


def _report_row(name: str, loc: dict[str, Any], web: dict[str, Any], *, with_events: bool, t_local: float, t_hosted: float) -> dict[str, Any]:
    diffs, n_drift = compare(loc, web, with_events=with_events)
    parity = all(not d for d in diffs.values())
    sm_l, sm_w = loc["view"]["score_map"], web["view"]["score_map"]
    return {
        "fixture": name, "parity": parity, "numeric_drift": n_drift,
        "local": {"bpm": sm_l["bpm"], "meter": sm_l["meter"], "key": sm_l["key"], "measures": len(sm_l["measures"]),
                  "written": len(sm_l["written_notes"]), "chords": len(sm_l.get("chord_symbols") or [])},
        "hosted": {"bpm": sm_w["bpm"], "meter": sm_w["meter"], "key": sm_w["key"], "measures": len(sm_w["measures"]),
                   "written": len(sm_w["written_notes"]), "chords": len(sm_w.get("chord_symbols") or [])},
        "sec": {"local": round(t_local, 1), "hosted": round(t_hosted, 1)},
        "diffs": diffs,
    }


def _print_row(row: dict[str, Any]) -> None:
    print(f"\n== {row['fixture']}")
    for name in ("local", "hosted"):
        r = row[name]
        print(f"  {name:6s}: bpm={r['bpm']} meter={r['meter']} key={r['key']} measures={r['measures']} written={r['written']} "
              f"chords={r['chords']}  ({row['sec'][name]} s)")
    verdict = "identical" if (row["parity"] and not row["numeric_drift"]) else (
        "identical (runtime numeric drift only)" if row["parity"] else "DIFFERENT")
    print(f"  PARITY: {verdict}" + (f"  drift: {row['numeric_drift']} values" if row["numeric_drift"] else ""))
    for key, d in row["diffs"].items():
        if d:
            print(f"    ! {key}: {d[0]}" + (f"  (+{len(d) - 1} more)" if len(d) > 1 else ""))


def _summary(rows: list[dict[str, Any]], what: str) -> bool:
    same = sum(r["parity"] for r in rows)
    exact = sum(r["parity"] and not r["numeric_drift"] for r in rows)
    print(f"\n{same}/{len(rows)} {what} produce the same result on local and hosted ({exact} bit-identical, "
          f"{same - exact} identical apart from TF/ONNX numeric drift)")
    return same == len(rows)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("transcribe", "import", "all"), default="transcribe")
    ap.add_argument("--only", default=None, help="substring filter on fixture names")
    ap.add_argument("--json", default=None, help="write the full report to this path")
    ap.add_argument("--datasets", default="eval,dev,acoustic-sim,indian")
    ap.add_argument("--import-dir", default=str(ROOT / "data" / "jobs"),
                    help="finished local jobs whose score files are imported too (default: data/jobs)")
    args = ap.parse_args()

    hosted_app = _load_hosted_app()
    ok = True
    report: dict[str, list[dict[str, Any]]] = {}
    with TestClient(local_app, base_url="http://127.0.0.1:8000") as local, TestClient(hosted_app) as hosted:
        if args.mode in ("transcribe", "all"):
            rows: list[dict[str, Any]] = []
            for ds in args.datasets.split(","):
                for wav in sorted((ROOT / "engine" / "fixtures" / ds).glob("*.wav")):
                    if args.only and args.only not in wav.name:
                        continue
                    mode = "indian_melody" if ds == "indian" else "solo_piano"
                    # The same multipart the upload panel sends (App.tsx handleUpload).
                    form = {
                        "mode": mode,
                        "backend": "swift_f0" if mode == "indian_melody" else "basic_pitch",
                        "refine_offsets": "true",
                        "min_confidence": "0.35", "grid": "16", "triplets": "false",
                    }
                    t0 = time.perf_counter()
                    loc = run_local(local, wav, form)
                    t_local = time.perf_counter() - t0
                    t0 = time.perf_counter()
                    web = run_hosted(hosted, wav, form)
                    t_hosted = time.perf_counter() - t0
                    row = _report_row(f"{ds}/{wav.stem}", loc, web, with_events=True, t_local=t_local, t_hosted=t_hosted)
                    rows.append(row)
                    _print_row(row)
            report["transcribe"] = rows
            ok &= _summary(rows, "audio fixtures")

        if args.mode in ("import", "all"):
            rows = []
            with tempfile.TemporaryDirectory(prefix="mne-parity-import-") as td:
                for path in _import_fixtures(Path(td) / "scores", Path(args.import_dir)):
                    if args.only and args.only not in path.name:
                        continue
                    t0 = time.perf_counter()
                    loc = run_local_import(local, path)
                    t_local = time.perf_counter() - t0
                    t0 = time.perf_counter()
                    web = run_hosted_import(hosted, path)
                    t_hosted = time.perf_counter() - t0
                    row = _report_row(f"import/{path.parent.name}/{path.name}", loc, web, with_events=True, t_local=t_local, t_hosted=t_hosted)
                    rows.append(row)
                    _print_row(row)
            report["import"] = rows
            ok &= _summary(rows, "imported score files")

    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
