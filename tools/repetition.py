"""Normalized delayed IQ correlation; this is not a protocol decoder."""
from __future__ import annotations

import numpy as np


def sliding_correlation(samples: np.ndarray, lag: int, width: int) -> np.ndarray:
    """Return C[n] for two width-sample windows starting at n and n+lag.

    Complex phase is retained. A repeated RF waveform can rotate in baseband;
    its correlation magnitude does not require a zero phase difference.
    Zero-energy window pairs return zero. No detection threshold is implied.
    """
    z = np.asarray(samples, dtype=np.complex128)
    if z.ndim != 1 or not np.isfinite(z).all():
        raise ValueError("samples must be a finite one-dimensional array")
    if not isinstance(lag, (int, np.integer)) or not isinstance(width, (int, np.integer)):
        raise ValueError("lag and width must be integers")
    if lag < 1 or width < 2 or lag + width > len(z):
        raise ValueError("lag and width must fit inside samples")

    def moving_sum(values: np.ndarray) -> np.ndarray:
        cumulative = np.concatenate(([0], np.cumsum(values)))
        return cumulative[width:] - cumulative[:-width]

    numerator = moving_sum(z[lag:] * z[:-lag].conj())
    earlier_energy = np.maximum(moving_sum(np.abs(z[:-lag]) ** 2), 0)
    later_energy = np.maximum(moving_sum(np.abs(z[lag:]) ** 2), 0)
    denominator = np.sqrt(earlier_energy * later_energy)
    result = np.zeros_like(numerator)
    np.divide(numerator, denominator, out=result, where=denominator > 0)
    return result


def lag_scan(samples: np.ndarray, start: int, lags: np.ndarray, width: int) -> np.ndarray:
    """Direct inner products at one fixed start; independent of rolling sums."""
    z = np.asarray(samples, dtype=np.complex128)
    if z.ndim != 1 or not np.isfinite(z).all():
        raise ValueError("samples must be a finite one-dimensional array")
    if not isinstance(start, (int, np.integer)) or start < 0 or width < 2:
        raise ValueError("invalid start or width")
    delays = np.asarray(lags)
    if delays.ndim != 1 or len(delays) == 0 or not np.issubdtype(delays.dtype, np.integer):
        raise ValueError("lags must be a nonempty integer array")
    if np.any(delays < 1) or start + int(delays.max()) + width > len(z):
        raise ValueError("lag scan exceeds sample bounds")
    first = z[start:start + width]
    values = []
    for delay in delays:
        second = z[start + delay:start + delay + width]
        denominator = np.sqrt(np.vdot(first, first).real * np.vdot(second, second).real)
        values.append(abs(np.vdot(first, second)) / denominator if denominator > 0 else 0.0)
    return np.asarray(values)