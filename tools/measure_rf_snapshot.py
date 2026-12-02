"""Measure a closed 16 MS/s, 14 MHz snapshot; no decoding or RF calibration.

PSD uses normalized complex sample units squared/Hz. Burst/background ratios
are conditional S/(N+I), not independently verified modem SNR. Frequency results
remain per-event repeated-waveform diagnostics, not identified device offsets.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path

import numpy as np

from tools.burst_windows import select_energy_supports
from tools.common import sha256_file, write_json_exclusive
from tools.compare_tuned_psd import COMMON_BAND, EXCLUSIONS, analyze_capture, db
from tools.find_slac_candidates import IQStream, normalized_correlation, template_at_rate
from tools.inspect_fine_time import scan, summarize
from tools.iq_notch import ComplexNotch, NotchedIQStream
from tools.rf_metrics import (homeplug_frequency_diagnostics, psd_metadata,
    restore_rf_reference, signal_background_metrics)

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_HASH = 'e30747e8a511494364b20ad7448ef5993696e51fbcb70bcdda011ceb1b205744'
MODES = {'raw': (), 'notch16': (16_000_000,),
         'notch3': (16_000_000, 14_000_000, 13_560_000)}
INTERVALS_US = {'before': (-840, -440), 'on': (160, 560), 'after': (1360, 1760)}


def span(values):
    values = [float(v) for v in values if v is not None]
    return {'count': len(values), 'min': min(values), 'median': float(np.median(values)),
            'max': max(values)} if values else {'count': 0}


def ratio_qualified(record):
    return (record['power']['status'] == 'conditional_estimate'
            and record['template']['on']['maximum_correlation'] >= .2
            and all(record['template'][key]['maximum_correlation'] < .2
                    for key in ('before', 'after')))


def offset_candidate(record):
    """Only a per-event diagnostic after independent structure/control screens."""
    if not ratio_qualified(record):
        return None
    results = record['frequency']['on']
    if any(results[mode]['status'] != 'crosscheck_pass_diagnostic_only'
           for mode in ('notch16', 'notch3')):
        return None
    estimates = [results[mode][part]['principal_offset_hz']
                 for mode in ('notch16', 'notch3')
                 for part in ('preamble', 'frame_control_cp')]
    if any(v is None or not np.isfinite(v) for v in estimates) or max(estimates)-min(estimates) > 500:
        return None
    if any(record['frequency'][key]['notch3']['status'] == 'crosscheck_pass_diagnostic_only'
           for key in ('before', 'after')):
        return None
    return float(np.mean(estimates))


def summarize_events(records):
    accepted = [r for r in records if ratio_qualified(r)]
    return {
        'selected_energy_support_count': len(records),
        'conditional_signal_to_background_db': span([
            r['power']['conditional_signal_to_background_db'] for r in accepted]),
        'background_window_difference_db': span([
            abs(r['power']['before_after_difference_db']) for r in accepted]),
        'frequency_crosscheck_pass_counts': {mode: sum(
            r['frequency']['on'][mode]['status'] == 'crosscheck_pass_diagnostic_only'
            for r in records) for mode in MODES},
        'screened_relative_offset_candidates_hz': [
            {'id': r['id'], 'hz': value} for r in records
            if (value := offset_candidate(r)) is not None],
        'reported_device_frequency_offset_hz': None,
        'source_identity_and_oscillator_calibration_verified': False,
        'noise_only_background_independently_verified': False,
        'ratios_are_conditional_not_modem_snr': True,
    }


def filtered_reader(stream, frequencies):
    result = stream
    for frequency in frequencies:
        result = NotchedIQStream(result, ComplexNotch(stream.rate,
            stream.metadata['center_frequency_hz'], frequency))
    return result


def template_peak(reader, template, anchor):
    first = anchor-round(128e-6*reader.rate)
    last = anchor+round(256e-6*reader.rate)
    correlations = normalized_correlation(reader.read(first, last+len(template)), template)
    peak = int(np.argmax(correlations))
    return {'sample': first+peak, 'maximum_correlation': float(correlations[peak]),
        'candidate_starts_searched': len(correlations),
        'screen_is_not_crc_or_protocol_validation': True}


def frequency_at(reader, anchor):
    left, right = round(20e-6*reader.rate), round(170e-6*reader.rate)
    restored = restore_rf_reference(reader.read(anchor-left, anchor+right),
        reader.rate, reader.metadata['center_frequency_hz'])
    return homeplug_frequency_diagnostics(restored, round(left*75_000_000/reader.rate))


def measure_event(stream, readers, template, support, number):
    anchor = support['start_saved_sample']
    bounds = {key: [anchor+round(t*stream.rate/1e6) for t in times]
              for key, times in INTERVALS_US.items()}
    values = {key: stream.read(*interval) for key, interval in bounds.items()}
    args = (values['on'], values['before'], values['after'], stream.rate,
            stream.metadata['center_frequency_hz'], COMMON_BAND)
    power, rf, spectra = signal_background_metrics(*args, EXCLUSIONS, nfft=1024)
    raw_power, _, _ = signal_background_metrics(*args, nfft=1024)
    controls = {'on': anchor, 'before': anchor-round(1e-3*stream.rate),
                'after': anchor+round(1.4e-3*stream.rate)}
    templates = {key: template_peak(readers['notch3'], template, position)
                 for key, position in controls.items()}
    refined = templates['on']['sample']
    frequency_anchors = {'on': refined, 'before': refined-round(1e-3*stream.rate),
                         'after': refined+round(1.4e-3*stream.rate)}
    record = {'id': f'event-{number:02d}', 'energy_selection': support,
        'measurement_windows_saved_samples': bounds, 'power': power,
        'unmasked_power_diagnostic': raw_power, 'template': templates,
        'frequency': {key: {mode: frequency_at(reader, position)
                           for mode, reader in readers.items()}
                      for key, position in frequency_anchors.items()}}
    record['relative_offset_candidate_hz'] = offset_candidate(record)
    return record, rf, spectra


def write_csv(path, fields, rows):
    with path.open('x', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream, lineterminator='\n')
        writer.writerow(fields)
        writer.writerows(rows)


def plot_report(output, report, rf, density, track, records, event_spectra):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(3, 1, figsize=(12, 10), constrained_layout=True)
    axes[0].plot(rf/1e6, db(density), lw=.8, label='Raw mean Welch PSD')
    for low, high in EXCLUSIONS:
        axes[0].axvspan(low/1e6, high/1e6, alpha=.12, color='orange')
    axes[0].set(xlim=(8, 21), xlabel='RF frequency (MHz)',
        ylabel='dB re normalized unit^2/Hz', title='Raw PSD; shaded bins excluded from conditional ratio only')
    axes[0].legend(fontsize=8)
    times = track['center_seconds']
    for index, label in ((0, '8-21 MHz raw'), (1, '12 MHz retained bins')):
        powers = track['powers'][:, index]
        axes[1].plot(times, db(powers/np.median(powers)), lw=.6, label=label)
    for row in records:
        axes[1].axvline(row['energy_selection']['start_saved_sample']/track['rate'], alpha=.25, color='black')
    axes[1].set(xlabel='Saved sample time (s)', ylabel='dB above own median',
        title='128 us Hann frames, 64 us hop; lines mark fixed time-stratum selections')
    axes[1].legend(fontsize=8)
    if event_spectra:
        frequencies, spectra = event_spectra
        for key in ('before', 'on', 'after'):
            axes[2].plot(frequencies/1e6, db(spectra[key]), lw=.7, label=key)
        axes[2].legend(fontsize=8)
    axes[2].set(xlim=(8, 21), xlabel='RF frequency (MHz)', ylabel='dB re normalized unit^2/Hz',
        title='First selected support: raw local PSD, including strong tones')
    for axis in axes:
        axis.grid(alpha=.2)
    fig.suptitle(f"Hardware snapshot | {report['session_name']} | uncalibrated", fontsize=10)
    fig.savefig(output/'psd-background.png', dpi=140)
    plt.close(fig)

    fig, axes = plt.subplots(2, 1, figsize=(11, 7), constrained_layout=True)
    positions = np.arange(len(records))
    for index, record in enumerate(records):
        metric = record['power']
        value = metric['conditional_signal_to_background_db']
        if value is not None:
            axes[0].plot(index, value, 'o', color='#0072B2' if ratio_qualified(record) else 'grey')
        for part, marker in (('preamble', 'o'), ('frame_control_cp', 'x')):
            result = record['frequency']['on']['notch3'][part]
            if result['principal_offset_hz'] is not None:
                axes[1].plot(index, result['principal_offset_hz'], marker, color='#0072B2' if part=='preamble' else '#D55E00')
    axes[0].set(ylabel='Conditional S/(N+I) (dB)', title='Blue: template/control and background screens passed; fixed 12 MHz mask')
    axes[1].set(ylabel='Principal relative offset (Hz)', xlabel='Selected energy support',
        title='Notch3 diagnostics: blue o = preamble; orange x = CP; not device CFO')
    for axis in axes:
        axis.set_xticks(positions, [r['id'] for r in records], rotation=30)
        axis.grid(alpha=.2)
    fig.savefig(output/'ratios-frequency.png', dpi=140)
    plt.close(fig)


def make_html(report, records):
    summary = report['summary']
    ratio = summary['conditional_signal_to_background_db']
    ratio_text = (f"{ratio['median']:.2f} dB（范围 {ratio['min']:.2f}–{ratio['max']:.2f}；{ratio['count']} 个窗口）"
                  if ratio['count'] else '没有通过背景与波形检查的窗口')
    rows = []
    for record in records:
        value = record['power']['conditional_signal_to_background_db']
        ratio_cell = f'{value:.2f}' if ratio_qualified(record) else '未通过背景／波形筛查'
        offset = record['relative_offset_candidate_hz']
        offset_cell = f'{offset:+.1f} Hz（候选）' if offset is not None else '未通过交叉检查'
        rows.append(f"<tr><td>{record['id']}</td><td>{ratio_cell}</td><td>{offset_cell}</td></tr>")
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>PLC 射频指标</title>
<style>body{{max-width:1100px;margin:30px auto;font:16px/1.7 system-ui;padding:0 18px;color:#203047}}img{{width:100%}}table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #ccd5df;padding:8px;text-align:left}}small{{color:#536578}}</style>
<h1>PLC 射频指标：有限时长 IQ 测量</h1><p>{escape(report['session_name'])}</p>
<p><b>PSD：</b>已计算双边 Welch 功率谱密度，单位为归一化样本单位²/Hz（未标定为 dBm/Hz）。
中心 14 MHz，16 MS/s，图中重点为 8–21 MHz；不代表同时覆盖整个 2–30 MHz。</p>
<p><b>局部信号／背景比：</b>{ratio_text}。使用 8–21 MHz 内排除四处强线后的 12 MHz，
背景包含噪声、干扰和可能漏检的通信，按 10 log10((P突发−P背景)/P背景) 计算。这是有条件的 S/(N+I)，不是调制解调器真实 SNR。</p>
<p><b>频偏：</b>{len(summary['screened_relative_offset_candidates_hz'])}/{len(records)} 个窗口通过两种陷波模式及前导／CP 交叉检查。
只保留每个突发的相对频偏候选；未标定时钟、未区分发送端，不给出设备绝对频偏或 ppm。</p>
<img src="psd-background.png" alt="原始 PSD 与局部背景"><img src="ratios-frequency.png" alt="条件功率比与频偏诊断">
<table><tr><th>选择窗口</th><th>条件信号／背景比（dB）</th><th>相对频偏候选</th></tr>{''.join(rows)}</table>
<p><small>本报告来自一次 3 秒快照，不是实时刷新。原始 IQ 保留在本机；完整参数及每个窗口结果见 report.json，数值见 CSV。波形相关与能量区间均不等于已解码报文。</small></p></html>'''


def run(session, output, template_path):
    if output.exists():
        raise FileExistsError('Choose a new output directory')
    if sha256_file(template_path) != TEMPLATE_HASH:
        raise ValueError('Pinned HomePlug preamble template differs')
    base, frequencies, density, _ = analyze_capture(session, .10, 2.95, 16384)
    if base['audit']['overruns_reported'] != 0 or not base['audit']['overrun_statistic_present']:
        raise ValueError('Snapshot has reported or unknown overruns; RF metrics not generated')
    if base['analysis_rail_component_count']:
        raise ValueError('Analysis interval contains ADC rail codes')
    stream = IQStream(session)
    if stream.rate != 16_000_000 or stream.metadata['center_frequency_hz'] != 14_000_000:
        raise ValueError('This fixed profile requires 16 MS/s and 14 MHz center')
    start, stop = round(.1*stream.rate), round(2.95*stream.rate)
    track = scan(stream, start, stop)
    selection = select_energy_supports(track['start_samples'], track['powers'][:, 1],
        rate=stream.rate, nfft=2048, start=start, stop=stop)
    readers = {key: filtered_reader(stream, values) for key, values in MODES.items()}
    template = template_at_rate(template_path, stream.rate, 14_000_000)
    for frequency in MODES['notch3']:
        template = ComplexNotch(stream.rate, 14_000_000, frequency).apply(template)
    records, example = [], None
    for number, support in enumerate(selection['selected']):
        record, rf, spectra = measure_event(stream, readers, template, support, number)
        records.append(record)
        if example is None:
            example = (rf, spectra)
    report = {'schema': 'plc-phy-lab.rf-snapshot.v1',
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'session_name': session.name, 'source': 'hardware', 'capture': base,
        'psd': psd_metadata(stream.rate, 16384),
        'analysis_saved_seconds': [.1, 2.95], 'energy_track': summarize(track),
        'selection': selection, 'power_window_offsets_us': INTERVALS_US,
        'rf_band_hz': COMMON_BAND, 'excluded_bands_hz': EXCLUSIONS,
        'frequency_preprocessing_rf_hz': MODES, 'template_sha256': TEMPLATE_HASH,
        'template_repository_commit': 'bb808003ed110eb63ddc5a9695dd117604ff811f',
        'method_code_sha256': sha256_file(Path(__file__)),
        'selection_scope': 'Exploratory first duration-qualified support in each of ten equal time strata; no selection by ratio or CFO result',
        'summary': summarize_events(records), 'events': records}
    output.mkdir(parents=True, exist_ok=False)
    write_json_exclusive(output/'report.json', report)
    rf = frequencies+14_000_000
    write_csv(output/'mean-psd.csv', ['rf_hz','density_unit2_per_hz','db_re_unit2_per_hz'],
        zip(rf, density, db(density)))
    write_csv(output/'events.csv', ['id','saved_start_s','conditional_signal_background_db','ratio_screens_pass','relative_offset_candidate_hz'],
        ((r['id'], r['energy_selection']['start_saved_sample']/stream.rate,
          r['power']['conditional_signal_to_background_db'], ratio_qualified(r), r['relative_offset_candidate_hz']) for r in records))
    plot_report(output, report, rf, density, track, records, example)
    (output/'report.html').write_text(make_html(report, records), encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--template', type=Path, default=ROOT/'.cache/hpgp-emis-rx/hpgprx/ref-data/HPAV1.1HybridPreamble.float')
    args = parser.parse_args()
    result = run(args.session.resolve(), args.output_dir.resolve(), args.template.resolve())
    print(json.dumps(result['summary'], indent=2, allow_nan=False))


if __name__ == '__main__':
    main()