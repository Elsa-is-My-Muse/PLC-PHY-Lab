"""Reproduce EXP-0021 from two closed native recordings; no device access."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np
from tools.common import sha256_file, write_json_exclusive
from tools.compare_idle_psd import activity_summary
from tools.compare_reader_background import validate_pair
from tools.compare_tuned_psd import analyze_capture, db, COMMON_BAND, EXCLUSIONS
from tools.find_slac_candidates import IQStream
from tools.inspect_fine_time import scan, summarize, feature_window_maxima
from tools.rf_metrics import psd_metadata


def write_csv(path, fields, rows):
    with path.open('x', encoding='utf-8', newline='') as handle:
        writer = csv.writer(handle, lineterminator='\n')
        writer.writerow(fields)
        writer.writerows(rows)


def run(session, previous, output):
    if output.exists():
        raise FileExistsError('Use a new output directory')
    g = analyze_capture(session, .1, 2.95, 16384)
    prefix = analyze_capture(session, .1, .95, 16384)
    f = analyze_capture(previous, .1, .95, 16384)
    validate_pair(f, prefix)
    observation = json.loads((session / 'operator-observations.local.json').read_text(encoding='utf-8'))
    if (g[0]['audit']['saved_sample_seconds'] != 3
            or g[0]['audit']['byte_count'] != 96_000_000
            or g[0]['audit']['total_rail_component_count'] != 0
            or observation.get('rfid_state') != 'unpowered_by_user_instruction_inherited'
            or observation.get('state_independently_verified') is not False):
        raise ValueError('Expected the closed three-second G and contextual declared state')
    stream = IQStream(session)
    fine = scan(stream, round(.1 * stream.rate), round(2.95 * stream.rate))
    bands = summarize(fine)
    maxima = feature_window_maxima(stream, round(.1 * stream.rate), round(2.95 * stream.rate))
    # Group 16 overlapping short frames for compact display/export only.
    blocks = [(i, min(i + 16, len(fine['powers']))) for i in range(0, len(fine['powers']), 16)]
    coarse_power = np.array([fine['powers'][i:j].mean(axis=0) for i, j in blocks])
    coarse_density = np.array([fine['coarse_density'][i:j].mean(axis=0) for i, j in blocks])
    times = np.array([fine['center_seconds'][i:j].mean() for i, j in blocks])
    comparison = {}
    for key in ('full_digital_band_power_unit2', 'common_band_power_unit2', 'masked_common_band_power_unit2'):
        a, b = prefix[0]['spectrum_summary'][key], f[0]['spectrum_summary'][key]
        comparison[key] = {'G_prefix_power_unit2': a, 'F_power_unit2': b,
                           'G_over_F_db': float(10 * np.log10(a / b))}
    for name in ('rf_13_56mhz', 'rf_16mhz', 'tuned_center'):
        a = prefix[0]['spectrum_summary']['feature_windows'][name]['integrated_power_unit2']
        b = f[0]['spectrum_summary']['feature_windows'][name]['integrated_power_unit2']
        comparison[name] = {'G_prefix_power_unit2': a, 'F_power_unit2': b,
                           'G_over_F_db': float(10 * np.log10(a / b))}
    provenance = {name: sha256_file(session / name) for name in (
        'session.json', 'session-recorder-defaults.local.json',
        'operator-observations.local.json', 'rawio-configuration.json')}
    report = {'schema': 'plc-phy-lab.reader-off-three-second.v1',
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'capture_G': g[0], 'comparison_F': f[0],
        'operator_state': {'plc_state': observation['plc_state'],
            'source': observation['source'], 'state_independently_verified': False,
            'reader_state': observation['rfid_state'], 'reader_rf_off_independently_verified': False,
            'power_stage_state': observation['power_stage_state']},
        'metadata_provenance_sha256': provenance,
        'mean_psd': psd_metadata(stream.rate, 16384),
        'full_G_mean_saved_seconds': [.1, 2.95],
        'equal_duration_F_G_comparison_saved_seconds': [.1, .95],
        'equal_duration_power_comparison': comparison,
        'fine_time_psd': psd_metadata(stream.rate, 2048),
        'fine_time_window_us': 128, 'fine_time_hop_us': 64,
        'fine_time_frame_count': len(fine['powers']),
        'fine_time_trailing_unanalyzed_samples': fine['trailing_unanalyzed_samples'],
        'fine_time_bands': bands, 'two_ms_energy_excursions': activity_summary(g[3]),
        'compact_track': {'group_frames': 16, 'full_group_hop_us': 1024,
            'groups': len(blocks), 'last_group_frames': blocks[-1][1] - blocks[-1][0],
            'mean_type': 'linear mean of frame power; last group shorter',
            'maximum_masked_power_in_each_group_also_exported': True,
            'coarse_display_frequency_spacing_hz': 125000},
        'unclassified_feature_search': {'band_hz': [14500000, 15300000],
            'block_seconds': .01, 'blocks': len(maxima),
            'psd': psd_metadata(stream.rate, 16384),
            'first_maximum_bin_rf_hz': maxima[0]['maximum_bin_rf_hz'],
            'last_maximum_bin_rf_hz': maxima[-1]['maximum_bin_rf_hz'],
            'minimum_maximum_bin_rf_hz': min(r['maximum_bin_rf_hz'] for r in maxima),
            'maximum_maximum_bin_rf_hz': max(r['maximum_bin_rf_hz'] for r in maxima),
            'physical_carrier_identity_established': False,
            'maximum_bin_retained_without_line_prominence_threshold': True},
        'common_band_hz': list(COMMON_BAND), 'excluded_bands_hz': [list(b) for b in EXCLUSIONS],
        'new_iq_bytes': 96_000_000, 'rf_power_calibrated': False,
        'plc_burst_verified_in_G': False, 'packet_snr_db': None, 'device_frequency_offset_hz': None,
        'recording_stopped': True,
        'limits': ['Operator communication readiness is contextual and not independently verified.',
            'No decoding was run. Lack of a large energy excursion does not prove PLC absence.',
            'Frame-relative temporal medians are not verified noise power; none of the lifts is SNR.',
            'F/G ratios compare equal saved durations at separate times; not insertion loss or reader causality.',
            'Overlapping STFT frames are correlated; threshold counts are not packets or statistical detection rates.',
            'Original PSD is retained; fixed integration exclusions do not modify IQ.',
            'Narrow-window maxima are unclassified; not identified PLC carriers or device CFO.',
            'Zero reported overruns does not prove continuity; no ADC rail codes does not prove analog linearity.'],
        'code_sha256': {str(p.relative_to(ROOT)).replace('\\', '/'): sha256_file(p) for p in (
            Path(__file__), ROOT / 'tools/inspect_fine_time.py', ROOT / 'tools/compare_tuned_psd.py',
            ROOT / 'tools/compare_reader_background.py', ROOT / 'tools/rf_metrics.py')}}
    output.mkdir(parents=True, exist_ok=False)
    write_csv(output / 'mean-psd.csv', ['rf_hz', 'F_psd_unit2_per_hz', 'G_prefix_psd_unit2_per_hz',
        'G_full_psd_unit2_per_hz'], zip(g[1] + stream.metadata['center_frequency_hz'], f[2], prefix[2], g[2]))
    write_csv(output / 'power-2ms.csv', list(g[3][0]), [list(row.values()) for row in g[3]])
    fields = ['first_frame_saved_sample', 'frame_count', 'mean_center_saved_seconds',
        'maximum_masked_frame_power_unit2'] + [b['name'] + '_mean_power_unit2' for b in bands]
    rows = ([int(fine['start_samples'][i]), j - i, times[k],
             float(fine['powers'][i:j, 1].max()), *coarse_power[k]] for k, (i, j) in enumerate(blocks))
    write_csv(output / 'power-short-window-grouped.csv', fields, rows)
    write_csv(output / 'unclassified-feature.csv', list(maxima[0]), [list(row.values()) for row in maxima])
    write_json_exclusive(output / 'report.json', report)

    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(3, 1, figsize=(13, 10), layout='constrained')
    rf = fine['rf_hz'].reshape(-1, 16).mean(axis=1)
    selected = (rf >= 8e6) & (rf < 21e6)
    image = axes[0].imshow(db(coarse_density[:, selected]).T, origin='lower', aspect='auto',
        extent=(times[0], times[-1], 8, 21), vmin=-115, vmax=-75, cmap='viridis')
    axes[0].set(title='G: original short-window PSD; display means 16 frames and 16 frequency bins',
        xlabel='Saved-sample time (s)', ylabel='RF (MHz)')
    fig.colorbar(image, ax=axes[0], label='dB re 1 unit^2/Hz; uncalibrated')
    masked = fine['powers'][:, 1]
    axes[1].plot(fine['center_seconds'], db(masked / np.median(masked)), lw=.4)
    axes[1].axhline(1, color='gray', ls='--', lw=.8)
    axes[1].set(title='128 us windows / 64 us hop; every frame shown; lift is not SNR',
        xlabel='Saved-sample time (s)', ylabel='Masked power / own median (dB)')
    axes[1].grid(alpha=.25)
    for label, result, style in [('F: earlier [0.10,0.95) s', f, '-'),
                                ('G: [0.10,0.95) s', prefix, '-'),
                                ('G: [0.10,2.95) s', g, '--')]:
        axes[2].plot((result[1] + 14e6) / 1e6, db(result[2]), style, lw=.8, label=label)
    axes[2].set(title='Unfiltered mean PSD; separate times, not an SNR measurement',
        xlabel='RF (MHz)', ylabel='PSD (dB re 1 unit^2/Hz)', xlim=(8, 21))
    axes[2].grid(alpha=.25)
    axes[2].legend(fontsize=8)
    fig.savefig(output / 'three-second-psd.png', dpi=140)
    plt.close(fig)
    fig, ax = plt.subplots(figsize=(12, 4.5), layout='constrained')
    contrast = [10 * np.log10(r['maximum_bin_psd_unit2_per_hz'] / r['search_window_median_psd_unit2_per_hz']) for r in maxima]
    points = ax.scatter([r['center_saved_seconds'] for r in maxima], [r['maximum_bin_rf_hz'] / 1e6 for r in maxima], c=contrast, s=12, cmap='viridis', vmin=0, vmax=25)
    fig.colorbar(points, ax=ax, label='Maximum / search-window median PSD (dB); not SNR')
    ax.set(title='G: maximum bin inside fixed 14.5-15.3 MHz search window; source unclassified',
        xlabel='Saved-sample time (s)', ylabel='Maximum-bin RF frequency (MHz)')
    ax.grid(alpha=.25)
    fig.savefig(output / 'unclassified-feature.png', dpi=140)
    plt.close(fig)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', required=True, type=Path)
    parser.add_argument('--previous', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    result = run(args.session, args.previous, args.output_dir)
    print(json.dumps({'fine_time': result['fine_time_bands'][1],
        'comparison': result['equal_duration_power_comparison'],
        'feature': result['unclassified_feature_search']}, indent=2))
