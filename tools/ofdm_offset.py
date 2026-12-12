"""Relative offset of a QPSK-like OFDM burst profile, without payload decoding.

Positions are relative to the matched template, not a verified frame boundary.
No sender identity, modem SNR or calibrated oscillator error is inferred.
"""
from __future__ import annotations

import numpy as np

from tools.compare_tuned_psd import COMMON_BAND, EXCLUSIONS
from tools.rf_metrics import HPAV_RATE, rf_mask

RATE, CENTER = 16_000_000, 14_000_000
SIZE, LEFT = 16384, 1024
UP_SIZE = SIZE * HPAV_RATE // RATE
FFT, GI = 3072, 417
STEP = FFT + GI
FC = 9 * 384 + 4 * (246 + 384) + 372
PAYLOAD = FC + 1374 + FFT
THIRD = PAYLOAD + 2 * (567 + FFT)
LAGS = (1, 3, 5)
SHIFT = 64
RF = np.fft.fftfreq(SIZE, 1 / RATE) + CENTER
KEEP = rf_mask(RF, COMMON_BAND, EXCLUSIONS)
UP_BINS = np.rint(RF[KEEP] * SIZE / RATE).astype(int)
TAPER = np.ones(SIZE)
TAPER[:LEFT] = TAPER[-LEFT:][::-1] = np.sin(np.arange(LEFT) * np.pi / (2 * LEFT)) ** 2
TONES = np.fft.fftfreq(FFT, 1 / HPAV_RATE)
USE = rf_mask(TONES, COMMON_BAND, EXCLUSIONS)
X_MHZ = (TONES[USE] - CENTER) / 1e6
SLOPES = np.arange(-80, 81)
RAD_PER_HZ = 4 * 2 * np.pi * STEP / HPAV_RATE
ROTATIONS = {lag: np.exp(-1j * RAD_PER_HZ * lag * np.outer(SLOPES, X_MHZ)) for lag in LAGS}


def restore_masked(iq):
    """One 1024 us DFT: exact-bin RF shift and interpolation, not extra bandwidth."""
    x = np.asarray(iq)
    if x.shape != (SIZE,) or not np.isfinite(x).all():
        raise ValueError('Expected one finite 16 MS/s block')
    spectrum = np.zeros(UP_SIZE, dtype=complex)
    spectrum[UP_BINS] = np.fft.fft(x * TAPER)[KEEP]
    restored = np.fft.ifft(spectrum) * (UP_SIZE / SIZE)
    return restored[LEFT * HPAV_RATE // RATE:]


def phase_fit(bins, lag):
    """Fit fourth-power inter-symbol phase vs RF, with no prior on offset sign."""
    if bins.shape != (8, len(X_MHZ)) or lag not in LAGS or not np.isfinite(bins).all():
        raise ValueError('Expected eight finite masked OFDM spectra and a supported lag')
    amplitude = np.abs(bins)
    weights = np.minimum(amplitude, 2 * np.median(amplitude)) ** 2
    # Fourfold symmetry cancels unknown QPSK rotations. Cap weights to limit
    # the contribution of residual narrow spectral lines.
    unit = np.divide(bins, amplitude, out=np.zeros_like(bins), where=amplitude > 0)
    q = unit ** 4 * weights
    cross = q[lag:] * q[:-lag].conj()
    total = float(np.abs(cross).sum())
    if total == 0:
        return {'hz': None, 'slope_hz_per_mhz': None, 'coherence': 0.0, 'side_min': 0.0}
    by_tone = cross.sum(axis=0)
    scores = np.einsum('ij,j->i', ROTATIONS[lag], by_tone)
    best = int(np.argmax(np.abs(scores)))
    score = scores[best]
    side = min(abs(np.sum((by_tone * ROTATIONS[lag][best])[part])) / total
               for part in (X_MHZ < 0, X_MHZ >= 0))
    return {'hz': float(np.angle(score) / (RAD_PER_HZ * lag)),
            'slope_hz_per_mhz': int(SLOPES[best]), 'coherence': float(abs(score) / total),
            'side_min': float(side)}


def lag_check(y, windows, delay=FFT):
    a = np.concatenate([y[u:v] for u, v in windows])
    b = np.concatenate([y[u+delay:v+delay] for u, v in windows])
    cross = np.vdot(a, b)
    scale = np.linalg.norm(a) * np.linalg.norm(b)
    return {'hz': float(np.angle(cross) * HPAV_RATE / (2 * np.pi * delay)) if abs(cross) else None,
            'coherence': float(abs(cross) / scale) if scale else 0.0}


def symbols(y, shift=0):
    # The first two guard intervals differ from the next eight. A fixed
    # FFT timing error within the CP cancels in the phase differences.
    first = THIRD + GI + 96 + shift
    blocks = np.stack([y[first+i*STEP:first+i*STEP+FFT] for i in range(8)])
    return np.fft.fft(blocks)[:, USE]


def inspect_block(iq):
    y = restore_masked(iq)
    preamble = lag_check(y, [(768, 1920)], 3 * 384)
    frame = lag_check(y, [(FC + 384, FC + 1200)])
    payload = lag_check(y, [(THIRD + i*STEP + 208, THIRD + i*STEP + GI - 24) for i in range(8)])
    result = {'preamble': preamble, 'frame_cp': frame, 'payload_cp': payload,
              'diagnostic_hz': None, 'reason': None}
    if min(preamble['coherence'], frame['coherence']) < .5 or payload['coherence'] < .4:
        result['reason'] = 'weak_repetition'
        return result
    bins = symbols(y)
    fits = [phase_fit(bins, lag) for lag in LAGS]
    result['fits'] = fits
    if any(f['coherence'] < .10 or f['side_min'] < .025 or abs(f['slope_hz_per_mhz']) >= 80
           for f in fits):
        result['reason'] = 'weak_or_boundary_fit'
        return result
    # Do not silently unwrap ambiguous phases. Limit reports to the interior
    # of the narrowest (lag 5) principal interval; CP also checks large aliases.
    value = fits[1]['hz']
    if (max(abs(f['hz']) for f in fits) > 480 or abs(fits[0]['hz'] - value) > 200
            or abs(fits[2]['hz'] - value) > 125):
        result['reason'] = 'lag_disagreement_or_ambiguity'
        return result
    shifted = [phase_fit(symbols(y, shift), 3) for shift in (-SHIFT, SHIFT)]
    result['shift_checks'] = shifted
    if any(f['coherence'] < .10 or abs(f['hz'] - value) > 100 for f in shifted):
        result['reason'] = 'timing_sensitive'
    elif (abs(frame['hz'] - value) > 750 or abs(payload['hz'] - value) > 750
          or abs(preamble['hz'] - value) > 2000):
        result['reason'] = 'repetition_disagreement'
    else:
        result['diagnostic_hz'] = value
    return result


def inspect_event(stream, anchor):
    if stream.rate != RATE or stream.metadata['center_frequency_hz'] != CENTER:
        raise ValueError('Relative offset profile requires 16 MS/s at 14 MHz')

    def at(us):
        start = anchor + round(us * RATE / 1e6) - LEFT
        return inspect_block(stream.read(start, start + SIZE))

    on = at(0)
    controls = [at(us) for us in (-1000, 1400)]
    contaminated = any(c['diagnostic_hz'] is not None for c in controls)
    return {'on': on, 'control_hz': [c['diagnostic_hz'] for c in controls],
            'reason': 'control_passed' if contaminated else on['reason'],
            'candidate_hz': None if contaminated else on['diagnostic_hz']}


def distribution(values):
    if not values:
        return {'count': 0}
    p10, median, p90 = np.percentile(values, [10, 50, 90])
    return {'count': len(values), 'median': float(median), 'p10': float(p10), 'p90': float(p90)}


def summarize(rows):
    ratios = [row['ratio_db'] for row in rows if row['ratio_db'] is not None]
    probes = [row['offset'] for row in rows if row['offset'] is not None]
    kept = [p for p in probes if p['candidate_hz'] is not None]
    offsets = distribution([p['candidate_hz'] for p in kept])
    controls = [hz for p in probes for hz in p['control_hz']]
    checks = {key: distribution([p['on'][key]['hz'] for p in probes
                                if p['on'][key]['coherence'] >= .5])
              for key in ('preamble', 'frame_cp', 'payload_cp')}
    stable = (len(kept) >= 8 and len(kept) * 2 >= len(probes)
              and offsets['p90'] - offsets['p10'] <= 200
              and all(hz is None for hz in controls)
              and all(c['count'] >= 8 and abs(c['median'] - offsets['median']) <= tolerance
                      for c, tolerance in zip(checks.values(), (500, 200, 200))))
    return {'duration_qualified': len(rows), 'signal_background_db': distribution(ratios),
            'offset_probes': len(probes), 'offset_candidates_hz': offsets,
            'control_probes': len(controls), 'control_passes': sum(hz is not None for hz in controls),
            'repetition_checks_hz': checks,
            'slope_hz_per_mhz': distribution([p['on']['fits'][1]['slope_hz_per_mhz'] for p in kept]),
            'relative_at_14mhz_hz': offsets['median'] if stable else None,
            'absolute_device_hz': None, 'modem_snr_db': None}
