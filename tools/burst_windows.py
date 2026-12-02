"""Select exploratory energy supports with fixed time and duration rules.

Supports are unions of above-threshold overlapping STFT frames, not packets.
Selection returns the first duration-qualified group in each equal time stratum.
"""
from __future__ import annotations

import math

import numpy as np


def select_energy_supports(starts, powers, *, rate, nfft, start, stop,
                           threshold_db=3.0, merge_gap_us=256.0,
                           duration_us=(600.0, 1500.0), strata=10):
    starts = np.asarray(starts)
    powers = np.asarray(powers, dtype=np.float64)
    if (starts.ndim != 1 or powers.shape != starts.shape or len(starts) < 1
            or not np.issubdtype(starts.dtype, np.integer)
            or np.any(np.diff(starts) <= 0)
            or not np.isfinite(powers).all() or (powers < 0).any()
            or not isinstance(rate, int) or rate <= 0
            or not isinstance(nfft, int) or nfft <= 0
            or not isinstance(start, int) or not isinstance(stop, int)
            or not 0 <= start < stop or starts[0] < start or starts[-1]+nfft > stop
            or not isinstance(strata, int) or strata <= 0
            or not math.isfinite(threshold_db) or threshold_db <= 0
            or not math.isfinite(merge_gap_us) or merge_gap_us < 0
            or len(duration_us) != 2 or not np.isfinite(duration_us).all()
            or not 0 < duration_us[0] <= duration_us[1]):
        raise ValueError('Invalid ordered frame supports, powers or selection settings')
    median = float(np.median(powers))
    if median <= 0:
        raise ValueError('Positive median energy required for a relative threshold')
    above = powers > median * 10**(threshold_db/10)
    changes = np.diff(np.r_[False, above, False].astype(np.int8))
    runs = list(zip(np.flatnonzero(changes == 1), np.flatnonzero(changes == -1)))
    groups = []
    gap_samples = round(merge_gap_us*rate/1e6)
    for i, j in runs:
        if groups and starts[i] - (starts[groups[-1][1]-1] + nfft) <= gap_samples:
            groups[-1][1] = int(j)
        else:
            groups.append([int(i), int(j)])
    rows = []
    for number, (i, j) in enumerate(groups):
        first, last = int(starts[i]), int(starts[j-1]) + nfft
        duration = (last-first)*1e6/rate
        stratum = min(strata-1, (first-start)*strata//(stop-start))
        rows.append({'energy_group_index': number, 'first_frame_index': i,
            'stop_frame_index': j, 'start_saved_sample': first, 'stop_saved_sample': last,
            'support_duration_us': duration, 'stratum_index': int(stratum),
            'span_frame_count': j-i, 'above_threshold_frame_count': int(above[i:j].sum()),
            'qualifies_duration': bool(duration_us[0] <= duration <= duration_us[1])})
    chosen = []
    for stratum in range(strata):
        eligible = [row for row in rows if row['stratum_index'] == stratum and row['qualifies_duration']]
        if eligible:
            chosen.append(eligible[0].copy())
    return {'threshold_db_over_own_median': threshold_db,
        'median_power_unit2': median, 'above_threshold_frame_count': int(above.sum()),
        'unmerged_run_count': len(runs), 'merged_group_count': len(rows),
        'time_strata': strata, 'empty_strata': [i for i in range(strata)
            if not any(row['stratum_index'] == i for row in chosen)],
        'groups': rows, 'selected': chosen,
        'support_and_threshold_counts_are_not_packet_counts': True}
