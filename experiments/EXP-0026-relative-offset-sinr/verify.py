"""Recheck saved power ratios and apply known frequency shifts in memory only."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools import ofdm_offset as ofdm
from tools.common import sha256_file, write_json_exclusive
from tools.find_slac_candidates import IQStream


def ratio_db(stream, start):
    # Independent 1024-point periodic Hann FFT. Identical density normalization,
    # bin width and number of windows cancel in the ratio of integrated powers.
    f = 14e6 + np.fft.fftfreq(1024, 1 / 16e6)
    keep = (f >= 8e6) & (f < 21e6)
    for center in (13.56e6, 14e6, 15e6, 16e6):
        keep &= (f < center - 125000) | (f >= center + 125000)
    window = np.hanning(1025)[:-1]

    def power(offset):
        x = stream.read(start + offset, start + offset + 6400)
        blocks = np.lib.stride_tricks.sliding_window_view(x, 1024)[::512]
        return np.sum(np.abs(np.fft.fft(blocks * window)[:, keep]) ** 2)

    background = (power(-13440) + power(21760)) / 2
    return 10 * np.log10(power(2560) / background - 1)


def verify(reports, captures):
    paths = sorted(reports.glob('rf-metrics-20261202-*/report.json'))
    if len(paths) != 5:
        raise ValueError('Expected the five EXP-0026 snapshot reports')
    output = {'schema': 'plc-phy-lab.exp0026.v1', 'sessions': [],
              'offset_code_sha256': sha256_file(Path(ofdm.__file__)),
              'scope': 'Historical masked signal/background and relative phase drift only'}
    t = np.arange(ofdm.SIZE) / ofdm.RATE
    rotations = {hz: np.exp(2j * np.pi * hz * t) for hz in (-400, 100, 900)}
    changes = {hz: [] for hz in rotations}
    seen, rows, errors = set(), [], []
    for path in paths:
        report = json.loads(path.read_text(encoding='utf-8'))
        source = report['capture']['audit']
        session = captures / path.parent.name.replace('rf-metrics-', 'rf-metrics-current-14mhz-')
        digest = sha256_file(session / 'stream.cs8')
        ext = report['extended']
        if (session.name != report['session_name'] or digest != source['source_sha256']
                or digest in seen or source['overruns_reported'] != 0
                or not source['overrun_statistic_present'] or report['capture']['analysis_rail_component_count']
                or ext['method_sha256'] != output['offset_code_sha256']
                or ofdm.summarize(ext['rows']) != ext['all']):
            raise ValueError(f'Inconsistent source, quality, code or summary: {path}')
        seen.add(digest)
        stream = IQStream(session)
        rows.extend(ext['rows'])
        output['sessions'].append({'capture_started_host_utc': source['capture_started_host_utc'],
            'source_sha256': digest, 'report_sha256': sha256_file(path),
            'duration_qualified': ext['all']['duration_qualified'],
            'signal_background_db': ext['all']['signal_background_db'],
            'offset_candidates_hz': ext['all']['offset_candidates_hz'],
            'relative_at_14mhz_hz': ext['all']['relative_at_14mhz_hz']})
        for row in ext['rows']:
            if row['ratio_db'] is None:
                continue
            errors.append(abs(ratio_db(stream, row['start_sample']) - row['ratio_db']))
            original = row['offset']['candidate_hz']
            if original is None:
                continue
            first = row['template_sample'] - ofdm.LEFT
            iq = stream.read(first, first + ofdm.SIZE)
            for hz, rotation in rotations.items():
                shifted = ofdm.inspect_block(iq * rotation)['diagnostic_hz']
                if shifted is not None:
                    changes[hz].append(shifted - original)
    if not errors or not np.isfinite(errors).all() or max(errors) > 1e-5:
        raise ValueError('Independent power calculation failed')
    output['all'] = ofdm.summarize(rows)
    output['excluding_first_per_stratum'] = ofdm.summarize([r for r in rows if not r['original']])
    output['offset_rejections'] = Counter(r['offset']['reason'] for r in rows
                                          if r['offset'] and r['offset']['reason'])
    output['independent_fft'] = {'windows': len(errors), 'max_abs_difference_db': float(max(errors))}
    output['in_memory_fixed_anchor_checks'] = {
        'input_count_per_shift': output['all']['offset_candidates_hz']['count'],
        'observed_change_hz_by_added_hz': {str(k): ofdm.distribution(v) for k, v in changes.items()}}
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reports', type=Path, required=True)
    parser.add_argument('--captures', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    write_json_exclusive(args.output, verify(args.reports, args.captures))
