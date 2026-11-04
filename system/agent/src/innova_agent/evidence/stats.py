"""Small statistics for the evidence reports: mean, quantiles (linear, as DuckDB `quantile_cont`)
and the Wilson score interval. No numpy."""

import math
from collections.abc import Sequence

WILSON_Z = 1.96
"""95 % two-sided."""


def mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def quantile(values: Sequence[float], q: float) -> float | None:
    """Linear interpolation between order statistics (`quantile_cont`); None when empty."""
    if not 0.0 <= q <= 1.0:
        raise ValueError(f"quantile must be within [0, 1], not {q}")
    if not values:
        return None
    ordered = sorted(values)
    pos = q * (len(ordered) - 1)
    low = math.floor(pos)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def wilson(successes: int, n: int, z: float = WILSON_Z) -> tuple[float | None, float | None]:
    """Wilson score interval of `successes / n`; (None, None) when n = 0."""
    if successes < 0 or n < 0 or successes > n:
        raise ValueError(f"need 0 <= successes <= n, got {successes} / {n}")
    if n == 0:
        return None, None
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def share(part: int | float, whole: int | float) -> float | None:
    return part / whole if whole else None
