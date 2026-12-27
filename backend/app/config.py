from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("SC_DATA_DIR", PROJECT_ROOT / "data")).resolve()
JOBS_DIR = DATA_DIR / "jobs"
FRONTEND_DIST = Path(os.environ.get("SC_FRONTEND_DIST") or (PROJECT_ROOT / "frontend" / "dist")).resolve()
MAX_UPLOAD_BYTES = 500 * 1024 * 1024
ALLOWED_EXTENSIONS = {".wav", ".mp3", ".flac", ".m4a", ".ogg", ".mp4", ".mov", ".mkv", ".webm"}
ALLOWED_IMPORT_EXTENSIONS = {".mid", ".midi", ".musicxml", ".xml", ".mxl"}

# Download allowlist: artifact key -> (file name in job dir, media type, download suffix)
ARTIFACTS = {
    "musicxml": ("score.musicxml", "application/vnd.recordare.musicxml+xml", ".musicxml"),
    "pdf": ("score.pdf", "application/pdf", ".pdf"),
    "score_midi": ("score.mid", "audio/midi", "_score.mid"),
    "performance_midi": ("performance.mid", "audio/midi", "_performance.mid"),
    "note_events": ("note_events.json", "application/json", "_events.json"),
    "score_map": ("score_map.json", "application/json", "_score_map.json"),
    "score_doc": ("score_doc.json", "application/json", "_score_doc.json"),
    "beat_grid": ("beat_grid.json", "application/json", "_beat_grid.json"),
    "timing_csv": ("timing.csv", "text/csv", "_timing.csv"),
    "report": ("report.json", "application/json", "_report.json"),
}

STAGE_ORDER = ["extracting", "transcribing", "timing", "engraving", "exporting"]
STAGE_LABELS = {
    "extracting": "Extracting audio",
    "transcribing": "Detecting notes",
    "timing": "Estimating tempo and key",
    "engraving": "Engraving the score",
    "exporting": "Writing exports",
}
STAGE_WEIGHTS = {"extracting": 0.08, "transcribing": 0.54, "timing": 0.08, "engraving": 0.24, "exporting": 0.06}
