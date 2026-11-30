"""Replay EXP-0006: partial-band repetition evidence and conditional burst power.

Receive-only hardware IQ stays local. No decoding, device access or RF calibration.
Run from the repository root; choose a new output directory for each replay.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform
import sys

import numpy as np
import scipy
from scipy import signal

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.analyze_iq import welch_psd
from tools.common import load_metadata, sha256_file, write_json_exclusive
from tools.estimate_snr import estimate_band_snr
from tools.repetition import lag_scan, sliding_correlation


def prepare(z: np.ndarray, config: dict) -> np.ndarray:
    return signal.resample_poly(
        z - np.mean(z), config['resample_up'], config['resample_down'],
        window=tuple(config['resample_window']), padtype=config['resample_padtype'],
    )


def describe(z: np.ndarray, config: dict, rate: float) -> tuple[dict, np.ndarray]:
    y = prepare(z, config)
    lag = config['correlation_lag_samples']
    width = config['correlation_width_samples']
    guard = config['correlation_boundary_guard_samples']
    lags = np.arange(config['nearby_lag_scan_samples'][0], config['nearby_lag_scan_samples'][1] + 1)
    c = sliding_correlation(y, lag, width)
    end = len(y) - int(lags.max()) - width - guard + 1
    if end <= guard:
        raise ValueError('Snippet is too short for guarded correlation and delay scan')
    best = guard + int(np.argmax(np.abs(c[guard:end])))
    scan = lag_scan(y, best, lags, width)
    target = int(np.flatnonzero(lags == lag)[0])
    if not np.isclose(scan[target], abs(c[best]), atol=1e-9, rtol=0):
        raise ValueError('Rolling correlation disagrees with independent direct inner product')
    native_lags = np.arange(config['native_lag_scan_samples'][0], config['native_lag_scan_samples'][1] + 1)
    native_start = int(best * config['resample_down'] / config['resample_up'])
    native_width = round(width * config['resample_down'] / config['resample_up'])
    native_scan = lag_scan(z - np.mean(z), native_start, native_lags, native_width)
    output_rate = rate * config['resample_up'] / config['resample_down']
    return {
        'input_samples': len(z),
        'searched_correlation_starts': end - guard,
        'peak_start_resampled_sample': best,
        'peak_start_offset_seconds': best / output_rate,
        'target_lag_peak_magnitude': float(abs(c[best])),
        'target_lag_phase_radians': float(np.angle(c[best])),
        'lag_scan_samples': lags.tolist(),
        'lag_scan_magnitude_at_selected_start': scan.tolist(),
        'best_lag_at_selected_start_samples': int(lags[np.argmax(scan)]),
        'nearby_lag_58_magnitude': float(scan[np.flatnonzero(lags == 58)[0]]),
        'nearby_lag_70_magnitude': float(scan[np.flatnonzero(lags == 70)[0]]),
        'native_lag_scan_samples': native_lags.tolist(),
        'native_lag_scan_magnitude': native_scan.tolist(),
        'native_best_lag_samples': int(native_lags[np.argmax(native_scan)]),
        'native_correlation_window_samples': native_width,
    }, y


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, default=Path(__file__).with_name('analysis_inputs.json'))
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error('Output directory already exists; choose a new directory')
    config = json.loads(args.inputs.read_text(encoding='utf8'))
    if config['schema'] != 'plc-phy-lab.repetition-inputs.v1':
        raise ValueError('Unsupported input manifest')
    metadata_path = ROOT / config['metadata']
    base = json.loads(metadata_path.read_text(encoding='utf8'))
    iq_path = ROOT / config['raw_directory'] / base['iq_file']
    meta = load_metadata(metadata_path, iq_path, verify_hash=True)
    if (meta['format'], meta['source'], meta['sample_rate_hz'], meta['center_frequency_hz']) != ('cs8', 'hardware', 10e6, 20e6):
        raise ValueError('This experiment requires the archived 20 MHz / 10 MS/s cs8 hardware record')
    energy_path = ROOT / config['energy_summary']
    energy = json.loads(energy_path.read_text(encoding='utf8'))
    if energy['input_sha256'] != meta['sha256']:
        raise ValueError('Energy candidate provenance does not match the verified IQ')
    events = energy['energy_candidates']['strongest_candidates_maximum_15']
    mapped = np.memmap(iq_path, dtype=np.int8, mode='r', shape=(meta['sample_count'], 2))
    rate = meta['sample_rate_hz']
    output_rate = rate * config['resample_up'] / config['resample_down']

    def read(start: int, stop: int) -> np.ndarray:
        if not 0 <= start < stop <= len(mapped):
            raise ValueError('Selected segment lies outside IQ')
        pairs = mapped[start:stop]
        return (pairs[:, 0].astype(float) + 1j * pairs[:, 1].astype(float)) / 128

    rows, adjacent, first_y = [], [], None
    for index, event in enumerate(events):
        start = event['start_sample'] - config['padding_input_samples']
        stop = event['stop_sample_exclusive'] + config['padding_input_samples']
        row, y = describe(read(start, stop), config, rate)
        row.update(energy_rank=index + 1, energy_event=event, snippet_input_samples=[start, stop],
                   peak_start_ms=(start / rate + row['peak_start_offset_seconds']) * 1000)
        rows.append(row)
        if index == 0:
            first_y = y
        length, gap = stop - start, config['adjacent_control_gap_input_samples']
        for label, a, b in [('before', start - gap - length, start - gap),
                            ('after', stop + gap, stop + gap + length)]:
            other, _ = describe(read(a, b), config, rate)
            other.update(associated_energy_rank=index + 1, position=label,
                         snippet_input_samples=[a, b], status='adjacent_unclassified_not_verified_noise')
            adjacent.append(other)

    # Controls have the same input length, processing and search size as rank 1.
    rng = np.random.default_rng(config['synthetic_seed'])
    count = rows[0]['input_samples']
    time = np.arange(count) / rate
    synthetic = {
        'complex_white_noise': (rng.normal(size=count) + 1j * rng.normal(size=count)) / np.sqrt(2),
        'single_tone_730kHz': np.exp(2j * np.pi * 730000 * time),
    }
    for period in (64, 72):
        spectrum = rng.normal(size=period) + 1j * rng.normal(size=period)
        spectrum[np.abs(np.fft.fftfreq(period, 1 / output_rate)) > 3.8e6] = 0
        block = np.fft.ifft(spectrum)
        length = int(np.ceil(count * output_rate / rate)) + 2 * period
        repeated = np.tile(block, int(np.ceil(length / period)))[:length]
        repeated *= np.exp(1j * 0.017 * np.arange(length))
        synthetic[f'generic_repetition_{period / output_rate * 1e6:.2f}us'] = signal.resample_poly(repeated, 4, 5)[:count]
    synthetic_rows = []
    for name, z in synthetic.items():
        row, _ = describe(z, config, rate)
        row.update(source='synthetic', name=name, is_homeplug_waveform=False)
        synthetic_rows.append(row)

    interval_data = {name: read(*bounds) for name, bounds in config['power_intervals_input_samples'].items()}
    power_rows, spectrum_data = [], {}
    for nfft in config['power_sensitivity_nfft']:
        pair = []
        for name in ('before', 'after'):
            estimate = estimate_band_snr(interval_data['on'], interval_data[name], rate,
                                        meta['center_frequency_hz'], tuple(config['power_rf_band_hz']),
                                        nfft, config['power_exclude_center_half_width_hz'])
            pair.append(estimate)
            power_rows.append({
                'background': name, 'nfft': nfft,
                'conditional_excess_to_background_db': estimate['snr_db'],
                'on_to_background_db': estimate['on_to_noise_db'],
                'on_power_unit_squared': estimate['burst_signal_plus_noise_power_unit_squared'],
                'background_power_unit_squared': estimate['idle_noise_power_unit_squared'],
                'integrated_bandwidth_hz': estimate['integrated_bandwidth_hz'],
                'selected_fft_bins': estimate['selected_fft_bins'],
            })
        on_power = pair[0]['burst_signal_plus_noise_power_unit_squared']
        bg_power = float(np.mean([item['idle_noise_power_unit_squared'] for item in pair]))
        power_rows.append({
            'background': 'equal_mean_of_before_after_psds', 'nfft': nfft,
            'conditional_excess_to_background_db': float(10 * np.log10((on_power - bg_power) / bg_power)),
            'on_to_background_db': float(10 * np.log10(on_power / bg_power)),
            'on_power_unit_squared': on_power, 'background_power_unit_squared': bg_power,
            'integrated_bandwidth_hz': pair[0]['integrated_bandwidth_hz'],
            'selected_fft_bins': pair[0]['selected_fft_bins'],
        })
    primary_nfft = config['power_primary_nfft']
    for name, z in interval_data.items():
        f, psd = welch_psd(z, rate, primary_nfft)
        spectrum_data[name] = psd
    f_rf = f + meta['center_frequency_hz']
    pooled = next(r for r in power_rows if r['nfft'] == primary_nfft and r['background'] == 'equal_mean_of_before_after_psds')
    backgrounds = {}
    for name in ('before', 'after'):
        backgrounds[name], _ = describe(interval_data[name], config, rate)
    # Keep both period hypotheses visible; no peak count is presented as packets.
    long_c = sliding_correlation(first_y, 512, config['correlation_width_samples'])
    lags = np.array(rows[0]['lag_scan_samples'])
    peaks = np.array([r['target_lag_peak_magnitude'] for r in rows])
    direct_values = [r['conditional_excess_to_background_db'] for r in power_rows if r['background'] in ('before', 'after')]
    result = {
        'schema': 'plc-phy-lab.repetition-analysis.v1', 'source': 'hardware',
        'analysis_date': '2026-11-30',
        'provenance': {
            'iq_file': iq_path.name, 'input_sha256': meta['sha256'], 'input_hash_verified': True,
            'metadata_path': config['metadata'], 'metadata_sha256': sha256_file(metadata_path),
            'energy_summary_path': config['energy_summary'], 'energy_summary_sha256': sha256_file(energy_path),
            'inputs_sha256': sha256_file(args.inputs), 'script_sha256': sha256_file(Path(__file__)),
            'repetition_module_sha256': sha256_file(ROOT / 'tools/repetition.py'),
            'power_estimator_sha256': sha256_file(ROOT / 'tools/estimate_snr.py'),
            'python': platform.python_version(), 'numpy': np.__version__, 'scipy': scipy.__version__,
        },
        'receiver': meta['receiver'], 'capture_quality': meta['capture_quality'],
        'traffic_state': meta['plc_traffic_state'], 'sample_rate_hz': rate,
        'resampled_rate_hz': output_rate, 'configuration': config,
        'conclusion': 'Repetition compatible with HomePlug AV timing in selected bursts; no protocol identity or decode',
        'selected_event_count': len(rows),
        'events_with_best_scanned_lag_at_5_12us': sum(r['best_lag_at_selected_start_samples'] == 64 for r in rows),
        'peak_magnitude_range': [float(peaks.min()), float(peaks.max())],
        'events': rows,
        'adjacent_unclassified_controls': adjacent,
        'adjacent_controls_peak_above_0_8_count_for_description_only': sum(r['target_lag_peak_magnitude'] > .8 for r in adjacent),
        'synthetic_controls': synthetic_rows,
        'strongest_event_40_96us_lag_peak': float(np.max(abs(long_c))),
        'power': {
            'status': 'conditional_received_excess_to_background_estimate',
            'formula': '10*log10((P_on-P_background)/P_background)',
            'primary_result': pooled, 'sensitivity_rows': power_rows,
            'sensitivity_min_max_db_not_confidence_interval': [min(direct_values), max(direct_values)],
            'background_interval_repetition': backgrounds,
            'welch': {'window': 'periodic Hann', 'overlap_fraction': .5, 'detrend': False,
                      'primary_bin_spacing_hz': rate / primary_nfft,
                      'primary_equivalent_noise_bandwidth_hz': 1.5 * rate / primary_nfft,
                      'segments_by_interval': {name: 1 + (len(z) - primary_nfft) // (primary_nfft // 2) for name, z in interval_data.items()}},
            'assumptions': ['Background representative during burst', 'Same linear receiver and unchanged gain',
                            'Uncorrelated additive signal and background', 'Positive excess belongs to selected received burst'],
            'limitations': ['Manual post-selection of strongest event', 'Very short backgrounds',
                            'No guaranteed target-free background', 'Analog linearity not independently verified',
                            'Includes receiver noise and interference; no coupling-response de-embedding'],
        },
        'plc_snr_db': None, 'modem_snr_db': None, 'calibrated_psd_dbm_per_hz': None,
        'slac_decoded': False, 'green_phy_identity_confirmed': False,
        'limitations': ['Strongest 15 selected energy events, not all bursts or a detection-rate sample',
                        'Time and lag selected after viewing data; no false-alarm probability estimated',
                        'Adjacent windows can contain other bursts',
                        'No exact preamble phase/template matching, frame control, CRC or protocol logs',
                        'Only a partial RF band and whole-cable common-mode-sensitive coupling'],
    }

    args.output_dir.mkdir(parents=True, exist_ok=False)
    write_json_exclusive(args.output_dir / 'summary.json', result)
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    first_start = rows[0]['snippet_input_samples'][0] / rate
    t_ms = (first_start + np.arange(len(first_y)) / output_rate) * 1000
    fig, axes = plt.subplots(4, 1, figsize=(11, 11), constrained_layout=True)
    smooth_power = signal.convolve(abs(first_y) ** 2, np.ones(64) / 64, mode='valid')
    axes[0].plot(t_ms[32:32 + len(smooth_power)], 10 * np.log10(smooth_power), lw=.9)
    axes[0].set(ylabel='Power (dB re unit^2)', title='Measured IQ: strongest selected burst | 20 MHz center, 30 dB external attenuation')
    for name, bounds in config['power_intervals_input_samples'].items():
        axes[0].axvspan(bounds[0] / rate * 1000, bounds[1] / rate * 1000,
                       color={'on': 'tab:orange', 'before': 'tab:green', 'after': 'tab:purple'}[name], alpha=.15, label=name)
    axes[0].legend(loc='lower center', ncol=3)
    for lag, label in [(58, '4.64 us'), (64, '5.12 us'), (70, '5.60 us')]:
        c = sliding_correlation(first_y, lag, config['correlation_width_samples'])
        axes[1].plot(t_ms[:len(c)], abs(c), label=label, lw=.8)
    axes[1].set(ylabel='|Correlation|', ylim=(0, 1.03))
    axes[1].legend()
    axes[2].plot(t_ms[:len(long_c)], abs(long_c), lw=.8, color='tab:red', label='40.96 us lag; exploratory CP-related evidence')
    axes[2].set(ylabel='|Correlation|', xlabel='Correlation-window start / record time (ms)', ylim=(0, 1.03))
    axes[2].legend()
    for row in rows:
        axes[3].plot(lags / output_rate * 1e6, row['lag_scan_magnitude_at_selected_start'], alpha=.5, lw=.8)
    axes[3].axvline(5.12, color='black', ls=':', lw=1)
    axes[3].set(xlabel='Lag (us)', ylabel='|Correlation| at selected start', title='All 15 selected strong events; time chosen by maximum 5.12 us correlation', ylim=(0, 1.03))
    for ax in axes:
        ax.grid(alpha=.25)
    fig.savefig(args.output_dir / 'repetition_evidence.png', dpi=150)
    plt.close(fig)

    fig, axes = plt.subplots(2, 1, figsize=(10, 8), constrained_layout=True)
    ranks = np.arange(1, len(rows) + 1)
    axes[0].plot(ranks, peaks, 'o-', label='Selected energy event')
    for pos, marker in [('before', 'x'), ('after', '+')]:
        subset = [r for r in adjacent if r['position'] == pos]
        axes[0].scatter(ranks, [r['target_lag_peak_magnitude'] for r in subset], marker=marker, label=f'Adjacent {pos}; not verified noise')
    axes[0].set(xlabel='Energy rank (strongest first)', ylabel='Maximum |C(5.12 us)|', ylim=(0, 1.05), title='Equal-length searches: adjacent windows sometimes contain other bursts')
    axes[0].legend()
    for row in synthetic_rows:
        axes[1].plot(lags / output_rate * 1e6, row['lag_scan_magnitude_at_selected_start'], label=row['name'])
    axes[1].set(xlabel='Lag (us)', ylabel='|Correlation| at selected start', ylim=(0, 1.05), title='SYNTHETIC controls; none is a HomePlug waveform')
    axes[1].legend(fontsize=8)
    for ax in axes:
        ax.grid(alpha=.25)
    fig.savefig(args.output_dir / 'controls.png', dpi=150)
    plt.close(fig)

    fig, axes = plt.subplots(2, 1, figsize=(11, 7), constrained_layout=True)
    for name, psd in spectrum_data.items():
        axes[0].plot(f_rf / 1e6, 10 * np.log10(np.maximum(psd, 1e-30)), label=name, lw=.9)
    axes[0].axvspan(19.95, 20.05, color='gray', alpha=.3, label='Excluded center +/-50 kHz')
    axes[0].set(xlabel='RF frequency (MHz)', ylabel='PSD (dB re 1 unit^2/Hz)', xlim=(16, 24),
                title='Measured burst and adjacent background PSD | uncalibrated digital units')
    axes[0].legend()
    for name, label in [('before', 'Background before'), ('after', 'Background after'), ('equal_mean_of_before_after_psds', 'Mean of background PSDs')]:
        subset = [r for r in power_rows if r['background'] == name]
        axes[1].plot([r['nfft'] for r in subset], [r['conditional_excess_to_background_db'] for r in subset], 'o-', label=label)
    axes[1].set(xlabel='FFT length (same RF band and center exclusion)', ylabel='Conditional excess/background (dB)',
                title='Background/FFT sensitivity; not a confidence interval or modem SNR')
    axes[1].legend()
    for ax in axes:
        ax.grid(alpha=.25)
    fig.savefig(args.output_dir / 'burst_psd_and_power.png', dpi=150)
    plt.close(fig)
    print(json.dumps({
        'events': len(rows), 'best_lag_64': result['events_with_best_scanned_lag_at_5_12us'],
        'correlation_range': result['peak_magnitude_range'], 'conditional_power': pooled,
        'sensitivity_db': result['power']['sensitivity_min_max_db_not_confidence_interval'],
        'adjacent_controls_above_0_8': result['adjacent_controls_peak_above_0_8_count_for_description_only'],
        'plc_snr_db': None, 'output': args.output_dir.as_posix(),
    }, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())