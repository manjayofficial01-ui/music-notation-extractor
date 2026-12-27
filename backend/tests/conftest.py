from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# Isolate job storage and make the backend package importable before app import.
_TMP_DATA = tempfile.mkdtemp(prefix="sscribe-test-data-")
os.environ["SC_DATA_DIR"] = _TMP_DATA
BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent
for p in (str(BACKEND_ROOT), str(PROJECT_ROOT / "engine")):
    if p not in sys.path:
        sys.path.insert(0, p)
