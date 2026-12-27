"""Local multi-instrument stem separation and multi-part transcription.

Uses a 100% local, zero-download DSP pipeline (HPSS + spectral foreground /
background masking + band-split bass isolation) so mixed recordings can be
split into ``melody``, ``harmony``, ``bass`` and ``percussion`` stems, each
transcribed with the best-fit engine and assembled into a multi-part
``score_doc`` (with percussion on GM channel 10 / MIDI index 9).

If the user has separately installed ``demucs``, ``demucs_available()`` reports
it; otherwise the built-in ``dsp_hpss_spectral`` separator is used and clearly
labelled in metadata and warnings so limitations remain transparent.
"""

from __future__ import annotations

import importlib.util
import time
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from .schema import NoteEvent, TranscriptionConfig, validate_events


def demucs_available() -> bool:
    return importlib.util.find_spec("demucs") is not None


def separate_stems(
    wav_path: str | Path,
    out_dir: str | Path,
    *,
    sr: int = 22050,
) -> dict[str, Any]:
    """Separate a mix into ``bass``, ``harmony``, ``melody`` and ``percussion`` WAVs.

    Method:
    1. Harmonic-Percussive Source Separation (HPSS) isolates drum/transient energy.
    2. On the harmonic signal, soft frequency-band masking separates bass
       (<240 Hz fundamental + smooth rolloff to 360 Hz).
    3. On the mid/high harmonic residual, median-filter background subtraction
       (REPET-inspired spectral salience mask) separates the foreground lead
       ``melody`` from sustained chordal ``harmony``.
    """
    import librosa

    t0 = time.perf_counter()
    y, _sr = librosa.load(str(wav_path), sr=sr, mono=True)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if len(y) == 0:
        raise ValueError("Audio is empty")

    # 1. HPSS separation (harmonic vs percussive).
    y_harm, y_perc = librosa.effects.hpss(y, margin=(1.5, 2.0))

    # 2. STFT-domain masking on the harmonic stem.
    n_fft = 2048
    hop = 512
    S_h = librosa.stft(y_harm, n_fft=n_fft, hop_length=hop)
    mag = np.abs(S_h)
    phase = np.exp(1j * np.angle(S_h))
    freqs = librosa.fft_frequencies(sr=sr, n_fft=n_fft)[:, None]

    # Smooth low-band mask for bass (1.0 below 220 Hz, cosine fade to 0 at 380 Hz).
    bass_mask = np.clip((380.0 - freqs) / (380.0 - 220.0), 0.0, 1.0)
    bass_mask = 0.5 - 0.5 * np.cos(np.pi * bass_mask)
    S_bass = mag * bass_mask * phase
    S_mid = mag * (1.0 - bass_mask)

    # 3. Foreground/background separation on mid/high harmonic stem:
    #    a sustained background template (long horizontal median) models pads/chords;
    #    prominent peaks above the background form the lead melody soft mask.
    from scipy.ndimage import median_filter

    bg = median_filter(S_mid, size=(1, 17))
    fg = np.maximum(S_mid - bg, 0.0)
    denom = fg + bg + 1e-8
    mel_mask = np.clip((fg / denom) ** 1.5, 0.0, 1.0)
    harm_mask = 1.0 - mel_mask

    y_bass = librosa.istft(S_bass, hop_length=hop, length=len(y)).astype(np.float32)
    y_mel = librosa.istft(S_mid * mel_mask * phase, hop_length=hop, length=len(y)).astype(np.float32)
    y_acmp = librosa.istft(S_mid * harm_mask * phase, hop_length=hop, length=len(y)).astype(np.float32)
    y_perc = y_perc.astype(np.float32)

    stems_raw = {
        "bass": y_bass,
        "harmony": y_acmp,
        "melody": y_mel,
        "percussion": y_perc,
    }
    stem_paths: dict[str, str] = {}
    stem_energies: dict[str, float] = {}
    total_e = float(np.sum(np.square(y, dtype=np.float64))) + 1e-12
    for name, sig in stems_raw.items():
        path = out / f"{name}.wav"
        sf.write(str(path), np.clip(sig, -1.0, 1.0), sr)
        stem_paths[name] = str(path)
        stem_energies[name] = round(float(np.sum(np.square(sig, dtype=np.float64)) / total_e), 4)

    return {
        "method": "dsp_hpss_spectral",
        "demucs_available": demucs_available(),
        "sample_rate": sr,
        "duration_sec": round(len(y) / float(sr), 3),
        "stems": stem_paths,
        "energy_shares": stem_energies,
        "runtime_sec": round(time.perf_counter() - t0, 3),
    }


def detect_drum_events(
    wav_path: str | Path,
    *,
    min_rms_ratio: float = 0.15,
) -> list[NoteEvent]:
    """Classify percussive transients into GM kick (36), snare (38) and hi-hat (42)."""
    import librosa

    y, sr = librosa.load(str(wav_path), sr=22050, mono=True)
    if len(y) < 512:
        return []
    rms = float(np.sqrt(np.mean(np.square(y, dtype=np.float64))))
    if rms < 0.004:
        return []

    hop = 256
    onset_frames = librosa.onset.onset_detect(
        y=y, sr=sr, hop_length=hop, backtrack=False, units="frames",
    )
    if len(onset_frames) == 0:
        return []

    events: list[NoteEvent] = []
    win = int(0.06 * sr)
    peak_rms = 0.0
    hits: list[tuple[float, int, float]] = []
    for frame in onset_frames:
        sample = int(frame * hop)
        seg = y[sample: min(len(y), sample + win)]
        if len(seg) < 64:
            continue
        seg_rms = float(np.sqrt(np.mean(seg * seg)))
        peak_rms = max(peak_rms, seg_rms)
        n_fft = 1 << int(np.ceil(np.log2(len(seg))))
        spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg)), n=n_fft)) ** 2
        freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
        low_e = float(np.sum(spec[freqs < 160.0]))
        mid_e = float(np.sum(spec[(freqs >= 160.0) & (freqs < 2500.0)]))
        hi_e = float(np.sum(spec[freqs >= 3500.0]))
        tot = low_e + mid_e + hi_e + 1e-12
        # Map dominant spectral band to GM drum pitch.
        if low_e / tot >= 0.45:
            pitch = 36  # Acoustic Bass Drum
        elif hi_e / tot >= 0.50:
            pitch = 42  # Closed Hi-Hat
        else:
            pitch = 38  # Acoustic Snare
        hits.append((float(sample) / float(sr), pitch, seg_rms))

    threshold = peak_rms * min_rms_ratio
    idx = 1
    for t_on, pitch, seg_rms in hits:
        if seg_rms < threshold:
            continue
        vel = int(max(30, min(127, round(40 + 85 * (seg_rms / max(peak_rms, 1e-9))))))
        conf = round(float(min(1.0, seg_rms / max(peak_rms, 1e-9))), 4)
        events.append(
            NoteEvent(
                id=f"drum-{idx:04d}",
                pitch=pitch,
                onset=round(t_on, 4),
                offset=round(t_on + 0.08, 4),
                velocity=vel,
                confidence=conf,
                confidence_kind="relative_transient_energy",
                instrument="percussion",
                source="model",
            )
        )
        idx += 1
    validate_events(events)
    return events


def transcribe_multi_instrument(
    wav_path: str | Path,
    stems_dir: str | Path,
    cfg: TranscriptionConfig | None = None,
) -> dict[str, Any]:
    """Separate mix into stems and transcribe each stem into labelled NoteEvents."""
    from .transcribe import BasicPitchBackend, SwiftF0Backend

    cfg = cfg or TranscriptionConfig(mode="multi_instrument")
    t0 = time.perf_counter()
    sep = separate_stems(wav_path, stems_dir)
    energies = sep["energy_shares"]
    stems = sep["stems"]

    by_stem: dict[str, list[NoteEvent]] = {"melody": [], "harmony": [], "bass": [], "percussion": []}
    warnings: list[str] = [
        "Multi-instrument separation uses local DSP (HPSS + spectral masking), not a neural stem "
        "separator (Demucs). Stem bleed between overlapping instruments is expected.",
    ]

    # 1. Harmony / accompaniment (polyphonic Basic Pitch).
    if energies.get("harmony", 0.0) >= 0.02:
        try:
            h_cfg = TranscriptionConfig(
                backend="basic_pitch", mode="other_unvalidated",
                onset_threshold=cfg.onset_threshold, frame_threshold=cfg.frame_threshold,
                minimum_note_ms=cfg.minimum_note_ms, refine_offsets=False,
            )
            h_res = BasicPitchBackend().transcribe(stems["harmony"], h_cfg)
            by_stem["harmony"] = [
                NoteEvent(**{**e.to_dict(), "id": f"harm-{i:04d}", "instrument": "piano"})
                for i, e in enumerate(h_res.events, start=1)
            ]
        except Exception as exc:
            warnings.append(f"Harmony stem transcription failed: {exc}")

    # 2. Melody (SwiftF0 monophonic lead).
    if energies.get("melody", 0.0) >= 0.04:
        try:
            m_cfg = TranscriptionConfig(
                backend="swift_f0", mode="other_unvalidated",
                minimum_frequency=130.0, maximum_frequency=1400.0,
                pitch_hold_ms=cfg.pitch_hold_ms,
            )
            m_res = SwiftF0Backend().transcribe(stems["melody"], m_cfg)
            by_stem["melody"] = [
                NoteEvent(**{**e.to_dict(), "id": f"mel-{i:04d}", "instrument": "voice"})
                for i, e in enumerate(m_res.events, start=1)
            ]
        except Exception as exc:
            warnings.append(f"Melody stem transcription failed: {exc}")

    # 3. Bass (low-range SwiftF0, falling back to Basic Pitch if empty).
    if energies.get("bass", 0.0) >= 0.03:
        try:
            b_cfg = TranscriptionConfig(
                backend="swift_f0", mode="other_unvalidated",
                minimum_frequency=40.0, maximum_frequency=360.0,
                pitch_hold_ms=100.0,
            )
            b_res = SwiftF0Backend().transcribe(stems["bass"], b_cfg)
            by_stem["bass"] = [
                NoteEvent(**{**e.to_dict(), "id": f"bass-{i:04d}", "instrument": "bass"})
                for i, e in enumerate(b_res.events, start=1)
            ]
        except Exception as exc:
            warnings.append(f"Bass stem transcription failed: {exc}")

    # 4. Percussion transients -> GM drum pitches.
    if energies.get("percussion", 0.0) >= 0.05:
        try:
            by_stem["percussion"] = detect_drum_events(stems["percussion"])
        except Exception as exc:
            warnings.append(f"Percussion detection failed: {exc}")

    merged: list[NoteEvent] = []
    for key in ("melody", "harmony", "bass", "percussion"):
        merged.extend(by_stem[key])
    merged.sort(key=lambda e: (e.onset, e.pitch, e.id))
    validate_events(merged)

    return {
        "separation": sep,
        "events": merged,
        "events_by_stem": {k: [e.to_dict() for e in v] for k, v in by_stem.items()},
        "counts": {k: len(v) for k, v in by_stem.items()},
        "runtime_sec": round(time.perf_counter() - t0, 3),
        "warnings": warnings,
    }


def build_multipart_score_doc(
    events_by_stem: dict[str, list[NoteEvent | dict[str, Any]]],
    *,
    bpm: float = 120.0,
    meter: str = "4/4",
    key: str = "C major",
    title: str = "Multi-instrument transcription",
) -> dict[str, Any]:
    """Assemble per-stem NoteEvents into a validated multi-part ``score_doc``."""
    from .score_doc import DIVISIONS, meter_quarters, normalize_score_doc, qround, spell_midi

    bar_q = meter_quarters(meter)
    sec_to_q = lambda s: (float(s) * float(bpm)) / 60.0

    # Determine overall measure count.
    max_t = 0.0
    norm_stems: dict[str, list[dict[str, Any]]] = {}
    for stem_name, items in events_by_stem.items():
        lst = []
        for it in items:
            d = it.to_dict() if hasattr(it, "to_dict") else dict(it)
            max_t = max(max_t, float(d["offset"]))
            lst.append(d)
        norm_stems[stem_name] = lst

    n_measures = max(1, int(np.ceil(max(sec_to_q(max_t), bar_q) / bar_q)))

    part_specs = [
        ("melody", "p1", "Melody", "Mel.", "voice", "treble"),
        ("harmony", "p2", "Harmony", "Harm.", "piano", "treble"),
        ("bass", "p3", "Bass", "B.", "bass", "bass"),
        ("percussion", "p4", "Drums", "Dr.", "percussion", "percussion"),
    ]
    parts: list[dict[str, Any]] = []
    for stem_key, pid, pname, abbr, inst, clef in part_specs:
        items = norm_stems.get(stem_key) or []
        if not items and stem_key != "harmony":
            continue
        measures: list[dict[str, Any]] = []
        for m_idx in range(n_measures):
            m_num = m_idx + 1
            m_start_q = m_idx * bar_q
            m_end_q = m_start_q + bar_q
            # Quantize to 16th-note grid inside measure.
            step = 0.25
            notes_raw: list[dict[str, Any]] = []
            for ev in items:
                on_q = sec_to_q(ev["onset"])
                off_q = sec_to_q(ev["offset"])
                if off_q <= m_start_q + 1e-4 or on_q >= m_end_q - 1e-4:
                    continue
                loc_on = max(0.0, round((on_q - m_start_q) / step) * step)
                loc_off = min(bar_q, max(loc_on + step, round((off_q - m_start_q) / step) * step))
                if loc_on >= bar_q:
                    continue
                dur_q = qround(min(bar_q - loc_on, loc_off - loc_on))
                if dur_q <= 0:
                    continue
                pitch = int(ev["pitch"])
                notes_raw.append({
                    "id": f"{pid}-m{m_num}-n{len(notes_raw) + 1}",
                    "onset_q": qround(loc_on),
                    "dur_q": dur_q,
                    "pitch": pitch,
                    "spelled": spell_midi(pitch, key) if inst != "percussion" else "C4",
                    "rest": False,
                    "tie": None,
                    "source": "model",
                    "source_event_id": ev.get("id"),
                })

            # Build non-overlapping tiled voice 1 (chord notes share onset).
            by_on: dict[float, list[dict[str, Any]]] = {}
            for nr in notes_raw:
                by_on.setdefault(round(nr["onset_q"], 4), []).append(nr)
            cursor = 0.0
            voice_notes: list[dict[str, Any]] = []
            for on_val in sorted(by_on.keys()):
                if on_val < cursor - 1e-5:
                    continue
                if on_val > cursor + 1e-5:
                    gap = qround(on_val - cursor)
                    if gap >= 1.0 / DIVISIONS:
                        voice_notes.append({
                            "id": f"{pid}-m{m_num}-r{len(voice_notes) + 1}",
                            "onset_q": qround(cursor),
                            "dur_q": gap,
                            "rest": True,
                        })
                group = by_on[on_val]
                dur_grp = qround(min(bar_q - on_val, max(n["dur_q"] for n in group)))
                seen_p: set[int] = set()
                for n in group:
                    if n["pitch"] in seen_p:
                        continue
                    seen_p.add(n["pitch"])
                    voice_notes.append({**n, "dur_q": dur_grp})
                cursor = qround(on_val + dur_grp)
            if cursor < bar_q - 1e-5:
                voice_notes.append({
                    "id": f"{pid}-m{m_num}-r{len(voice_notes) + 1}",
                    "onset_q": qround(cursor),
                    "dur_q": qround(bar_q - cursor),
                    "rest": True,
                })

            measures.append({
                "number": m_num,
                "meter": meter,
                "key": key,
                "is_pickup": False,
                "voices": [{"staff": 0, "voice": 1, "notes": voice_notes}],
                "dynamics": [],
                "directions": [],
                "chords": [],
                "lyrics": [],
                "hairpins": [],
                "pedals": [],
            })
        parts.append({
            "id": pid,
            "name": pname,
            "abbreviation": abbr,
            "instrument": inst,
            "transpose": 0,
            "staves": [{"clef": clef}],
            "measures": measures,
        })

    if not parts:
        parts.append({
            "id": "p1",
            "name": "Harmony",
            "abbreviation": "Harm.",
            "instrument": "piano",
            "transpose": 0,
            "staves": [{"clef": "treble"}],
            "measures": [{
                "number": 1, "meter": meter, "key": key, "is_pickup": False,
                "voices": [{"staff": 0, "voice": 1, "notes": [
                    {"id": "p1-m1-r1", "onset_q": 0.0, "dur_q": bar_q, "rest": True},
                ]}],
            }],
        })

    doc = {
        "schema_version": "1.0.0",
        "title": title,
        "tempo_bpm": float(bpm),
        "divisions": DIVISIONS,
        "parts": parts,
        "slurs": [],
        "tempo_changes": [],
    }
    return normalize_score_doc(doc)
