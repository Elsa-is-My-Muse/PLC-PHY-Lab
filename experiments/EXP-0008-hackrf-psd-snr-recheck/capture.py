"""Bounded receive-only recheck using unchanged IF/VGA and protection assumptions."""
import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.common import build_metadata, write_json_exclusive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hackrf-transfer', required=True)
    parser.add_argument('--centers-mhz', nargs='+', type=int, default=[20, 14, 26], choices=range(5, 31))
    parser.add_argument('--if-gain', type=int, default=32, choices=range(0, 41, 8))
    parser.add_argument('--vga-gain', type=int, default=32, choices=range(0, 63, 2))
    args = parser.parse_args()
    rate, samples, bandwidth = 10_000_000, 20_000_000, 8_000_000
    session = datetime.now().astimezone().strftime('%Y%m%d_%H%M%S_%f')
    records = []
    for center_mhz in args.centers_mhz:
        center = center_mhz * 1_000_000
        stamp = datetime.now().astimezone().strftime('%Y%m%d_%H%M%S_%f')
        path = ROOT / 'data/raw' / f'homeplug_{center//1000000}MHz_10MSps_att30_if{args.if_gain}_vga{args.vga_gain}_{stamp}.cs8'
        with path.open('xb'):
            pass
        command = [args.hackrf_transfer, '-r', str(path), '-f', str(center), '-s', str(rate),
                   '-b', str(bandwidth), '-a', '0', '-p', '0', '-l', str(args.if_gain), '-g', str(args.vga_gain), '-n', str(samples), '-B']
        started = datetime.now(timezone.utc)
        begin = time.monotonic()
        timed_out = False
        try:
            process = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=12)
            console, return_code = process.stdout.decode('utf-8', 'replace'), process.returncode
        except subprocess.TimeoutExpired as error:
            timed_out, return_code = True, None
            console = (error.stdout or b'').decode('utf-8', 'replace')
        elapsed = time.monotonic() - begin
        console_path = path.with_suffix('.console.txt')
        console_path.write_text(console, encoding='utf-8', newline='\n')
        overrun_matches = re.findall(r'(\d+) overruns, longest (\d+) bytes', console)
        overruns = max((int(row[0]) for row in overrun_matches), default=None)
        longest = max((int(row[1]) for row in overrun_matches), default=None)
        actual_bytes = path.stat().st_size
        complete = not timed_out and return_code == 0 and actual_bytes == samples * 2
        quality = {'overruns_reported': overruns, 'longest_overrun_bytes': longest,
                   'sample_continuity_independently_verified': False,
                   'status': 'no_overruns_reported' if complete and overruns == 0 else 'incomplete_or_overruns_or_unknown'}
        receiver = {'if_gain_db': args.if_gain, 'vga_gain_db': args.vga_gain, 'analog_bandwidth_hz': bandwidth,
                    'external_attenuation_db_nominal': 30, 'external_attenuation_evidence': 'last_user_report_not_physically_reverified',
                    'rf_amplifier': 'off', 'antenna_port_power': 'off', 'protection_validation': 'not_independently_verified'}
        record = {'source': 'hardware', 'capture_program': 'hackrf_transfer', 'iq_file': path.name,
                  'started_at_utc': started.isoformat(), 'started_at_local': started.astimezone().isoformat(),
                  'finished_at_utc': datetime.now(timezone.utc).isoformat(), 'process_elapsed_seconds': elapsed,
                  'return_code': return_code, 'timed_out': timed_out, 'requested_complex_samples': samples,
                  'expected_bytes': samples * 2, 'actual_bytes': actual_bytes, 'capture_complete': complete,
                  'sample_rate_hz': rate, 'center_frequency_hz': center, 'format': 'cs8', 'receiver': receiver,
                  'capture_quality': quality, 'plc_traffic_state': 'not_confirmed_at_capture',
                  'setup': {'coupler_model': 'MICU300A-S', 'coupler_variant': '-S',
                            'sampling_geometry': 'whole_charging_cable_including_CP_and_PE_through_clamp',
                            'geometry_evidence': 'previous_user_report', 'limiter': 'VLM-33W-2W-S+',
                            'retained_attenuator': 'VAT-30A+', 'removed_attenuator': 'VAT-10A+'},
                  'console_file': console_path.name,
                  'command': ['hackrf_transfer', '-r', path.name, *command[3:]]}
        write_json_exclusive(path.with_suffix('.capture.json'), record)
        if actual_bytes > 0 and actual_bytes % 2 == 0:
            metadata = build_metadata(path, iq_format='cs8', sample_rate=rate, center_frequency=center,
                                      source='hardware', receiver=receiver,
                                      notes='Receive-only recheck; sequential subbands, not a simultaneous 2-30 MHz recording; traffic unconfirmed.')
            metadata.update({'capture_started_at_utc': started.isoformat(), 'capture_quality': quality,
                             'plc_traffic_state': record['plc_traffic_state']})
            write_json_exclusive(path.with_suffix('.metadata.json'), metadata)
        records.append(record)
        print(json.dumps({'iq_file': path.name, 'complete': complete, 'overruns': overruns, 'bytes': actual_bytes}), flush=True)
        if not complete:
            break
    manifest_path = ROOT / 'data/raw' / f'rf_recheck_{session}.json'
    write_json_exclusive(manifest_path, {'schema': 'plc-phy-lab.rf-recheck-inputs.v1', 'source': 'hardware', 'records': records})
    print(f'Manifest: {manifest_path}', flush=True)
    return 0 if len(records) == len(args.centers_mhz) and all(record['capture_complete'] for record in records) else 2


if __name__ == '__main__':
    raise SystemExit(main())
