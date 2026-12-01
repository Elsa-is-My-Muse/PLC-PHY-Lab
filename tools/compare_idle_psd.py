"""Compare user-reported communicating and idle states at identical tuning.

This reports PSD and state-averaged power differences. An operator's idle
report is not an independently verified signal-free noise measurement.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from tools.compare_tuned_psd import (COMMON_BAND, EXCLUSIONS, analyze_capture,
                                     matching_receiver_settings)
from tools.record_stream import atomic_json
from tools.rf_metrics import psd_metadata


def power_comparison(active, idle):
    """A ratio of state averages, preserving negative excess without SNR claims."""
    if not np.isfinite([active, idle]).all() or min(active, idle) < 0:
        raise ValueError('Powers must be finite and nonnegative')
    return {'active_power_unit2': float(active), 'idle_power_unit2': float(idle),
        'active_minus_idle_power_unit2': float(active - idle),
        'active_over_idle_db': float(10 * math.log10(active / idle)) if active > 0 and idle > 0 else None,
        'ratio_defined': bool(active > 0 and idle > 0),
        'ratio_is_packet_snr': False}


def activity_summary(track, threshold_db=1.0):
    """Flag excursions above each trace's median without classifying signals."""
    values = np.array([row['masked_common_band_power_unit2'] for row in track])
    if (not len(values) or not np.isfinite(values).all() or (values <= 0).any()
            or not math.isfinite(threshold_db) or threshold_db <= 0):
        raise ValueError('Need positive finite powers and excursion threshold')
    db = 10 * np.log10(values)
    median = float(np.median(db))
    high = db > median + threshold_db
    indices = np.flatnonzero(high)
    groups = np.split(indices, np.flatnonzero(np.diff(indices) > 1) + 1)
    intervals = [[track[group[0]]['start_saved_seconds'], track[group[-1]]['stop_saved_seconds']]
                 for group in groups if len(group)]
    return {'block_count': len(values), 'median_band_power_db_re_unit2': median,
        'threshold_above_own_trace_median_db': threshold_db,
        'elevated_block_count': int(high.sum()),
        'elevated_block_fraction': float(high.mean()),
        'elevated_intervals_saved_seconds': intervals,
        'band_power_quantiles_db_re_unit2': {
            str(q): float(np.quantile(db, q)) for q in (0, .1, .5, .9, 1)},
        'these_are_energy_excursions_not_packets_or_noise_labels': True}


def validate_pair(active, idle):
    settings = matching_receiver_settings(active['receiver_settings'], idle['receiver_settings'])
    if active['center_frequency_hz'] != idle['center_frequency_hz']:
        raise ValueError('Active/idle comparison requires identical center frequency')
    if active['rawio_runtime_identity'] != idle['rawio_runtime_identity']:
        raise ValueError('Active/idle runtime identity differs')
    if (active['plc_state'] != 'communicating_user_reported'
            or idle['plc_state'] != 'idle_user_reported'):
        raise ValueError('Capture roles must agree with the saved operator reports')
    for report in (active, idle):
        if report['audit']['overruns_reported'] != 0 or report['analysis_rail_component_count'] != 0:
            raise ValueError('Requires reported zero overruns and no analysis-window ADC rails')
    return settings


def plots(results, report, destination):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    colors = ('#0072B2', '#D55E00')
    labels = ('A: communicating (user reported)', 'C: idle (user reported)')
    fig, ax = plt.subplots(figsize=(12, 5), constrained_layout=True)
    for color, label, (item, f, p, _) in zip(colors, labels, results):
        ax.plot((f + item['center_frequency_hz'])/1e6, 10*np.log10(np.maximum(p, 1e-30)),
                lw=.85, color=color, label=label)
    for low, high in EXCLUSIONS:
        ax.axvspan(low/1e6, high/1e6, color='grey', alpha=.13)
    ax.set(xlabel='RF frequency (MHz)', ylabel='PSD (dB re normalized sample unit^2/Hz)',
           title='Original PSD at 14 MHz tuning; shaded bands excluded only from masked integration')
    ax.grid(alpha=.2)
    ax.legend(loc='lower right')
    fig.savefig(destination/'active-idle-psd.png', dpi=150)
    plt.close(fig)

    fig, axes = plt.subplots(2, 1, figsize=(12, 7), sharex=True, sharey=True, constrained_layout=True)
    for ax, color, label, (key, item) in zip(axes, colors, labels, zip(('A', 'C'), results)):
        track = item[3]
        times = [(row['start_saved_seconds'] + row['stop_saved_seconds'])/2 for row in track]
        values = 10*np.log10(np.array([row['masked_common_band_power_unit2'] for row in track]))
        activity = report['activity'][key]
        ax.plot(times, values, color=color, lw=1)
        ax.axhline(activity['median_band_power_db_re_unit2'] + 1, color='black', ls='--', lw=.8,
                   label='Own trace median + 1 dB (diagnostic only)')
        ax.set(title=label)
        ax.legend(loc='upper right')
        ax.grid(alpha=.2)
    fig.supylabel('Masked power (dB re normalized sample unit^2)')
    axes[-1].set_xlabel('Saved-sample time within each separate recording (s)')
    fig.suptitle('8-21 MHz with the same four exclusions; 2 ms windows; no packet/noise classification')
    fig.savefig(destination/'active-idle-bandpower.png', dpi=150)
    plt.close(fig)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--active-session', type=Path, required=True)
    parser.add_argument('--idle-session', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.output_dir.exists():
        raise FileExistsError(args.output_dir)
    results = [analyze_capture(path, .1, .95, 16384)
               for path in (args.active_session, args.idle_session)]
    a, c = [item[0] for item in results]
    settings = validate_pair(a, c)
    if not np.array_equal(results[0][1], results[1][1]):
        raise ValueError('Frequency bins differ')
    activity = {label: activity_summary(result[3]) for label, result in zip(('A', 'C'), results)}
    band_comparisons = {}
    for band, key in [('full_digital_band', 'full_digital_band_power_unit2'),
                      ('common_band', 'common_band_power_unit2'),
                      ('masked_common_band', 'masked_common_band_power_unit2')]:
        band_comparisons[band] = power_comparison(a['spectrum_summary'][key], c['spectrum_summary'][key])
    line_comparisons = {feature: power_comparison(
        a['spectrum_summary']['feature_windows'][feature]['integrated_power_unit2'],
        c['spectrum_summary']['feature_windows'][feature]['integrated_power_unit2'])
        for feature in ('rf_16mhz', 'rf_13_56mhz', 'tuned_center')}
    elapsed = (datetime.fromisoformat(c['audit']['capture_started_host_utc']) -
               datetime.fromisoformat(a['audit']['capture_started_host_utc'])).total_seconds()
    report = {'schema': 'plc-phy-lab.active-idle-psd.v1',
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'captures': {'A': a, 'C': c}, 'receiver_settings': settings,
        'mean_psd': psd_metadata(settings['sample_rate_hz'], 16384),
        'common_band_hz': COMMON_BAND, 'excluded_bands_hz': EXCLUSIONS,
        'masked_integrated_bandwidth_hz': a['spectrum_summary']['masked_common_band_integrated_bandwidth_hz'],
        'capture_start_separation_host_seconds': elapsed,
        'band_power_comparisons': band_comparisons, 'feature_band_power_comparisons': line_comparisons,
        'activity': activity,
        'rf_power_calibrated': False, 'device_frequency_offset_hz': None,
        'packet_snr_db': None, 'modem_snr_db': None,
        'snr_not_reported_reasons': [
            'User-reported idle is not an independently verified noise-only reference',
            'Power-stage state and physical setup changes were not independently verified',
            'A/C are separate recordings; burst duty cycle and per-packet windows are not established',
            *(['Idle trace has elevated 2 ms windows; source not identified']
              if activity['C']['elevated_block_count'] else [])],
        'setup': {'coupler': 'MICU300A-S', 'attenuator': 'VAT-30A+',
            'limiter': 'VLM-33W-2W-S+', 'removed_attenuator': 'VAT-10A+',
            'geometry': 'Whole charging cable including CP and PE through clamp',
            'evidence': 'Inherited user report, not physically reverified'},
        'no_iq_filtering_or_decoding_performed': True,
        'spectral_line_sources_identified': False,
        'analysis_code_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'reused_code_sha256': {name: hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in (
            'tools/compare_tuned_psd.py', 'tools/analyze_iq.py', 'tools/rf_metrics.py')}}
    args.output_dir.mkdir(parents=True, exist_ok=False)
    atomic_json(args.output_dir/'report.json', report)
    with (args.output_dir/'mean-psd.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream, lineterminator='\n')
        writer.writerow(('rf_hz', 'A_psd_unit2_per_hz', 'C_psd_unit2_per_hz'))
        for rf, ap, cp in zip(results[0][1] + a['center_frequency_hz'], results[0][2], results[1][2]):
            writer.writerow((float(rf), float(ap), float(cp)))
    with (args.output_dir/'bandpower.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['capture', *results[0][3][0]], lineterminator='\n')
        writer.writeheader()
        for label, result in zip(('A', 'C'), results):
            writer.writerows({'capture': label, **row} for row in result[3])
    plots(results, report, args.output_dir)
    print(json.dumps({'output_dir': str(args.output_dir),
        'masked_mean_power_change_db': band_comparisons['masked_common_band']['active_over_idle_db'],
        'elevated_2ms_windows': {label: row['elevated_block_count'] for label, row in activity.items()},
        'packet_snr_db': None}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
