"""Bounded blind QPSK phase fitting for recorded HomePlug payload tones.

The fitted frequency slope is a phase correction, not a measured sample-clock
error or SNR. No expected packet bits, CRC feedback, or device identities enter
this estimator. Diagonal QPSK and <pi/4 adjacent-symbol common phase drift are
required; normal PHY CRC validation remains mandatory.
"""
from __future__ import annotations
import numpy as np
from scipy.optimize import minimize_scalar


def qpsk_affine_phase(values, weights, tone_indices, reference_tone,
                      previous=0.0, max_delay_samples=4.0):
    """Fit phase + 2*pi*(tone-reference)*delay/3072 via fourth-order symmetry.

    Delay units refer to the receiver's reconstructed 75 MS/s / 3072-bin FFT,
    not the HackRF sample clock. A fixed coarse grid resolves local maxima;
    bounded refinement maximizes circular coherence, never a checksum score.
    """
    values = np.asarray(values, dtype=complex)
    weights = np.asarray(weights, dtype=float)
    tones = np.asarray(tone_indices, dtype=float)
    if values.ndim != 1 or values.shape != weights.shape or values.shape != tones.shape:
        raise ValueError("Matching one-dimensional tone vectors required")
    if not np.isfinite([reference_tone, previous, max_delay_samples]).all() or not 0 < max_delay_samples <= 4:
        raise ValueError("Invalid phase fit bounds")
    amplitude = np.abs(values)
    valid = np.isfinite(values) & np.isfinite(weights) & (weights > 0) & (amplitude > 1e-9) & np.isfinite(tones)
    if np.count_nonzero(valid) < 8 or np.ptp(tones[valid]) < 32:
        raise ValueError("Too few or insufficiently separated tones")
    w = weights[valid] / np.sum(weights[valid])
    x = 2*np.pi*(tones[valid]-reference_tone)/3072
    fourth = -(values[valid]/amplitude[valid])**4
    def moment(delay):
        return np.sum(w*fourth*np.exp(-4j*x*delay))
    grid = np.linspace(-max_delay_samples, max_delay_samples, 65)
    score = np.abs(np.exp(-4j*grid[:, None]*x) @ (w*fourth))
    best = int(np.argmax(score))
    delay = float(grid[best])
    hit_bound = best in (0, len(grid)-1)
    if not hit_bound:
        fitted = minimize_scalar(lambda v: -abs(moment(v)),
            bounds=(grid[best-1], grid[best+1]), method="bounded",
            options={"xatol": 1e-7})
        if fitted.success:
            delay = float(fitted.x)
    # Do not silently apply a fit outside the prespecified physical-phase range.
    if hit_bound:
        delay = 0.0
    m = moment(delay)
    coherence = float(abs(m))
    if coherence < 1e-6:
        raise ValueError("Indeterminate QPSK phase")
    phase = float(np.angle(m)/4)
    phase += round((previous-phase)/(np.pi/2))*(np.pi/2)
    return {"phase_radians": phase, "delay_samples_at_75mhz": delay,
            "coherence": coherence, "common_only_coherence": float(abs(moment(0))),
            "bound_fallback": bool(hit_bound)}
