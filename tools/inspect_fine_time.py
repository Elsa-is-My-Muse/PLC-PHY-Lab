"""Inspect existing IQ with short STFT windows; energy is not packet identity.

Reads bounded sample blocks only. Does not record, decode, transmit or save IQ.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np
from scipy import fft, signal

from tools.analyze_iq import welch_psd
from tools.audit_native_capture import audit_session
from tools.common import sha256_file, write_json_exclusive
from tools.compare_tuned_psd import COMMON_BAND, EXCLUSIONS, matching_receiver_settings
from tools.find_slac_candidates import IQStream
from tools.rf_metrics import cs8_rail_count, psd_metadata, rf_mask

ROOT = Path(__file__).resolve().parents[1]


def band_definitions(rf):
    definitions = [('common_raw', COMMON_BAND, ()),
                   ('common_masked', COMMON_BAND, EXCLUSIONS)]
    definitions += [(f'masked_{low // 1000000}_{low // 1000000 + 1}mhz',
                     (low, low + 1_000_000), EXCLUSIONS)
                    for low in range(*COMMON_BAND, 1_000_000)]
    definitions += [(name, (center - 125_000, center + 125_000), ()) for name, center in (
        ('feature_13_56mhz', 13_560_000), ('feature_center_14mhz', 14_000_000),
        ('feature_15mhz', 15_000_000), ('feature_16mhz', 16_000_000))]
    df = float(rf[1] - rf[0])
    if rf[0] > COMMON_BAND[0] or rf[-1] + df < COMMON_BAND[1]:
        raise ValueError('Recording must cover 8-21 MHz')
    masks = np.array([rf_mask(rf, band, excluded) for _, band, excluded in definitions])
    descriptions = [{'name': name, 'band_hz': list(band),
        'excluded_bands_hz': [list(b) for b in excluded],
        'integrated_bandwidth_hz': float(mask.sum() * df)}
        for (name, band, excluded), mask in zip(definitions, masks)]
    return descriptions, masks


def scan(stream, start, stop, *, nfft=2048, hop=1024, frames_per_chunk=256):
    """Periodic-Hann density, no detrend; frame positions survive chunk boundaries."""
    if (not 0 <= start < stop <= stream.samples or not isinstance(nfft, int)
            or nfft < 16 or nfft % 16 or not isinstance(hop, int) or not 0 < hop <= nfft
            or not isinstance(frames_per_chunk, int) or frames_per_chunk < 1
            or stop - start < nfft):
        raise ValueError('Invalid interval, FFT, hop or chunk size')
    rate = stream.rate
    rf = fft.fftshift(fft.fftfreq(nfft, 1 / rate)) + stream.metadata['center_frequency_hz']
    descriptions, masks = band_definitions(rf)
    count = 1 + (stop - start - nfft) // hop
    powers = np.empty((count, len(masks)), dtype=np.float64)
    # Display only: 16 adjacent FFT bins are linearly averaged; no IQ is saved.
    coarse_density = np.empty((count, nfft // 16), dtype=np.float32)
    density_sum = np.zeros(nfft, dtype=np.float64)
    window = signal.get_window('hann', nfft).astype(np.float32)
    denominator = rate * float(np.sum(window.astype(float) ** 2))
    for first in range(0, count, frames_per_chunk):
        end = min(count, first + frames_per_chunk)
        low = start + first * hop
        high = start + (end - 1) * hop + nfft
        values = stream.read(low, high)
        if not np.isfinite(values).all() or cs8_rail_count(values):
            raise ValueError('Analysis requires finite, rail-free normalized cs8 samples')
        frames = np.lib.stride_tricks.sliding_window_view(values, nfft)[::hop]
        transformed = fft.fftshift(fft.fft(frames * window, axis=1), axes=1)
        density = (transformed.real.astype(float) ** 2 + transformed.imag.astype(float) ** 2) / denominator
        powers[first:end] = density @ masks.T.astype(float) * rate / nfft
        coarse_density[first:end] = density.reshape(end - first, -1, 16).mean(axis=2)
        density_sum += density.sum(axis=0)
    starts = start + np.arange(count, dtype=np.int64) * hop
    return {'start_samples': starts, 'center_seconds': (starts + nfft / 2) / rate,
        'powers': powers, 'bands': descriptions, 'mean_psd': density_sum / count,
        'rf_hz': rf, 'coarse_density': coarse_density, 'nfft': nfft, 'hop': hop,
        'rate': rate, 'trailing_unanalyzed_samples': int(stop - starts[-1] - nfft)}


def summarize(result):
    rows = []
    for index, band in enumerate(result['bands']):
        values = result['powers'][:, index]
        median = float(np.median(values))
        relative = 10 * np.log10(np.maximum(values, 1e-300) / median) if median > 0 else None
        row = {**band, 'frame_count': len(values), 'median_power_unit2': median,
            'min_power_unit2': float(values.min()), 'max_power_unit2': float(values.max()),
            'p95_lift_over_own_median_db': float(np.percentile(relative, 95)) if relative is not None else None,
            'p99_lift_over_own_median_db': float(np.percentile(relative, 99)) if relative is not None else None,
            'max_lift_over_own_median_db': float(relative.max()) if relative is not None else None,
            'maximum_frame_start_saved_sample': int(result['start_samples'][np.argmax(values)]),
            'frames_above_own_median': {str(threshold) + 'db': int((relative > threshold).sum())
                if relative is not None else None for threshold in (1, 3, 6)}}
        rows.append(row)
    return rows


def frame_region(result, anchor, interval_us):
    low, high = (anchor + round(us * result['rate'] / 1e6) for us in interval_us)
    selected = (result['start_samples'] >= low) & (result['start_samples'] + result['nfft'] <= high)
    if not selected.any():
        raise ValueError('No complete STFT frame fits this selected reference region')
    return selected


def reference_contrast(result, anchor, intervals):
    regions = {name: frame_region(result, anchor, span) for name, span in intervals.items()}
    means = {name: result['powers'][mask, 1].mean() for name, mask in regions.items()}
    background = float((means['before'] + means['after']) / 2)
    return {'region_complete_frame_counts': {k: int(v.sum()) for k, v in regions.items()},
        'mean_masked_power_unit2': {k: float(v) for k, v in means.items()},
        'flank_background_mean_power_unit2': background,
        'on_over_flank_background_db': float(10 * np.log10(means['on'] / background))
            if background > 0 and means['on'] > 0 else None,
        'not_a_new_snr_or_packet_detection': True}


def feature_window_maxima(stream, start, stop, *, block_samples=160000, nfft=16384):
    """Maxima in a fixed RF search window; no physical carrier/CFO attribution."""
    if not (0 <= start < stop <= stream.samples and block_samples >= nfft
            and (stop - start) % block_samples == 0):
        raise ValueError('Feature interval must contain complete blocks of at least nfft')
    rows = []
    for low in range(start, stop, block_samples):
        f, p = welch_psd(stream.read(low, low + block_samples), stream.rate, nfft)
        rf = f + stream.metadata['center_frequency_hz']
        selected = np.flatnonzero(rf_mask(rf, (14_500_000, 15_300_000)))
        peak = selected[np.argmax(p[selected])]
        rows.append({'start_saved_sample': low, 'stop_saved_sample': low + block_samples,
            'center_saved_seconds': (low + block_samples / 2) / stream.rate,
            'maximum_bin_rf_hz': float(rf[peak]),
            'maximum_bin_psd_unit2_per_hz': float(p[peak]),
            'search_window_median_psd_unit2_per_hz': float(np.median(p[selected]))})
    return rows


def write_track(path, result, *, anchor=0):
    with path.open('x', newline='', encoding='utf-8') as handle:
        writer = csv.writer(handle)
        writer.writerow(['frame_start_saved_sample', 'frame_center_relative_seconds'] +
                        [b['name'] + '_power_unit2' for b in result['bands']])
        for first, center, row in zip(result['start_samples'], result['center_seconds'], result['powers']):
            writer.writerow([int(first), f'{center - anchor / result["rate"]:.9f}'] +
                            [f'{v:.10g}' for v in row])


def make_plots(output, field, controls, maxima):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    def spectrogram(ax, result, origin=0):
        times = result['center_seconds'] - origin / result['rate']
        coarse_rf = result['rf_hz'].reshape(-1, 16).mean(axis=1)
        selected = (coarse_rf >= COMMON_BAND[0]) & (coarse_rf < COMMON_BAND[1])
        values = 10 * np.log10(np.maximum(result['coarse_density'][:, selected].T, 1e-30))
        image = ax.imshow(values, origin='lower', aspect='auto', interpolation='nearest',
            extent=(times[0], times[-1], 8, 21), vmin=-115, vmax=-75, cmap='viridis')
        ax.set(ylabel='RF (MHz)', xlabel='Saved-sample time (s)' if origin == 0 else 'Time from preamble anchor (s)')
        return image

    fig, axes = plt.subplots(3, 1, figsize=(13, 10), layout='constrained')
    image = spectrogram(axes[0], field)
    axes[0].set_title('F: original short-window PSD; display frequency averaging = 125 kHz')
    fig.colorbar(image, ax=axes[0], label='dB re 1 unit^2/Hz; uncalibrated')
    bands = field['powers'][:, 2:15]
    relative = 10 * np.log10(bands / np.median(bands, axis=0))
    image = axes[1].imshow(relative.T, origin='lower', aspect='auto', interpolation='nearest',
        extent=(field['center_seconds'][0], field['center_seconds'][-1], 8, 21),
        cmap='RdBu_r', vmin=-3, vmax=3)
    axes[1].set(ylabel='Masked 1 MHz RF band', xlabel='Saved-sample time (s)',
                title='F: each band relative to its own median; energy diagnostic, not packet identity')
    fig.colorbar(image, ax=axes[1], label='dB above own band median')
    p = field['powers'][:, 1]
    axes[2].plot(field['center_seconds'], 10 * np.log10(p / np.median(p)), lw=.5)
    axes[2].axhline(1, color='gray', linestyle='--', lw=.8)
    axes[2].set(xlabel='Saved-sample time (s)', ylabel='Masked power / own median (dB)',
                title='F: 128 us windows, 64 us hop; no filtering or new recording')
    axes[2].grid(alpha=.2)
    fig.savefig(output / 'field-fine-time.png', dpi=140)
    plt.close(fig)

    fig, axes = plt.subplots(2, 1, figsize=(13, 7.5), layout='constrained')
    first = controls[0]
    image = spectrogram(axes[0], first['analysis'], first['anchor'])
    axes[0].set_title('Historical positive waveform control: event-00; original PSD, same STFT method')
    fig.colorbar(image, ax=axes[0], label='dB re 1 unit^2/Hz; uncalibrated')
    for control in controls:
        result = control['analysis']
        baseline = control['contrast']['flank_background_mean_power_unit2']
        axes[1].plot((result['center_seconds'] - control['anchor'] / result['rate']) * 1e3,
            10 * np.log10(result['powers'][:, 1] / baseline), label=control['id'], lw=.9)
    axes[1].set(xlabel='Saved-sample time from preamble anchor (ms)',
        ylabel='Masked power / flank background (dB)',
        title='Nine historical, success-selected controls; contrast is not a current SNR result')
    axes[1].legend(ncol=3, fontsize=8)
    axes[1].grid(alpha=.25)
    fig.savefig(output / 'positive-waveform-controls.png', dpi=140)
    plt.close(fig)


    fig, ax = plt.subplots(figsize=(12, 4.5), layout='constrained')
    ax.axhspan(14.875, 15.125, color='gray', alpha=.2,
        label='Excluded from the fixed 12 MHz integration mask')
    ax.plot([r['center_saved_seconds'] for r in maxima],
        [r['maximum_bin_rf_hz'] / 1e6 for r in maxima], '.-', ms=3, lw=1)
    ax.set(xlabel='Saved-sample time (s)', ylabel='Maximum-bin RF frequency (MHz)',
        ylim=(14.5, 15.15), title='F: changing narrow spectral feature; not an identified PLC carrier or device CFO')
    ax.grid(alpha=.25)
    ax.legend(loc='lower right', fontsize=9)
    fig.savefig(output / 'unclassified-feature-trajectory.png', dpi=140)
    plt.close(fig)


def run(field_session, control_session, profile_path, previous_report, output):
    if output.exists():
        raise FileExistsError('Use a new output directory')
    previous = json.loads(previous_report.read_text(encoding='utf-8'))
    expected = previous['captures']['F']
    audit = audit_session(field_session)
    if (audit['source_sha256'] != expected['audit']['source_sha256']
            or audit['total_rail_component_count'] != 0
            or audit['overruns_reported'] != 0 or not audit['capture_complete_reported']
            or audit['receiver_return_code'] != 0):
        raise ValueError('Field source must match the audited, closed, rail-free capture F')
    field_stream, control_stream = IQStream(field_session), IQStream(control_session)
    settings = matching_receiver_settings(field_stream.metadata, control_stream.metadata)
    matching_receiver_settings(field_stream.metadata, expected['receiver_settings'])
    if not (field_stream.metadata['center_frequency_hz'] == control_stream.metadata['center_frequency_hz']
            == expected['center_frequency_hz']):
        raise ValueError('Receiver centers must match')
    profile = json.loads(profile_path.read_text(encoding='utf-8'))
    if len(control_stream.parts) != 1:
        raise ValueError('Reference profile requires its original single IQ file')
    control_path = control_stream.parts[0][2]
    if (control_path.stat().st_size != profile['source_byte_count']
            or sha256_file(control_path) != profile['source_sha256']
            or profile['sample_rate_hz'] != control_stream.rate
            or profile['center_frequency_hz'] != control_stream.metadata['center_frequency_hz']):
        raise ValueError('Reference source disagrees with verified-event selection profile')
    field = scan(field_stream, round(.1 * field_stream.rate), round(.95 * field_stream.rate))
    maxima = feature_window_maxima(field_stream, round(.1 * field_stream.rate), round(.95 * field_stream.rate))
    controls = []
    for event in profile['events']:
        anchor = event['preamble_sample']
        result = scan(control_stream, anchor - round(.0005 * control_stream.rate),
                      anchor + round(.0018 * control_stream.rate))
        contrast = reference_contrast(result, anchor, profile['intervals_relative_us'])
        controls.append({'id': event['id'], 'anchor': anchor, 'analysis': result, 'contrast': contrast})
    report = {'schema': 'plc-phy-lab.fine-time-energy.v1',
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'field_source_sha256': audit['source_sha256'], 'control_source_sha256': profile['source_sha256'],
        'both_source_hashes_verified_this_run': True,
        'profile_sha256': sha256_file(profile_path), 'previous_report_sha256': sha256_file(previous_report),
        'field_capture_reader_state_preserved': expected['reader_state_declared'],
        'field_capture_plc_state_preserved': expected['plc_state'],
        'receiver_settings': settings, 'center_frequency_hz': field_stream.metadata['center_frequency_hz'],
        'field_analysis_saved_seconds': [.1, .95], 'psd': psd_metadata(field_stream.rate, 2048),
        'window_duration_us': 128, 'hop_samples': 1024, 'hop_duration_us': 64,
        'display_frequency_average_bins': 16, 'display_frequency_spacing_hz': 125000,
        'field_frame_count': len(field['powers']), 'field_trailing_unanalyzed_samples': field['trailing_unanalyzed_samples'],
        'field_bands': summarize(field),
        'unclassified_feature': {'search_rf_band_hz': [14500000, 15300000],
            'block_duration_seconds': .01, 'psd': psd_metadata(field_stream.rate, 16384),
            'block_count': len(maxima), 'first_maximum_bin_rf_hz': maxima[0]['maximum_bin_rf_hz'],
            'last_maximum_bin_rf_hz': maxima[-1]['maximum_bin_rf_hz'],
            'first_to_last_maximum_bin_change_hz': maxima[-1]['maximum_bin_rf_hz'] - maxima[0]['maximum_bin_rf_hz'],
            'not_identified_as_physical_carrier_or_device_cfo': True},
        'controls': [{k: v for k, v in c.items() if k != 'analysis'} for c in controls],
        'positive_control_selection': profile['selection'],
        'energy_thresholds_db': [1, 3, 6], 'rf_power_calibrated': False,
        'plc_packet_presence_verified_in_F': False, 'packet_snr_db': None, 'device_frequency_offset_hz': None,
        'new_iq_bytes': 0,
        'limits': ['Overlapping Hann windows are correlated; threshold counts are neither packet counts nor statistical detections.',
            'Each F band uses its own temporal median, not a verified noise reference; lifts are not SNR.',
            'Historical verified events are success-selected, at different times and with unverified identical physical setup; not a sensitivity calibration.',
            'Finite 128 us windows smear shorter events and cannot exclude weaker, briefer or out-of-band PLC.',
            'Coarse display averages PSD linearly over frequency only; CSV energy tracks retain every 64 us step.',
            'Zero reported overruns does not independently verify continuity; no rail codes does not prove analog linearity.',
            'RFID remains unpowered by later user choice; this does not retrospectively verify its state during F.',
            'No decoding, carrier identification, device CFO, modem SNR, absolute power or reader-causality result.'],
        'analysis_code_sha256': {str(p.relative_to(ROOT)).replace('\\', '/'): sha256_file(p) for p in (
            Path(__file__), ROOT / 'tools/rf_metrics.py', ROOT / 'tools/find_slac_candidates.py',
            ROOT / 'tools/audit_native_capture.py', ROOT / 'tools/compare_tuned_psd.py')}}
    output.mkdir(parents=True, exist_ok=False)
    write_track(output / 'field-track.csv', field)
    for control in controls:
        write_track(output / (control['id'] + '-track.csv'), control['analysis'], anchor=control['anchor'])
    with (output / 'mean-psd.csv').open('x', encoding='utf-8', newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(['rf_hz', 'field_psd_unit2_per_hz'])
        writer.writerows(zip(field['rf_hz'], field['mean_psd']))
    with (output / 'unclassified-feature.csv').open('x', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(maxima[0]))
        writer.writeheader()
        writer.writerows(maxima)
    write_json_exclusive(output / 'report.json', report)
    make_plots(output, field, controls, maxima)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--field-session', type=Path, required=True)
    parser.add_argument('--control-session', type=Path, required=True)
    parser.add_argument('--profile', type=Path, default=ROOT / 'experiments/EXP-0013-psd-snr-frequency-offset/profile.json')
    parser.add_argument('--previous-report', type=Path, default=ROOT / 'experiments/EXP-0019-restored-field-reader-unplugged/evidence/report.json')
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    report = run(args.field_session, args.control_session, args.profile, args.previous_report, args.output_dir)
    masked = report['field_bands'][1]
    print(json.dumps({'frames': report['field_frame_count'], 'masked_band': masked,
        'control_contrast_db': [c['contrast']['on_over_flank_background_db'] for c in report['controls']],
        'output_dir': str(args.output_dir)}, indent=2))


if __name__ == '__main__':
    main()
