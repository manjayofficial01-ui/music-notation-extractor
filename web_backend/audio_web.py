"""Audio decoding for Vercel serverless using soundfile + soxr (no FFmpeg required).

`librosa.load(..., sr=..., mono=True)` in librosa >= 1.0 uses soundfile for WAV/MP3/FLAC/OGG
decoding and `soxr.resample(..., quality="HQ")` for resampling. Using the same two
libraries produces the same mono float32 signal at 22,050 Hz without numba/librosa.
"""

from __future__ import annotations

import io
import math
from pathlib import Path

import numpy as np
import soundfile as sf
import soxr

SUPPORTED_AUDIO_EXTS = {".wav", ".mp3", ".flac", ".ogg"}
# Vercel's default edge request-body ceiling is 4.5 MB; keep multipart overhead safe.
MAX_WEB_UPLOAD_BYTES = int(4.2 * 1024 * 1024)
# Keep CPU time comfortably bounded inside a single serverless invocation.
MAX_WEB_AUDIO_SECONDS = 180.0


class AudioWebError(ValueError):
    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def decode_mono(data: bytes, filename: str) -> tuple[np.ndarray, int]:
    """Decode audio bytes into (mono float32 waveform, sample_rate)."""
    ext = Path(filename or "").suffix.lower()
    if ext not in SUPPORTED_AUDIO_EXTS:
        raise AudioWebError(
            f"Unsupported audio format '{ext or '(none)'}' in the hosted web version. "
            "Supported formats: WAV, MP3, FLAC, OGG. Use the desktop app for video, M4A and larger files.",
            400,
        )
    if len(data) > MAX_WEB_UPLOAD_BYTES:
        raise AudioWebError("File exceeds the 4 MB hosted web upload limit.", 413)
    if not data:
        raise AudioWebError("The uploaded file is empty (0 bytes).")

    try:
        info = sf.info(io.BytesIO(data))
        sr = int(info.samplerate)
        if info.duration > MAX_WEB_AUDIO_SECONDS + 1.0:
            raise AudioWebError(
                f"This clip is {info.duration:.0f} seconds long; the hosted web version analyzes clips up to "
                f"{int(MAX_WEB_AUDIO_SECONDS)} seconds so serverless runs stay fast. Trim a passage or use the desktop app.",
                422,
            )
        audio, sr = sf.read(io.BytesIO(data), dtype="float32", always_2d=True)
    except AudioWebError:
        raise
    except Exception as exc:
        raise AudioWebError(
            f"Could not decode '{Path(filename).name}': {exc}. Please provide a standard PCM WAV, MP3, FLAC or OGG file.",
            422,
        ) from exc

    if audio.shape[0] == 0 or sr <= 0:
        raise AudioWebError("Decoded audio contains no samples.", 422)

    mono = audio.mean(axis=1) if audio.shape[1] > 1 else audio[:, 0]
    mono = np.nan_to_num(np.asarray(mono, dtype=np.float32), nan=0.0, posinf=0.0, neginf=0.0)
    duration = len(mono) / float(sr)
    if duration < 0.25:
        raise AudioWebError("Audio is shorter than 0.25 seconds — please upload a longer musical passage.", 422)
    if duration > MAX_WEB_AUDIO_SECONDS:
        raise AudioWebError(
            f"Audio is {duration:.1f} seconds long; maximum for hosted web transcription is {int(MAX_WEB_AUDIO_SECONDS)} seconds.",
            422,
        )
    peak = float(np.max(np.abs(mono))) if len(mono) else 0.0
    if peak < 1e-5:
        raise AudioWebError("The recording appears to be silent (peak level near zero). Please upload a recording with audible notes.", 422)
    return mono, sr


def resample_mono(y: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    if int(orig_sr) == int(target_sr):
        return np.asarray(y, dtype=np.float32)
    out = soxr.resample(np.asarray(y, dtype=np.float32), int(orig_sr), int(target_sr), quality="HQ")
    return np.asarray(out, dtype=np.float32)


def write_wav_16(path: str | Path, y: np.ndarray, sr: int) -> Path:
    p = Path(path)
    sf.write(str(p), np.asarray(y, dtype=np.float32), int(sr), subtype="PCM_16", format="WAV")
    return p
