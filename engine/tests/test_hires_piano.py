"""High-resolution piano backend: restricted checkpoint loading and release-echo removal."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from torch.serialization import MAGIC_NUMBER

from sc_engine.safe_checkpoint import ALLOWED_GLOBALS, UnsafeCheckpointError, load_checkpoint
from sc_engine.schema import NoteEvent, TranscriptionConfig
from sc_engine.transcribe import (
    ByteDancePianoBackend,
    TranscriptionCancelled,
    _format_eta,
    _forward_with_progress,
    backend_status,
    suppress_release_echoes,
)


def _ev(pitch: int, onset: float, offset: float, velocity: int = 70, index: int = 1) -> NoteEvent:
    return NoteEvent(
        id=f"ev-{index:04d}",
        pitch=pitch,
        onset=onset,
        offset=offset,
        velocity=velocity,
        confidence=0.9,
        confidence_kind="uncalibrated_model_score",
        instrument="piano",
        source="model",
    )


def test_release_echo_is_removed_but_repeated_notes_survive():
    events = [
        _ev(60, 0.30, 0.75, velocity=70, index=1),
        _ev(60, 0.758, 0.83, velocity=29, index=2),  # echo: 8 ms after release, much softer
        _ev(60, 1.00, 1.45, velocity=68, index=3),  # a real repeat: 170 ms after the echo ends
        _ev(62, 1.00, 1.45, velocity=70, index=4),  # another pitch starting at the same moment is untouched
    ]
    kept, removed = suppress_release_echoes(events)
    assert removed == 1
    assert [e.id for e in kept] == ["ev-0001", "ev-0003", "ev-0004"]


def test_release_echo_threshold_drops_exactly_80_percent_velocity():
    events = [
        _ev(60, 0.30, 0.75, velocity=100, index=1),
        _ev(60, 0.76, 0.85, velocity=80, index=2),  # exactly 80% as loud, <= 50 ms gap, <= 200 ms duration
    ]
    kept, removed = suppress_release_echoes(events)
    assert removed == 1
    assert [e.id for e in kept] == ["ev-0001"]


@pytest.mark.parametrize(
    "onset,offset,velocity",
    [
        (0.81, 0.88, 30),  # 60 ms after the release
        (0.76, 1.10, 30),  # starts right after the release but is long: a held note, not an echo
        (0.758, 0.83, 69),  # as loud as the note before it: a repeated strike
        (0.925, 1.00, 30),  # well after the release
    ],
)
def test_notes_that_are_not_release_echoes_are_kept(onset, offset, velocity):
    events = [_ev(60, 0.30, 0.75, index=1), _ev(60, onset, offset, velocity=velocity, index=2)]
    kept, removed = suppress_release_echoes(events)
    assert removed == 0
    assert len(kept) == 2


def test_release_echo_removal_can_be_switched_off_in_config():
    cfg = TranscriptionConfig.from_dict({"backend": "bytedance_piano", "suppress_release_echoes": False})
    assert cfg.suppress_release_echoes is False
    assert "suppress_release_echoes" in TranscriptionConfig().to_dict()
    with pytest.raises(Exception):
        TranscriptionConfig.from_dict({"suppress_release_echoes": "yes"})


def test_allowlist_contains_no_executable_or_import_machinery():
    for module, name in ALLOWED_GLOBALS:
        assert module in ("collections", "torch", "torch._utils")
        assert "import" not in name.lower() and "eval" not in name.lower() and "builtin" not in module


def _save_legacy(obj: object, path: Path) -> None:
    """Write a real pre-1.6-format checkpoint (the format torch.load refuses with weights_only=True)."""
    torch = pytest.importorskip("torch")
    torch.save(obj, path, _use_new_zipfile_serialization=False)
    assert not zipfile.is_zipfile(path)


def test_legacy_pickle_with_a_forbidden_class_is_rejected(tmp_path: Path):
    path = tmp_path / "hostile.pth"
    _save_legacy({"model": {"weights": set([1.0])}}, path)
    with pytest.raises(UnsafeCheckpointError):
        load_checkpoint(path)


def test_legacy_state_dictionary_of_tensors_loads(tmp_path: Path):
    torch = pytest.importorskip("torch")
    path = tmp_path / "legacy.pth"
    _save_legacy({"model": {"w": torch.zeros(2, 3)}}, path)
    assert load_checkpoint(path)["model"]["w"].shape == (2, 3)


def test_modern_state_dictionary_loads_through_the_safe_path(tmp_path: Path):
    torch = pytest.importorskip("torch")
    path = tmp_path / "modern.pth"
    torch.save({"model": {"w": torch.zeros(2, 3)}}, path)
    state = load_checkpoint(path)
    assert state["model"]["w"].shape == (2, 3)


def test_backend_status_reports_the_piano_checkpoint_and_download_hint():
    entry = backend_status()["bytedance_piano"]
    assert isinstance(entry["available"], bool)
    assert "download-piano" in entry["detail"] or "checkpoint present" in entry["detail"]


@pytest.mark.skipif(not ByteDancePianoBackend().available(), reason="high-resolution piano checkpoint not installed")
def test_high_resolution_piano_transcribes_a_chord_fixture_with_usable_confidence():
    from sc_engine.media import extract_audio
    from sc_engine.transcribe import transcribe_audio

    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "dev" / "dev_01_triad_chords.wav"
    wav = extract_audio(fixture, fixture.with_name("dev_01_triad_chords.analysis.wav"), 22050, 1)
    try:
        result = transcribe_audio(str(wav), TranscriptionConfig(backend="bytedance_piano"))
    finally:
        Path(wav).unlink(missing_ok=True)
    assert result.backend == "bytedance_piano"
    assert len(result.events) >= 15
    # Every note must carry a real frame-activity score: a zero would be discarded by notation cleaning.
    assert all(e.confidence is not None and e.confidence > 0.0 for e in result.events)
    assert all(e.velocity is not None and 0 < e.velocity < 128 for e in result.events)
    assert all(e.duration > 0 for e in result.events)
    # High-resolution piano does not run Basic Pitch offset refinement.
    assert result.original_offsets == {}


def test_format_eta_renders_seconds_and_minutes():
    assert _format_eta(12.2) == "12s"
    assert _format_eta(60) == "1m"
    assert _format_eta(125) == "2m 5s"


def test_forward_with_progress_emits_segment_updates_and_cancels():
    import threading

    import numpy as np
    import torch

    class _DummyModel(torch.nn.Module):
        def forward(self, x):
            return {"frame_output": torch.zeros((x.shape[0], 4, 88))}

    segments = np.zeros((3, 160), dtype=np.float32)
    updates: list[tuple[float, str]] = []
    out = _forward_with_progress(
        _DummyModel(),
        segments,
        torch.device("cpu"),
        progress_cb=lambda frac, msg: updates.append((frac, msg)),
    )
    assert out["frame_output"].shape == (3, 4, 88)
    assert len(updates) == 3
    assert updates[0][0] < updates[1][0] < updates[2][0]
    assert "1/3 segments" in updates[0][1]
    assert "3/3 segments" in updates[2][1]

    cancel = threading.Event()
    calls = 0

    def _cb(_frac: float, _msg: str) -> None:
        nonlocal calls
        calls += 1
        cancel.set()

    with pytest.raises(TranscriptionCancelled):
        _forward_with_progress(
            _DummyModel(),
            segments,
            torch.device("cpu"),
            progress_cb=_cb,
            cancel_event=cancel,
        )
    assert calls == 1
