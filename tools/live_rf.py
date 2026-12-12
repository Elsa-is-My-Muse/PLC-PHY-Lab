"""Read-only, sampled RF monitor. Emit small JSON frames, never raw IQ."""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from threading import Event, Thread
import time

import numpy as np

from tools import ofdm_offset
from tools.audit_native_capture import audit_session
from tools.burst_windows import select_energy_supports
from tools.common import sha256_file
from tools.compare_tuned_psd import COMMON_BAND, db
from tools.find_slac_candidates import template_at_rate
from tools.inspect_fine_time import scan
from tools.iq_notch import ComplexNotch
from tools.measure_rf_snapshot import (MODES, ROOT, TEMPLATE_HASH, filtered_reader,
                                       measure_support, ratio_qualified)
from tools.ofdm_offset import RATE, CENTER
from tools.record_rawio import mode_confirmed
from tools.rf_metrics import rf_mask

TEMPLATE = ROOT / '.cache/hpgp-emis-rx/hpgprx/ref-data/HPAV1.1HybridPreamble.float'
PERIOD = RATE // 2
LEFT = RATE // 10
WIDTH = RATE // 5
MARGIN = 3 * RATE // 1000
NFFT = 2048
MAX_PROBES = 12
SPECTRUM = np.fft.fftshift(np.fft.fftfreq(NFFT, 1 / RATE)) + CENTER
DISPLAY = rf_mask(SPECTRUM, COMMON_BAND)


class IQBlock:
    rate = RATE
    metadata = {'center_frequency_hz': CENTER}
    parts = ()

    def __init__(self, data):
        if len(data) != 2 * WIDTH:
            raise ValueError('IQ 数据不完整')
        self.raw = np.frombuffer(data, dtype=np.int8)
        self.samples = WIDTH

    def read(self, start, stop):
        if not 0 <= start < stop <= self.samples:
            raise ValueError('IQ 读取越界')
        return self.raw[2*start:2*stop].astype(np.float32).view(np.complex64) / 128


def load_template():
    if not TEMPLATE.is_file() or sha256_file(TEMPLATE) != TEMPLATE_HASH:
        raise ValueError('缺少固定版本的 HomePlug 前导模板或校验不符')
    template = template_at_rate(TEMPLATE, RATE, CENTER)
    for freq in MODES['notch3']:
        template = ComplexNotch(RATE, CENTER, freq).apply(template)
    return template


def analyze(data, template):
    stream = IQBlock(data)
    if stream.raw.min() == -128 or stream.raw.max() == 127:
        return {'reason': 'ADC 触轨，本段不出具读数'}
    track = scan(stream, 0, WIDTH, nfft=NFFT)
    masked = track['powers'][:, 1]
    if np.median(masked) <= 0:
        return {'reason': '缺少有效背景功率'}
    selection = select_energy_supports(track['start_samples'], masked, rate=RATE,
        nfft=NFFT, start=0, stop=WIDTH, strata=MAX_PROBES)
    reader = filtered_reader(stream, MODES['notch3'])
    rows = []
    for support in selection['selected']:
        # Reserve enough IQ for both background and shifted template checks.
        if not MARGIN <= support['start_saved_sample'] < WIDTH - MARGIN:
            continue
        record, _, _, _ = measure_support(stream, reader, template, support)
        if ratio_qualified(record):
            rows.append({'ratio_db': record['power']['conditional_signal_to_background_db'],
                         'offset': ofdm_offset.inspect_event(stream, record['template']['on']['sample'])})
    stats = ofdm_offset.summarize(rows)
    return {'psd': np.round(db(track['mean_psd'][DISPLAY]), 3).tolist(),
            'ratio_db': stats['signal_background_db'].get('median'),
            'ratio_count': len(rows), 'offset_hz': stats['relative_at_14mhz_hz'],
            'offset_count': stats['offset_candidates_hz']['count'],
            'control_passes': stats['control_passes']}


def check_replay(session):
    audit = audit_session(session)
    if not audit['capture_complete_reported'] or audit['receiver_return_code'] != 0:
        raise ValueError('录制未正常结束')
    if audit['overruns_reported'] != 0 or not audit['overrun_statistic_present']:
        raise ValueError('USB 溢出或缺少溢出统计，本次回放已拒绝')
    if not mode_confirmed((session / 'receiver.local.log').read_bytes(), 1):
        raise ValueError('录制日志未确认 RAW_IO 模式')
    if (audit['sample_rate_hz'], audit['center_frequency_hz'], audit['analog_bandwidth_hz'],
            audit['if_gain_db'], audit['vga_gain_db'], audit['rf_amp'], audit['antenna_power'],
            audit['sample_count']) != (RATE, CENTER, 15_000_000, 32, 32, False, False, 3 * RATE):
        raise ValueError('请选择 14 MHz、16 MS/s 的标准三秒快照目录')
    start = datetime.fromisoformat(audit['capture_started_host_utc'])
    return start.astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')


def replay(session, stop):
    stamp = check_replay(session)
    with (session / 'stream.cs8').open('rb') as stream:
        start = time.monotonic()
        for index in range(3 * RATE // PERIOD):
            if stop.wait(max(0, start + index * PERIOD / RATE - time.monotonic())):
                return
            stream.seek(2 * (index * PERIOD + LEFT))
            yield index, stream.read(2 * WIDTH), stamp


def send(frame):
    print(json.dumps(frame, separators=(',', ':'), allow_nan=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--replay', type=Path)
    source.add_argument('--live', action='store_true')
    parser.add_argument('--watch-stdin', action='store_true')
    args = parser.parse_args()
    stop = Event()
    if args.watch_stdin:
        def watch():
            os.read(sys.stdin.fileno(), 1)
            stop.set()
        Thread(target=watch, daemon=True).start()
    try:
        template = load_template()
        if args.live:
            from tools.live_rx import live_blocks
            blocks = live_blocks(stop, PERIOD, LEFT, WIDTH)
        else:
            blocks = replay(args.replay, stop)
        try:
            for index, data, stamp in blocks:
                frame = analyze(data, template)
                if stop.is_set():
                    break
                send(dict(frame, index=index, recorded=stamp))
        finally:
            blocks.close()
    except (FileNotFoundError, KeyError, json.JSONDecodeError):
        send({'error': '会话或接收运行库不完整，检查所选目录及配置'})
        return 1
    except (ValueError, OSError, RuntimeError) as exc:
        send({'error': str(exc)})
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
