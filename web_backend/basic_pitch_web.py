"""ONNX Runtime Basic Pitch inference + note decoding for Vercel serverless.

Adapted from Spotify AB's Basic Pitch (`basic_pitch/inference.py` and
`basic_pitch/note_creation.py`, Copyright 2022 Spotify AB), licensed under the
Apache License, Version 2.0. The model weights (`models/nmp.onnx`) and the original
license text (`models/LICENSE-BasicPitch.txt`) are distributed alongside this file.

Differences from upstream: audio is supplied as an already-resampled mono float32
NumPy array at 22,050 Hz (resampled with `soxr` in `audio_web.py`, matching
librosa's `soxr_hq` default), frequency conversions use exact logarithmic formulas,
and pitch-bend post-processing is computed with NumPy instead of librosa/pretty_midi.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import onnxruntime as ort

# Constants mirrored from basic_pitch/constants.py (Spotify AB, Apache-2.0).
FFT_HOP = 256
AUDIO_SAMPLE_RATE = 22050
AUDIO_WINDOW_LENGTH = 2
AUDIO_N_SAMPLES = AUDIO_SAMPLE_RATE * AUDIO_WINDOW_LENGTH - FFT_HOP  # 43824
ANNOTATIONS_FPS = AUDIO_SAMPLE_RATE // FFT_HOP  # 86
ANNOT_N_FRAMES = ANNOTATIONS_FPS * AUDIO_WINDOW_LENGTH  # 172
CONTOURS_BINS_PER_SEMITONE = 3
N_FREQ_BINS_CONTOURS = 88 * CONTOURS_BINS_PER_SEMITONE  # 264
ANNOTATIONS_BASE_FREQUENCY = 27.5

# Constants from basic_pitch/note_creation.py.
MIDI_OFFSET = 21
MAX_FREQ_IDX = 87

MODEL_PATH = Path(__file__).resolve().parent / "models" / "nmp.onnx"

_SESSION: Optional[ort.InferenceSession] = None
_SESSION_LOCK = threading.Lock()

NoteEventTuple = Tuple[float, float, int, float, Optional[List[int]]]


def get_session() -> ort.InferenceSession:
    global _SESSION
    if _SESSION is None:
        with _SESSION_LOCK:
            if _SESSION is None:
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 2
                opts.inter_op_num_threads = 1
                _SESSION = ort.InferenceSession(
                    str(MODEL_PATH),
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )
    return _SESSION


def _predict_batch(session: ort.InferenceSession, batch: np.ndarray) -> Dict[str, np.ndarray]:
    """Run one batch of windows shaped (B, AUDIO_N_SAMPLES, 1)."""
    outputs = session.run(
        ["StatefulPartitionedCall:1", "StatefulPartitionedCall:2", "StatefulPartitionedCall:0"],
        {"serving_default_input_2:0": batch},
    )
    # Upstream Model.predict maps these exact tensors to note / onset / contour.
    return {"note": outputs[0], "onset": outputs[1], "contour": outputs[2]}


def run_inference_from_audio(audio: np.ndarray, batch_size: int = 8) -> Dict[str, np.ndarray]:
    """Window 22.05 kHz mono audio and run the Basic Pitch ONNX model.

    Mirrors `basic_pitch.inference.run_inference`: 30 overlapping frames on each
    side, half-overlap prepended as zeros, and unwrapping that removes the overlap
    frames and trims to the original audio length.
    """
    session = get_session()
    y = np.asarray(audio, dtype=np.float32).reshape(-1)
    original_length = int(y.shape[0])

    n_overlapping_frames = 30
    overlap_len = n_overlapping_frames * FFT_HOP  # 7680
    hop_size = AUDIO_N_SAMPLES - overlap_len  # 36144

    padded = np.concatenate(
        [np.zeros((int(overlap_len / 2),), dtype=np.float32), y],
        axis=0,
    )
    windows: List[np.ndarray] = []
    for i in range(0, padded.shape[0], hop_size):
        window = padded[i : i + AUDIO_N_SAMPLES]
        if window.shape[0] < AUDIO_N_SAMPLES:
            window = np.pad(window, (0, AUDIO_N_SAMPLES - window.shape[0]))
        windows.append(np.expand_dims(window.astype(np.float32, copy=False), axis=(0, -1)))

    if not windows:
        windows = [np.zeros((1, AUDIO_N_SAMPLES, 1), dtype=np.float32)]

    collected: Dict[str, List[np.ndarray]] = {"note": [], "onset": [], "contour": []}
    step = max(1, int(batch_size))
    for start in range(0, len(windows), step):
        batch = np.concatenate(windows[start : start + step], axis=0)
        out = _predict_batch(session, batch)
        for k, v in out.items():
            collected[k].append(v)

    n_olap = int(0.5 * n_overlapping_frames)
    n_output_frames_original = int(np.floor(original_length * (ANNOTATIONS_FPS / AUDIO_SAMPLE_RATE)))
    result: Dict[str, np.ndarray] = {}
    for k in ("note", "onset", "contour"):
        merged = np.concatenate(collected[k], axis=0)
        if n_olap > 0:
            merged = merged[:, n_olap:-n_olap, :]
        flat = merged.reshape(merged.shape[0] * merged.shape[1], merged.shape[2])
        result[k] = flat[:n_output_frames_original, :]
    return result


def _hz_to_midi(freq: float) -> float:
    return 69.0 + 12.0 * np.log2(freq / 440.0)


def _midi_to_hz(pitch_midi: float) -> float:
    return 440.0 * (2.0 ** ((pitch_midi - 69.0) / 12.0))


def _gaussian(m: int, std: float) -> np.ndarray:
    n = np.arange(0, m, dtype=np.float64) - (m - 1.0) / 2.0
    return np.exp(-(n ** 2) / (2.0 * std * std))


def get_infered_onsets(onsets: np.ndarray, frames: np.ndarray, n_diff: int = 2) -> np.ndarray:
    diffs = []
    for n in range(1, n_diff + 1):
        frames_appended = np.concatenate([np.zeros((n, frames.shape[1])), frames])
        diffs.append(frames_appended[n:, :] - frames_appended[:-n, :])
    frame_diff = np.min(diffs, axis=0)
    frame_diff[frame_diff < 0] = 0
    frame_diff[:n_diff, :] = 0
    max_fd = np.max(frame_diff)
    if max_fd > 0:
        frame_diff = np.max(onsets) * frame_diff / max_fd
    return np.max([onsets, frame_diff], axis=0)


def constrain_frequency(
    onsets: np.ndarray,
    frames: np.ndarray,
    max_freq: Optional[float],
    min_freq: Optional[float],
) -> Tuple[np.ndarray, np.ndarray]:
    onsets = np.array(onsets, copy=True)
    frames = np.array(frames, copy=True)
    if max_freq is not None:
        max_freq_idx = int(np.round(_hz_to_midi(max_freq) - MIDI_OFFSET))
        onsets[:, max_freq_idx:] = 0
        frames[:, max_freq_idx:] = 0
    if min_freq is not None:
        min_freq_idx = int(np.round(_hz_to_midi(min_freq) - MIDI_OFFSET))
        onsets[:, :min_freq_idx] = 0
        frames[:, :min_freq_idx] = 0
    return onsets, frames


def model_frames_to_time(n_frames: int) -> np.ndarray:
    original_times = np.arange(n_frames, dtype=np.float64) * (FFT_HOP / AUDIO_SAMPLE_RATE)
    window_numbers = np.floor(np.arange(n_frames) / ANNOT_N_FRAMES)
    window_offset = (FFT_HOP / AUDIO_SAMPLE_RATE) * (
        ANNOT_N_FRAMES - (AUDIO_N_SAMPLES / FFT_HOP)
    ) + 0.0018
    return original_times - (window_offset * window_numbers)


def output_to_notes_polyphonic(
    frames: np.ndarray,
    onsets: np.ndarray,
    onset_thresh: float,
    frame_thresh: float,
    min_note_len: int,
    infer_onsets: bool = True,
    max_freq: Optional[float] = None,
    min_freq: Optional[float] = None,
    melodia_trick: bool = True,
    energy_tol: int = 11,
) -> List[Tuple[int, int, int, float]]:
    n_frames = frames.shape[0]
    onsets, frames = constrain_frequency(onsets, frames, max_freq, min_freq)
    if infer_onsets:
        onsets = get_infered_onsets(onsets, frames)

    peak_thresh_mat = np.zeros(onsets.shape)
    from scipy.signal import argrelmax

    peaks = argrelmax(onsets, axis=0)
    peak_thresh_mat[peaks] = onsets[peaks]

    onset_idx = np.where(peak_thresh_mat >= onset_thresh)
    onset_time_idx = onset_idx[0][::-1]
    onset_freq_idx = onset_idx[1][::-1]

    remaining_energy = np.array(frames, copy=True)
    note_events: List[Tuple[int, int, int, float]] = []

    for note_start_idx, freq_idx in zip(onset_time_idx, onset_freq_idx):
        if note_start_idx >= n_frames - 1:
            continue
        i = note_start_idx + 1
        k = 0
        while i < n_frames - 1 and k < energy_tol:
            if remaining_energy[i, freq_idx] < frame_thresh:
                k += 1
            else:
                k = 0
            i += 1
        i -= k
        if i - note_start_idx <= min_note_len:
            continue

        remaining_energy[note_start_idx:i, freq_idx] = 0
        if freq_idx < MAX_FREQ_IDX:
            remaining_energy[note_start_idx:i, freq_idx + 1] = 0
        if freq_idx > 0:
            remaining_energy[note_start_idx:i, freq_idx - 1] = 0

        amplitude = float(np.mean(frames[note_start_idx:i, freq_idx]))
        note_events.append((note_start_idx, i, freq_idx + MIDI_OFFSET, amplitude))

    if melodia_trick and remaining_energy.size:
        energy_shape = remaining_energy.shape
        while np.max(remaining_energy) > frame_thresh:
            i_mid, freq_idx = np.unravel_index(np.argmax(remaining_energy), energy_shape)
            remaining_energy[i_mid, freq_idx] = 0

            # Forward pass.
            i = i_mid + 1
            k = 0
            while i < n_frames - 1 and k < energy_tol:
                if remaining_energy[i, freq_idx] < frame_thresh:
                    k += 1
                else:
                    k = 0
                remaining_energy[i, freq_idx] = 0
                if freq_idx < MAX_FREQ_IDX:
                    remaining_energy[i, freq_idx + 1] = 0
                if freq_idx > 0:
                    remaining_energy[i, freq_idx - 1] = 0
                i += 1
            i_end = i - 1 - k

            # Backward pass.
            i = i_mid - 1
            k = 0
            while i > 0 and k < energy_tol:
                if remaining_energy[i, freq_idx] < frame_thresh:
                    k += 1
                else:
                    k = 0
                remaining_energy[i, freq_idx] = 0
                if freq_idx < MAX_FREQ_IDX:
                    remaining_energy[i, freq_idx + 1] = 0
                if freq_idx > 0:
                    remaining_energy[i, freq_idx - 1] = 0
                i -= 1
            i_start = i + 1 + k

            if i_end - i_start <= min_note_len:
                continue
            amplitude = float(np.mean(frames[i_start:i_end, freq_idx]))
            note_events.append((i_start, i_end, freq_idx + MIDI_OFFSET, amplitude))

    return note_events


def get_pitch_bends(
    contours: np.ndarray,
    note_events: List[Tuple[int, int, int, float]],
    n_bins_tolerance: int = 25,
) -> List[NoteEventTuple]:
    window_length = n_bins_tolerance * 2 + 1
    freq_gaussian = _gaussian(window_length, 5.0)
    out: List[NoteEventTuple] = []
    for start_idx, end_idx, pitch_midi, amplitude in note_events:
        pitch_hz = _midi_to_hz(pitch_midi)
        freq_idx = int(np.round(12.0 * CONTOURS_BINS_PER_SEMITONE * np.log2(pitch_hz / ANNOTATIONS_BASE_FREQUENCY)))
        freq_start_idx = max(freq_idx - n_bins_tolerance, 0)
        freq_end_idx = min(N_FREQ_BINS_CONTOURS, freq_idx + n_bins_tolerance + 1)
        g_lo = max(0, n_bins_tolerance - freq_idx)
        g_hi = window_length - max(0, freq_idx - (N_FREQ_BINS_CONTOURS - n_bins_tolerance - 1))

        sub = contours[start_idx:end_idx, freq_start_idx:freq_end_idx] * freq_gaussian[g_lo:g_hi]
        if sub.shape[1] == 0 or sub.shape[0] == 0:
            out.append((start_idx, end_idx, pitch_midi, amplitude, None))
            continue
        pb_shift = n_bins_tolerance - max(0, n_bins_tolerance - freq_idx)
        bends = list(np.argmax(sub, axis=1) - pb_shift)
        out.append((start_idx, end_idx, pitch_midi, amplitude, [int(b) for b in bends]))
    return out


def decode_note_events(
    model_output: Dict[str, np.ndarray],
    onset_thresh: float = 0.5,
    frame_thresh: float = 0.3,
    min_note_len: int = 11,
    min_freq: Optional[float] = None,
    max_freq: Optional[float] = None,
    melodia_trick: bool = True,
) -> List[NoteEventTuple]:
    """Exact counterpart of `note_creation.model_output_to_notes` returning note tuples."""
    estimated = output_to_notes_polyphonic(
        model_output["note"],
        model_output["onset"],
        onset_thresh=onset_thresh,
        frame_thresh=frame_thresh,
        infer_onsets=True,
        min_note_len=min_note_len,
        min_freq=min_freq,
        max_freq=max_freq,
        melodia_trick=melodia_trick,
    )
    with_bends = get_pitch_bends(model_output["contour"], estimated)
    times_s = model_frames_to_time(model_output["contour"].shape[0])
    n_t = len(times_s)
    result: List[NoteEventTuple] = []
    for start_idx, end_idx, pitch, amp, bends in with_bends:
        s_i = max(0, min(n_t - 1, int(start_idx)))
        e_i = max(0, min(n_t - 1, int(end_idx)))
        if e_i <= s_i:
            continue
        result.append((float(times_s[s_i]), float(times_s[e_i]), int(pitch), float(amp), bends))
    return result
