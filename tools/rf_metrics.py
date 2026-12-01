"""Uncalibrated PSD/background metrics and repeated-waveform frequency diagnostics.

No payload decoding, absolute RF calibration, or automatic noise classification.
A coherent tone can pass the lag-coherence screen: coherence alone is NOT proof
of a packet, an unbiased frequency estimate, or a noise/SNR measurement.
"""
from __future__ import annotations

from fractions import Fraction
import math

import numpy as np
from scipy import signal

from tools.analyze_iq import welch_psd

HPAV_RATE = 75_000_000


def _samples(values):
    values = np.asarray(values, dtype=np.complex128)
    if values.ndim != 1 or len(values) < 2 or not np.isfinite(values).all():
        raise ValueError("Expected a finite, one-dimensional complex sample vector")
    return values


def _positive(value, name):
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")
    return float(value)


def rf_mask(frequencies, band_hz, excluded_bands_hz=()):
    """Half-open RF bands; excludes bins without modifying the original samples."""
    frequencies = np.asarray(frequencies)
    low, high = band_hz
    if not np.isfinite([low, high]).all() or low >= high:
        raise ValueError("RF band must be finite and ordered")
    mask = (frequencies >= low) & (frequencies < high)
    for a, b in excluded_bands_hz:
        if not np.isfinite([a, b]).all() or a >= b:
            raise ValueError("Excluded bands must be finite and ordered")
        mask &= ~((frequencies >= a) & (frequencies < b))
    if not mask.any():
        raise ValueError("No FFT bins selected")
    return mask


def cs8_rail_count(values):
    """Count exact ADC rail codes in normalized cs8, not analog compression."""
    values = np.asarray(values)
    return int(np.count_nonzero((values.real == -1) | (values.real == 127/128)) +
               np.count_nonzero((values.imag == -1) | (values.imag == 127/128)))


def psd_metadata(sample_rate, nfft):
    rate = _positive(sample_rate, "sample_rate")
    if not isinstance(nfft, int) or nfft < 2:
        raise ValueError("nfft must be an integer >= 2")
    w = signal.get_window("hann", nfft)
    return {
        "fft_length": nfft, "fft_bin_spacing_hz": rate/nfft,
        "window": "periodic Hann", "overlap_samples": nfft//2,
        "equivalent_noise_bandwidth_hz": float(rate*np.sum(w*w)/np.sum(w)**2),
        "scaling": "two-sided density; no detrend; mean of linear periodograms",
        "units": "normalized sample unit^2/Hz; I/128 + jQ/128 for cs8",
        "rf_power_calibrated": False,
    }


def signal_background_metrics(on, before, after, sample_rate, center_frequency,
                              band_hz, excluded_bands_hz=(), nfft=1024,
                              max_background_difference_db=1.0,
                              max_background_subband_difference_db=3.0):
    """Conditional S/(N+I) by subtraction, screened using BOTH background windows.

    Screens are diagnostic choices, not stationarity tests with known coverage.
    Background includes receiver noise, ambient interference and any missed traffic.
    Never clamp negative per-bin excess to zero before integrating.
    """
    rate = _positive(sample_rate, "sample_rate")
    if not math.isfinite(center_frequency):
        raise ValueError("center_frequency must be finite")
    if not center_frequency-rate/2 <= band_hz[0] < band_hz[1] <= center_frequency+rate/2:
        raise ValueError("RF band is outside this recording")
    config = psd_metadata(rate, nfft)
    for threshold in (max_background_difference_db, max_background_subband_difference_db):
        _positive(threshold, "background threshold")
    vectors = {name: _samples(x) for name, x in (("on", on), ("before", before), ("after", after))}
    if min(map(len, vectors.values())) < nfft:
        raise ValueError("All intervals must be at least nfft samples long")
    spectra = {}
    for name, x in vectors.items():
        frequencies, spectra[name] = welch_psd(x, rate, nfft)
    frequencies += center_frequency
    mask = rf_mask(frequencies, band_hz, excluded_bands_hz)
    df = rate/nfft
    powers = {name: float(np.sum(d[mask], dtype=np.float64)*df) for name, d in spectra.items()}
    background = (powers["before"] + powers["after"])/2
    excess = powers["on"]-background

    def db_ratio(a, b):
        return float(10*(math.log10(a)-math.log10(b))) if a > 0 and b > 0 else None

    gap = db_ratio(powers["before"], powers["after"])
    gaps = []
    edges = np.linspace(*band_hz, 5)
    for low, high in zip(edges[:-1], edges[1:]):
        selected = mask & (frequencies >= low) & (frequencies < high)
        if selected.any():
            gaps.append(db_ratio(float(np.sum(spectra["before"][selected])),
                                 float(np.sum(spectra["after"][selected]))))
    rails = {name: cs8_rail_count(x) for name, x in vectors.items()}
    reasons = []
    if any(rails.values()):
        reasons.append("cs8_rail_codes_present")
    if gap is None or any(g is None for g in gaps):
        reasons.append("zero_background_power")
    else:
        if abs(gap) > max_background_difference_db:
            reasons.append("background_total_changed")
        if any(abs(g) > max_background_subband_difference_db for g in gaps):
            reasons.append("background_spectrum_changed")
    if excess <= 0:
        reasons.append("nonpositive_excess")
    ratio = db_ratio(excess, background)
    result = {
        "status": "rejected" if reasons else "conditional_estimate",
        "rejection_reasons": reasons,
        "conditional_signal_to_background_db": ratio if not reasons else None,
        "diagnostic_unqualified_ratio_db": ratio,
        "on_to_background_db": db_ratio(powers["on"], background),
        "on_power_unit_squared": powers["on"],
        "before_power_unit_squared": powers["before"], "after_power_unit_squared": powers["after"],
        "background_power_unit_squared": background, "excess_power_unit_squared": excess,
        "before_after_difference_db": gap, "background_quarter_band_differences_db": gaps,
        "max_background_difference_db": max_background_difference_db,
        "max_background_subband_difference_db": max_background_subband_difference_db,
        "requested_band_hz": list(band_hz), "excluded_bands_hz": list(excluded_bands_hz),
        "selected_fft_bins": int(mask.sum()), "integrated_bandwidth_hz": float(mask.sum()*df),
        "cs8_rail_component_counts": rails,
        "welch_segment_counts": {name: 1+(len(x)-nfft)//(nfft-nfft//2) for name, x in vectors.items()},
        "psd": config,
        "method": "10 log10((P_on - (P_before+P_after)/2) / ((P_before+P_after)/2))",
        "scope": "Selected RF bins at the receiver; conditional, not modem SNR or CP-PE power",
        "background_independently_verified_noise_only": False,
        "analog_linearity_independently_verified": False,
    }
    return result, frequencies, spectra


def repeated_frequency_offset(values, sample_rate, start, stop, lag, min_coherence=0.5):
    """Positive angle conj(earlier)*later => positive effective frequency offset.

    The input must already restore any known tuning shift. Return the principal
    interval [-fs/(2*lag), fs/(2*lag)); no alias unwrapping or ppm inference.
    """
    x = _samples(values)
    rate = _positive(sample_rate, "sample_rate")
    if any(not isinstance(v, (int, np.integer)) for v in (start, stop, lag)):
        raise ValueError("Lag and bounds must be integer samples")
    if not (lag > 0 and 0 <= start < stop and stop+lag <= len(x)):
        raise ValueError("Lagged windows are outside the buffer")
    if not math.isfinite(min_coherence) or not 0 <= min_coherence <= 1:
        raise ValueError("min_coherence must be in [0,1]")
    a, b = x[start:stop], x[start+lag:stop+lag]
    ea, eb = float(np.vdot(a, a).real), float(np.vdot(b, b).real)
    correlation = np.vdot(a, b)
    coherence = float(min(1, abs(correlation)/math.sqrt(ea*eb))) if ea > 0 and eb > 0 else 0.0
    phase = float(np.angle(correlation)) if abs(correlation) > 0 else None
    hz = phase*rate/(2*np.pi*lag) if phase is not None else None
    half_range = rate/(2*lag)
    if hz is not None:
        hz = float((hz+half_range) % (2*half_range)-half_range)
    status = "coherent_diagnostic" if hz is not None and coherence >= min_coherence else "low_coherence"
    return {
        "status": status, "principal_offset_hz": hz,
        "coherence": coherence, "min_coherence": min_coherence,
        "lag_samples": int(lag), "lag_seconds": lag/rate,
        "earlier_window_samples": [int(start), int(stop)],
        "principal_interval_hz": [-half_range, half_range],
        "warning": "High coherence can be produced by a stationary interfering tone; not proof of CFO",
    }


def restore_rf_reference(values, sample_rate, center_frequency):
    """Rational resampling to 75 MS/s and COMPLEX upconversion.

    Does not recover unrecorded frequencies. Using exact 384/3072-sample lags
    here avoids rounding 81.92/655.36-sample lags at 16 MS/s.
    """
    x = _samples(values)
    rate = _positive(sample_rate, "sample_rate")
    if rate != int(rate) or not math.isfinite(center_frequency):
        raise ValueError("Expected integer-Hz sample rate and finite center frequency")
    if not 0 <= center_frequency-rate/2 < center_frequency+rate/2 <= HPAV_RATE/2:
        raise ValueError("RF band must fit in the restored positive-frequency interval")
    ratio = Fraction(HPAV_RATE, int(rate))
    up = signal.resample_poly(x, ratio.numerator, ratio.denominator)
    return up*np.exp(2j*np.pi*center_frequency/HPAV_RATE*np.arange(len(up)))


def homeplug_frequency_diagnostics(restored, preamble_start, min_coherence=0.5,
                                   max_estimator_difference_hz=500.0):
    """Fixed interior windows of SYNCP and AV frame-control cyclic prefix.

    Constants follow hpgp-emis-rx bb80800 HPAVrxphy.py, not an imported decoder.
    Bounds are intentionally inside repeated portions to reduce edge/channel
    transients. +/-32 restored samples tests timing sensitivity, not a CI.
    """
    _positive(max_estimator_difference_hz, "max_estimator_difference_hz")
    rows = []
    for shift in (-32, 0, 32):
        origin = preamble_start+shift
        pre = repeated_frequency_offset(restored, HPAV_RATE, origin+384, origin+2304, 384, min_coherence)
        cp = repeated_frequency_offset(restored, HPAV_RATE, origin+6348+384, origin+6348+1200, 3072, min_coherence)
        rows.append({"timing_shift_75mhz_samples": shift, "preamble": pre, "frame_control_cp": cp})
    nominal = rows[1]
    a, b = nominal["preamble"], nominal["frame_control_cp"]
    difference = (a["principal_offset_hz"]-b["principal_offset_hz"]
                  if a["principal_offset_hz"] is not None and b["principal_offset_hz"] is not None else None)
    status = "crosscheck_pass_diagnostic_only"
    if any(r[k]["status"] != "coherent_diagnostic" for r in rows for k in ("preamble", "frame_control_cp")):
        status = "inconclusive_low_coherence"
    elif any(abs(r["preamble"]["principal_offset_hz"]-r["frame_control_cp"]["principal_offset_hz"]) >
             max_estimator_difference_hz for r in rows):
        status = "inconclusive_estimator_disagreement"
    return {
        "status": status, "preamble": a, "frame_control_cp": b,
        "preamble_minus_cp_hz": difference, "timing_sensitivity": rows,
        "max_estimator_difference_hz": max_estimator_difference_hz,
        "absolute_oscillator_offset_verified": False, "reported_absolute_offset_hz": None,
        "scope": "Relative repeated-waveform phase slope; clock, channel and interference biases unresolved",
    }
