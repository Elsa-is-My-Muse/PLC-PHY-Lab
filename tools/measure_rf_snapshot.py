"""Measure a closed 16 MS/s, 14 MHz snapshot; no decoding or RF calibration.

PSD uses normalized complex sample units squared/Hz. Burst/background ratios
are conditional S/(N+I), not independently verified modem SNR. Frequency results
describe relative phase drift at a reference frequency, not a device oscillator.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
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
from tools import ofdm_offset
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


def measure_support(stream, reader, template, support):
    anchor = support['start_saved_sample']
    bounds = {key: [anchor+round(t*stream.rate/1e6) for t in times]
              for key, times in INTERVALS_US.items()}
    values = {key: stream.read(*interval) for key, interval in bounds.items()}
    args = (values['on'], values['before'], values['after'], stream.rate,
            stream.metadata['center_frequency_hz'], COMMON_BAND)
    power, rf, spectra = signal_background_metrics(*args, EXCLUSIONS, nfft=1024)
    controls = {'on': anchor, 'before': anchor-round(1e-3*stream.rate),
                'after': anchor+round(1.4e-3*stream.rate)}
    templates = {key: template_peak(reader, template, position)
                 for key, position in controls.items()}
    return {'energy_selection': support, 'measurement_windows_saved_samples': bounds,
            'power': power, 'template': templates}, rf, spectra, args


def measure_event(stream, readers, template, support, number):
    record, rf, spectra, args = measure_support(stream, readers['notch3'], template, support)
    raw_power, _, _ = signal_background_metrics(*args, nfft=1024)
    refined = record['template']['on']['sample']
    frequency_anchors = {'on': refined, 'before': refined-round(1e-3*stream.rate),
                         'after': refined+round(1.4e-3*stream.rate)}
    record.update({'id': f'event-{number:02d}', 'unmasked_power_diagnostic': raw_power,
        'frequency': {key: {mode: frequency_at(reader, position)
                           for mode, reader in readers.items()}
                      for key, position in frequency_anchors.items()}})
    record['relative_offset_candidate_hz'] = offset_candidate(record)
    return record, rf, spectra


def extended_measurement(stream, reader, template, selection, records):
    """Keep the original ten windows and the remaining supports distinguishable."""
    original = {r['energy_selection']['start_saved_sample']: r for r in records}
    rows = []
    for group in selection['groups']:
        if not group['qualifies_duration']:
            continue
        start = group['start_saved_sample']
        record = original.get(start)
        if record is None:
            record, _, _, _ = measure_support(stream, reader, template, group)
        accepted = ratio_qualified(record)
        anchor = record['template']['on']['sample']
        rows.append({'start_sample': start, 'template_sample': anchor, 'original': start in original,
                     'power_rejections': record['power']['rejection_reasons'],
                     'template_correlations': {k: v['maximum_correlation'] for k, v in record['template'].items()},
                     'ratio_db': record['power']['conditional_signal_to_background_db'] if accepted else None,
                     'offset': ofdm_offset.inspect_event(stream, anchor) if accepted else None})
    return {'schema': 'plc-phy-lab.relative-offset.v1', 'reference_hz': ofdm_offset.CENTER,
            'method_sha256': sha256_file(Path(ofdm_offset.__file__)),
            'scope': 'Exploratory masked QPSK phase fit; no sender identity, absolute clock or modem SNR',
            'all': ofdm_offset.summarize(rows),
            'original': ofdm_offset.summarize([r for r in rows if r['original']]),
            'remaining': ofdm_offset.summarize([r for r in rows if not r['original']]), 'rows': rows}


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


def display_ratio(report):
    if 'extended' in report:
        return report['extended']['all']['signal_background_db']
    return report['summary']['conditional_signal_to_background_db']


def capture_time(report):
    start = report.get('capture', {}).get('audit', {}).get('capture_started_host_utc')
    if not start:
        return ''
    local = datetime.fromisoformat(start).astimezone(timezone(timedelta(hours=8)))
    return f'录制时间：{local:%Y-%m-%d %H:%M:%S}（UTC+8） · '


def plot_explanation(output, report, rf, density):
    """Plain-language figures from existing metrics, without remeasuring IQ."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    import os

    font_path = Path(os.environ.get('WINDIR', 'C:/Windows'))/'Fonts/msyh.ttc'
    family = 'DejaVu Sans'
    if font_path.exists():
        font_manager.fontManager.addfont(str(font_path))
        family = font_manager.FontProperties(fname=font_path).get_name()
    ratio = display_ratio(report)
    with plt.rc_context({'font.family': family, 'axes.unicode_minus': False, 'font.size': 11}):
        fig, axes = plt.subplots(2, 1, figsize=(11, 8), constrained_layout=True,
                                 gridspec_kw={'height_ratios': [1.4, 1]})
        axes[0].plot(rf/1e6, db(density), color='#2563eb', lw=.9, label='收到的信号在各频率上的强弱')
        for number, (low, high) in enumerate(EXCLUSIONS):
            axes[0].axvspan(low/1e6, high/1e6, color='#f59e0b', alpha=.14,
                label='计算信号／背景比时排除的频段' if number == 0 else None)
        selected = (rf >= 15_875_000)&(rf < 16_125_000)
        if selected.any():
            peak = np.flatnonzero(selected)[np.argmax(density[selected])]
            axes[0].annotate('16 MHz 附近的局部峰值',
                xy=(rf[peak]/1e6, float(db(density[peak]))),
                xytext=(17.3, float(db(density[peak]))-15),
                arrowprops={'arrowstyle': '->', 'color': '#b45309'}, color='#92400e', fontsize=10)
        axes[0].set(xlim=(8, 21), xlabel='频率（MHz）',
            ylabel='功率谱密度\n（dB，相对 1 单位²/Hz）',
            title='① PSD：先看哪里有峰、哪里有起伏；纵轴尚未标定为 dBm/Hz')
        axes[0].grid(alpha=.2)
        axes[0].legend(loc='lower left', fontsize=9)
        if ratio['count']:
            value = ratio['median']
            signal_multiple = 10**(value/10)
            total = 1+signal_multiple
            axes[1].barh([0, 1], [1, 1], height=.5, color='#94a3b8')
            axes[1].barh(1, signal_multiple, left=1, height=.5, color='#38bdf8')
            axes[1].text(.5, 0, '背景 1 份', va='center', ha='center', fontsize=10)
            axes[1].text(.5, 1, '背景 1 份', va='center', ha='center', fontsize=10)
            axes[1].text(1+signal_multiple/2, 1, f'估出的信号约 {signal_multiple:.1f} 份',
                         va='center', ha='center', fontsize=10)
            axes[1].text(total+.08, 1, f'合计约 {total:.1f} 份', va='center', fontsize=10)
            axes[1].set(yticks=[0, 1], yticklabels=['突发前后（背景）', '突发发生时'],
                xlim=(0, max(5, total*1.3)), ylim=(1.65, -.65),
                xlabel='相对功率：把背景当作 1 份',
                title=f'② {value:.2f} dB 的意思：扣除背景后，估出的信号约为背景的 {signal_multiple:.1f} 倍')
            axes[1].grid(axis='x', alpha=.15)
        else:
            axes[1].text(.5, .5, '还没有通过筛查的窗口，暂不换算信号／背景比。',
                         ha='center', va='center', transform=axes[1].transAxes)
            axes[1].set_axis_off()
        fig.savefig(output/'reading-guide.png', dpi=140)
        plt.close(fig)


def make_html(report, records):
    summary = report['summary']
    ratio = display_ratio(report)
    extended = report.get('extended', {}).get('all')
    candidates = summary['screened_relative_offset_candidates_hz']
    if ratio['count']:
        multiple = 10**(ratio['median']/10)
        ratio_heading = f"约 {ratio['median']:.2f} dB"
        ratio_explanation = f'把背景看作 1 份，扣除背景后估出的信号约为 {multiple:.1f} 份。'
        if extended:
            ratio_detail = (f"{extended['duration_qualified']} 个符合时长的窗口中，{ratio['count']} 个通过信号和背景检查。"
                            f"中间 80% 的比值为 {ratio['p10']:.2f} 至 {ratio['p90']:.2f} dB。窗口数不代表报文数。")
        else:
            ratio_detail = f"这次检查了 {ratio['count']} 个通过筛查的窗口，结果为 {ratio['min']:.2f}–{ratio['max']:.2f} dB，中位数为 {ratio['median']:.2f} dB。"
        activity = '这次看到了高于附近背景的突发信号。它们的来源和报文内容还没有通过解码确认。'
    else:
        ratio_heading = '暂时没有可用数值'
        ratio_explanation = '还没有同时通过背景和波形筛查的窗口。'
        ratio_detail = '当前数据不足以给出通过筛查的信号／背景比。'
        activity = '有符合时长的窗口，但没有通过背景和波形检查的信号。' if extended and extended['duration_qualified'] else '没有找到符合时长要求的突发窗口。'
    offset_heading = '还没测准' if not candidates else '有候选，仍待确认'
    offset_explanation = ('前导和循环前缀两种检查方法没有在不同滤波条件下稳定对上。'
                          if not candidates else '只得到部分突发的相对频偏候选，尚未确认设备的绝对频偏。')
    if extended:
        hz = extended['relative_at_14mhz_hz']
        count = extended['offset_candidates_hz']['count']
        if hz is None:
            offset_heading = '暂无可靠估计'
            if not ratio['count']:
                offset_explanation = '没有通过信号筛查的窗口，未估算频偏。这不代表频偏为零。'
            elif extended['control_passes']:
                offset_explanation = '相邻背景也出现类似信号，无法把频偏归给这一组突发。'
            elif count < 8 or count * 2 < extended['offset_probes']:
                offset_explanation = f'{count} 个窗口通过频偏检查，数量或占比不足。这不代表频偏为零。'
            else:
                offset_explanation = '不同窗口的估计过于分散，或与重复结构的检查结果不一致。'
        else:
            offset_heading = f'{hz:+.0f} Hz'
            offset_explanation = (f'相对 HackRF，以 14 MHz 为参考，{count} 个窗口的估计中位数。'
                                  '正值表示接收波形比预期偏高，负值表示偏低。只报告 ±480 Hz 内通过检查的结果。')
    spectrum = report.get('capture', {}).get('spectrum_summary', {})
    feature = spectrum.get('feature_windows', {}).get('rf_16mhz', {})
    fraction = feature.get('fraction_of_full_digital_band_power')
    strong_line = (f'16 MHz 附近这一小段占本次全数字带平均功率约 {100*fraction:.1f}%。'
                   if fraction is not None else '')
    lower_panel = ('灰色是背景，蓝色是扣除背景后估出的信号；两者加起来才是突发期间的总功率。这是中位比值的换算示意。'
                   if ratio['count'] else '没有符合条件的功率比，因此不画信号与背景的对比。')
    rows = []
    for number, record in enumerate(records, 1):
        value = record['power']['conditional_signal_to_background_db']
        ratio_cell = f'{value:.2f}' if ratio_qualified(record) else '未通过背景／波形筛查'
        offset = record['relative_offset_candidate_hz']
        offset_cell = f'{offset:+.1f} Hz（相对候选）' if offset is not None else '暂不出具数值'
        rows.append(f'<tr><td>窗口 {number}</td><td>{ratio_cell}</td><td>{offset_cell}</td></tr>')
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>PLC 测量报告：先看懂三个结果</title>
<style>
*{{box-sizing:border-box}}body{{max-width:1100px;margin:32px auto;font:16px/1.8 "Microsoft YaHei",system-ui,sans-serif;padding:0 20px;color:#243449;background:#f7f9fc}}
h1{{font-size:28px;line-height:1.4;margin-bottom:8px}}h2{{font-size:21px;margin-top:30px}}h3{{margin:0;font-size:16px}}
.subtle,small{{color:#607086}}.cards{{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:22px 0}}
.card,section{{background:white;border:1px solid #dce3ec;border-radius:12px;padding:20px}}.value{{font-size:27px;font-weight:700;color:#1d4ed8;margin:9px 0}}.pending{{color:#a16207}}
.card p{{margin:8px 0;font-size:14px}}.takeaway{{padding:16px 20px;border-left:4px solid #3b82f6;background:#eef5ff}}
img{{display:block;width:100%;height:auto;margin:16px 0}}.note{{background:#fff8e7;border-radius:8px;padding:14px 18px}}
summary{{cursor:pointer;font-weight:700;padding:12px 0}}details{{margin:20px 0}}table{{border-collapse:collapse;width:100%;font-size:14px}}td,th{{border:1px solid #dce3ec;padding:9px;text-align:left}}
code{{overflow-wrap:anywhere}}a{{color:#1d4ed8}}@media(max-width:720px){{.cards{{grid-template-columns:1fr}}h1{{font-size:24px}}}}
</style></head><body>
<h1>这次测量，先看懂三个结果</h1>
<p class="subtle">{capture_time(report)}3 秒快照 · 8–21 MHz · 打开本页不会重新采集。</p>
<div class="takeaway">{activity} 这份报告还不能单独判断充电通信的好坏。</div>
<div class="cards">
<div class="card"><h3>① PSD：各个频率上有多强</h3><div class="value">已经画出来</div><p>横轴是频率。曲线在某处越高，表示接收到的信号在那一小段频率上越强。</p><p>先看峰和起伏的位置。纵轴还没有标定为实际输入功率。</p></div>
<div class="card"><h3>② 信号相对背景有多强</h3><div class="value">{ratio_heading}</div><p>{ratio_explanation}</p><p>这是选定频带内的估算，背景里包含噪声和干扰；还不能直接当作调制解调器内部的 SNR。</p></div>
<div class="card"><h3>③ 相对频偏</h3><div class="value pending">{offset_heading}</div><p>{offset_explanation}</p><p>接收机自身也可能有偏差，不能据此断定车或桩的时钟偏了多少。</p></div>
</div>
<section><h2>这张图这样看</h2>
<p><b>上半张：</b>看信号分布在哪些频率。不能把 16 MHz 附近的峰值位置当成 PLC 的频偏。</p>
<p><b>下半张：</b>{lower_panel}</p>
<img src="reading-guide.png" alt="中文读图说明：各频率的相对强弱，以及信号和背景功率的份数关系">
<p>{ratio_detail}</p>
<div class="note"><b>为什么要排除几段频率？</b> {strong_line} 为免窄带强线掩盖突发变化，图中橙色底的四小段没有参与信号／背景比计算；原始 PSD 曲线仍保留它们。这个比值只针对保留的 12 MHz，不能推广成整个 PLC 频段的 SNR。</div>
</section>
<h2>这次结果能说明什么</h2>
<p>可以用来观察突发是否出现，以及在接线、增益和计算频带都相同的条件下比较不同测量。暂时不能据此给充电链路打分、判定丢包原因，或说车端／桩端的频率偏了多少。</p>
<details><summary>展开：原抽样窗口与旧方法对照</summary>
<p>{'首页用全部符合时长的窗口复核。相对频偏来自多个符号的相位变化，并用前导、循环前缀和背景位置复查。下表和原始图只展示旧方法的抽样结果。' if extended else '下表只展示抽样窗口。'}</p>
<table><tr><th>选取的窗口</th><th>条件信号／背景比（dB）</th><th>相对频偏检查</th></tr>{''.join(rows)}</table>
<p>PSD 使用双边 Welch 密度，数字归一化为 I/128+jQ/128，单位为归一化样本单位²/Hz；尚未标定为 dBm/Hz。信号／背景比积分范围为 8–21 MHz，排除四处强线附近的频段后保留 12 MHz。</p>
<p>算法先取突发前后两个窗口的平均功率作为背景，再从突发期间总功率中扣除背景，最后计算 <code>10 log10(估出的信号功率 / 背景功率)</code>。背景中可能还有干扰或漏检的通信，因此结果属于有条件的 S/(N+I)。</p>
<p>旧方法：有 {len(candidates)} 个抽样窗口通过频偏检查。两种重复结构的估计、不同滤波模式和背景控制需要相互支持；这些检查也不能替代发送端识别和频率参考。</p>
<p>完整参数见 <a href="report.json">结果 JSON</a>；数值可下载 <a href="mean-psd.csv">PSD CSV</a> 和 <a href="events.csv">窗口 CSV</a>。</p>
</details>
<details><summary>展开：原始分析图，供进一步研究</summary>
<p>第一张图依次是平均 PSD、随时间变化的功率、一个突发前后的 PSD 对比。第二张图上方是各窗口功率比，下方是两种频偏估计的中间结果。频偏中间结果的蓝点和橙色叉号不能直接当作设备真实频偏。</p>
<img src="psd-background.png" alt="原始平均 PSD、短时功率和局部 PSD 对比"><img src="ratios-frequency.png" alt="逐窗口功率比，以及尚未验证的频偏中间结果">
</details>
<p class="subtle"><small>记录：{escape(report['session_name'])}。波形特征和能量突发不等于已解码报文。原始 IQ 保留在本机；打开或刷新本页不会启动采集。</small></p>
</body></html>'''


def render_saved_report(output):
    """Refresh only presentation assets; keep numerical evidence byte-for-byte."""
    output = Path(output)
    data_path = output/'report.json'
    csv_path = output/'mean-psd.csv'
    report_digest, csv_digest = sha256_file(data_path), sha256_file(csv_path)
    report = json.loads(data_path.read_text(encoding='utf-8'))
    columns = np.loadtxt(csv_path, delimiter=',', skiprows=1)
    plot_explanation(output, report, columns[:, 0], columns[:, 1])
    (output/'report.html').write_text(make_html(report, report['events']), encoding='utf-8')
    assert sha256_file(data_path) == report_digest and sha256_file(csv_path) == csv_digest
    presentation = {'schema': 'plc-phy-lab.rf-report-presentation.v1',
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'numeric_report_sha256': report_digest, 'mean_psd_csv_sha256': csv_digest,
        'renderer_code_sha256': sha256_file(Path(__file__)),
        'scope': 'Chinese reading guide and presentation only; measurements unchanged; no new IQ'}
    (output/'presentation.json').write_text(json.dumps(presentation, indent=2)+'\n', encoding='utf-8')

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
        'summary': summarize_events(records), 'events': records,
        'extended': extended_measurement(stream, readers['notch3'], template, selection, records)}
    output.mkdir(parents=True, exist_ok=False)
    write_json_exclusive(output/'report.json', report)
    rf = frequencies+14_000_000
    write_csv(output/'mean-psd.csv', ['rf_hz','density_unit2_per_hz','db_re_unit2_per_hz'],
        zip(rf, density, db(density)))
    write_csv(output/'events.csv', ['id','saved_start_s','conditional_signal_background_db','ratio_screens_pass','relative_offset_candidate_hz'],
        ((r['id'], r['energy_selection']['start_saved_sample']/stream.rate,
          r['power']['conditional_signal_to_background_db'], ratio_qualified(r), r['relative_offset_candidate_hz']) for r in records))
    plot_report(output, report, rf, density, track, records, example)
    plot_explanation(output, report, rf, density)
    (output/'report.html').write_text(make_html(report, records), encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--template', type=Path, default=ROOT/'.cache/hpgp-emis-rx/hpgprx/ref-data/HPAV1.1HybridPreamble.float')
    args = parser.parse_args()
    result = run(args.session.resolve(), args.output_dir.resolve(), args.template.resolve())
    print(json.dumps(result['extended']['all'], indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
