"""Optional offline complex notch; preserves originals and saved-sample indices.

H(z) = (1+r)/2 * (1-exp(j*w0)*z^-1)/(1-r*exp(j*w0)*z^-1).
The pole radius is fixed before decoding; this is not an SNR estimator.
"""
from __future__ import annotations
import hashlib
from pathlib import Path
import numpy as np
from scipy import signal

POLE_RADIUS = 0.995
WARMUP_SAMPLES = 8192


class ComplexNotch:
    def __init__(self, sample_rate_hz, center_frequency_hz, notch_rf_hz):
        values = np.asarray([sample_rate_hz, center_frequency_hz, notch_rf_hz], dtype=float)
        if not np.isfinite(values).all() or sample_rate_hz <= 0:
            raise ValueError("Finite frequencies and positive sample rate required")
        offset = float(notch_rf_hz) - float(center_frequency_hz)
        if not -sample_rate_hz/2 < offset < sample_rate_hz/2:
            raise ValueError("Notch frequency must lie inside the sampled RF interval")
        zero = np.exp(2j*np.pi*offset/sample_rate_hz)
        self.b = np.array([1, -zero]) * (1+POLE_RADIUS)/2
        self.a = np.array([1, -POLE_RADIUS*zero])
        self.description = {"method": "complex_first_order_iir_notch",
            "rf_frequency_hz": float(notch_rf_hz), "baseband_frequency_hz": offset,
            "pole_radius": POLE_RADIUS, "warmup_samples": WARMUP_SAMPLES,
            "source_code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "original_iq_modified": False, "sample_indices_preserved": True,
            "note": "Experimental linear filter; removes desired energy near notch too. Not an SNR measurement."}

    def apply(self, values):
        return signal.lfilter(self.b, self.a, values).astype(np.complex64)


class NotchedIQStream:
    """Read-only stream wrapper with left context to suppress boundary transients."""
    def __init__(self, raw, notch):
        self.raw, self.notch = raw, notch
        self.rate, self.samples = raw.rate, raw.samples
        self.metadata, self.parts = raw.metadata, raw.parts

    def read(self, start, stop):
        if not 0 <= start < stop <= self.samples:
            raise ValueError("Sample interval is outside the saved stream")
        first = max(0, start-WARMUP_SAMPLES)
        return self.notch.apply(self.raw.read(first, stop))[start-first:]

    def locate(self, sample):
        return self.raw.locate(sample)
