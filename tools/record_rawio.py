"""Use a verified, isolated RAW_IO receiver with the bounded native recorder.

The mode must be explicitly confirmed in the receiver log. This confirms the
host API setting only, not absence of sample loss or successful RF decoding.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from tools import record_stream


def verify_runtime(directory):
    directory = Path(directory).resolve()
    manifest = json.loads((directory / 'runtime.json').read_text(encoding='utf-8'))
    if manifest.get('schema') != 'plc-phy-lab.rawio-runtime.v1':
        raise ValueError('Unknown experimental receiver manifest')
    files = manifest['runtime_files']
    for required in ('hackrf_transfer.exe', 'hackrf-0.dll', 'libusb-1.0.dll', 'libwinpthread-1.dll'):
        if required not in files:
            raise ValueError(f'Missing runtime identity: {required}')
    for name, digest in files.items():
        if Path(name).name != name or '/' in name or '\\' in name or ':' in name:
            raise ValueError('Runtime manifest must only contain local filenames')
        path = directory / name
        if path.resolve().parent != directory or not path.is_file():
            raise ValueError('Runtime file escapes the selected directory or is missing')
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f'Runtime file hash mismatch: {name}')
    return manifest


def mode_confirmed(log, requested):
    values = re.findall(rb'PLC_RAW_IO: supported=(-?\d+) requested=(\d+) set_result=(-?\d+) endpoint=0x([0-9a-fA-F]+)', log)
    return len(values) == 1 and tuple(int(v, 16 if i == 3 else 10) for i, v in enumerate(values[0])) == (1, requested, 0, 0x81)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--runtime-dir', type=Path, required=True)
    parser.add_argument('--mode', choices=['on', 'off'], default='on')
    parser.add_argument('--output-dir', type=Path, required=True)
    args, forwarded = parser.parse_known_args(argv)
    allowed = {'--seconds', '--sample-rate', '--center-hz', '--bandwidth',
               '--if-gain', '--vga-gain', '--min-free-bytes', '--stop-on-overrun'}
    if any(token.startswith('--') and token.split('=', 1)[0] not in allowed for token in forwarded):
        parser.error('Only bounded recorder options may be forwarded; use full option names')
    runtime = args.runtime_dir.resolve()
    manifest = verify_runtime(runtime)
    destination = args.output_dir.resolve()
    if destination.exists():
        raise FileExistsError(destination)
    requested = int(args.mode == 'on')
    old_environment = os.environ.get('PLC_LAB_RAW_IO')
    old_argv = sys.argv
    try:
        os.environ['PLC_LAB_RAW_IO'] = str(requested)
        sys.argv = ['record_stream', '--hackrf-transfer', str(runtime / 'hackrf_transfer.exe'),
                    '--output-dir', str(destination), *forwarded]
        result = record_stream.main()
    finally:
        sys.argv = old_argv
        if old_environment is None:
            os.environ.pop('PLC_LAB_RAW_IO', None)
        else:
            os.environ['PLC_LAB_RAW_IO'] = old_environment
    log = (destination / 'receiver.local.log').read_bytes()
    confirmed = mode_confirmed(log, requested)
    report = {'schema': 'plc-phy-lab.rawio-capture-configuration.v1',
        'requested_mode': args.mode, 'setting_confirmed_in_receiver_log': confirmed,
        'receiver_log_sha256': hashlib.sha256(log).hexdigest(),
        'runtime': manifest, 'recorder_return_code': result,
        'sample_continuity_independently_verified': False}
    record_stream.atomic_json(destination / 'rawio-configuration.json', report)
    if not confirmed:
        print('RAW_IO setting was not confirmed by the receiver log.', file=sys.stderr)
        return 2
    return result


if __name__ == '__main__':
    raise SystemExit(main())
