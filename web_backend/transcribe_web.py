"""Note detection for the hosted (serverless) pipeline.

A line-by-line mirror of ``sc_engine.transcribe.transcribe_audio`` and its
backends, with the two models that run on ONNX Runtime:

* ``basic_pitch`` — Spotify Basic Pitch (ICASSP 2022 NMP) on the same ``nmp.onnx``
  weights the TensorFlow path uses, with the identical note decoding.
* ``swift_f0`` — SwiftF0 0.3.0 monophonic melody tracker (unchanged package).

All post-processing (offset refinement, octave-doubling recovery, sustain-pedal
proxy, event schema validation, tuning-centre estimation) calls the exact same
``sc_engine`` functions as the desktop/server pipeline, and the optional
denoiser is a NumPy port of ``sc_engine.acoustics.denoise_audio``.
"""

from __future__ import annotations

import math
import tempfile
import time
from pathlib import Path

import numpy as np

from sc_engine.schema import NoteEvent, TranscriptionConfig
from sc_engine.transcribe import (
    BackendUnavailable,
    TranscriptionResult,
    _make_events,
    recover_octave_doublings_from_model_output,
    refine_piano_offsets,
    resolve_backend_name,
)

from .audio_web import load_mono_like_librosa, resample_like_librosa
from .basic_pitch_web import (
    AUDIO_SAMPLE_RATE as BP_SR,
    FFT_HOP,
    decode_note_events,
    run_inference_from_audio,
)

_SWIFT_DETECTOR = None


def _get_swift_detector():
    global _SWIFT_DETECTOR
    if _SWIFT_DETECTOR is None:
        from swift_f0 import SwiftF0

        # spin=False keeps idle CPU low between requests on a shared warm instance.
        _SWIFT_DETECTOR = SwiftF0(threads=2, spin=False)
    return _SWIFT_DETECTOR


def denoise_audio_web(
    wav_path: str | Path,
    out_path: str | Path,
    *,
    highpass_hz: float = 30.0,
    noise_reduction_strength: float = 1.0,
) -> Path:
    """NumPy port of ``sc_engine.acoustics.denoise_audio`` (same filters, same output file)."""
    import soundfile as sf
    from scipy.signal import butter, filtfilt

    from .librosa_port import istft, stft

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
        S = stft(mono, n_fft=n_fft, hop_length=hop)
        mag = np.abs(S)
        phase = np.exp(1j * np.angle(S))
        noise_profile = np.percentile(mag, 10, axis=1, keepdims=True)
        alpha = float(max(0.2, min(2.0, noise_reduction_strength)))
        snr_est = np.maximum(mag - alpha * noise_profile, 0.0) / np.maximum(mag, 1e-8)
        gain = np.clip(snr_est, 0.2, 1.0)
        # Light temporal smoothing keeps attacks crisp without warbling.
        if gain.shape[1] >= 3:
            gain[:, 1:-1] = 0.2 * gain[:, :-2] + 0.6 * gain[:, 1:-1] + 0.2 * gain[:, 2:]
        cleaned = istft(mag * gain * phase, n_fft=n_fft, hop_length=hop, length=len(mono))
        mono = cleaned.astype(np.float32)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out), np.clip(mono, -1.0, 1.0), sr)
    return out


class WebBasicPitchBackend:
    """Basic Pitch on ONNX Runtime; mirrors ``sc_engine.transcribe.BasicPitchBackend``."""

    name = "basic_pitch"
    model_id = "spotify/basic-pitch ICASSP 2022 NMP (ONNX Runtime, CPU)"
    model_version = "0.4.0"

    def transcribe(self, wav_path: str | Path, cfg: TranscriptionConfig) -> TranscriptionResult:
        t0 = time.perf_counter()
        try:
            import onnxruntime  # noqa: F401
        except Exception as exc:  # pragma: no cover - environment-specific
            raise BackendUnavailable(f"Basic Pitch could not be imported: {exc}") from exc

        # The desktop path loads the analysis WAV through librosa inside basic_pitch.
        audio = load_mono_like_librosa(wav_path, BP_SR)
        model_output = run_inference_from_audio(audio, batch_size=8)
        min_note_len = int(np.round(float(cfg.minimum_note_ms) / 1000.0 * (BP_SR / FFT_HOP)))
        note_events = decode_note_events(
            model_output,
            onset_thresh=float(cfg.onset_threshold),
            frame_thresh=float(cfg.frame_threshold),
            min_note_len=min_note_len,
            min_freq=cfg.minimum_frequency,
            max_freq=cfg.maximum_frequency,
            melodia_trick=bool(cfg.melodia_trick),
        )
        raw = [(float(s), float(e), int(p), float(a), None) for (s, e, p, a, _b) in note_events]
        events = _make_events(raw)
        original_offsets: dict[str, float] = {}
        pedal_events: list[dict] = []
        recovered_octaves = 0
        warnings = ["Basic Pitch confidence is an uncalibrated model score, not a probability."]
        if cfg.mode == "solo_piano" and cfg.detect_pedal and events:
            try:
                from sc_engine.pedal import detect_sustain_pedal

                pedal_events = detect_sustain_pedal(wav_path, events)
            except Exception:
                pedal_events = []
        if cfg.mode == "solo_piano" and cfg.refine_offsets and events:
            refined = refine_piano_offsets(wav_path, events, cfg.minimum_note_ms, pedal_events=pedal_events)
            original_offsets = {e.id: e.offset for e, r in zip(events, refined) if e.offset != r.offset}
            events = refined
        if cfg.mode == "solo_piano" and cfg.detect_octaves and events:
            try:
                import soundfile as sf

                dur_s = float(sf.info(str(wav_path)).duration)
                events, recovered_octaves = recover_octave_doublings_from_model_output(
                    model_output, dur_s, events
                )
                if recovered_octaves:
                    warnings.append(
                        f"Recovered {recovered_octaves} candidate octave doubling(s) from Basic Pitch activations; review in workspace."
                    )
            except Exception:
                recovered_octaves = 0
        if pedal_events:
            warnings.append(
                f"Detected {len(pedal_events)} acoustic sustain-pedal interval(s) (proxy estimate, not a dedicated pedal model)."
            )
        runtime = time.perf_counter() - t0
        return TranscriptionResult(
            events=events,
            backend=self.name,
            model=self.model_id,
            model_version=self.model_version,
            runtime_sec=round(runtime, 3),
            device="cpu",
            pedal_events=pedal_events,
            warnings=warnings,
            original_offsets=original_offsets,
            recovered_octaves=recovered_octaves,
        )


class WebSwiftF0Backend:
    """SwiftF0 monophonic tracker; mirrors ``sc_engine.transcribe.SwiftF0Backend``."""

    name = "swift_f0"
    model_id = "SwiftF0 0.3.0 monophonic F0 + notes (ONNX Runtime, CPU)"
    model_version = "0.3.0"

    def transcribe(self, wav_path: str | Path, cfg: TranscriptionConfig) -> TranscriptionResult:
        t0 = time.perf_counter()
        try:
            import swift_f0  # noqa: F401
        except Exception as exc:  # pragma: no cover - environment-specific
            raise BackendUnavailable(f"SwiftF0 could not be imported: {exc}") from exc
        try:
            from swift_f0 import segment_notes

            detector = _get_swift_detector()
            # SwiftF0 works at 16 kHz mono. The pipeline's analysis WAV is 22.05 kHz.
            y = load_mono_like_librosa(wav_path, 16000)
            if len(y) == 0:
                raise ValueError("Audio is empty")
            peak = float(np.max(np.abs(y)))
            if 0.0 < peak < 10 ** (-35.0 / 20.0):
                # SwiftF0 does not normalize level; lift very quiet recordings.
                y = (y * (0.5 / peak)).astype(np.float32)

            fmin = cfg.minimum_frequency
            fmax = cfg.maximum_frequency
            result = detector.detect(y, 16000, fmin=fmin, fmax=fmax)
            notes = segment_notes(result, pitch_hold_ms=float(cfg.pitch_hold_ms))

            # Estimate a single tuning offset (cents) from confident frames so a
            # recording tuned away from A=440 still rounds to the right notes.
            voiced = result.confidence >= 0.5
            tuning_semitones = 0.0
            tuning_cents: float | None = None
            if bool(np.any(voiced)):
                hz = result.pitch_hz[voiced]
                conf = result.confidence[voiced]
                midi_float = 69.0 + 12.0 * np.log2(hz / 440.0)
                deviation = midi_float - np.round(midi_float)
                ang = 2.0 * np.pi * deviation
                sin_mean = float(np.sum(conf * np.sin(ang)))
                cos_mean = float(np.sum(conf * np.cos(ang)))
                tuning_semitones = math.atan2(sin_mean, cos_mean) / (2.0 * np.pi)
                tuning_cents = round(tuning_semitones * 100.0, 1)

            raw = []
            confident_times = result.timestamps
            confident_values = result.confidence
            for nt in notes:
                if nt.end <= nt.start or nt.pitch_hz <= 0:
                    continue
                midi_float = 69.0 + 12.0 * math.log2(nt.pitch_hz / 440.0) - tuning_semitones
                pitch = int(math.floor(midi_float + 0.5))
                if not 0 <= pitch <= 127:
                    continue
                # Mean frame voicing confidence over this note.
                mask = (confident_times >= nt.start - 1e-6) & (confident_times < nt.end) & (confident_values >= 0.01)
                conf_val = float(np.mean(confident_values[mask])) if bool(np.any(mask)) else None
                raw.append((float(nt.start), float(nt.end), pitch, conf_val, None))
            events = _make_events(raw, instrument="melody", confidence_kind="mean_voicing_confidence")
            runtime = time.perf_counter() - t0
            warnings = [
                "SwiftF0 is a monophonic tracker: it follows one melody line and does not separate chords or overlapping parts.",
                "SwiftF0 confidence is the mean frame voicing score, not a probability that the written note is correct.",
            ]
            if tuning_cents is not None and abs(tuning_cents) >= 15.0:
                warnings.append(
                    f"Recording tuning is about {tuning_cents:+.0f} cents from A=440; note rounding was corrected by that offset."
                )
            f0_contour = {
                "timestamps": [round(float(x), 4) for x in result.timestamps],
                "pitch_hz": [round(float(x), 2) for x in result.pitch_hz],
                "confidence": [round(float(x), 4) for x in result.confidence],
                "tuning_cents": tuning_cents,
            }
            return TranscriptionResult(
                events=events,
                backend=self.name,
                model=self.model_id,
                model_version=self.model_version,
                runtime_sec=round(runtime, 3),
                device="cpu",
                tuning_cents=tuning_cents,
                warnings=warnings,
                f0_contour=f0_contour,
            )
        except BackendUnavailable:
            raise
        except Exception as exc:  # pragma: no cover - runtime-specific
            raise BackendUnavailable(f"SwiftF0 transcription failed: {type(exc).__name__}: {exc}") from exc


class _ByteDanceUnavailable:
    name = "bytedance_piano"
    model_id = "Kong et al. high-resolution piano transcription (PyTorch checkpoint; desktop only)"

    def transcribe(self, wav_path: str, cfg: TranscriptionConfig) -> TranscriptionResult:
        raise BackendUnavailable(
            "The ByteDance piano checkpoint backend requires a desktop Python + PyTorch runtime and is not hosted on Vercel. "
            "Choose Basic Pitch (solo piano) or SwiftF0 (melody)."
        )


WEB_BACKENDS = {
    "basic_pitch": WebBasicPitchBackend,
    "bytedance_piano": _ByteDanceUnavailable,
    "swift_f0": WebSwiftF0Backend,
}


def transcribe_audio_web(wav_path: str | Path, cfg: TranscriptionConfig) -> TranscriptionResult:
    """Mirror of ``sc_engine.transcribe.transcribe_audio`` on the ONNX backends.

    Multi-instrument stem separation (``sc_engine.separate``) is a local DSP path
    that depends on the TensorFlow Basic Pitch and is not hosted."""
    # Optional conservative denoising for noisy microphone recordings.
    actual_wav: str | Path = wav_path
    tmp_dir_obj = None
    extra_warnings: list[str] = []
    if cfg.denoise in ("auto", "on"):
        try:
            from sc_engine.acoustics import analyze_acoustic_profile

            should_denoise = cfg.denoise == "on"
            if cfg.denoise == "auto":
                prof = analyze_acoustic_profile(wav_path)
                snr = prof.get("snr_db")
                # Only denoise genuinely noisy recordings (SNR < 18 dB) so clean studio
                # or synthetic fixtures stay completely untouched.
                should_denoise = snr is not None and snr < 18.0
            if should_denoise:
                tmp_dir_obj = tempfile.TemporaryDirectory()
                cleaned_wav = Path(tmp_dir_obj.name) / "denoised.wav"
                denoise_audio_web(wav_path, cleaned_wav)
                actual_wav = cleaned_wav
                extra_warnings.append("Conservative noise reduction was applied before note detection.")
        except Exception:
            actual_wav = wav_path

    try:
        if cfg.mode == "multi_instrument":
            raise BackendUnavailable(
                "Multi-instrument HPSS stem separation is not enabled in the hosted web version. "
                "Choose Solo piano or Indian melody (Sa Re Ga Ma) here, or use the desktop app for stem separation."
            )

        name = resolve_backend_name(cfg.backend, cfg.mode)
        result = WEB_BACKENDS[name]().transcribe(actual_wav, cfg)
        result.warnings = extra_warnings + list(result.warnings)
    finally:
        if tmp_dir_obj is not None:
            tmp_dir_obj.cleanup()

    if cfg.mode == "indian_melody":
        result.warnings.append(
            "Indian melody mode is experimental: Sa and scale are estimates, and accuracy on real Indian "
            "recordings (ornaments, gamaka, meend, tuning) has not been validated in this build."
        )
    elif cfg.mode != "solo_piano":
        result.warnings.append(
            "Outside validated scope: this recording is not a solo piano input. Results are "
            "experimental and must not be treated as a reliable full score."
        )
    return result


__all__ = [
    "BackendUnavailable",
    "TranscriptionResult",
    "WEB_BACKENDS",
    "denoise_audio_web",
    "transcribe_audio_web",
]
