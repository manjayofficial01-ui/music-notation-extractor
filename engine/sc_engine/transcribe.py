"""Phase 1: note detection backends.

Both backends implement the same interface so solo melody, other instruments
and mixed recordings can be evaluated separately later. The primary path is
always audio analysis, never title lookup or a language model guessing notes.
"""

from __future__ import annotations

import os
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from .schema import CONFIDENCE_KIND, NoteEvent, TranscriptionConfig, validate_events

TranscribeProgressCallback = Callable[[float, str], None]


class BackendUnavailable(RuntimeError):
    """The selected transcription backend cannot run in this environment."""


class TranscriptionCancelled(Exception):
    """Raised when cancellation is requested between inference segments."""


def _format_eta(seconds: float) -> str:
    secs = max(0, int(round(seconds)))
    if secs < 60:
        return f"{secs}s"
    mins, rem = divmod(secs, 60)
    if rem == 0:
        return f"{mins}m"
    return f"{mins}m {rem}s"


def _forward_with_progress(
    model,
    segments,
    device,
    *,
    progress_cb: TranscribeProgressCallback | None = None,
    cancel_event=None,
) -> dict:
    """Run ``model`` segment-by-segment with inference_mode, progress and cancellation."""
    import numpy as np
    import torch

    total = int(len(segments))
    output_dict: dict[str, list] = {}
    if total == 0:
        return {}
    started = time.perf_counter()
    with torch.inference_mode():
        for idx in range(total):
            if cancel_event is not None and cancel_event.is_set():
                raise TranscriptionCancelled("Job cancelled by user")
            batch = torch.from_numpy(np.asarray(segments[idx : idx + 1], dtype=np.float32)).to(device)
            batch_out = model(batch)
            for key, value in batch_out.items():
                output_dict.setdefault(key, []).append(value.detach().cpu().numpy())
            done = idx + 1
            if progress_cb is not None:
                elapsed = time.perf_counter() - started
                per_seg = elapsed / done
                eta = per_seg * (total - done)
                frac = 0.08 + 0.86 * (done / total)
                if done < total:
                    msg = f"Detecting notes ({done}/{total} segments · ~{_format_eta(eta)} left)"
                else:
                    msg = f"Finishing note detection ({total}/{total} segments)"
                progress_cb(frac, msg)
    return {key: np.concatenate(vals, axis=0) for key, vals in output_dict.items()}


@dataclass
class TranscriptionResult:
    events: list[NoteEvent]
    backend: str
    model: str
    model_version: str | None
    runtime_sec: float
    device: str
    pedal_events: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    tuning_cents: float | None = None
    original_offsets: dict[str, float] = field(default_factory=dict)
    f0_contour: dict | None = None
    recovered_octaves: int = 0


def refine_piano_offsets(
    wav_path: str | Path,
    events: list[NoteEvent],
    minimum_ms: float,
    *,
    pedal_events: list[dict] | None = None,
) -> list[NoteEvent]:
    """Find a transition from sustain to rapid damping near or beyond each model offset.

    Read bounded windows of the analysis WAV. A Hann-windowed projection at
    the fundamental avoids treating the whole chord as a single amplitude.
    Improvements:
    - Noise-floor awareness: avoids treating broadband noise as lingering tone.
    - Sustained-note extension: when the fundamental is still ringing cleanly
      above the local noise floor and steadily decaying at the model's offset
      (common in soft/noisy and rubato performances where Basic Pitch stops
      early), extends the forward search up to +2.2 s (never past a same-pitch
      re-attack) to catch the real damper release.
    - Pedal awareness: skips aggressive shortening when the offset falls inside
      a detected sustain-pedal interval.
    """
    import numpy as np
    import soundfile as sf

    from .pedal import is_time_pedaled

    result = list(events)
    following: dict[int, float] = {}
    with sf.SoundFile(wav_path) as audio:
        sr = audio.samplerate
        total_sec = len(audio) / sr
        hop = round(0.010 * sr)
        half = round(0.040 * sr)
        window = np.hanning(2 * half)
        samples = np.arange(2 * half) / sr
        kernels: dict[int, np.ndarray] = {}

        # Estimate broadband noise floor from a quick subsample of the WAV.
        audio.seek(0)
        full_y = audio.read(dtype="float32", always_2d=True).mean(axis=1)
        blk = max(1, int(0.025 * sr))
        n_blk = len(full_y) // blk
        if n_blk >= 8:
            b_rms = np.sqrt(np.mean(full_y[: n_blk * blk].reshape(n_blk, blk) ** 2, axis=1))
            noise_floor = float(np.percentile(b_rms, 10))
        else:
            noise_floor = 0.0
        # Per-frequency projection floor (~narrowband noise in 80 ms Hann window).
        bin_noise = noise_floor * 0.22 + 1e-5

        def _kernel(pitch: int) -> np.ndarray:
            if pitch not in kernels:
                f = 440.0 * 2.0 ** ((pitch - 69) / 12.0)
                kernels[pitch] = window * np.exp(-2j * np.pi * f * samples) / window.sum()
            return kernels[pitch]

        for i in range(len(events) - 1, -1, -1):
            ev = events[i]
            limit = following.get(ev.pitch, total_sec)
            following[ev.pitch] = ev.onset
            if ev.edited or ev.source != "model" or ev.pitch < 33 or hop < 1:
                continue
            start = max(ev.onset + max(0.07, minimum_ms / 1000.0), ev.offset - 0.18)
            # First check the normal local window [-0.18, +0.36].
            stop = min(limit - 0.04, ev.offset + 0.36)
            if stop <= start:
                continue

            # Compare 50 ms of preceding sustain to 60 ms of subsequent decay.
            def _search_window(w_start: float, w_stop: float) -> float | None:
                left = max(0, round(w_start * sr) - 5 * hop - half)
                right = min(round(limit * sr), round(w_stop * sr) + 6 * hop + half)
                if right - left < 2 * half + 11 * hop:
                    return None
                seg = full_y[left:right]
                frames = np.lib.stride_tricks.sliding_window_view(seg, 2 * half)[::hop]
                level = np.abs(np.einsum("ij,j->i", frames, _kernel(ev.pitch)))
                if len(level) < 12:
                    return None
                before, at, after = level[:-11], level[5:-6], level[11:]
                floor_gate = max(bin_noise * 3.5, 1e-5, 0.2 * float(level.max()))
                valid = (
                    (at > floor_gate)
                    & (at >= 0.72 * before)
                    & (at <= 1.2 * before)
                    & (after < 0.55 * at)
                    & (level[8:-3] < 0.85 * at)
                )
                if not valid.any():
                    return None
                score = np.where(valid, at - after - np.abs(before - at), -np.inf)
                cand = round((left + half + (5 + int(score.argmax())) * hop) / sr, 4)
                return cand if (w_start - 0.0001 <= cand <= w_stop) else None

            release = _search_window(start, stop)

            # Sustained-note extension: if no damping drop was found locally, check
            # whether the fundamental is still genuinely ringing well above the
            # noise floor right after ev.offset. If so, extend forward up to +2.2 s
            # to locate the real key-up drop.
            if release is None and (limit - ev.offset) > 0.45:
                probe_l = max(0, round(ev.offset * sr) - half)
                probe_r = min(len(full_y), round((ev.offset + 0.16) * sr) + half)
                init_l = max(0, round(ev.onset * sr))
                init_r = min(len(full_y), round(min(ev.offset, ev.onset + 0.14) * sr) + half)
                if probe_r - probe_l >= 2 * half and init_r - init_l >= 2 * half:
                    kern = _kernel(ev.pitch)
                    p_frames = np.lib.stride_tricks.sliding_window_view(full_y[probe_l:probe_r], 2 * half)[::hop]
                    i_frames = np.lib.stride_tricks.sliding_window_view(full_y[init_l:init_r], 2 * half)[::hop]
                    p_amp = float(np.median(np.abs(np.einsum("ij,j->i", p_frames, kern))))
                    i_amp = float(np.max(np.abs(np.einsum("ij,j->i", i_frames, kern))))
                    # Still strongly ringing (>=30% of attack level and >=6x narrowband noise floor).
                    if i_amp > 1e-4 and p_amp >= max(bin_noise * 6.0, 0.30 * i_amp):
                        ext_stop = min(limit - 0.04, ev.offset + 2.2)
                        ext_rel = _search_window(ev.offset - 0.02, ext_stop)
                        if ext_rel is not None:
                            release = ext_rel

            if release is not None and abs(release - ev.offset) >= 0.02:
                # Don't aggressively shorten a note whose release sits under sustain pedal.
                if release < ev.offset - 0.05 and is_time_pedaled(ev.offset, pedal_events):
                    continue
                result[i] = replace(ev, offset=release)
    return result


def suppress_release_echoes(events: list[NoteEvent], *, max_gap_sec: float = 0.05, max_duration_sec: float = 0.2) -> tuple[list[NoteEvent], int]:
    """Drop brief same-pitch fragments that start as the previous note of that pitch is released.

    On short, detached playing the high-resolution piano model reports a second,
    much softer attack a few milliseconds after the key-up. A repeated key strike
    is separated from the previous release by a longer pause or is not much
    softer, so it survives: a fragment is removed only when it starts within
    ``max_gap_sec`` of the release, lasts at most ``max_duration_sec`` and is
    clearly softer than the note it follows.
    """
    kept: list[NoteEvent] = []
    removed = 0
    for ev in events:
        drop = False
        for prev in reversed(kept):
            if prev.pitch != ev.pitch:
                continue
            gap = ev.onset - prev.offset
            softer = ev.velocity is None or prev.velocity is None or ev.velocity <= 0.8 * prev.velocity
            if -0.02 <= gap <= max_gap_sec and ev.duration <= max_duration_sec and softer:
                drop = True
            break
        if drop:
            removed += 1
        else:
            kept.append(ev)
    if removed:
        validate_events(kept)
    return kept, removed


def recover_octave_doublings_from_model_output(
    model_output: dict,
    duration_sec: float,
    events: list[NoteEvent],
    *,
    onset_floor: float = 0.65,
    frame_floor: float = 0.50,
) -> tuple[list[NoteEvent], int]:
    """Recover missed upper-octave (+12) doublings using Basic Pitch's own activations.

    With ``frame_threshold=0.75`` Basic Pitch frequently discards true
    simultaneous upper octaves whose note activation peaks at 0.55-0.74 while
    their onset activation is strong (0.75-0.95). Conversely, single-key
    acoustic/sampled piano notes whose 2nd harmonic happens to be loud stay far
    below 0.35 in Basic Pitch's frame posteriorgram. Checking the already
    computed ``onset`` and ``note`` matrices gives clean separation with zero
    extra inference cost.
    """
    import numpy as np

    if not events or not isinstance(model_output, dict):
        return list(events), 0
    onset_mat = model_output.get("onset")
    note_mat = model_output.get("note")
    if onset_mat is None or note_mat is None or duration_sec <= 0:
        return list(events), 0
    n_frames, n_bins = note_mat.shape
    if n_frames < 6 or n_bins < 13:
        return list(events), 0
    fps = n_frames / float(duration_sec)
    min_pitch = 21  # A0

    added: list[NoteEvent] = []
    next_idx = len(events) + 1
    for ev in events:
        cand_p = ev.pitch + 12
        bi = cand_p - min_pitch
        if bi < 0 or bi >= n_bins or ev.duration < 0.08:
            continue
        # Skip if already detected or already sounding across this attack.
        if any(
            o.pitch == cand_p
            and (abs(o.onset - ev.onset) <= 0.09 or (o.onset < ev.onset - 0.04 and o.offset > ev.onset + 0.06))
            for o in events
        ):
            continue
        if any(a.pitch == cand_p and abs(a.onset - ev.onset) <= 0.09 for a in added):
            continue

        ti = max(0, min(n_frames - 1, int(round(ev.onset * fps))))
        t_lo = max(0, ti - 2)
        t_hi = min(n_frames, ti + 4)
        peak_on = float(np.max(onset_mat[t_lo:t_hi, bi]))
        if peak_on < onset_floor:
            continue

        # Check sustained frame activation starting near attack (require >=3 frames).
        end_frame = min(n_frames, max(ti + 6, int(round(ev.offset * fps))))
        note_slice = note_mat[t_lo:end_frame, bi]
        if len(note_slice) < 3:
            continue
        peak_note = float(np.max(note_slice[: min(len(note_slice), 12)]))
        active_frames = int(np.sum(note_slice >= frame_floor * 0.85))
        if peak_note < frame_floor or active_frames < 3:
            continue

        # Trace offset while posterior stays above sustain cutoff (0.35).
        off_idx = ti
        below = 0
        for fi in range(ti + 2, end_frame):
            if float(note_mat[fi, bi]) >= 0.35:
                off_idx = fi
                below = 0
            else:
                below += 1
                if below >= 3:
                    break
        est_off = min(ev.offset, max(ev.onset + 0.12, round((off_idx + 1) / fps, 4)))
        conf = round(float(min(0.95, 0.5 * peak_on + 0.5 * peak_note)), 4)
        added.append(
            NoteEvent(
                id=f"oct-{next_idx:04d}",
                pitch=cand_p,
                onset=ev.onset,
                offset=est_off,
                velocity=ev.velocity,
                confidence=conf,
                confidence_kind="spectral_octave_doubling",
                instrument=ev.instrument,
                source="model",
                source_event_ids=[ev.id],
            )
        )
        next_idx += 1

    if not added:
        return list(events), 0
    merged = sorted(list(events) + added, key=lambda e: (round(e.onset, 4), e.pitch))
    validate_events(merged)
    return merged, len(added)


def recover_octave_doublings(
    wav_path: str | Path,
    events: list[NoteEvent],
) -> tuple[list[NoteEvent], int]:
    """Deprecated standalone fallback kept for direct callers/tests."""
    return list(events), 0


def _make_events(
    raw: list[tuple[float, float, int, float | None, int | None]],
    *,
    instrument: str = "piano",
    confidence_kind: str = CONFIDENCE_KIND,
) -> list[NoteEvent]:
    """Turn raw (onset, offset, pitch, confidence, velocity) tuples into sorted NoteEvents."""
    raw = [r for r in raw if r[1] > r[0]]
    raw.sort(key=lambda r: (round(r[0], 4), r[2]))
    events: list[NoteEvent] = []
    for i, (on, off, pitch, conf, vel) in enumerate(raw, start=1):
        events.append(
            NoteEvent(
                id=f"ev-{i:04d}",
                pitch=int(pitch),
                onset=round(float(on), 4),
                offset=round(float(off), 4),
                velocity=vel,
                confidence=round(float(conf), 4) if conf is not None else None,
                confidence_kind=confidence_kind if conf is not None else None,
                instrument=instrument,
                source="model",
            )
        )
    validate_events(events)
    return events


class BasicPitchBackend:
    name = "basic_pitch"
    model_id = "spotify/basic-pitch ICASSP 2022 NMP (ONNX Runtime, CPU)"
    _model = None

    @classmethod
    def _version(cls) -> str | None:
        try:
            from importlib.metadata import version

            return version("basic-pitch")
        except Exception:
            return None

    @classmethod
    def _get_model(cls):
        if cls._model is None:
            from basic_pitch import ICASSP_2022_MODEL_PATH
            from basic_pitch.inference import Model

            cls._model = Model(ICASSP_2022_MODEL_PATH)
        return cls._model

    def transcribe(
        self,
        wav_path: str | Path,
        cfg: TranscriptionConfig,
        *,
        progress_cb: TranscribeProgressCallback | None = None,
        cancel_event=None,
    ) -> TranscriptionResult:
        t0 = time.perf_counter()
        if cancel_event is not None and cancel_event.is_set():
            raise TranscriptionCancelled("Job cancelled by user")
        if progress_cb is not None:
            progress_cb(0.1, "Running Basic Pitch note detection…")
        try:
            from basic_pitch.inference import predict
        except Exception as exc:  # pragma: no cover - environment-specific
            raise BackendUnavailable(f"Basic Pitch could not be imported: {exc}") from exc

        model = self._get_model()
        # Basic Pitch prints progress to stdout; keep stdout clean for CLI JSON.
        import contextlib
        import sys

        with contextlib.redirect_stdout(sys.stderr):
            _model_output, _midi_data, note_events = predict(
                str(wav_path),
                model,
                onset_threshold=float(cfg.onset_threshold),
                frame_threshold=float(cfg.frame_threshold),
                minimum_note_length=float(cfg.minimum_note_ms),
                minimum_frequency=cfg.minimum_frequency,
                maximum_frequency=cfg.maximum_frequency,
                melodia_trick=bool(cfg.melodia_trick),
            )
        raw = []
        for ev in note_events:
            start, end, pitch, amplitude = ev[0], ev[1], ev[2], ev[3]
            raw.append((float(start), float(end), int(pitch), float(amplitude), None))
        events = _make_events(raw)
        original_offsets: dict[str, float] = {}
        pedal_events: list[dict] = []
        recovered_octaves = 0
        warnings = ["Basic Pitch confidence is an uncalibrated model score, not a probability."]
        if cfg.mode == "solo_piano" and cfg.detect_pedal and events:
            try:
                from .pedal import detect_sustain_pedal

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
                    _model_output, dur_s, events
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
            model_version=self._version(),
            runtime_sec=round(runtime, 3),
            device="cpu",
            pedal_events=pedal_events,
            warnings=warnings,
            original_offsets=original_offsets,
            recovered_octaves=recovered_octaves,
        )


class ByteDancePianoBackend:
    """Kong et al. high-resolution piano transcription (notes + pedal).

    The pip package does not bundle weights. The documented checkpoint URL
    returned HTTP 500 on 2026-12-17, so this backend reports a clear blocker
    unless a checkpoint is supplied through SC_PIANO_CHECKPOINT.
    """

    name = "bytedance_piano"
    model_id = "Kong et al. high-resolution piano transcription (CRNN Note_pedal, PyTorch)"
    CHECKPOINT_ENV = "SC_PIANO_CHECKPOINT"
    DEFAULT_FILENAME = "note_F1=0.9677_pedal_F1=0.9186.pth"
    DOCUMENTED_URL = (
        "https://zenodo.org/record/4034264/files/"
        "CRNN_note_F1%3D0.9677_pedal_F1%3D0.9186.pth?download=1"
    )
    # Public mirror of the same checkpoint (Zenodo returned HTTP 500 on 2026-12-17).
    MIRROR_URL = (
        "https://huggingface.co/xavriley/midi-transcription-models/resolve/main/"
        "note_F1%3D0.9677_pedal_F1%3D0.9186.pth"
    )
    CHECKPOINT_SHA256 = "c3fa9730725bf4a762f1c14bc80cd5986eacda01b026f5a4a2525cd607876141"
    _model_cache: tuple[str, int, str, object] | None = None

    @classmethod
    def _get_model(cls, ckpt: Path, device: str):
        import torch
        from piano_transcription_inference import config
        from piano_transcription_inference.models import Note_pedal

        from .safe_checkpoint import load_checkpoint

        mtime_ns = ckpt.stat().st_mtime_ns
        cache_key = (str(ckpt), mtime_ns, device)
        if cls._model_cache is not None and cls._model_cache[:3] == cache_key:
            return cls._model_cache[3]
        model = Note_pedal(
            frames_per_second=config.frames_per_second, classes_num=config.classes_num
        )
        state = load_checkpoint(ckpt, device=device)
        if "model" not in state:
            raise BackendUnavailable("ByteDance piano checkpoint has no 'model' state.")
        model.load_state_dict(state["model"], strict=False)
        if device == "cuda":
            model.to(torch.device(device))
        model.eval()
        cls._model_cache = (*cache_key, model)
        return model

    def _version(self) -> str | None:
        try:
            from importlib.metadata import version

            return version("piano-transcription-inference")
        except Exception:
            return None

    def default_checkpoint(self) -> Path:
        env = os.environ.get(self.CHECKPOINT_ENV)
        if env:
            return Path(env)
        return Path.home() / "piano_transcription_inference_data" / self.DEFAULT_FILENAME

    def available(self) -> bool:
        p = self.default_checkpoint()
        return p.exists() and p.stat().st_size >= 1.6e8

    def download(self) -> Path:
        """Fetch the checkpoint from the public mirror and verify size and digest before use."""
        import hashlib
        import urllib.request

        target = self.default_checkpoint()
        if self.available():
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".part")
        digest = hashlib.sha256()
        with urllib.request.urlopen(self.MIRROR_URL, timeout=60) as response, open(partial, "wb") as out:
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                digest.update(chunk)
                out.write(chunk)
        if partial.stat().st_size < 1.6e8 or digest.hexdigest() != self.CHECKPOINT_SHA256:
            partial.unlink(missing_ok=True)
            raise BackendUnavailable(
                "Downloaded piano checkpoint did not match the expected size or SHA-256 digest; it was discarded."
            )
        partial.replace(target)
        return target

    def transcribe(
        self,
        wav_path: str | Path,
        cfg: TranscriptionConfig,
        *,
        progress_cb: TranscribeProgressCallback | None = None,
        cancel_event=None,
    ) -> TranscriptionResult:
        ckpt = self.default_checkpoint()
        if not self.available():
            raise BackendUnavailable(
                "ByteDance piano checkpoint is not available. The documented Zenodo URL returned "
                f"HTTP 500 on 2026-12-17: {self.DOCUMENTED_URL}\n"
                f"Place the ~165 MB checkpoint at {ckpt} (or set {self.CHECKPOINT_ENV}) and retry, "
                "or run `sscribe backends --download-piano` to fetch it from the public mirror."
            )
        try:
            import contextlib
            import sys

            import librosa
            import numpy as np
            import torch
            from piano_transcription_inference import PianoTranscription, config, sample_rate
            from piano_transcription_inference.utilities import RegressionPostProcessor

            if cancel_event is not None and cancel_event.is_set():
                raise TranscriptionCancelled("Job cancelled by user")
            t0 = time.perf_counter()
            if progress_cb is not None:
                progress_cb(0.04, "Loading high-resolution piano model…")
            audio, _ = librosa.load(str(wav_path), sr=sample_rate, mono=True)
            device = "cuda" if cfg.device == "cuda" and torch.cuda.is_available() else "cpu"
            torch_device = torch.device(device)
            # The upstream constructor calls torch.load() without weights_only on a
            # legacy-format pickle. Build the model here and load through the
            # allowlisted loader instead (see safe_checkpoint.py).
            transcriptor = PianoTranscription.__new__(PianoTranscription)
            transcriptor.segment_samples = sample_rate * 10
            transcriptor.frames_per_second = config.frames_per_second
            transcriptor.classes_num = config.classes_num
            transcriptor.onset_threshold = 0.3
            transcriptor.offset_threshod = 0.3
            transcriptor.frame_threshold = 0.1
            transcriptor.pedal_offset_threshold = 0.2
            transcriptor.model = self._get_model(ckpt, device)

            # Same segmentation as the upstream transcribe(): 10 s windows, 50 % overlap.
            mono = audio[None, :]
            audio_len = mono.shape[1]
            pad_len = int(np.ceil(audio_len / transcriptor.segment_samples)) * transcriptor.segment_samples - audio_len
            mono = np.concatenate((mono, np.zeros((1, pad_len))), axis=1)
            segments = transcriptor.enframe(mono, transcriptor.segment_samples)
            if progress_cb is not None:
                progress_cb(0.08, f"Detecting notes (0/{len(segments)} segments)")
            output_dict = _forward_with_progress(
                transcriptor.model,
                segments,
                torch_device,
                progress_cb=progress_cb,
                cancel_event=cancel_event,
            )
            max_frames = int(np.ceil(audio_len / sample_rate * transcriptor.frames_per_second)) + 2
            for key in output_dict:
                output_dict[key] = transcriptor.deframe(output_dict[key])[0:max_frames]
            if progress_cb is not None:
                progress_cb(0.96, "Extracting note and pedal events…")
            post = RegressionPostProcessor(
                transcriptor.frames_per_second,
                classes_num=transcriptor.classes_num,
                onset_threshold=transcriptor.onset_threshold,
                offset_threshold=transcriptor.offset_threshod,
                frame_threshold=transcriptor.frame_threshold,
                pedal_offset_threshold=transcriptor.pedal_offset_threshold,
            )
            with contextlib.redirect_stdout(sys.stderr):
                result = {"est_note_events": post.output_dict_to_midi_events(output_dict)}
            # Upstream returns (note_events, pedal_events).
            note_tuple = result["est_note_events"]
            if isinstance(note_tuple, tuple) and len(note_tuple) == 2 and isinstance(note_tuple[0], list):
                result["est_note_events"], result["est_pedal_events"] = note_tuple
            # Per-note frame activity, averaged over the sounding span: an
            # uncalibrated score used only for ranking and optional filtering.
            frame_out = output_dict.get("frame_output")
            # (segments, batch, frames, 88 keys from A0 = MIDI 21), flattened to (frames, 88).
            frame_mat = np.asarray(frame_out, dtype=np.float32).reshape(-1, transcriptor.classes_num) if frame_out is not None else None
            fps = transcriptor.frames_per_second
            raw, pedal_events = [], []
            for ev in result.get("est_note_events", []):
                if isinstance(ev, dict):
                    on = ev.get("onset_time", ev.get("onset"))
                    off = ev.get("offset_time", ev.get("offset"))
                    pitch = ev.get("midi_note", ev.get("pitch"))
                    vel = ev.get("velocity")
                else:
                    on, off, pitch, vel = ev[0], ev[1], ev[2], ev[3]
                if on is None or off is None or pitch is None:
                    continue
                conf = None
                key = int(pitch) - 21  # A0
                if frame_mat is not None and 0 <= key < frame_mat.shape[1]:
                    f0, f1 = int(on * fps), max(int(on * fps) + 1, int(off * fps))
                    span = frame_mat[f0:f1, key]
                    conf = round(float(span.mean()), 4) if len(span) else None
                raw.append((float(on), float(off), int(pitch), conf, int(vel) if vel is not None else None))
            for pev in result.get("est_pedal_events", []):
                if isinstance(pev, dict):
                    pedal_events.append({k: float(v) for k, v in pev.items() if isinstance(v, (int, float))})
                elif len(pev) >= 2:
                    pedal_events.append({"onset": float(pev[0]), "offset": float(pev[1])})
            events = _make_events(raw)
            removed = 0
            if cfg.suppress_release_echoes:
                events, removed = suppress_release_echoes(events)
            runtime = time.perf_counter() - t0
            warnings = [
                "Velocity is reported by the model (uncalibrated). "
                "Per-note confidence is the mean frame activity over the note, an uncalibrated model score."
            ]
            if removed:
                warnings.append(
                    f"Removed {removed} brief same-pitch fragment(s) that began within 50 ms of the previous "
                    "note's release (release echoes); review fast repeated notes."
                )
            return TranscriptionResult(
                events=events,
                backend=self.name,
                model=self.model_id,
                model_version=self._version(),
                runtime_sec=round(runtime, 3),
                device=str(device),
                pedal_events=pedal_events,
                warnings=warnings,
            )
        except (BackendUnavailable, TranscriptionCancelled):
            raise
        except Exception as exc:  # pragma: no cover - model/runtime-specific
            raise BackendUnavailable(f"ByteDance piano transcription failed: {type(exc).__name__}: {exc}") from exc


class SwiftF0Backend:
    """Monophonic pitch tracker and note segmenter for one melody line.

    Selected for Indian melody (Sargam) mode: the tracker follows a continuous
    F0 contour and segments it into notes. It does not separate chords or
    overlapping parts. The model is ONNX (CPU) and bundled with the package.
    """

    name = "swift_f0"
    model_id = "SwiftF0 0.3.0 monophonic F0 + notes (ONNX Runtime, CPU)"
    _detector = None

    @classmethod
    def _version(cls) -> str | None:
        try:
            from importlib.metadata import version

            return version("swift-f0")
        except Exception:
            return None

    @classmethod
    def _get_detector(cls):
        if cls._detector is None:
            from swift_f0 import SwiftF0

            # spin=False keeps idle CPU low between jobs in the local server.
            cls._detector = SwiftF0(threads=4, spin=False)
        return cls._detector

    def available(self) -> bool:
        try:
            import swift_f0
        except Exception:
            return False
        return Path(swift_f0.__file__).with_name("model.onnx").exists()

    def transcribe(self, wav_path: str | Path, cfg: TranscriptionConfig) -> TranscriptionResult:
        t0 = time.perf_counter()
        try:
            from swift_f0 import segment_notes
        except Exception as exc:  # pragma: no cover - environment-specific
            raise BackendUnavailable(f"SwiftF0 could not be imported: {exc}") from exc
        try:
            import librosa
            import math

            import numpy as np

            detector = self._get_detector()
            # SwiftF0 works at 16 kHz mono. The pipeline's analysis WAV is 22.05 kHz.
            y, sr = librosa.load(str(wav_path), sr=16000, mono=True)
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
                model_version=self._version(),
                runtime_sec=round(runtime, 3),
                device="cpu",
                tuning_cents=tuning_cents,
                warnings=warnings,
                f0_contour=f0_contour,
            )
        except (BackendUnavailable, TranscriptionCancelled):
            raise
        except Exception as exc:  # pragma: no cover - runtime-specific
            raise BackendUnavailable(f"SwiftF0 transcription failed: {type(exc).__name__}: {exc}") from exc


BACKENDS = {
    "basic_pitch": BasicPitchBackend,
    "bytedance_piano": ByteDancePianoBackend,
    "swift_f0": SwiftF0Backend,
}


def resolve_backend_name(name: str, mode: str = "solo_piano") -> str:
    if name == "auto":
        return "swift_f0" if mode == "indian_melody" else "basic_pitch"
    if name not in BACKENDS:
        raise BackendUnavailable(f"Unknown backend '{name}'. Choices: {sorted(BACKENDS)}")
    return name


def transcribe_audio(
    wav_path: str | Path,
    cfg: TranscriptionConfig,
    *,
    progress_cb: TranscribeProgressCallback | None = None,
    cancel_event=None,
) -> TranscriptionResult:
    """Run the selected backend on a decoded PCM WAV file."""
    # Optional conservative denoising for noisy microphone recordings.
    actual_wav: str | Path = wav_path
    tmp_dir_obj = None
    extra_warnings: list[str] = []
    if cfg.denoise in ("auto", "on"):
        try:
            from .acoustics import analyze_acoustic_profile, denoise_audio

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
                denoise_audio(wav_path, cleaned_wav)
                actual_wav = cleaned_wav
                extra_warnings.append("Conservative noise reduction was applied before note detection.")
        except Exception:
            actual_wav = wav_path

    try:
        if cfg.mode == "multi_instrument":
            from .separate import transcribe_multi_instrument

            t0 = time.perf_counter()
            sep_dir = Path(wav_path).parent / "stems"
            multi = transcribe_multi_instrument(actual_wav, sep_dir, cfg)
            return TranscriptionResult(
                events=multi["events"],
                backend="dsp_multi_instrument",
                model="HPSS + spectral masking (Basic Pitch + SwiftF0 + drum band detector)",
                model_version=None,
                runtime_sec=round(time.perf_counter() - t0, 3),
                device="cpu",
                warnings=extra_warnings + list(multi["warnings"]),
            )

        name = resolve_backend_name(cfg.backend, cfg.mode)
        backend_inst = BACKENDS[name]()
        if name in ("bytedance_piano", "basic_pitch"):
            result = backend_inst.transcribe(
                actual_wav,
                cfg,
                progress_cb=progress_cb,
                cancel_event=cancel_event,
            )
        else:
            result = backend_inst.transcribe(actual_wav, cfg)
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


def backend_status() -> dict:
    status: dict = {}
    for name, cls in BACKENDS.items():
        inst = cls()
        available = True
        detail = "ready"
        if hasattr(inst, "available"):
            available = bool(inst.available())
            if name == "swift_f0":
                detail = "ready (monophonic melody tracker)" if available else "not installed (install swift-f0)"
            elif name == "bytedance_piano":
                detail = (
                    "checkpoint present (high-resolution piano: notes, velocity and sustain pedal)"
                    if available
                    else "checkpoint missing (run: sscribe backends --download-piano)"
                )
            else:
                detail = "ready" if available else "unavailable"
        status[name] = {
            "available": available,
            "detail": detail,
            "model": getattr(inst, "model_id", name),
        }
    return status
