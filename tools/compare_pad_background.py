"""Compare historical field captures with an open-ended attenuator input control.

No decoding, hardware access, noise classification, or SNR/CFO calibration.
The pad control has an unmeasured input match and operator-reported wiring.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
import math
from pathlib import Path

import numpy as np

from tools.common import sha256_file, write_json_exclusive
from tools.compare_idle_psd import activity_summary
from tools.compare_tuned_psd import (
    COMMON_BAND, EXCLUSIONS, analyze_capture, db, matching_receiver_settings)
from tools.rf_metrics import psd_metadata

ROOT = Path(__file__).resolve().parents[1]
PAD_ROLE = 'open_ended_40db_pad_receiver_background'


def power_change(target, reference):
    if not np.isfinite([target, reference]).all() or min(target, reference) < 0:
        raise ValueError('Powers must be finite and nonnegative')
    return {'target_power_unit2': float(target), 'reference_power_unit2': float(reference),
            'target_minus_reference_power_unit2': float(target-reference),
            'target_over_reference_db': float(10*math.log10(target/reference))
                if target > 0 and reference > 0 else None,
            'is_packet_snr': False}


def validate_pad_setup(setup, observation):
    """Check consistent declared topology, without claiming physical verification."""
    if setup.get('role') != PAD_ROLE or observation.get('role') != PAD_ROLE:
        raise ValueError('Expected explicit open-ended pad control role')
    for entry in (setup, observation):
        if (entry.get('attenuators') != ['VAT-30A+', 'VAT-10A+']
                or entry.get('far_end') != 'open'
                or entry.get('field_rf_chain_disconnected') is not True
                or entry.get('independent_50ohm_load') is not False
                or entry.get('actual_match_verified') is not False):
            raise ValueError('Pad topology or unverified match declaration differs')
    if (setup.get('nominal_external_attenuation_db') != 40
            or observation.get('nominal_attenuation_db') != 40
            or setup.get('coupler_connected') is not False
            or setup.get('limiter_connected') is not False
            or observation.get('state_independently_verified') is not False):
        raise ValueError('Expected nominal 40 dB, disconnected field chain, user-reported setup')


def validate_results(results):
    reports = {key: value[0] for key, value in results.items()}
    a = reports['A']
    for label, report in reports.items():
        matching_receiver_settings(a['receiver_settings'], report['receiver_settings'])
        if (a['center_frequency_hz'] != report['center_frequency_hz']
                or a['rawio_runtime_identity'] != report['rawio_runtime_identity']):
            raise ValueError('Tuning or receiver runtime differs')
        if (report['audit'].get('overruns_reported') != 0
                or report['analysis_rail_component_count'] != 0
                or report.get('rawio_on_confirmed_in_receiver_log') is not True):
            raise ValueError('Need zero reported overruns, confirmed RAW_IO and rail-free analysis')
        if not np.array_equal(results['A'][1], results[label][1]):
            raise ValueError('RF frequency bins differ')
    if a['plc_state'] != 'communicating_user_reported' or reports['C']['plc_state'] != 'idle_user_reported':
        raise ValueError('Historical field roles do not match')
    return a['receiver_settings']


def plot_results(results, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    colors = {'A': '#0072B2', 'C': '#D55E00', 'D': '#009E73'}
    labels = {'A': 'A: field, communicating', 'C': 'C: field, idle / power stage stopped',
              'D': 'D: 40 dB pads, far end open'}
    fig, axes = plt.subplots(2, 1, figsize=(12, 8), layout='constrained')
    for key, (report, f, p, track) in results.items():
        axes[0].plot((f+report['center_frequency_hz'])/1e6, db(p), lw=.8,
                     color=colors[key], label=labels[key])
        axes[1].plot([r['start_saved_seconds'] for r in track],
                     db([r['masked_common_band_power_unit2'] for r in track]), lw=.8,
                     color=colors[key], label=labels[key])
    for low, high in EXCLUSIONS:
        axes[0].axvspan(low/1e6, high/1e6, color='gray', alpha=.15)
    axes[0].set(xlabel='RF frequency (MHz)', ylabel='PSD (dB re 1 unit^2/Hz)',
                title='Raw receiver PSD; no filtering or RF power calibration')
    axes[1].set(xlabel='Saved-sample time within each separate recording (s)',
                ylabel='Masked power (dB re 1 unit^2)',
                title='2 ms power windows; records are not simultaneous; energy is not packet identification')
    for ax in axes:
        ax.grid(alpha=.25)
        ax.legend(loc='best')
    fig.savefig(output/'receiver-background-psd.png', dpi=145)
    plt.close(fig)

    fig, axes = plt.subplots(1, 3, figsize=(14, 4.5), layout='constrained')
    for ax, feature, title in zip(axes, (13.56e6, 14e6, 16e6),
                                  ('13.56 MHz region', '14 MHz tuning center', '16 MHz region')):
        for key, (report, f, p, _) in results.items():
            rf = f+report['center_frequency_hz']
            keep = (rf >= feature-125000) & (rf < feature+125000)
            ax.plot(rf[keep]/1e6, db(p[keep]), lw=.9, color=colors[key], label=key)
        ax.set(title=title, xlabel='RF frequency (MHz)', ylabel='PSD (dB re 1 unit^2/Hz)')
        ax.grid(alpha=.25)
        ax.legend()
    fig.suptitle('Original PSD, same FFT and receiver settings; peaks are not device CFO')
    fig.savefig(output/'spectral-feature-controls.png', dpi=145)
    plt.close(fig)


def run_comparison(sessions, output):
    if output.exists():
        raise FileExistsError('Use a new output directory')
    pad = sessions['D']
    pad_session = json.loads((pad/'session.json').read_text(encoding='utf-8'))
    pad_observation = json.loads((pad/'operator-observations.local.json').read_text(encoding='utf-8'))
    validate_pad_setup(pad_session['setup'], pad_observation)
    results = {key: analyze_capture(path, .1, .95, 16384) for key, path in sessions.items()}
    settings = validate_results(results)
    captures = {key: value[0] for key, value in results.items()}
    for key, path in sessions.items():
        session = json.loads((path/'session.json').read_text(encoding='utf-8'))
        captures[key]['physical_setup_declared'] = session['setup']
    comparisons = {}
    target = captures['D']['spectrum_summary']
    for reference in ('A', 'C'):
        source = captures[reference]['spectrum_summary']
        separation = (datetime.fromisoformat(captures['D']['audit']['capture_started_host_utc'])
                      - datetime.fromisoformat(captures[reference]['audit']['capture_started_host_utc'])).total_seconds()
        comparisons['D_over_'+reference] = {
            'capture_start_separation_host_seconds': separation,
            'band_powers': {key: power_change(target[key], source[key]) for key in (
                'full_digital_band_power_unit2', 'common_band_power_unit2', 'masked_common_band_power_unit2')},
            'feature_band_powers': {key: power_change(
                target['feature_windows'][key]['integrated_power_unit2'],
                source['feature_windows'][key]['integrated_power_unit2'])
                for key in ('rf_16mhz', 'rf_13_56mhz', 'tuned_center')},
        }
    report = {
        'schema': 'plc-phy-lab.pad-background-control.v1',
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'captures': captures, 'receiver_settings': settings,
        'mean_psd': psd_metadata(settings['sample_rate_hz'], 16384),
        'common_band_hz': list(COMMON_BAND), 'excluded_bands_hz': [list(b) for b in EXCLUSIONS],
        'comparisons': comparisons,
        'energy_excursions': {key: activity_summary(result[3]) for key, result in results.items()},
        'pad_setup': pad_session['setup'],
        'operator_state_independently_verified': False,
        'field_rf_chain_disconnection_evidence': pad_observation['field_rf_chain_disconnected_evidence'],
        'pad_session_metadata': {
            'recorder_historical_setup_defaults_corrected': 'setup_metadata_correction' in pad_session,
            'corrected_session_sha256': sha256_file(pad/'session.json'),
            'original_default_session_preserved_locally': (pad/'session-recorder-defaults.local.json').is_file(),
            'operator_observations_sha256': sha256_file(pad/'operator-observations.local.json'),
            'original_default_session_sha256': sha256_file(pad/'session-recorder-defaults.local.json')
                if (pad/'session-recorder-defaults.local.json').is_file() else None,
        },
        'packet_snr_db': None, 'modem_snr_db': None, 'device_frequency_offset_hz': None,
        'rf_power_calibrated': False, 'spectral_line_source_identified': False,
        'no_iq_filtering_or_decoding_performed': True,
        'limits': [
            'Physical wiring follows user confirmation, not an independent inspection',
            'Pad input match is unmeasured; not a calibrated 50 ohm termination or noise source',
            'Historical A/C and new D are separated in time, not a reversible adjacent-time control',
            'PLC and power-stage state during D and USB port continuity were not independently established',
            'Different RF input networks; power differences are not insertion loss, packet SNR or receiver noise figure',
            '16 MHz persistence does not uniquely identify an internal source or exclude housing/USB pickup',
            'Peak FFT bin is not calibrated carrier frequency or device CFO',
            'Zero reported overruns and rail-free selected windows do not prove sample continuity or analog linearity',
        ],
        'analysis_code_sha256': {p.relative_to(ROOT).as_posix(): sha256_file(p) for p in (
            Path(__file__), ROOT/'tools/compare_tuned_psd.py', ROOT/'tools/compare_idle_psd.py',
            ROOT/'tools/audit_native_capture.py', ROOT/'tools/analyze_iq.py', ROOT/'tools/rf_metrics.py')},
    }
    output.mkdir(parents=True, exist_ok=False)
    write_json_exclusive(output/'report.json', report)
    with (output/'mean-psd.csv').open('x', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream, lineterminator='\n')
        writer.writerow(['rf_hz', 'A_psd_unit2_per_hz', 'C_psd_unit2_per_hz', 'D_psd_unit2_per_hz'])
        for i, f in enumerate(results['A'][1]):
            writer.writerow([float(f+captures['A']['center_frequency_hz']),
                             *[float(results[key][2][i]) for key in ('A', 'C', 'D')]])
    with (output/'bandpower.csv').open('x', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['capture', *results['A'][3][0]], lineterminator='\n')
        writer.writeheader()
        for key, result in results.items():
            writer.writerows(dict(capture=key, **row) for row in result[3])
    plot_results(results, output)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--active-session', type=Path, required=True)
    parser.add_argument('--idle-session', type=Path, required=True)
    parser.add_argument('--pad-session', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    report = run_comparison({'A': args.active_session, 'C': args.idle_session, 'D': args.pad_session}, args.output_dir)
    print(json.dumps({'comparisons': report['comparisons'],
        'pad_16mhz_fraction': report['captures']['D']['spectrum_summary']['feature_windows']['rf_16mhz']['fraction_of_full_digital_band_power'],
        'packet_snr_db': None, 'device_frequency_offset_hz': None}, indent=2, allow_nan=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
