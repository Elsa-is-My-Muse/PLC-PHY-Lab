"""Compare two closed, native cs8 captures without decoding or claiming SNR/CFO.

Mean raw PSD is retained. Identical RF exclusions are a separate integration
mask, not a filter, noise classifier, or correction of the recorded samples.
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

from tools.analyze_iq import welch_psd
from tools.audit_native_capture import audit_session
from tools.find_slac_candidates import IQStream
from tools.record_rawio import mode_confirmed
from tools.record_stream import atomic_json
from tools.rf_metrics import cs8_rail_count, psd_metadata, rf_mask

RECEIVER_FIELDS = ('sample_rate_hz', 'analog_bandwidth_hz', 'if_gain_db',
                   'vga_gain_db', 'rf_amp', 'antenna_power', 'format')
COMMON_BAND = (8_000_000, 21_000_000)
EXCLUSIONS = ((13_435_000, 13_685_000), (13_875_000, 14_125_000),
              (14_875_000, 15_125_000), (15_875_000, 16_125_000))
FEATURES = (('rf_16mhz', 16_000_000), ('rf_13_56mhz', 13_560_000))


def matching_receiver_settings(a, b):
    """Reject missing or changed settings before a numerical comparison."""
    for key in RECEIVER_FIELDS:
        if key not in a or key not in b or a[key] != b[key]:
            raise ValueError(f'Receiver settings missing or different: {key}')
    if a['format'] != 'cs8':
        raise ValueError('Expected normalized signed 8-bit complex IQ')
    return {key: a[key] for key in RECEIVER_FIELDS}


def spectral_summary(baseband, density, center_hz):
    """Integrate original PSD and report window maxima, not detected carriers."""
    baseband = np.asarray(baseband, dtype=float)
    density = np.asarray(density, dtype=float)
    if (baseband.ndim != 1 or density.shape != baseband.shape or len(baseband) < 2
            or not np.isfinite(baseband).all() or not np.isfinite(density).all()
            or (density < 0).any() or not math.isfinite(center_hz)):
        raise ValueError('Expected finite frequency bins and nonnegative density')
    df = float(baseband[1] - baseband[0])
    if df <= 0 or not np.allclose(np.diff(baseband), df):
        raise ValueError('Expected uniformly increasing frequency bins')
    full = float(density.sum() * df)
    if full <= 0:
        raise ValueError('Zero-power recording cannot yield power fractions')
    rf = baseband + center_hz
    if COMMON_BAND[0] < rf[0] or COMMON_BAND[1] > rf[-1] + df:
        raise ValueError('Capture does not cover the comparison RF band')
    common = rf_mask(rf, COMMON_BAND)
    masked = rf_mask(rf, COMMON_BAND, EXCLUSIONS)
    common_power = float(density[common].sum() * df)
    features = {}
    for name, frequency in (*FEATURES, ('tuned_center', center_hz)):
        search = rf_mask(rf, (frequency - 25_000, frequency + 25_000))
        indices = np.flatnonzero(search)
        peak = int(indices[np.argmax(density[indices])])
        band = rf_mask(rf, (frequency - 125_000, frequency + 125_000))
        power = float(density[band].sum() * df)
        features[name] = {'search_reference_rf_hz': frequency,
            'maximum_bin_rf_hz': float(rf[peak]),
            'maximum_bin_baseband_hz': float(baseband[peak]),
            'maximum_bin_density_unit2_per_hz': float(density[peak]),
            'integration_band_hz': [frequency - 125_000, frequency + 125_000],
            'integrated_power_unit2': power,
            'fraction_of_full_digital_band_power': power / full,
            'fraction_of_common_band_power': power / common_power if common_power > 0 else None}
    return {'full_digital_band_power_unit2': full,
        'common_band_power_unit2': common_power,
        'masked_common_band_power_unit2': float(density[masked].sum() * df),
        'common_band_integrated_bandwidth_hz': int(common.sum()) * df,
        'masked_common_band_integrated_bandwidth_hz': int(masked.sum()) * df,
        'feature_windows': features,
        'window_maxima_are_not_carrier_detection_or_device_frequency_offset': True}


def analyze_capture(directory, start_s, stop_s, nfft):
    audit = audit_session(directory)
    if not audit['capture_complete_reported'] or audit['receiver_return_code'] != 0:
        raise ValueError('Expected a complete, closed recording')
    log = (directory / 'receiver.local.log').read_bytes()
    if not mode_confirmed(log, 1):
        raise ValueError('RAW_IO on was not confirmed in this receiver log')
    configuration = json.loads((directory / 'rawio-configuration.json').read_text(encoding='utf-8'))
    if (configuration['requested_mode'] != 'on'
            or not configuration['setting_confirmed_in_receiver_log']
            or configuration['receiver_log_sha256'] != audit['receiver_log_sha256']
            or configuration['recorder_return_code'] != 0):
        raise ValueError('RAW_IO configuration disagrees with capture audit')
    runtime = configuration['runtime']
    stream = IQStream(directory)
    start, stop = round(start_s * stream.rate), round(stop_s * stream.rate)
    block = round(.05 * stream.rate)
    track_block = round(.002 * stream.rate)
    if (not 0 <= start < stop <= stream.samples or nfft > block or nfft < 2
            or nfft % 2 or track_block < 2048 or (stop-start) % block
            or (stop-start) % track_block):
        raise ValueError('Use an in-range interval divisible by 50 ms and 2 ms; FFT must fit 50 ms')
    sums = None
    rails = 0
    count = 0
    for first in range(start, stop, block):
        iq = stream.read(first, first + block)
        f, p = welch_psd(iq, stream.rate, nfft)
        sums = p.astype(float) if sums is None else sums + p
        rails += cs8_rail_count(iq)
        count += 1
    density = sums / count
    summary = spectral_summary(f, density, stream.metadata['center_frequency_hz'])
    track = []
    for first in range(start, stop, track_block):
        iq = stream.read(first, first + track_block)
        tf, tp = welch_psd(iq, stream.rate, 2048)
        rf = tf + stream.metadata['center_frequency_hz']
        df = stream.rate / 2048
        common = rf_mask(rf, COMMON_BAND)
        masked = rf_mask(rf, COMMON_BAND, EXCLUSIONS)
        track.append({'start_saved_seconds': first / stream.rate,
            'stop_saved_seconds': (first + track_block) / stream.rate,
            'common_band_power_unit2': float(tp[common].sum() * df),
            'masked_common_band_power_unit2': float(tp[masked].sum() * df),
            'rail_component_count': cs8_rail_count(iq)})
    observations = directory / 'operator-observations.local.json'
    obs = json.loads(observations.read_text(encoding='utf-8')) if observations.exists() else {}
    report = {'session_name': directory.name, 'audit': audit,
        'center_frequency_hz': stream.metadata['center_frequency_hz'],
        'receiver_settings': {key: stream.metadata[key] for key in RECEIVER_FIELDS},
        'plc_state': obs.get('plc_state', 'unknown'),
        'operator_state_independently_verified': obs.get('state_independently_verified', False),
        'power_stage_state': obs.get('power_stage_state', 'unknown'),
        'rawio_on_confirmed_in_receiver_log': True,
        'rawio_runtime_identity': {key: runtime[key] for key in (
            'upstream_hackrf_tag', 'libusb_version', 'transfer_count',
            'transfer_buffer_bytes', 'patched_source_sha256', 'runtime_files')},
        'analysis_start_saved_sample': start, 'analysis_stop_saved_sample': stop,
        'analysis_rail_component_count': rails, 'mean_psd_50ms_block_count': count,
        'spectrum_summary': summary,
        'tracking_summary': {'block_count': len(track), 'block_seconds': .002,
            'psd': psd_metadata(stream.rate, 2048),
            'common_band_integrated_bandwidth_hz': int(common.sum()) * df,
            'masked_common_band_integrated_bandwidth_hz': int(masked.sum()) * df,
            'masked_power_min_unit2': min(row['masked_common_band_power_unit2'] for row in track),
            'masked_power_max_unit2': max(row['masked_common_band_power_unit2'] for row in track),
            'masked_power_is_not_classified_as_signal_or_noise': True}}
    return report, f, density, track


def db(values):
    return 10 * np.log10(np.maximum(values, 1e-30))


def make_plots(results, destination):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    colors = ['#0072B2', '#D55E00']
    fig, axes = plt.subplots(2, 1, figsize=(12, 8), constrained_layout=True)
    for label, color, (report, f, p, _) in zip(('A', 'B'), colors, results):
        center = report['center_frequency_hz']
        title = f'{label}: center {center/1e6:g} MHz'
        axes[0].plot((f + center)/1e6, db(p), lw=.85, color=color, label=title)
        axes[1].plot(f/1e6, db(p), lw=.85, color=color, label=title)
    axes[0].set(xlabel='Absolute RF frequency (MHz)', title='Original PSD: absolute RF axis')
    axes[0].axvspan(*[x/1e6 for x in COMMON_BAND], color='grey', alpha=.08,
                    label='Common integration band: 8-21 MHz')
    axes[1].set(xlabel='Baseband frequency (MHz)', title='Original PSD: receiver-relative axis')
    for ax in axes:
        ax.set_ylabel('PSD (dB re normalized sample unit^2/Hz)')
        ax.grid(alpha=.2)
        ax.legend(loc='lower right')
    fig.suptitle('Separate 1 s recordings; mean uses [0.10, 0.95) s; no filtering')
    fig.savefig(destination/'psd-comparison.png', dpi=150)
    plt.close(fig)

    fig, axes = plt.subplots(1, 3, figsize=(15, 4), constrained_layout=True)
    for label, color, (report, f, p, _) in zip(('A', 'B'), colors, results):
        rf = (f + report['center_frequency_hz']) / 1e6
        axes[0].plot(rf, db(p), lw=1, color=color, label=label)
        axes[1].plot(rf, db(p), lw=1, color=color, label=label)
        axes[2].plot(f/1e3, db(p), lw=1, color=color, label=label)
    axes[0].set(xlim=(15.85, 16.15), xlabel='RF (MHz)', title='16 MHz feature')
    axes[1].set(xlim=(13.45, 13.67), xticks=(13.45, 13.50, 13.55, 13.60, 13.65),
                xlabel='RF (MHz)', title='13.56 MHz feature')
    axes[2].set(xlim=(-100, 100), xlabel='Baseband (kHz)', title='Tuned-center feature')
    for ax in axes:
        ax.set_ylim(-115, -35)
        ax.set_ylabel('PSD (dB re normalized sample unit^2/Hz)')
        ax.grid(alpha=.2)
        ax.legend()
    fig.savefig(destination/'spectral-lines.png', dpi=150)
    plt.close(fig)

    fig, axes = plt.subplots(2, 1, figsize=(12, 7), sharex=True, constrained_layout=True)
    for label, ax, (report, _, _, track) in zip(('A', 'B'), axes, results):
        times = [(row['start_saved_seconds'] + row['stop_saved_seconds'])/2 for row in track]
        for key, title in [('common_band_power_unit2', 'Original 8-21 MHz'),
                           ('masked_common_band_power_unit2', 'Same RF masks in A/B')]:
            ax.plot(times, db(np.array([row[key] for row in track])), lw=1, label=title)
        ax.set(title=f'{label}: center {report["center_frequency_hz"]/1e6:g} MHz; 2 ms windows',
               ylabel='Band power (dB re normalized sample unit^2)')
        ax.grid(alpha=.2)
        ax.legend(loc='right')
    axes[-1].set_xlabel('Saved-sample time within each separate recording (s)')
    fig.suptitle('Masked band power is a diagnostic; no signal/noise classification')
    fig.savefig(destination/'bandpower-tracking.png', dpi=150)
    plt.close(fig)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session-a', type=Path, required=True)
    parser.add_argument('--session-b', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--start-seconds', type=float, default=.10)
    parser.add_argument('--stop-seconds', type=float, default=.95)
    parser.add_argument('--nfft', type=int, default=16384)
    args = parser.parse_args(argv)
    if args.output_dir.exists():
        raise FileExistsError(args.output_dir)
    if not np.isfinite([args.start_seconds, args.stop_seconds]).all():
        raise ValueError('Time interval must be finite')
    meta = [json.loads((path/'session.json').read_text(encoding='utf-8'))
            for path in (args.session_a, args.session_b)]
    settings = matching_receiver_settings(*meta)
    results = [analyze_capture(path, args.start_seconds, args.stop_seconds, args.nfft)
               for path in (args.session_a, args.session_b)]
    if results[0][0]['rawio_runtime_identity'] != results[1][0]['rawio_runtime_identity']:
        raise ValueError('Capture runtime identity differs')
    report = {'schema': 'plc-phy-lab.tuned-psd-comparison.v1',
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'receiver_settings': settings,
        'mean_psd': psd_metadata(settings['sample_rate_hz'], args.nfft),
        'mean_psd_average': 'Equal average of equal-length 50 ms Welch estimates; no cross-block overlap',
        'analysis_start_saved_seconds': args.start_seconds,
        'analysis_stop_saved_seconds': args.stop_seconds,
        'common_band_hz': COMMON_BAND, 'excluded_bands_hz': EXCLUSIONS,
        'feature_search_width_hz': 50000,
        'setup': {'coupler': 'MICU300A-S', 'attenuator': 'VAT-30A+',
            'limiter': 'VLM-33W-2W-S+', 'removed_attenuator': 'VAT-10A+',
            'geometry': 'Whole charging cable including CP and PE through clamp',
            'evidence': 'Last user-reported setup; not physically reverified'},
        'captures': {label: result[0] for label, result in zip(('A', 'B'), results)},
        'calibrated_rf_power': False, 'snr_estimated': False, 'device_cfo_estimated': False,
        'spectral_feature_physical_sources_identified': False,
        'sequential_captures_are_not_synchronous_or_stitched_full_band': True,
        'identical_gain_settings_do_not_prove_flat_frequency_response': True,
        'exclusions_only_select_integration_bins_no_notch_or_iq_modification': True,
        'analysis_code_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'welch_code_sha256': hashlib.sha256(Path('tools/analyze_iq.py').read_bytes()).hexdigest()}
    args.output_dir.mkdir(parents=True, exist_ok=False)
    atomic_json(args.output_dir/'report.json', report)
    with (args.output_dir/'mean-psd.csv').open('w', newline='', encoding='utf-8') as out:
        writer = csv.writer(out)
        writer.writerow(['baseband_hz', 'A_rf_hz', 'A_density_unit2_per_hz',
                         'B_rf_hz', 'B_density_unit2_per_hz'])
        for index, bb in enumerate(results[0][1]):
            writer.writerow([float(bb), float(bb + meta[0]['center_frequency_hz']),
                float(results[0][2][index]), float(bb + meta[1]['center_frequency_hz']),
                float(results[1][2][index])])
    with (args.output_dir/'bandpower.csv').open('w', newline='', encoding='utf-8') as out:
        fields = ['capture', *results[0][3][0]]
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        for label, result in zip(('A', 'B'), results):
            writer.writerows({'capture': label, **row} for row in result[3])
    make_plots(results, args.output_dir)
    print(json.dumps({'output_dir': str(args.output_dir), 'bytes_a': results[0][0]['audit']['byte_count'],
        'bytes_b': results[1][0]['audit']['byte_count'],
        'analysis_rail_components': [result[0]['analysis_rail_component_count'] for result in results]}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
