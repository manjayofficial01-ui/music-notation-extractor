"""Acoustic recording diagnostics and conservative microphone cleanup.

Analyzes any decoded mono WAV for real-world recording issues (noise floor,
SNR estimate, clipping, DC offset, low-frequency rumble, dynamic range and a
rough reverberation-tail proxy) so transcription results carry honest acoustic
warnings rather than assuming clean studio audio.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf


def _rms_db(x: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))
    return float(20.0 * np.log10(max(rms, 1e-12)))


def _estimate_rt_proxy(y: np.ndarray, sr: int, noise_rms: float) -> float | None:
    """Rough room-decay (RT30-like) proxy from post-transient energy slopes.

    Finds sharp energy peaks followed by a monotonic drop toward the noise
    floor and extrapolates the slope to -60 dB. Returns ``None`` when the
    signal is too continuous or short to estimate decay reliably.
    """
    frame = max(1, int(0.020 * sr))
    hop = max(1, int(0.010 * sr))
    if len(y) < frame + 20 * hop:
        return None
    n_frames = (len(y) - frame) // hop + 1
    env = np.empty(n_frames, dtype=np.float64)
    for i in range(n_frames):
        seg = y[i * hop: i * hop + frame]
        env[i] = float(np.sqrt(np.mean(seg * seg)))
    env_db = 20.0 * np.log10(np.maximum(env, 1e-12))
    noise_db = 20.0 * np.log10(max(noise_rms, 1e-12))
    peak_db = float(np.max(env_db))
    if peak_db - noise_db < 18.0:
        return None

    dt = hop / float(sr)
    slopes: list[float] = []
    # Scan for local peaks that drop at least 12 dB within 0.8 s without re-attacking.
    max_look = min(n_frames - 1, int(0.8 / dt))
    for i in range(2, n_frames - 10):
        if env_db[i] < peak_db - 24.0:
            continue
        if env_db[i] < env_db[i - 1] or env_db[i] < env_db[i + 1]:
            continue
        if i + 4 >= n_frames:
            continue
        # Stop at the first significant re-attack (+3 dB) or noise floor + 6 dB.
        end = i + 1
        limit = min(n_frames, i + max_look)
        min_db = env_db[i]
        while end < limit:
            if env_db[end] <= noise_db + 6.0:
                break
            if env_db[end] > min_db + 3.0:
                break
            min_db = min(min_db, env_db[end])
            end += 1
        drop_db = env_db[i] - env_db[end - 1]
        span_sec = (end - 1 - i) * dt
        if drop_db >= 12.0 and span_sec >= 0.08:
            t_arr = np.arange(end - i, dtype=np.float64) * dt
            d_arr = env_db[i:end]
            slope = float(np.polyfit(t_arr, d_arr, 1)[0])  # dB/s (negative)
            if -300.0 < slope < -5.0:
                slopes.append(-60.0 / slope)
    if len(slopes) < 2:
        return None
    return round(float(np.median(slopes)), 3)


def analyze_acoustic_profile(
    wav_path: str | Path,
    *,
    tuning_cents: float | None = None,
) -> dict[str, Any]:
    """Compute acoustic quality diagnostics for a recording."""
    p = Path(wav_path)
    y, sr = sf.read(str(p), dtype="float32", always_2d=True)
    mono = y.mean(axis=1)
    duration_sec = len(mono) / float(sr) if sr else 0.0
    if len(mono) == 0:
        return {
            "duration_sec": 0.0,
            "sample_rate": int(sr),
            "quality": "empty",
            "warnings": ["Audio file is empty."],
        }

    dc_offset = float(np.mean(mono))
    centered = mono - dc_offset
    peak = float(np.max(np.abs(centered)))
    peak_dbfs = float(20.0 * np.log10(max(peak, 1e-12)))
    rms = float(np.sqrt(np.mean(np.square(centered, dtype=np.float64))))
    rms_dbfs = float(20.0 * np.log10(max(rms, 1e-12)))
    crest_db = round(peak_dbfs - rms_dbfs, 2)
    clip_ratio = float(np.mean(np.abs(mono) >= 0.995))

    # Frame RMS distribution estimates signal level vs noise floor robustly.
    # For dense tonal recordings with no silence, the 10th-percentile frame may
    # still be a quiet ringing note (low spectral flatness), NOT broadband noise.
    frame = max(1, int(0.025 * sr))
    n_frames = len(centered) // frame
    if n_frames >= 4:
        blocks = centered[: n_frames * frame].reshape(n_frames, frame)
        f_rms = np.sqrt(np.mean(np.square(blocks, dtype=np.float64), axis=1))
        signal_rms = float(np.percentile(f_rms, 90))
        q10 = float(np.percentile(f_rms, 10))
        noise_rms = q10
        # Check spectral flatness of quietest frames to tell true broadband noise
        # apart from soft sustained piano decay.
        if signal_rms > 0 and q10 > 0:
            quiet_idx = np.argsort(f_rms)[: max(2, n_frames // 10)]
            flat_vals = []
            for qi in quiet_idx[:12]:
                seg = blocks[qi] * np.hanning(frame)
                mag = np.abs(np.fft.rfft(seg)) + 1e-12
                gmean = float(np.exp(np.mean(np.log(mag))))
                amean = float(np.mean(mag))
                flat_vals.append(gmean / amean)
            med_flat = float(np.median(flat_vals)) if flat_vals else 0.0
            # Real broadband mic/room noise has spectral flatness > ~0.18;
            # soft tonal piano frames are strongly peaked (< 0.12).
            if med_flat < 0.15:
                noise_rms = float(np.percentile(f_rms, 2))
                # If even the quietest 2% is tonal, floor is below measurement.
                if med_flat < 0.08:
                    noise_rms = min(noise_rms, signal_rms * 0.01)
    else:
        noise_rms = 0.0
        signal_rms = rms

    noise_floor_dbfs = float(20.0 * np.log10(max(noise_rms, 1e-12)))
    if noise_rms <= 1e-7:
        snr_db: float | None = 80.0
    elif signal_rms <= 1e-7:
        snr_db = 0.0
    else:
        snr_db = round(float(20.0 * np.log10(max(signal_rms, 1e-12) / max(noise_rms, 1e-12))), 1)
    dynamic_range_db = round(float(20.0 * np.log10(max(signal_rms, 1e-12) / max(noise_rms, 1e-7))), 1) if signal_rms > 0 else 0.0

    # Low-frequency rumble ratio (< 50 Hz energy vs total energy).
    rumble_ratio = 0.0
    if len(centered) >= 1024:
        n_fft = min(65536, 1 << int(np.ceil(np.log2(len(centered)))))
        spec = np.abs(np.fft.rfft(centered[: min(len(centered), n_fft)], n=n_fft)) ** 2
        freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
        total_e = float(np.sum(spec))
        if total_e > 1e-12:
            rumble_ratio = float(np.sum(spec[freqs < 50.0]) / total_e)

    rt_proxy_sec = _estimate_rt_proxy(centered, sr, noise_rms)

    warnings: list[str] = []
    issues: list[str] = []
    if clip_ratio > 0.002:
        issues.append("clipped")
        warnings.append(
            f"Clipping detected ({clip_ratio * 100:.2f}% of samples near full scale); "
            "overtones from clipping may trigger false notes."
        )
    if snr_db is not None and snr_db < 22.0:
        issues.append("noisy")
        warnings.append(
            f"Low estimated SNR ({snr_db:.1f} dB, noise floor {noise_floor_dbfs:.1f} dBFS); "
            "quiet notes and release times will be less reliable."
        )
    if peak_dbfs < -24.0:
        issues.append("quiet")
        warnings.append(
            f"Very quiet recording (peak {peak_dbfs:.1f} dBFS); consider normalizing before recording."
        )
    if rumble_ratio > 0.12:
        issues.append("rumble")
        warnings.append(
            f"Substantial low-frequency rumble ({rumble_ratio * 100:.1f}% below 50 Hz); "
            "microphone handling or room noise may affect bass detection."
        )
    if rt_proxy_sec is not None and rt_proxy_sec > 1.6:
        issues.append("reverberant")
        warnings.append(
            f"Long decay tail detected (RT proxy ~{rt_proxy_sec:.2f} s); "
            "room reverb or sustain pedal can blur note offsets."
        )
    if abs(dc_offset) > 0.02:
        warnings.append(f"DC offset detected ({dc_offset:+.3f}).")
    if tuning_cents is not None and abs(tuning_cents) >= 15.0:
        warnings.append(f"Estimated tuning deviates {tuning_cents:+.1f} cents from A=440 Hz.")

    if not issues:
        quality = "good" if (snr_db is None or snr_db >= 32.0) else "fair"
    elif "clipped" in issues or (snr_db is not None and snr_db < 14.0):
        quality = "poor"
    else:
        quality = "degraded"

    return {
        "duration_sec": round(duration_sec, 3),
        "sample_rate": int(sr),
        "channels": int(y.shape[1]),
        "peak_dbfs": round(peak_dbfs, 2),
        "rms_dbfs": round(rms_dbfs, 2),
        "crest_db": crest_db,
        "noise_floor_dbfs": round(noise_floor_dbfs, 2),
        "snr_db": snr_db,
        "dynamic_range_db": dynamic_range_db,
        "clip_ratio": round(clip_ratio, 6),
        "dc_offset": round(dc_offset, 6),
        "rumble_ratio": round(rumble_ratio, 4),
        "rt_proxy_sec": rt_proxy_sec,
        "tuning_cents": round(float(tuning_cents), 1) if tuning_cents is not None else None,
        "issues": issues,
        "quality": quality,
        "warnings": warnings,
    }


def denoise_audio(
    wav_path: str | Path,
    out_path: str | Path,
    *,
    highpass_hz: float = 30.0,
    noise_reduction_strength: float = 1.0,
) -> Path:
    """Gentle rumble high-pass + spectral-gate noise reduction for mic recordings.

    Preserves note attacks and upper harmonics by capping attenuation at -14 dB
    and using soft spectral Wiener-like gain smoothing.
    """
    import librosa
    from scipy.signal import butter, filtfilt

    y, sr = sf.read(str(wav_path), dtype="float32", always_2d=True)
    mono = y.mean(axis=1)
    mono = mono - float(np.mean(mono))
    if len(mono) < 64:
        sf.write(str(out_path), mono, sr)
        return Path(out_path)

    # 1. Remove sub-bass microphone rumble (< highpass_hz).
    if highpass_hz > 0 and highpass_hz < sr * 0.4:
        b, a = butter(2, highpass_hz / (0.5 * sr), btype="highpass")
        mono = filtfilt(b, a, mono).astype(np.float32)

    # 2. Soft Wiener spectral attenuation based on 10th-percentile noise profile.
    if noise_reduction_strength > 0:
        n_fft = 2048
        hop = 512
        S = librosa.stft(mono, n_fft=n_fft, hop_length=hop)
        mag = np.abs(S)
        phase = np.exp(1j * np.angle(S))
        noise_profile = np.percentile(mag, 10, axis=1, keepdims=True)
        # Estimate soft gain: floor at 0.2 (-14 dB) to avoid musical noise artifacts.
        alpha = float(max(0.2, min(2.0, noise_reduction_strength)))
        snr_est = np.maximum(mag - alpha * noise_profile, 0.0) / np.maximum(mag, 1e-8)
        gain = np.clip(snr_est, 0.2, 1.0)
        # Light temporal smoothing keeps attacks crisp without warbling.
        if gain.shape[1] >= 3:
            gain[:, 1:-1] = 0.2 * gain[:, :-2] + 0.6 * gain[:, 1:-1] + 0.2 * gain[:, 2:]
        cleaned = librosa.istft(mag * gain * phase, hop_length=hop, length=len(mono))
        mono = cleaned.astype(np.float32)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out), np.clip(mono, -1.0, 1.0), sr)
    return out
