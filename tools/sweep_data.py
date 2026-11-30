"""Parse and assemble hackrf_sweep CSV without implying simultaneous RF capture."""
from __future__ import annotations

from dataclasses import dataclass
import math
import numpy as np


@dataclass
class SweepRow:
    timestamp: str
    low_hz: float
    high_hz: float
    bin_width_hz: float
    fft_size: int
    power_db: np.ndarray


def parse_row(line: bytes | str) -> SweepRow:
    text = line.decode('ascii') if isinstance(line, bytes) else line
    fields = text.strip().split(',', 6)
    if len(fields) != 7:
        raise ValueError('Incomplete hackrf_sweep CSV row')
    low, high, width = map(float, fields[2:5])
    fft_size = int(fields[5])
    # Strict conversion rejects truncated or nonnumeric bins instead of hiding gaps.
    power = np.array([float(item) for item in fields[6].split(',')], dtype=float)
    if not all(math.isfinite(x) for x in (low, high, width)) or not 0 <= low < high or width <= 0:
        raise ValueError('Invalid frequency fields')
    if fft_size < 4 or fft_size % 4 or len(power) != fft_size // 4:
        raise ValueError('FFT-bin count does not match hackrf_sweep header')
    if not np.isfinite(power).all():
        raise ValueError('Nonfinite sweep power')
    if not math.isclose((high - low) / len(power), width, abs_tol=.02):
        raise ValueError('FFT bins do not cover the advertised interval')
    return SweepRow(fields[0].strip() + 'T' + fields[1].strip(), low, high, width, fft_size, power)


class SweepAssembler:
    """Require full requested-band coverage, then sort interleaved sweep chunks.

    Uses the first frequency chunk as a sweep boundary, plus -n timestamp labels.
    Host timestamp labels may repeat; they are not per-bin RF timestamps.
    Bin-center coordinates are inferred from the CSV interval for display.
    """
    def __init__(self, low_hz: float, high_hz: float):
        if not 0 < low_hz < high_hz:
            raise ValueError('Invalid requested band')
        self.low_hz, self.high_hz = low_hz, high_hz
        self.timestamp: str | None = None
        self.rows: dict[tuple[float, float], SweepRow] = {}
        self.complete = 0
        self.incomplete = 0
        self.duplicate_rows = 0
        self.actual_low_hz: float | None = None
        self.actual_high_hz: float | None = None

    def add(self, row: SweepRow) -> dict | None:
        finished = None
        if self.rows and (row.low_hz == self.low_hz or row.timestamp != self.timestamp):
            finished = self.finish()
        self.timestamp = row.timestamp
        key = row.low_hz, row.high_hz
        if key in self.rows:
            self.duplicate_rows += 1
        self.rows[key] = row
        self.actual_low_hz = min(row.low_hz, self.actual_low_hz) if self.actual_low_hz is not None else row.low_hz
        self.actual_high_hz = max(row.high_hz, self.actual_high_hz) if self.actual_high_hz is not None else row.high_hz
        return finished

    def finish(self) -> dict | None:
        if not self.rows:
            return None
        rows = sorted(self.rows.values(), key=lambda r: r.low_hz)
        self.rows = {}
        label, self.timestamp = self.timestamp, None
        cursor = self.low_hz
        freqs, powers = [], []
        spacing = None
        for row in rows:
            if row.high_hz <= self.low_hz or row.low_hz >= self.high_hz:
                continue
            delta = (row.high_hz - row.low_hz) / len(row.power_db)
            if row.low_hz > cursor + 1 or (spacing is not None and not math.isclose(delta, spacing, rel_tol=1e-8)):
                self.incomplete += 1
                return None
            if row.high_hz <= cursor:
                continue
            centers = row.low_hz + (np.arange(len(row.power_db)) + .5) * delta
            keep = (centers >= max(cursor, self.low_hz)) & (centers < self.high_hz)
            freqs.extend(centers[keep])
            powers.extend(row.power_db[keep])
            cursor = max(cursor, row.high_hz)
            spacing = delta
        if cursor < self.high_hz or not freqs:
            self.incomplete += 1
            return None
        self.complete += 1
        return {'timestamp_label': label, 'frequencies_hz': np.array(freqs),
                'power_db': np.array(powers), 'bin_width_hz': spacing}