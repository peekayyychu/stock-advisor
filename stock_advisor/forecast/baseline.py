"""Last-close estimates with bands based on historical price moves."""

from collections.abc import Sequence
from statistics import quantiles


def forecast_last_close(
    closes: Sequence[float], horizon: int
) -> list[tuple[float, float, float]]:
    last_close = closes[-1]
    bands = []
    for step in range(1, horizon + 1):
        moves = [abs(end / start - 1) for start, end in zip(closes, closes[step:])]
        radius = last_close * quantiles(moves, n=5, method="inclusive")[-1]
        bands.append((max(0.0, last_close - radius), last_close, last_close + radius))
    return bands
