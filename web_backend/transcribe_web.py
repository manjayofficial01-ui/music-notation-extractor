"""Note detection backends for serverless: Basic Pitch ONNX + SwiftF0.

Post-processing (piano offset refinement, octave-doubling recovery, sustain-pedal
proxy, event schema validation, SwiftF0 tuning-centre estimation) calls the exact
same `sc_engine` functions used by the desktop/server pipeline.
"""

from __future__ import annotations

import math
import time
from pathlib import Path

import numpy as np

from sc_engine import __version__ as ENGINE_VERSION
from sc_engine.schema import NoteEvent, TranscriptionConfig
from sc_engine.transcribe import (
    BackendUnavailable,
    TranscriptionResult,
    _make_events,
    recover_octave_doublings_from_model_output,
    refine_piano_offsets,
    resolve_backend_name,
)

from .audio_web import write_wav_16
from .basic_pitch_web import (
    AUDIO_SAMPLE_RATE as BP_SR,
    decode_note_events,
    run_inference_from_audio,
)

_SWIFT_DETECTOR = None


def _get_swift_detector():
    global _SWIFT_DETECTOR
    if _SWIFT_DETECTOR is None:
        from swift_f0 import SwiftF0

        _SWIFT_DETECTOR = SwiftF0(threads=2, spin=False)
    return _SWIFT_DETECTOR


def transcribe_analysis_wav(
    wav_path: str | Path,
    y_22050: np.ndarray,
    cfg: TranscriptionConfig,
) -> TranscriptionResult:
    wav_path = Path(wav_path)
    t0 = time.perf_counter()
    backend_name = resolve_backend_name(cfg.backend, cfg.mode)
    if backend_name == "bytedance_piano":
        raise BackendUnavailable(
            "The ByteDance piano checkpoint backend requires a desktop Python + PyTorch runtime and is not hosted on Vercel. "
            "Choose Basic Pitch (solo piano) or SwiftF0 (melody)."
        )
    if cfg.mode == "multi_instrument":
        raise BackendUnavailable(
            "Multi-instrument HPSS stem separation is not enabled in the hosted web version. "
            "Choose Solo piano or Indian melody (Sa Re Ga Ma) here, or use the desktop app for stem separation."
        )

    warnings: list[str] = []
    if backend_name == "swift_f0":
        import soxr

        res = _get_swift_detector()
        y16 = soxr.resample(np.asarray(y_22050, dtype=np.float32), BP_SR, 16000, quality="HQ") if BP_SR != 16000 else y_22050
        if len(y16) == 0:
            raise BackendUnavailable("Audio is empty.")
        peak = float(np.max(np.abs(y16)))
        if 0.0 < peak < 10 ** (-35.0 / 20.0):
            y16 = (y16 * (0.5 / peak)).astype(np.float32)

        result = res.detect(y16, 16000, fmin=cfg.minimum_frequency, fmax=cfg.maximum_frequency)
        from swift_f0 import segment_notes

        notes = segment_notes(result, pitch_hold_ms=float(cfg.pitch_hold_ms))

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
            mask = (confident_times >= nt.start - 1e-6) & (confident_times < nt.end) & (confident_values >= 0.01)
            conf_val = float(np.mean(confident_values[mask])) if bool(np.any(mask)) else None
            raw.append((float(nt.start), float(nt.end), pitch, conf_val, None))
        events = _make_events(raw, instrument="melody", confidence_kind="mean_voicing_confidence")
        runtime = round(time.perf_counter() - t0, 3)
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
        out = TranscriptionResult(
            events=events,
            backend="swift_f0",
            model="SwiftF0 0.3.0 monophonic F0 + notes (ONNX Runtime, CPU)",
            model_version="0.3.0",
            runtime_sec=runtime,
            device="cpu",
            tuning_cents=tuning_cents,
            warnings=warnings,
            f0_contour=f0_contour,
        )
    else:
        model_output = run_inference_from_audio(y_22050, batch_size=8)
        min_note_len = int(np.round(float(cfg.minimum_note_ms) / 1000.0 * (BP_SR / 256.0)))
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
        out = TranscriptionResult(
            events=events,
            backend="basic_pitch",
            model="spotify/basic-pitch ICASSP 2022 NMP (ONNX Runtime, CPU)",
            model_version="0.4.0",
            runtime_sec=round(time.perf_counter() - t0, 3),
            device="cpu",
            pedal_events=pedal_events,
            warnings=warnings,
            original_offsets=original_offsets,
            recovered_octaves=recovered_octaves,
        )

    # Acoustic profile diagnostics (pure NumPy/soundfile in sc_engine.acoustics).
    try:
        from sc_engine.acoustics import analyze_acoustic_profile

        prof = analyze_acoustic_profile(wav_path)
        out.warnings = list(prof.get("warnings") or []) + list(out.warnings)
        out.f0_contour = out.f0_contour  # acoustic profile attached separately by caller
        out._acoustic_profile = prof  # type: ignore[attr-defined]
    except Exception:
        pass

    if cfg.mode == "indian_melody":
        out.warnings.append(
            "Indian melody mode is experimental: Sa and scale are estimates, and accuracy on real Indian "
            "recordings (ornaments, gamaka, meend, tuning) has not been validated in this build."
        )
    elif cfg.mode != "solo_piano":
        out.warnings.append(
            "Outside validated scope: this recording is not a solo piano input. Results are "
            "experimental and must not be treated as a reliable full score."
        )
    return out


__all__ = ["ENGINE_VERSION", "transcribe_analysis_wav", "write_wav_16", "NoteEvent"]
