"""Profile previously verified events in common RF bins; no decoder or RF access.

Ratios use neighboring backgrounds, retain negative per-bin excess, and reject
unstable backgrounds. Event selection and hardware calibration remain external.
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
from tools.compare_tuned_psd import COMMON_BAND, EXCLUSIONS
from tools.find_slac_candidates import IQStream
from tools.rf_metrics import psd_metadata, rf_mask, signal_background_metrics

ROOT = Path(__file__).resolve().parents[1]


def ratio_db(signal_plus_background, background):
    """Subtract in linear power; negative dB is valid, nonpositive excess is not."""
    excess = signal_plus_background - background
    return 10 * math.log10(excess / background) if background > 0 and excess > 0 else None


def span(values):
    values = [v for v in values if v is not None]
    return ({'count': len(values), 'min': min(values),
             'median': float(np.median(values)), 'max': max(values)}
            if values else {'count': 0})


def analyze_windows(windows, rate, center, profile):
    """Use existing screened metrics for each whole band and each 1 MHz band."""
    def measure(band, excluded, nfft=1024):
        return signal_background_metrics(
            windows['on'], windows['before'], windows['after'], rate, center,
            band, excluded, nfft,
            profile['max_background_difference_db'],
            profile['max_background_subband_difference_db'])

    definitions = [
        ('legacy_13_5mhz', profile['band_hz'], profile['excluded_bands_hz']),
        ('trim_7_8mhz', COMMON_BAND, profile['excluded_bands_hz']),
        ('exclude_13_56mhz', COMMON_BAND, [*profile['excluded_bands_hz'], EXCLUSIONS[0]]),
        ('common_12mhz', COMMON_BAND, EXCLUSIONS),
    ]
    modes = {name: measure(band, excluded)[0] for name, band, excluded in definitions}
    _, frequencies, spectra = measure(COMMON_BAND, EXCLUSIONS)
    bands = []
    for low in range(8, 21):
        band = (low * 1_000_000, (low + 1) * 1_000_000)
        metric = measure(band, EXCLUSIONS)[0]
        metric['before_only_unqualified_ratio_db'] = ratio_db(
            metric['on_power_unit_squared'], metric['before_power_unit_squared'])
        metric['after_only_unqualified_ratio_db'] = ratio_db(
            metric['on_power_unit_squared'], metric['after_power_unit_squared'])
        bands.append({'label_mhz': f'{low}-{low+1}', 'metric': metric})
    sensitivity = [dict(nfft=n, metric=measure(COMMON_BAND, EXCLUSIONS, n)[0])
                   for n in profile['nfft_sensitivity']]
    return {'masks': modes, 'subbands': bands, 'fft_sensitivity': sensitivity}, frequencies, spectra


def summarize(events):
    common = [e['masks']['common_12mhz'] for e in events]
    bands = []
    for i in range(13):
        metrics = [e['subbands'][i]['metric'] for e in events]
        reasons = {}
        for m in metrics:
            for reason in m['rejection_reasons']:
                reasons[reason] = reasons.get(reason, 0) + 1
        bands.append({
            'label_mhz': events[0]['subbands'][i]['label_mhz'],
            'integrated_bandwidth_hz': metrics[0]['integrated_bandwidth_hz'],
            'accepted': sum(m['status'] == 'conditional_estimate' for m in metrics),
            'rejected': sum(m['status'] == 'rejected' for m in metrics),
            'conditional_ratio_db': span(m['conditional_signal_to_background_db'] for m in metrics),
            'rejection_reason_counts': reasons,
        })
    spans = []
    for event in events:
        values = [x['metric']['conditional_signal_to_background_db'] for x in event['fft_sensitivity']]
        valid = [v for v in values if v is not None]
        if len(valid) == len(values):
            spans.append(max(valid)-min(valid))
    return {
        'event_count': len(events),
        'common_ratio_db': span(m['conditional_signal_to_background_db'] for m in common),
        'common_background_abs_difference_db': span(abs(m['before_after_difference_db'])
            if m['before_after_difference_db'] is not None else None for m in common),
        'mask_progression_ratio_db': {name: span(e['masks'][name]['conditional_signal_to_background_db']
            for e in events) for name in events[0]['masks']},
        'maximum_fft_ratio_span_db': max(spans) if spans else None,
        'subband_cells': len(events)*13,
        'subband_cells_rejected': sum(b['rejected'] for b in bands),
        'subbands': bands,
        'packet_snr_db': None, 'modem_snr_db': None, 'device_frequency_offset_hz': None,
    }


def plot_results(output, events, frequencies, spectra):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    matrix = np.array([[b['metric']['conditional_signal_to_background_db']
                        if b['metric']['conditional_signal_to_background_db'] is not None else np.nan
                        for b in e['subbands']] for e in events])
    fig, ax = plt.subplots(figsize=(12, 5.5), layout='constrained')
    palette = plt.get_cmap('viridis').copy()
    palette.set_bad('#d7d7d7')
    image = ax.imshow(np.ma.masked_invalid(matrix), aspect='auto', cmap=palette, vmin=-5, vmax=12)
    for row in range(len(events)):
        for col in range(13):
            value = matrix[row, col]
            ax.text(col, row, f'{value:.1f}' if np.isfinite(value) else 'x', ha='center', va='center',
                    color='white' if np.isfinite(value) and value < 7 else 'black', fontsize=9)
    ax.set_xticks(range(13), [b['label_mhz'] for b in events[0]['subbands']])
    ax.set_yticks(range(len(events)), [e['id'] for e in events])
    ax.set_xlabel('RF band (MHz); same fixed exclusions inside each band')
    ax.set_title('Conditional signal/background ratio by RF band\nGray x: background screen rejected; neither channel SNR nor channel response')
    fig.colorbar(image, ax=ax, label='10 log10((P_on - P_bg) / P_bg), dB')
    fig.savefig(output/'subband-ratios.png', dpi=150)
    plt.close(fig)

    averaged = {key: np.mean([s[key] for s in spectra], axis=0) for key in ('on', 'before', 'after')}
    background = (averaged['before'] + averaged['after'])/2
    fig, ax = plt.subplots(figsize=(12, 5.4), layout='constrained')
    for name, density in [('Event on', averaged['on']), ('Before/after background mean', background)]:
        ax.plot(frequencies/1e6, 10*np.log10(np.maximum(density, 1e-30)), label=name, linewidth=1)
    for low, high in EXCLUSIONS:
        ax.axvspan(low/1e6, high/1e6, color='gray', alpha=.25)
    ax.set_xlim(8, 21)
    ax.set_xlabel('RF frequency (MHz)')
    ax.set_ylabel('PSD (dB re 1 normalized unit^2/Hz)')
    ax.set_title('Nine equally weighted verified events: raw PSD\nGray: excluded only from power integration; no sample filtering')
    ax.grid(alpha=.25)
    ax.legend()
    fig.savefig(output/'event-background-psd.png', dpi=150)
    plt.close(fig)


def analyze_session(session, profile_path, output):
    if output.exists():
        raise FileExistsError('Use a new output directory')
    profile = json.loads(profile_path.read_text(encoding='utf-8'))
    if profile['nfft'] != 1024:
        raise ValueError('This comparison fixes nfft=1024')
    events = profile['events']
    if not events or len({e['id'] for e in events}) != len(events):
        raise ValueError('Expected nonempty, distinct event identifiers')
    reader = IQStream(session)
    center = reader.metadata['center_frequency_hz']
    if reader.metadata['format'] != 'cs8' or reader.rate != profile['sample_rate_hz'] or center != profile['center_frequency_hz']:
        raise ValueError('Capture format, rate or center differs from profile')
    if len(reader.parts) != 1 or reader.samples*2 != profile['source_byte_count']:
        raise ValueError('Expected the single retained source file')
    source = reader.parts[0][2]
    if reader.parts[0][3]['sha256'] != profile['source_sha256'] or sha256_file(source) != profile['source_sha256']:
        raise ValueError('Source hash differs from event profile')
    records, densities = [], []
    for event in events:
        position = event['preamble_sample']
        bounds = {key: [position+round(a*reader.rate/1e6), position+round(b*reader.rate/1e6)]
                  for key, (a, b) in profile['intervals_relative_us'].items()}
        windows = {key: reader.read(*interval) for key, interval in bounds.items()}
        record, frequencies, spectra = analyze_windows(windows, reader.rate, center, profile)
        record.update(id=event['id'], preamble_sample=position,
                      saved_sample_seconds=position/reader.rate, intervals_original_samples=bounds)
        records.append(record)
        densities.append(spectra)
    # At each event the subbands exactly partition the common selected RF bins.
    for record in records:
        for name in ('on', 'before', 'after'):
            key = name+'_power_unit_squared'
            total = sum(b['metric'][key] for b in record['subbands'])
            if not math.isclose(total, record['masks']['common_12mhz'][key], rel_tol=1e-10):
                raise ValueError('Subband powers do not partition the common mask')
    report = {
        'schema': 'plc-phy-lab.event-band-profile.v1',
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'source_sha256': profile['source_sha256'], 'source_hash_verified_this_run': True,
        'source_byte_count': profile['source_byte_count'],
        'profile_sha256': sha256_file(profile_path),
        'selection': profile['selection'], 'window_selection': profile['window_selection'],
        'intervals_relative_us': profile['intervals_relative_us'],
        'recording_settings': {k: reader.metadata[k] for k in (
            'sample_rate_hz', 'center_frequency_hz', 'analog_bandwidth_hz', 'if_gain_db',
            'vga_gain_db', 'rf_amp', 'antenna_power', 'setup')},
        'psd': psd_metadata(reader.rate, 1024),
        'common_band_hz': list(COMMON_BAND), 'excluded_bands_hz': [list(b) for b in EXCLUSIONS],
        'code_sha256': {p.relative_to(ROOT).as_posix(): sha256_file(p) for p in (
            Path(__file__), ROOT/'tools/rf_metrics.py', ROOT/'tools/analyze_iq.py',
            ROOT/'tools/compare_tuned_psd.py', ROOT/'tools/find_slac_candidates.py')},
        'summary': summarize(records), 'events': records,
        'limits': [
            'Nine success-selected events of one source, not independent random traffic sampling',
            'Same RF mask as EXP-0014/0015; time windows and PSD resolution still differ',
            'No absolute power, modem SNR, channel transfer function or oscillator calibration',
            'Per-band results include transmitter PSD, channel, coupling and receiver response',
            'Background screens are engineering diagnostics, not confidence intervals',
            'Fixed exclusions remove wanted energy as well as narrowband interference',
            'No new capture, full IQ copy, payload decoding or hardware changes',
        ],
    }
    output.mkdir(parents=True, exist_ok=False)
    write_json_exclusive(output/'report.json', report)
    with (output/'subbands.csv').open('x', encoding='utf-8', newline='') as stream:
        columns = ['event', 'saved_sample_seconds', 'band_mhz', 'integrated_bandwidth_hz',
                   'status', 'conditional_signal_to_background_db', 'on_power_unit_squared',
                   'background_power_unit_squared', 'excess_power_unit_squared',
                   'before_after_difference_db', 'rejection_reasons']
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for event in records:
            for band in event['subbands']:
                row = {key: band['metric'][key] for key in columns[3:]}
                row['rejection_reasons'] = ';'.join(row['rejection_reasons'])
                writer.writerow(dict(event=event['id'], saved_sample_seconds=event['saved_sample_seconds'],
                                     band_mhz=band['label_mhz'], **row))
    mask = rf_mask(frequencies, COMMON_BAND, EXCLUSIONS)
    means = {key: np.mean([d[key] for d in densities], axis=0) for key in ('on', 'before', 'after')}
    with (output/'mean-psd.csv').open('x', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['rf_hz', 'selected_common_mask', 'on_unit2_per_hz',
                         'before_unit2_per_hz', 'after_unit2_per_hz', 'signed_excess_unit2_per_hz'])
        for i, frequency in enumerate(frequencies):
            writer.writerow([frequency, int(mask[i]), means['on'][i], means['before'][i],
                             means['after'][i], means['on'][i]-(means['before'][i]+means['after'][i])/2])
    plot_results(output, records, frequencies, densities)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', type=Path, required=True)
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    report = analyze_session(args.session, args.profile, args.output_dir)
    print(json.dumps(report['summary'], ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
