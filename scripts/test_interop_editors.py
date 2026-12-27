"""Run ScoreScribe's external notation-editor interoperability matrix.

Verifies all built-in templates across:
- Editor-specific MusicXML 4.0 linter (MuseScore, Dorico, Sibelius, Finale, Flat, Soundslice)
- Native MusicXML round-trip (parse_musicxml_to_score_doc)
- Compressed .mxl ZIP round-trip
- music21 parse & warning check
- Verovio engraving SVG render check
- Optional headless MuseScore CLI conversion (reported honestly as not_installed if absent)

Writes docs/research/interop_report.json and exits 0 only when all required
local engines pass.
"""

from __future__ import annotations

import json
from pathlib import Path

from sc_engine.interop import probe_external_editors, verify_score_interop
from sc_engine.score_ops import list_templates, template_doc


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    templates = list_templates()
    ext = probe_external_editors()
    results = []
    passed = 0
    for tpl in templates:
        tid = tpl["id"]
        doc = template_doc(tid, title=f"Interop {tid}", measures=4)
        # Inject a sustain pedal mark on piano templates to exercise <pedal> round-trip.
        if doc.get("parts") and doc["parts"][0].get("instrument") == "piano":
            doc["parts"][0]["measures"][0].setdefault("pedals", []).append({"beat": 0.0, "type": "start", "staff": 0})
            doc["parts"][0]["measures"][0]["pedals"].append({"beat": 2.0, "type": "stop", "staff": 0})
        res = verify_score_interop(doc, name=tid)
        results.append(res)
        if res["ok"]:
            passed += 1
        print(f"  [{ 'PASS' if res['ok'] else 'FAIL' }] {tid:20s} "
              f"lint_err={res['lint']['errors']} "
              f"rt={res['engines']['sc_musicxml_roundtrip']['ok']} "
              f"mxl={res['engines']['mxl_roundtrip']['ok']} "
              f"m21={res['engines']['music21']['ok']} "
              f"verovio={res['engines']['verovio']['ok']}")

    report = {
        "kind": "interop_report",
        "templates_tested": len(results),
        "templates_passed": passed,
        "external_editors": ext,
        "results": results,
    }
    out_path = root / "docs" / "research" / "interop_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nInterop summary: {passed}/{len(results)} passed. Report: {out_path}")
    print(f"External editors detected: {ext}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
