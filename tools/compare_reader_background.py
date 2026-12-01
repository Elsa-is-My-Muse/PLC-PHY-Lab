"""Compare pad-input PSD after a reported reader unplug with a historical pad record.

The historical reader state is not inferred. No hardware access or SNR/CFO claim.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np

from tools.common import sha256_file, write_json_exclusive
from tools.compare_idle_psd import activity_summary
from tools.compare_pad_background import power_change, validate_pad_setup
from tools.compare_tuned_psd import (
    COMMON_BAND, EXCLUSIONS, analyze_capture, db, matching_receiver_settings)
from tools.rf_metrics import psd_metadata

ROOT = Path(__file__).resolve().parents[1]


def validate_pair(reference, target):
    """Require comparable files, without treating declarations as physical checks."""
    a, b = reference[0], target[0]
    settings = matching_receiver_settings(a['receiver_settings'], b['receiver_settings'])
    if (a['center_frequency_hz'] != b['center_frequency_hz']
            or a['rawio_runtime_identity'] != b['rawio_runtime_identity']
            or not np.array_equal(reference[1], target[1])):
        raise ValueError('Center, runtime or frequency bins differ')
    for report in (a, b):
        if (report['audit'].get('overruns_reported') != 0
                or report['analysis_rail_component_count'] != 0
                or report.get('rawio_on_confirmed_in_receiver_log') is not True):
            raise ValueError('Need zero reported overruns, confirmed RAW_IO and rail-free analysis')
    return settings


def declared_reader_state(observation):
    return observation.get('rfid_state', 'not_recorded_at_capture_time')


def validate_unplug_report(setup, observation):
    validate_pad_setup(setup, observation)
    if (declared_reader_state(observation) != 'unplugged_user_reported'
            or setup.get('rfid_state') != 'unplugged_user_reported'
            or observation.get('rfid_field_off_independently_verified') is not False
            or setup.get('rfid_field_off_independently_verified') is not False):
        raise ValueError('Need explicit user-reported unplug, without verified RF-off claim')


def plot_results(results, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(2, 2, figsize=(14, 8), layout='constrained')
    labels = {'D': 'D: earlier pad; reader state unrecorded',
              'E': 'E: pad; reader unplugged (user report)'}
    for key, color in (('D', '#0072B2'), ('E', '#D55E00')):
        report, f, p, track = results[key]
        rf = (f+report['center_frequency_hz'])/1e6
        for ax in (axes[0, 0], axes[0, 1], axes[1, 0]):
            ax.plot(rf, db(p), lw=.9, color=color, label=labels[key])
        axes[1, 1].plot([r['start_saved_seconds'] for r in track],
            db([r['masked_common_band_power_unit2'] for r in track]),
            lw=.9, color=color, label=labels[key])
    axes[0, 0].set(title='Original mean PSD; no notch or RF power calibration', xlabel='RF (MHz)')
    axes[0, 0].legend(fontsize=8)
    axes[0, 1].set(title='13.56 MHz neighborhood; no carrier identification',
                   xlim=(13.53, 13.59), ylim=(-110, -95), xlabel='RF (MHz)')
    axes[1, 0].set(title='16 MHz neighborhood', xlim=(15.975, 16.025), xlabel='RF (MHz)')
    axes[1, 1].set(title='2 ms masked power; energy is not packet identity',
        xlabel='Saved-sample time in each separate record (s)', ylabel='dB re 1 unit^2')
    for ax in (axes[0, 0], axes[0, 1], axes[1, 0]):
        ax.set_ylabel('PSD (dB re 1 unit^2/Hz)')
    for ax in axes.flat:
        ax.grid(alpha=.25)
        ax.ticklabel_format(axis='x', style='plain', useOffset=False)
    fig.suptitle('Temporary pad input; field coupler disconnected; recordings are not simultaneous')
    fig.savefig(output/'reader-unplugged-psd.png', dpi=145)
    plt.close(fig)


def run_comparison(reference, target, output):
    if output.exists():
        raise FileExistsError('Use a new output directory')
    sessions = {'D': reference, 'E': target}
    metadata = {k: json.loads((p/'session.json').read_text(encoding='utf-8')) for k, p in sessions.items()}
    observations = {k: json.loads((p/'operator-observations.local.json').read_text(encoding='utf-8'))
                    for k, p in sessions.items()}
    validate_pad_setup(metadata['D']['setup'], observations['D'])
    validate_unplug_report(metadata['E']['setup'], observations['E'])
    results = {k: analyze_capture(p, .1, .95, 16384) for k, p in sessions.items()}
    settings = validate_pair(results['D'], results['E'])
    captures = {k: v[0] for k, v in results.items()}
    for k in captures:
        captures[k]['physical_setup_declared'] = metadata[k]['setup']
        captures[k]['reader_state_declared'] = declared_reader_state(observations[k])
    summary = {k: v['spectrum_summary'] for k, v in captures.items()}
    comparison = {'bands': {name: power_change(summary['E'][name], summary['D'][name]) for name in (
        'full_digital_band_power_unit2', 'common_band_power_unit2', 'masked_common_band_power_unit2')},
        'features': {name: power_change(summary['E']['feature_windows'][name]['integrated_power_unit2'],
            summary['D']['feature_windows'][name]['integrated_power_unit2'])
            for name in ('rf_16mhz', 'rf_13_56mhz', 'tuned_center')}}
    narrow = {}
    for k, (report, f, p, _) in results.items():
        rf = f+report['center_frequency_hz']
        keep = (rf >= 13_555_000) & (rf < 13_565_000)
        narrow[k] = float(p[keep].sum()*(f[1]-f[0]))
    comparison['rf_13_56mhz_plusminus_5khz'] = {
        'requested_band_hz': [13_555_000, 13_565_000],
        'integrated_bin_bandwidth_hz': int(keep.sum())*float(f[1]-f[0]),
        **power_change(narrow['E'], narrow['D']), 'is_carrier_detection': False}
    separation = (datetime.fromisoformat(captures['E']['audit']['capture_started_host_utc'])
                  - datetime.fromisoformat(captures['D']['audit']['capture_started_host_utc'])).total_seconds()
    report = {'schema': 'plc-phy-lab.reader-unplugged-pad-comparison.v1',
        'created_at_utc': datetime.now(timezone.utc).isoformat(), 'captures': captures,
        'receiver_settings': settings, 'mean_psd': psd_metadata(settings['sample_rate_hz'], 16384),
        'analysis_saved_seconds': [.1, .95], 'common_band_hz': list(COMMON_BAND),
        'excluded_bands_hz': [list(b) for b in EXCLUSIONS], 'target_over_reference': comparison,
        'capture_start_separation_host_seconds': separation,
        'energy_excursions': {k: activity_summary(v[3]) for k, v in results.items()},
        'metadata_provenance': {k: {
            'corrected_session_sha256': sha256_file(p/'session.json'),
            'original_session_sha256': sha256_file(p/'session-recorder-defaults.local.json'),
            'operator_observation_sha256': sha256_file(p/'operator-observations.local.json'),
            'historical_recorder_defaults_corrected': 'setup_metadata_correction' in metadata[k]}
            for k, p in sessions.items()},
        'target_wiring_inherited_not_reconfirmed': True,
        'reader_rf_field_off_independently_verified': False,
        'reader_on_off_on_control_completed': False, 'reader_causality_established': False,
        'rfid_interference_in_original_field_chain_excluded': False,
        'rf_power_calibrated': False, 'packet_snr_db': None, 'device_frequency_offset_hz': None,
        'limits': [
            'Historical D reader state was not recorded; do not relabel it reader-on',
            'Reader unplug is user-reported; RF-off, reader frequency and disconnection method are unverified',
            'Pad wiring is inherited from the last confirmation, without a fresh physical inspection',
            'Field coupler is disconnected; this does not measure reader coupling into the original field chain',
            'Records are separated in time and other device states are not independently controlled',
            'Actual pad input match is unmeasured; no standard termination or noise calibration',
            'Narrow-band integration and peak bins do not identify a carrier, source, packet SNR or device CFO',
            'Zero reported overruns and rail-free analysis do not prove continuity or analog linearity'],
        'analysis_code_sha256': {p.relative_to(ROOT).as_posix(): sha256_file(p) for p in (
            Path(__file__), ROOT/'tools/compare_tuned_psd.py', ROOT/'tools/compare_pad_background.py',
            ROOT/'tools/compare_idle_psd.py', ROOT/'tools/audit_native_capture.py',
            ROOT/'tools/analyze_iq.py', ROOT/'tools/rf_metrics.py')}}
    output.mkdir(parents=True, exist_ok=False)
    write_json_exclusive(output/'report.json', report)
    with (output/'mean-psd.csv').open('x', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream, lineterminator='\n')
        writer.writerow(['rf_hz', 'D_psd_unit2_per_hz', 'E_psd_unit2_per_hz'])
        for i, f in enumerate(results['D'][1]):
            writer.writerow([float(f+captures['D']['center_frequency_hz']),
                             *[float(results[k][2][i]) for k in ('D', 'E')]])
    with (output/'bandpower.csv').open('x', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['capture', *results['D'][3][0]], lineterminator='\n')
        writer.writeheader()
        for k in results:
            writer.writerows(dict(capture=k, **row) for row in results[k][3])
    plot_results(results, output)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference-session', type=Path, required=True)
    parser.add_argument('--unplugged-session', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    report = run_comparison(args.reference_session, args.unplugged_session, args.output_dir)
    print(json.dumps(report['target_over_reference'], indent=2, allow_nan=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
