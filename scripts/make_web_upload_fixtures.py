#!/usr/bin/env python3
"""Regenerate the tiny container fixtures used by ``frontend/src/lib/audioContainerInfo.test.ts``.

Each file is a 0.12-second 440 Hz tone produced by the project's FFmpeg in a
different container / sample rate, so the header parser is tested against real
encoder output rather than hand-built bytes.

Usage:
    python scripts/make_web_upload_fixtures.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "engine"))

from sc_engine.media import find_ffmpeg  # noqa: E402

OUT = REPO_ROOT / "frontend" / "src" / "lib" / "__fixtures__" / "upload"
TONE = "sine=frequency=440:sample_rate=48000:duration=0.12"
VIDEO = "testsrc=size=64x64:rate=5:duration=0.12"

# (file name, output arguments, input arguments before the tone / video)
CASES = [
    ("tone_48k_pcm.wav", ["-c:a", "pcm_s16le"], ["-ac", "2"]),
    ("tone_22050_pcm.wav", ["-c:a", "pcm_s16le", "-ar", "22050"], ["-ac", "1"]),
    ("tone_96k_float.wav", ["-c:a", "pcm_f32le", "-ar", "96000"], ["-ac", "2"]),
    ("tone_96k.flac", ["-c:a", "flac", "-ar", "96000"], ["-ac", "2"]),
    ("tone_44100_vorbis.ogg", ["-c:a", "libvorbis", "-ar", "44100", "-q:a", "3"], ["-ac", "2"]),
    ("tone_48000_opus.ogg", ["-c:a", "libopus", "-ar", "48000"], ["-ac", "1"]),
    ("tone_44100_mp3.mp3", ["-c:a", "libmp3lame", "-ar", "44100", "-b:a", "128k"], ["-ac", "2"]),
    ("tone_22050_mp3.mp3", ["-c:a", "libmp3lame", "-ar", "22050", "-b:a", "64k"], ["-ac", "1"]),
    ("tone_32000_mp3_id3.mp3", ["-c:a", "libmp3lame", "-ar", "32000", "-b:a", "96k", "-write_id3v2", "1", "-id3v2_version", "3",
                                "-metadata", "title=header fixture"], ["-ac", "2"]),
    ("tone_48000_aac.m4a", ["-c:a", "aac", "-ar", "48000", "-b:a", "96k"], ["-ac", "2"]),
    ("video_then_tone_44100_aac.mp4", ["-c:v", "libx264", "-c:a", "aac", "-ar", "44100", "-b:a", "96k", "-shortest"], ["-ac", "2"]),
    ("video_then_tone_48000_aac.mov", ["-c:v", "libx264", "-c:a", "aac", "-ar", "48000", "-b:a", "96k", "-shortest"], ["-ac", "2"]),
    ("tone_48000_opus.webm", ["-c:a", "libopus", "-ar", "48000"], ["-ac", "1"]),
    ("video_then_tone_48000_pcm.mkv", ["-c:v", "libx264", "-c:a", "pcm_s16le", "-shortest"], ["-ac", "2"]),
    ("video_then_tone_44100_vorbis.mkv", ["-c:v", "libx264", "-c:a", "libvorbis", "-ar", "44100", "-q:a", "3", "-shortest"], ["-ac", "2"]),
]


def main() -> int:
    ffmpeg = find_ffmpeg()
    OUT.mkdir(parents=True, exist_ok=True)
    for name, out_args, tone_args in CASES:
        has_video = name.startswith("video_")
        inputs = ["-f", "lavfi", "-i", VIDEO] if has_video else []
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *inputs,
               "-f", "lavfi", "-i", TONE, *tone_args, *out_args, str(OUT / name)]
        subprocess.run(cmd, check=True)
        print(f"{name:40s} {(OUT / name).stat().st_size:6d} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
