"""Audio decoding for the hosted pipeline: the same FFmpeg path as the local one.

``sc_engine.media.extract_audio`` (FFmpeg -> 22.05 kHz mono PCM_16 WAV) is what
the desktop/server pipeline writes as ``analysis.wav``. Running the exact same
decode here makes the hosted analysis signal bit-identical to the local one —
the isolation experiment in ``scripts/test_web_parity.py`` showed that the
resampler (not the model runtime) is the only source of note-level drift — and
it accepts every format FFmpeg knows (WAV, MP3, FLAC, M4A, OGG, MP4, MOV, MKV,
WebM), the same list as the local server.

FFmpeg comes from the static binary bundled with ``imageio-ffmpeg`` (no shared
library dependencies, ~80 MB). If it cannot run, decoding falls back to
soundfile + soxr (WAV, MP3, FLAC, OGG only), which is accurate but not
bit-identical to the desktop pipeline.
"""

from __future__ import annotations

import io
import re
from pathlib import Path

import numpy as np
import soundfile as sf
import soxr

from sc_engine.media import MediaError, MediaInfo, extract_audio, probe_media

# Same set as sc_engine.media.SUPPORTED_EXTENSIONS when FFmpeg is available.
SUPPORTED_AUDIO_EXTS = {".wav", ".mp3", ".flac", ".m4a", ".ogg", ".mp4", ".mov", ".mkv", ".webm"}
_FALLBACK_AUDIO_EXTS = {".wav", ".mp3", ".flac", ".ogg"}
# Vercel's default edge request-body ceiling is 4.5 MB; keep multipart overhead safe.
MAX_WEB_UPLOAD_BYTES = int(4.2 * 1024 * 1024)
# Analysis-window bound for one hosted transcription pass. Chosen so the whole
# run (download + FFmpeg decode + ONNX Basic Pitch + timing analysis) fits
# comfortably inside the function's maxDuration; measured with
# scripts/test_web_parity-style runs on reference hardware.
MAX_WEB_AUDIO_SECONDS = 600.0
# Streaming-download cap for the remote-source transcription path
# (POST /api/compute/transcribe-remote). The browser uploads the original
# audio/video file to Anna storage, and this endpoint fetches it by URL, so
# Vercel's request-body limit never applies to the media itself.
MAX_REMOTE_SOURCE_BYTES = 600 * 1024 * 1024


class AudioWebError(ValueError):
    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def safe_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", Path(name or "input").name).strip(" .")
    return cleaned[:120] or "input"


_FFMPEG_OK: bool | None = None


def ffmpeg_available() -> bool:
    """True when the bundled FFmpeg is present, executable and actually runs.

    The result is cached per instance: a static binary that cannot execute (for
    example a lost executable bit on a read-only filesystem) switches the hosted
    app to the soundfile + soxr fallback instead of failing every upload."""
    global _FFMPEG_OK
    if _FFMPEG_OK is not None:
        return _FFMPEG_OK
    _FFMPEG_OK = _probe_ffmpeg()
    return _FFMPEG_OK


def _bundled_ffmpeg() -> str | None:
    """Path of the static FFmpeg shipped with imageio-ffmpeg, when it is installed."""
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None
    return exe if exe and Path(exe).is_file() else None


def _probe_ffmpeg() -> bool:
    import os
    import subprocess

    # Prefer the bundled binary over anything on PATH: it is the decode
    # ``scripts/test_web_parity.py`` verifies and the only FFmpeg the hosted
    # function ships. An explicit SC_FFMPEG still wins.
    if not os.environ.get("SC_FFMPEG"):
        bundled = _bundled_ffmpeg()
        if bundled:
            os.environ["SC_FFMPEG"] = bundled
    try:
        from sc_engine.media import find_ffmpeg

        exe = Path(find_ffmpeg())
    except Exception:
        return False
    if not exe.is_file():
        return False
    if not exe.stat().st_mode & 0o111:
        # Some deployment pipelines drop the executable bit; restore it when we can.
        try:
            exe.chmod(0o755)
        except OSError:
            return False
    try:
        proc = subprocess.run([str(exe), "-hide_banner", "-version"], capture_output=True, timeout=30)
    except Exception:
        return False
    return proc.returncode == 0


def supported_audio_extensions() -> set[str]:
    return SUPPORTED_AUDIO_EXTS if ffmpeg_available() else _FALLBACK_AUDIO_EXTS


def decode_to_analysis_wav(data: bytes, filename: str, workdir: str | Path) -> tuple[Path, MediaInfo | None]:
    """Decode uploaded audio/video bytes into the pipeline's analysis WAV.

    Primary path: ``sc_engine.media.probe_media`` + ``extract_audio`` (FFmpeg),
    exactly like ``sc_engine.pipeline.run_pipeline``. Returns the analysis WAV path
    and the probe, so ``duration_sec`` matches the local report. Raises
    ``AudioWebError`` with a user-facing message for anything the local server
    would reject too."""
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    if ffmpeg_available():
        src = workdir / "source" / safe_name(filename)
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(data)
        try:
            info = probe_media(src)
        except MediaError as exc:
            raise AudioWebError(str(exc), 422) from exc
        check_web_duration(info.duration_sec, filename)
        try:
            analysis = Path(extract_audio(src, workdir / "analysis.wav", 22050, 1))
        except MediaError as exc:
            raise AudioWebError(str(exc), 422) from exc
        return analysis, info
    return _decode_with_soundfile(data, filename, workdir)


def check_web_duration(duration_sec: float | None, filename: str) -> None:
    """Reject clips longer than the hosted analysis window (MAX_WEB_AUDIO_SECONDS + 1 s)."""
    if duration_sec is not None and duration_sec > MAX_WEB_AUDIO_SECONDS + 1.0:
        raise AudioWebError(
            f"{Path(filename).name} is {duration_sec:.0f} seconds long; one hosted analysis pass covers up to "
            f"{int(MAX_WEB_AUDIO_SECONDS)} seconds ({int(MAX_WEB_AUDIO_SECONDS // 60)} minutes). "
            "Split the recording and transcribe the parts separately, or use the desktop app for hour-long files.",
            422,
        )


def _decode_with_soundfile(data: bytes, filename: str, workdir: str | Path) -> tuple[Path, MediaInfo | None]:
    """Fallback decoder (soundfile + soxr) used only when FFmpeg cannot run."""
    ext = Path(filename or "").suffix.lower()
    if ext not in _FALLBACK_AUDIO_EXTS:
        raise AudioWebError(
            f"Unsupported audio format '{ext or '(none)'}' in the hosted web version. "
            "Supported formats: WAV, MP3, FLAC, OGG. Use the desktop app for video, M4A and larger files.",
            400,
        )
    try:
        info = sf.info(io.BytesIO(data))
        sr = int(info.samplerate)
        check_web_duration(info.duration, filename)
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
    mono = np.nan_to_num(np.asarray(downmix_like_ffmpeg(audio), dtype=np.float32), nan=0.0, posinf=0.0, neginf=0.0)
    duration = len(mono) / float(sr)
    if duration < 0.25:
        raise AudioWebError("Audio is shorter than 0.25 seconds — please upload a longer musical passage.", 422)
    check_web_duration(duration, filename)
    if float(np.max(np.abs(mono))) < 1e-5:
        raise AudioWebError("The recording appears to be silent (peak level near zero). Please upload a recording with audible notes.", 422)
    y = resample_mono(mono, sr, 22050)
    analysis = write_wav_16(Path(workdir) / "analysis.wav", y, 22050)
    return analysis, None


# ---- Direct signal helpers (used by the fallback and by tests) ----------------


def decode_mono(data: bytes, filename: str) -> tuple[np.ndarray, int]:
    """Decode audio bytes into (mono float32 waveform, sample_rate) with soundfile."""
    ext = Path(filename or "").suffix.lower()
    if ext not in _FALLBACK_AUDIO_EXTS:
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
        audio, sr = sf.read(io.BytesIO(data), dtype="float32", always_2d=True)
    except Exception as exc:
        raise AudioWebError(
            f"Could not decode '{Path(filename).name}': {exc}. Please provide a standard PCM WAV, MP3, FLAC or OGG file.",
            422,
        ) from exc
    if audio.shape[0] == 0 or sr <= 0:
        raise AudioWebError("Decoded audio contains no samples.", 422)
    mono = downmix_like_ffmpeg(audio)
    return np.nan_to_num(np.asarray(mono, dtype=np.float32), nan=0.0, posinf=0.0, neginf=0.0), int(sr)


def downmix_like_ffmpeg(audio: np.ndarray) -> np.ndarray:
    """Mono downmix matching FFmpeg's ``-ac 1`` (``(frames, channels)`` input).

    Measured against ``extract_audio`` for PCM_16 and float input at 22.05, 44.1
    and 48 kHz: swresample's stereo -> mono matrix is a plain average, the same
    as librosa's ``to_mono``, so the fallback decoder keeps the level the desktop
    pipeline analyses."""
    if audio.shape[1] == 1:
        return audio[:, 0]
    return audio.mean(axis=1)


def resample_mono(y: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    """Decode-side resample used by the fallback decoder (soxr HQ)."""
    if int(orig_sr) == int(target_sr):
        return np.asarray(y, dtype=np.float32)
    out = soxr.resample(np.asarray(y, dtype=np.float32), int(orig_sr), int(target_sr), quality="HQ")
    return np.asarray(out, dtype=np.float32)


def resample_like_librosa(y: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    """``librosa.resample(y, orig_sr, target_sr, res_type="soxr_hq")`` (the default of librosa.load).

    Matches the sample count (``ceil(len * ratio)``, trimmed or zero-padded) and the
    dtype librosa produces."""
    if int(orig_sr) == int(target_sr):
        return np.asarray(y, dtype=y.dtype)
    ratio = float(target_sr) / orig_sr
    n_samples = int(np.ceil(y.shape[-1] * ratio))
    out = soxr.resample(y, in_rate=int(orig_sr), out_rate=int(target_sr), quality="HQ")
    if len(out) > n_samples:
        out = out[:n_samples]
    elif len(out) < n_samples:
        out = np.pad(out, (0, n_samples - len(out)))
    return np.asarray(out, dtype=y.dtype)


def load_mono_like_librosa(path: str | Path, sr: int = 22050) -> np.ndarray:
    """``librosa.load(path, sr=sr, mono=True)`` for an analysis WAV (soundfile + soxr HQ).

    The desktop pipeline reads every WAV through librosa; reading the same PCM_16
    file the same way keeps the hosted signal bit-identical to the local one."""
    audio, native_sr = sf.read(str(path), dtype="float32", always_2d=True)
    mono = audio.T.mean(axis=0) if audio.shape[1] > 1 else audio[:, 0]
    mono = np.ascontiguousarray(np.asarray(mono, dtype=np.float32))
    if int(native_sr) != int(sr):
        mono = resample_like_librosa(mono, int(native_sr), int(sr))
    return mono


def write_wav_16(path: str | Path, y: np.ndarray, sr: int) -> Path:
    p = Path(path)
    sf.write(str(p), np.asarray(y, dtype=np.float32), int(sr), subtype="PCM_16", format="WAV")
    return p


__all__ = [
    "MAX_WEB_AUDIO_SECONDS",
    "MAX_WEB_UPLOAD_BYTES",
    "SUPPORTED_AUDIO_EXTS",
    "AudioWebError",
    "decode_mono",
    "check_web_duration",
    "decode_to_analysis_wav",
    "downmix_like_ffmpeg",
    "ffmpeg_available",
    "load_mono_like_librosa",
    "resample_like_librosa",
    "resample_mono",
    "safe_name",
    "supported_audio_extensions",
    "write_wav_16",
]
