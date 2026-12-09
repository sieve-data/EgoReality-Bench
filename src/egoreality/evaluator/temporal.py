"""Interval arithmetic for entity matching and evaluation."""

from collections.abc import Iterable, Sequence

TOLERANCE_S = 1e-6


type Span = tuple[float, float]


def union(spans: Iterable[Span]) -> list[Span]:
    """Merge overlapping or touching spans; positive gaps stay gaps."""
    merged: list[Span] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1] + TOLERANCE_S:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def duration(spans: Iterable[Span]) -> float:
    return sum(end - start for start, end in union(spans))


def overlap(a: Iterable[Span], b: Iterable[Span]) -> float:
    """Duration covered by both span sets (each set unioned first)."""
    left, right = union(a), union(b)
    total, i, j = 0.0, 0, 0
    while i < len(left) and j < len(right):
        start = max(left[i][0], right[j][0])
        end = min(left[i][1], right[j][1])
        if end > start:
            total += end - start
        if left[i][1] < right[j][1]:
            i += 1
        else:
            j += 1
    return total


def iou(a: Sequence[Span], b: Sequence[Span]) -> float:
    """Overlap over union of two span sets, preserving inactive gaps."""
    shared = overlap(a, b)
    either = duration(a) + duration(b) - shared
    return shared / either if either > 0 else 0.0
