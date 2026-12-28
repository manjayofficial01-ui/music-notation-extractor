"""Versioned data contracts for the transcription and notation engine.

Contracts
---------
- NoteEvent      : one detected or user-edited note, timing in seconds.
- BeatGrid       : timing/key analysis kept separate from note events.
- TranscriptionConfig : Phase 1 (audio -> note events) settings.
- ScoreSettings  : Phase 2 (note events -> notation) settings.

Unknown values are written as explicit ``null``/``None``. Model confidence is
labelled ``uncalibrated_model_score``; it is a ranking score, not a probability.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any
from datetime import datetime, timezone

SCHEMA_VERSION = "1.0.0"
VALIDATED_SCOPE = "solo_piano"
CONFIDENCE_KIND = "uncalibrated_model_score"

from .theory import SUPPORTED_KEYS, SUPPORTED_METERS  # noqa: F401  (re-exported contract constants)


class SchemaError(ValueError):
    """Raised when an object violates the engine data contract."""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class NoteEvent:
    id: str
    pitch: int
    onset: float
    offset: float
    velocity: int | None = None
    confidence: float | None = None
    confidence_kind: str | None = CONFIDENCE_KIND
    instrument: str | None = "piano"
    source: str = "model"
    edited: bool = False
    source_event_ids: list[str] = field(default_factory=list)
    pitch_bend: list[float] | None = None
    hand: str | None = None  # None = automatic staff assignment; "RH"/"LH" = user override

    @property
    def duration(self) -> float:
        return self.offset - self.onset

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "NoteEvent":
        allowed = {f.name for f in cls.__dataclass_fields__.values()}
        unknown = set(data) - allowed
        if unknown:
            raise SchemaError(f"Unknown NoteEvent field(s): {sorted(unknown)}")
        return cls(**data)


def validate_event(ev: NoteEvent) -> None:
    if not isinstance(ev.id, str) or not ev.id.strip():
        raise SchemaError("NoteEvent.id must be a non-empty string")
    if not isinstance(ev.pitch, int) or isinstance(ev.pitch, bool) or not 0 <= ev.pitch <= 127:
        raise SchemaError(f"Event {ev.id}: pitch must be an integer in [0, 127]")
    for name, val in (("onset", ev.onset), ("offset", ev.offset)):
        if not isinstance(val, (int, float)) or isinstance(val, bool) or val != val:
            raise SchemaError(f"Event {ev.id}: {name} must be a number")
    if ev.onset < 0:
        raise SchemaError(f"Event {ev.id}: onset must be >= 0")
    if ev.offset <= ev.onset:
        raise SchemaError(f"Event {ev.id}: offset must be greater than onset")
    if ev.velocity is not None and (
        not isinstance(ev.velocity, int) or isinstance(ev.velocity, bool) or not 0 <= ev.velocity <= 127
    ):
        raise SchemaError(f"Event {ev.id}: velocity must be an integer in [0, 127] or null")
    if ev.confidence is not None and not isinstance(ev.confidence, (int, float)):
        raise SchemaError(f"Event {ev.id}: confidence must be a number or null")
    if ev.hand is not None and ev.hand not in ("RH", "LH"):
        raise SchemaError(f"Event {ev.id}: hand must be 'RH', 'LH' or null")


def validate_events(events: list[NoteEvent]) -> None:
    seen: set[str] = set()
    for ev in events:
        validate_event(ev)
        if ev.id in seen:
            raise SchemaError(f"Duplicate event id: {ev.id}")
        seen.add(ev.id)


def new_event_id(events: list[NoteEvent]) -> str:
    used = {e.id for e in events}
    n = len(events) + 1
    while f"ev-{n:04d}" in used:
        n += 1
    return f"ev-{n:04d}"


@dataclass
class TranscriptionConfig:
    # basic_pitch | bytedance_piano | swift_f0 | auto
    # (auto: swift_f0 for indian_melody, basic_pitch for other modes)
    backend: str = "basic_pitch"
    # solo_piano (validated on synthetic piano) | indian_melody (monophonic, experimental)
    # | multi_instrument (local DSP stem separation, experimental) | other_unvalidated (experimental)
    mode: str = "solo_piano"
    onset_threshold: float = 0.6  # Basic Pitch; tuned on dev fixtures only (2026-12-17)
    frame_threshold: float = 0.75  # Basic Pitch; tuned on dev fixtures only; offsets remain approximate
    minimum_note_ms: float = 58.0
    minimum_frequency: float | None = None
    maximum_frequency: float | None = None
    melodia_trick: bool = True
    device: str = "cpu"
    pitch_hold_ms: float = 120.0  # SwiftF0 note-segmentation penalty (higher = fewer, longer notes)
    refine_offsets: bool = True  # Basic Pitch solo piano only
    detect_octaves: bool = True  # Spectral octave-doubling recovery for solo piano
    detect_pedal: bool = True  # Acoustic proxy sustain-pedal detection for solo piano
    suppress_release_echoes: bool = True  # high-resolution piano only; drop brief same-pitch release fragments
    denoise: str = "auto"  # off | auto | on (conservative rumble + spectral gate for noisy mics)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "TranscriptionConfig":
        if not data:
            return cls()
        allowed = {f.name for f in cls.__dataclass_fields__.values()}
        unknown = set(data) - allowed
        if unknown:
            raise SchemaError(f"Unknown TranscriptionConfig field(s): {sorted(unknown)}")
        cfg = cls(**data)
        if not isinstance(cfg.refine_offsets, bool):
            raise SchemaError("refine_offsets must be a boolean")
        if not isinstance(cfg.detect_octaves, bool):
            raise SchemaError("detect_octaves must be a boolean")
        if not isinstance(cfg.detect_pedal, bool):
            raise SchemaError("detect_pedal must be a boolean")
        if not isinstance(cfg.suppress_release_echoes, bool):
            raise SchemaError("suppress_release_echoes must be a boolean")
        if cfg.denoise not in ("off", "auto", "on"):
            raise SchemaError(f"Unsupported denoise mode: {cfg.denoise}")
        if cfg.backend not in ("basic_pitch", "bytedance_piano", "swift_f0", "auto"):
            raise SchemaError(f"Unsupported backend: {cfg.backend}")
        if cfg.mode not in ("solo_piano", "indian_melody", "multi_instrument", "other_unvalidated"):
            raise SchemaError(f"Unsupported mode: {cfg.mode}")
        if not isinstance(cfg.pitch_hold_ms, (int, float)) or isinstance(cfg.pitch_hold_ms, bool) or not 0 <= cfg.pitch_hold_ms <= 1000:
            raise SchemaError("pitch_hold_ms must be between 0 and 1000")
        return cfg


@dataclass
class BeatGrid:
    method: str
    bpm: float | None
    beats: list[float]
    downbeats: list[float] = field(default_factory=list)
    meter: str = "4/4"
    meter_confidence: float | None = None
    meter_ambiguous: bool = True
    key: str | None = None
    key_confidence: float | None = None
    key_ambiguous: bool = True
    tempo_stability: str = "unknown"  # steady | variable | unknown
    tempo_cv: float | None = None
    note: str | None = None
    meter_grouping: str | None = None  # e.g. "2+3", "2+2+3", "3+3"
    meter_candidates: list[dict[str, Any]] = field(default_factory=list)
    key_candidates: list[dict[str, Any]] = field(default_factory=list)
    # Quarter-note duration of one tracked beat in ``beats`` (1.0 for simple
    # quarter-note pulse, 1.5 for dotted-quarter beat in compound meter, 0.5 for
    # eighth-note pulse). ``bpm`` is always quarter-note BPM (quarters per minute).
    beat_unit_q: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BeatGrid":
        allowed = {f.name for f in cls.__dataclass_fields__.values()}
        unknown = set(data) - allowed
        if unknown:
            raise SchemaError(f"Unknown BeatGrid field(s): {sorted(unknown)}")
        return cls(**data)


@dataclass
class ScoreSettings:
    """User-facing musical assumptions. All fields are optional overrides."""

    time_signature: str | None = None
    key: str | None = None
    tempo_bpm: float | None = None
    grid: int = 16  # divisions per whole note: 4, 8, 16, 32, 64
    triplets: bool = False
    pickup_beats: float | None = None  # denominator-unit beats in bar 1 (None = auto)
    min_confidence: float = 0.35  # applied to uncalibrated model score
    reduce_harmonic_bleed: bool = True
    min_note_ms: float = 50.0
    meter_changes: list[dict[str, Any]] = field(default_factory=list)
    key_changes: list[dict[str, Any]] = field(default_factory=list)
    beat_origin: float | None = None
    emit_dynamics: bool = False  # off by default: model velocity is uncalibrated
    emit_chord_symbols: bool = True
    chord_overrides: dict[str, str] = field(default_factory=dict)  # measure number -> symbol, e.g. {"1": "Am"}
    title: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ScoreSettings":
        if not data:
            return cls()
        allowed = {f.name for f in cls.__dataclass_fields__.values()}
        unknown = set(data) - allowed
        if unknown:
            raise SchemaError(f"Unknown ScoreSettings field(s): {sorted(unknown)}")
        cfg = cls(**data)
        if cfg.grid not in (4, 8, 16, 32, 64):
            raise SchemaError("grid must be one of 4, 8, 16, 32, 64")
        if cfg.pickup_beats is not None and (
            not isinstance(cfg.pickup_beats, (int, float))
            or isinstance(cfg.pickup_beats, bool)
            or not 0.0 <= float(cfg.pickup_beats) <= 64.0
        ):
            raise SchemaError("pickup_beats must be a number in [0, 64] or null")
        if cfg.time_signature is not None and cfg.time_signature not in SUPPORTED_METERS:
            raise SchemaError(f"Unsupported time signature: {cfg.time_signature}")
        if cfg.key is not None and cfg.key not in SUPPORTED_KEYS:
            raise SchemaError(f"Unsupported key: {cfg.key}")
        if cfg.tempo_bpm is not None and not (20 <= cfg.tempo_bpm <= 400):
            raise SchemaError("tempo_bpm must be between 20 and 400")
        if not 0.0 <= cfg.min_confidence <= 1.0:
            raise SchemaError("min_confidence must be in [0, 1]")
        if not isinstance(cfg.emit_chord_symbols, bool):
            raise SchemaError("emit_chord_symbols must be a boolean")
        if cfg.chord_overrides is None:
            cfg.chord_overrides = {}
        if not isinstance(cfg.chord_overrides, dict):
            raise SchemaError("chord_overrides must be an object of measure number -> chord symbol")
        for measure_key, symbol in cfg.chord_overrides.items():
            try:
                measure_num = int(str(measure_key))
            except ValueError as exc:
                raise SchemaError(f"chord_overrides key '{measure_key}' must be a measure number") from exc
            if measure_num < 1:
                raise SchemaError(f"chord_overrides key '{measure_key}' must be >= 1")
            if not isinstance(symbol, str) or not symbol.strip() or len(symbol) > 24:
                raise SchemaError(f"chord_overrides value for measure {measure_key} must be a short chord symbol")
        for change in cfg.meter_changes:
            if change.get("time_signature") not in SUPPORTED_METERS:
                raise SchemaError(f"Unsupported meter change: {change}")
            if not isinstance(change.get("measure"), int) or change["measure"] < 2:
                raise SchemaError(f"Invalid meter change measure: {change}")
        if cfg.key_changes is None:
            cfg.key_changes = []
        if not isinstance(cfg.key_changes, list):
            raise SchemaError("key_changes must be a list of {measure, key} objects")
        for change in cfg.key_changes:
            if not isinstance(change, dict) or change.get("key") not in SUPPORTED_KEYS:
                raise SchemaError(f"Unsupported key change: {change}")
            if not isinstance(change.get("measure"), int) or change["measure"] < 1:
                raise SchemaError(f"Invalid key change measure: {change}")
        return cfg


def event_document(
    events: list[NoteEvent],
    *,
    duration_sec: float | None,
    config: TranscriptionConfig | None = None,
    source_file: str | None = None,
) -> dict[str, Any]:
    validate_events(events)
    return {
        "schema_version": SCHEMA_VERSION,
        "validated_scope": VALIDATED_SCOPE,
        "kind": "note_events",
        "created_utc": utc_now(),
        "source_file": source_file,
        "duration_sec": duration_sec,
        "config": config.to_dict() if config else None,
        "events": [e.to_dict() for e in events],
    }


def load_event_document(data: dict[str, Any]) -> tuple[list[NoteEvent], dict[str, Any]]:
    events = [NoteEvent.from_dict(e) for e in data.get("events", [])]
    validate_events(events)
    return events, {k: v for k, v in data.items() if k != "events"}
