"""Evaluation metrics for note-event detection and timing analysis.

- Pitch + onset: one-to-one matching (same MIDI pitch, onset within tolerance).
- Onset + offset: independently match notes with offset within
  max(offset_tolerance_sec, offset_ratio * reference_duration).
- All results are counts; ratios state numerator and denominator.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable

from .schema import NoteEvent


@dataclass
class MatchReport:
    tolerance_onset_sec: float
    tolerance_offset_sec: float
    offset_ratio: float
    ref_count: int
    est_count: int
    tp: int
    fp: int
    fn: int
    offset_tp: int
    offset_fp: int  # all estimates unmatched under the stricter criterion
    onset_errors: list[float] = field(default_factory=list)
    offset_errors: list[float] = field(default_factory=list)
    matched_pairs: list[dict] = field(default_factory=list)
    missed: list[dict] = field(default_factory=list)
    extra: list[dict] = field(default_factory=list)
    mistimed: list[dict] = field(default_factory=list)

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if (self.tp + self.fp) else 0.0

    @property
    def recall(self) -> float:
        return self.tp / (self.tp + self.fn) if (self.tp + self.fn) else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if (p + r) else 0.0

    @property
    def offset_precision(self) -> float:
        return self.offset_tp / (self.offset_tp + self.offset_fp) if (self.offset_tp + self.offset_fp) else 0.0

    @property
    def offset_recall(self) -> float:
        return self.offset_tp / self.ref_count if self.ref_count else 0.0

    @property
    def offset_f1(self) -> float:
        p, r = self.offset_precision, self.offset_recall
        return 2 * p * r / (p + r) if (p + r) else 0.0

    def summary(self) -> dict:
        onset_err = self.onset_errors
        off_err = self.offset_errors
        return {
            "tolerances": {
                "onset_sec": self.tolerance_onset_sec,
                "offset_sec": self.tolerance_offset_sec,
                "offset_ratio": self.offset_ratio,
            },
            "counts": {"ref": self.ref_count, "est": self.est_count, "tp": self.tp, "fp": self.fp, "fn": self.fn},
            "pitch_onset": {
                "precision": round(self.precision, 4),
                "recall": round(self.recall, 4),
                "f1": round(self.f1, 4),
                "numerator": f"{self.tp} matched",
                "denominator": f"{self.tp + self.fp} estimated / {self.tp + self.fn} reference",
            },
            "onset_offset": {
                "precision": round(self.offset_precision, 4),
                "recall": round(self.offset_recall, 4),
                "f1": round(self.offset_f1, 4),
                "offset_tp": self.offset_tp,
                "offset_fp": self.offset_fp,
                "offset_mistimed": self.tp - self.offset_tp,
            },
            "onset_error_sec": {
                "mean_abs": round(float(sum(abs(e) for e in onset_err) / len(onset_err)), 4) if onset_err else None,
                "max_abs": round(max((abs(e) for e in onset_err), default=0.0), 4) if onset_err else None,
                "median_signed": round(float(sorted(onset_err)[len(onset_err) // 2]), 4) if onset_err else None,
            },
            "offset_error_sec": {
                "mean_abs": round(float(sum(abs(e) for e in off_err) / len(off_err)), 4) if off_err else None,
                "max_abs": round(max((abs(e) for e in off_err), default=0.0), 4) if off_err else None,
            },
            "examples": {
                "missed": self.missed[:5],
                "extra": self.extra[:5],
                "mistimed": self.mistimed[:5],
            },
        }


def _as_tuple(ev) -> tuple[float, float, int]:
    if isinstance(ev, NoteEvent):
        return ev.onset, ev.offset, ev.pitch
    if isinstance(ev, dict):
        return float(ev["onset"]), float(ev["offset"]), int(ev["pitch"])
    return float(ev[0]), float(ev[1]), int(ev[2])


def match_notes(
    reference: Iterable,
    estimated: Iterable,
    *,
    onset_tolerance: float = 0.05,
    offset_tolerance: float = 0.05,
    offset_ratio: float = 0.2,
) -> MatchReport:
    """Maximum cardinality on two sparse graphs, using inclusive time windows."""
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import maximum_bipartite_matching

    ref = [_as_tuple(e) for e in reference]
    est = [_as_tuple(e) for e in estimated]
    by_pitch = defaultdict(list)
    for j, (eo, _, ep) in enumerate(est):
        by_pitch[ep].append((eo, j))
    for values in by_pitch.values():
        values.sort()
    onset_edges, strict_edges = [], []
    # Protect exact boundary cases such as 1.05 - 1.0 from float roundoff.
    eps = 1e-10
    for i, (ro, rf, rp) in enumerate(ref):
        values = by_pitch[rp]
        lo = bisect_left(values, (ro - onset_tolerance - eps, -1))
        hi = bisect_right(values, (ro + onset_tolerance + eps, len(est)))
        for _, j in values[lo:hi]:
            onset_edges.append((i, j))
            if abs(rf - est[j][1]) <= max(offset_tolerance, offset_ratio * (rf - ro)) + eps:
                strict_edges.append((i, j))

    def matching(edges):
        if not edges:
            return []
        rows, cols = zip(*edges)
        graph = csr_matrix(([1] * len(edges), (rows, cols)), shape=(len(ref), len(est)))
        return [(i, int(j)) for i, j in enumerate(maximum_bipartite_matching(graph, perm_type='column')) if j >= 0]

    strict = matching(strict_edges)
    pairs = matching(onset_edges)
    if len(strict) == len(pairs):
        pairs = strict
    used_r = {i for i, _ in pairs}
    used_e = {j for _, j in pairs}
    strict_refs = {i for i, _ in strict}

    report = MatchReport(
        tolerance_onset_sec=onset_tolerance,
        tolerance_offset_sec=offset_tolerance,
        offset_ratio=offset_ratio,
        ref_count=len(ref),
        est_count=len(est),
        tp=len(pairs),
        fp=len(est) - len(pairs),
        fn=len(ref) - len(pairs),
        offset_tp=len(strict),
        offset_fp=len(est) - len(strict),
    )
    for i, j in sorted(pairs):
        ro, rf, rp = ref[i]
        eo, ef, ep = est[j]
        on_err = eo - ro
        off_err = ef - rf
        report.onset_errors.append(on_err)
        report.offset_errors.append(off_err)
        if i not in strict_refs and abs(off_err) > max(offset_tolerance, offset_ratio * (rf - ro)) + eps:
            report.mistimed.append(
                {"pitch": rp, "ref_onset": round(ro, 3), "est_onset": round(eo, 3),
                 "ref_offset": round(rf, 3), "est_offset": round(ef, 3), "offset_error": round(off_err, 3)}
            )
        report.matched_pairs.append(
            {"ref": [ro, rf, rp], "est": [eo, ef, ep], "onset_error": round(on_err, 4)}
        )
    for i, (ro, rf, rp) in enumerate(ref):
        if i not in used_r:
            report.missed.append({"pitch": rp, "onset": round(ro, 3), "offset": round(rf, 3)})
    for j, (eo, ef, ep) in enumerate(est):
        if j not in used_e:
            report.extra.append({"pitch": ep, "onset": round(eo, 3), "offset": round(ef, 3)})
    return report


def aggregate_reports(reports: dict[str, MatchReport]) -> dict:
    total_tp = sum(r.tp for r in reports.values())
    total_fp = sum(r.fp for r in reports.values())
    total_fn = sum(r.fn for r in reports.values())
    total_otp = sum(r.offset_tp for r in reports.values())
    total_ref = sum(r.ref_count for r in reports.values())
    p = total_tp / (total_tp + total_fp) if (total_tp + total_fp) else 0.0
    rcl = total_tp / (total_tp + total_fn) if (total_tp + total_fn) else 0.0
    f1 = 2 * p * rcl / (p + rcl) if (p + rcl) else 0.0
    op = total_otp / (total_tp + total_fp) if total_tp + total_fp else 0.0
    orc = total_otp / total_ref if total_ref else 0.0
    of1 = 2 * op * orc / (op + orc) if (op + orc) else 0.0
    return {
        "fixtures": len(reports),
        "micro": {
            "tp": total_tp, "fp": total_fp, "fn": total_fn,
            "pitch_onset_precision": round(p, 4),
            "pitch_onset_recall": round(rcl, 4),
            "pitch_onset_f1": round(f1, 4),
            "onset_offset_offset_accuracy": round(total_otp / total_tp, 4) if total_tp else 0.0,
            "onset_offset_precision": round(op, 4),
            "onset_offset_recall": round(orc, 4),
            "onset_offset_f1": round(of1, 4),
        },
        "per_fixture": {name: rep.summary() for name, rep in reports.items()},
    }
