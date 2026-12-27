"""Media ingestion: validate, probe, and decode audio/video to PCM WAV.

FFmpeg is located in this order: the SC_FFMPEG environment variable, ``ffmpeg``
on PATH, then the binary bundled with ``imageio-ffmpeg``. The source timeline
is preserved: the decoded WAV starts at the first audio sample of the source,
and playback uses the original file when a browser can decode it.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

AUDIO_EXTENSIONS = {".wav", ".mp3", ".flac", ".m4a", ".ogg"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm"}
SUPPORTED_EXTENSIONS = AUDIO_EXTENSIONS | VIDEO_EXTENSIONS
MAX_UPLOAD_BYTES = 500 * 1024 * 1024  # 500 MB
ANALYSIS_SAMPLE_RATE = 22050
PLAYBACK_SAMPLE_RATE = 44100


class MediaError(ValueError):
    """User-actionable media problem (unsupported type, decode failure, ...)."""


@dataclass
class MediaInfo:
    path: str
    kind: str  # "audio" | "video"
    extension: str
    duration_sec: float | None
    sample_rate: int | None
    channels: int | None
    has_audio: bool
    ffmpeg: str
    container: str | None = None
    probe_note: str | None = None

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "kind": self.kind,
            "extension": self.extension,
            "duration_sec": self.duration_sec,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "has_audio": self.has_audio,
            "container": self.container,
            "probe_note": self.probe_note,
        }


def find_ffmpeg() -> str:
    env = os.environ.get("SC_FFMPEG")
    if env and Path(env).exists():
        return env
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            return exe
    except Exception:  # pragma: no cover - optional dependency
        pass
    raise MediaError(
        "FFmpeg was not found. Install FFmpeg and add it to PATH, set SC_FFMPEG, "
        "or run: pip install imageio-ffmpeg"
    )


def _parse_ffmpeg_info(stderr_text: str) -> dict:
    """Parse duration / stream info from `ffmpeg -i` output."""
    info: dict = {"duration_sec": None, "sample_rate": None, "channels": None, "container": None, "has_audio": False, "has_video": False}
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr_text)
    if m:
        h, mi, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
        info["duration_sec"] = round(h * 3600 + mi * 60 + s, 3)
    if re.search(r"Stream #\d+:\d+.*: Audio:", stderr_text):
        info["has_audio"] = True
    if re.search(r"Stream #\d+:\d+.*: Video:", stderr_text):
        info["has_video"] = True
    m = re.search(r"Audio:.*?(\d+) Hz,\s*([a-z0-9.()]+(?:\([a-z0-9.]+\))?)", stderr_text)
    if m:
        info["sample_rate"] = int(m.group(1))
    m = re.search(r"Audio:.*?(mono|stereo|5\.1|7\.1|quad)", stderr_text)
    if m:
        ch = m.group(1)
        info["channels"] = {"mono": 1, "stereo": 2, "quad": 4, "5.1": 6, "7.1": 8}.get(ch)
    m = re.search(r"Input #0,\s*([^,]+),\s*from", stderr_text)
    if m:
        info["container"] = m.group(1).strip()
    return info


def probe_media(path: str | Path) -> MediaInfo:
    path = Path(path)
    if not path.exists():
        raise MediaError(f"File not found: {path}")
    ext = path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise MediaError(
            f"Unsupported file type '{ext or '(none)'}'. Supported: "
            + ", ".join(sorted(e.lstrip('.') for e in SUPPORTED_EXTENSIONS))
        )
    if path.stat().st_size == 0:
        raise MediaError("The file is empty (0 bytes).")
    ffmpeg = find_ffmpeg()
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
    except Exception as exc:
        raise MediaError(f"Could not run FFmpeg: {exc}") from exc
    parsed = _parse_ffmpeg_info(proc.stderr or "")
    if not parsed["has_audio"]:
        note = "No audio stream found in this file."
        if ext in VIDEO_EXTENSIONS and parsed["has_video"]:
            note = "The video has no audio stream to transcribe."
        raise MediaError(note)
    kind = "video" if ext in VIDEO_EXTENSIONS else "audio"
    return MediaInfo(
        path=str(path),
        kind=kind,
        extension=ext.lstrip("."),
        duration_sec=parsed["duration_sec"],
        sample_rate=parsed["sample_rate"],
        channels=parsed["channels"],
        has_audio=True,
        ffmpeg=ffmpeg,
        container=parsed["container"],
    )


def extract_audio(src: str | Path, dst: str | Path, sample_rate: int = ANALYSIS_SAMPLE_RATE, channels: int = 1) -> str:
    """Decode any supported media to uncompressed PCM WAV with FFmpeg.

    The full source timeline is kept (no trimming), so note times map directly
    back to the original recording.
    """
    info = probe_media(src)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = find_ffmpeg()
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(src),
        "-vn", "-acodec", "pcm_s16le", "-ar", str(sample_rate), "-ac", str(channels),
        str(dst),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    if proc.returncode != 0 or not dst.exists() or dst.stat().st_size == 0:
        detail = (proc.stderr or "unknown decode error").strip().splitlines()[-1] if (proc.stderr or "").strip() else "unknown decode error"
        raise MediaError(f"Audio extraction failed for {Path(src).name}: {detail}")
    if info.duration_sec is not None:
        # Sanity check: decoded duration should match the source within tolerance.
        out_info = probe_media(dst)
        if out_info.duration_sec is not None and abs(out_info.duration_sec - info.duration_sec) > 2.0:
            raise MediaError(
                f"Decoded audio duration ({out_info.duration_sec:.1f}s) differs from source "
                f"({info.duration_sec:.1f}s); the file may be corrupted."
            )
    return str(dst)


def browser_playable(path: str | Path) -> bool:
    """True when a browser can play the original file directly."""
    ext = Path(path).suffix.lower()
    return ext in {".wav", ".mp3", ".m4a", ".mp4", ".mov", ".webm", ".ogg"}
