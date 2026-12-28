"""Restricted loading of legacy (pre-zipfile) PyTorch checkpoints.

PyTorch's ``torch.load(weights_only=True)`` refuses checkpoints saved before
PyTorch 1.6, and the usual advice is to fall back to ``weights_only=False``,
which runs whatever the pickle references. A model checkpoint is tensors in a
plain dictionary and needs nothing else, so the legacy format is unpickled
here through an allowlist: any other class reference aborts the load.
"""

from __future__ import annotations

import pickle
import types
from pathlib import Path

import torch

# (module, name) pairs a state dictionary may legitimately reference.
ALLOWED_GLOBALS: frozenset[tuple[str, str]] = frozenset(
    {
        ("collections", "OrderedDict"),
        ("torch._utils", "_rebuild_tensor_v2"),
        ("torch._utils", "_rebuild_parameter"),
        ("torch", "Size"),
    }
)


class UnsafeCheckpointError(RuntimeError):
    """The checkpoint references code outside the tensor allowlist."""


def _load_legacy(handle, device: str) -> dict:
    from torch.serialization import _legacy_load

    referenced: set[tuple[str, str]] = set()

    class _RestrictedUnpickler(pickle.Unpickler):
        def find_class(self, module: str, name: str) -> object:
            key = (module, name)
            if key not in ALLOWED_GLOBALS:
                raise UnsafeCheckpointError(
                    f"Checkpoint references {module}.{name}, which is not a tensor or dictionary type. "
                    "Refusing to load it."
                )
            referenced.add(key)
            return super().find_class(module, name)

    # torch reads the legacy header pickles through pickle_module.load, so route
    # those through the restricted class as well.
    def _restricted_load(file, **_kwargs):
        return _RestrictedUnpickler(file).load()

    shim = types.SimpleNamespace(Unpickler=_RestrictedUnpickler, load=_restricted_load, __name__="pickle")
    state = _legacy_load(handle, map_location=device, pickle_module=shim)
    if not isinstance(state, dict):
        raise UnsafeCheckpointError("Checkpoint root is not a dictionary.")
    if not referenced <= ALLOWED_GLOBALS:
        raise UnsafeCheckpointError("Checkpoint contained unexpected references.")
    return state


def load_checkpoint(path: str | Path, device: str = "cpu") -> dict:
    """Return a checkpoint dict: the safe loader first, the allowlisted legacy loader second."""
    with open(path, "rb") as handle:
        try:
            return torch.load(handle, map_location=device, weights_only=True)
        except pickle.UnpicklingError:
            handle.seek(0)
            return _load_legacy(handle, device)
