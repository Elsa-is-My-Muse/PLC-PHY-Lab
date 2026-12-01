"""Build an isolated Windows receiver for the EXP-0012 RAW_IO comparison.

Requires Python 3.12+, zstandard, a 64-bit MinGW-w64 GCC, and an existing
hackrf_transfer.exe from the 2024.02.1 host tools. Does not install drivers
or firmware. Downloaded sources and the libusb package are SHA256 pinned.
"""
from __future__ import annotations
import argparse
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import urllib.request
import zipfile

SOURCES = {
    'hackrf.c': ('https://raw.githubusercontent.com/greatscottgadgets/hackrf/v2024.02.1/host/libhackrf/src/hackrf.c', 'c148fff21f4b3ccc668174c688d0640623f1fbddd1f63d98b4e41b407de9d5f4'),
    'hackrf.h': ('https://raw.githubusercontent.com/greatscottgadgets/hackrf/v2024.02.1/host/libhackrf/src/hackrf.h', '789ed07d071ae34e4298c78fa61856e7c9dc387b01a229162b971d3039a7d93d'),
    'libusb.conda': ('https://conda.anaconda.org/conda-forge/win-64/libusb-1.0.30-h6a83c73_1.conda', 'b6a4af4d521c5494b5deffdc846823bf3ee18b4d6cb0dd60b1ff5505f8ff6d13'),
}
KNOWN_TRANSFER_SHA256 = '3e82d8e25676fb1706e82ac3ffb55e69a7d214aefbc61ff3be6d09f2a847f53c'
PATCH_BODY = '''\t/* PLC-PHY-Lab: controlled WinUSB RX RAW_IO experiment. */
\tconst char* plc_raw_io = getenv("PLC_LAB_RAW_IO");
\tif (plc_raw_io == NULL ||
\t    (strcmp(plc_raw_io, "0") != 0 && strcmp(plc_raw_io, "1") != 0)) {
\t\tfprintf(stderr, "PLC_RAW_IO: explicit PLC_LAB_RAW_IO=0 or 1 required\\n");
\t\tfree(lib_device);
\t\tlibusb_release_interface(usb_device, 0);
\t\tlibusb_close(usb_device);
\t\treturn HACKRF_ERROR_INVALID_PARAM;
\t}
\tint plc_supported = libusb_endpoint_supports_raw_io(usb_device, RX_ENDPOINT_ADDRESS);
\tint plc_enable = plc_raw_io[0] == '1';
\tint plc_result = plc_supported == 1 ?
\t\tlibusb_endpoint_set_raw_io(usb_device, RX_ENDPOINT_ADDRESS, plc_enable) :
\t\tLIBUSB_ERROR_NOT_SUPPORTED;
\tfprintf(stderr, "PLC_RAW_IO: supported=%d requested=%d set_result=%d endpoint=0x%02x\\n",
\t\tplc_supported, plc_enable, plc_result, RX_ENDPOINT_ADDRESS);
\tif (plc_result != LIBUSB_SUCCESS) {
\t\tfree(lib_device);
\t\tlibusb_release_interface(usb_device, 0);
\t\tlibusb_close(usb_device);
\t\treturn HACKRF_ERROR_LIBUSB;
\t}
'''


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def checked_bytes(data, digest):
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError('Downloaded bytes do not match the pinned SHA256')
    return data


def patch_source(data, transfers):
    checked_bytes(data, SOURCES['hackrf.c'][1])
    if transfers not in (4, 32):
        raise ValueError('Only the two experimental queue sizes are supported')
    text = data.decode('utf-8')
    anchor = '\tlib_device->usb_device = usb_device;'
    if text.count(anchor) != 1 or text.count('#define TRANSFER_COUNT        4') != 1:
        raise ValueError('Unexpected upstream source layout')
    text = text.replace('#include <string.h>', '#include <string.h>\n#include <stdio.h>')
    text = text.replace(anchor, PATCH_BODY + '\n' + anchor)
    return text.replace('#define TRANSFER_COUNT        4', f'#define TRANSFER_COUNT        {transfers}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gcc', type=Path, required=True)
    parser.add_argument('--hackrf-transfer', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--transfers', type=int, choices=[4, 32], default=4)
    args = parser.parse_args()
    compiler = args.gcc.resolve()
    original_tool = args.hackrf_transfer.resolve()
    if sha256(original_tool) != KNOWN_TRANSFER_SHA256:
        parser.error('This experiment requires the recorded conda-forge 2024.02.1 hackrf_transfer.exe; a different build must be separately reviewed.')
    root = args.output_dir.resolve()
    root.mkdir(parents=True, exist_ok=False)
    sources = root / 'sources'
    sources.mkdir()
    for name, (url, digest) in SOURCES.items():
        with urllib.request.urlopen(url, timeout=30) as response:
            data = checked_bytes(response.read(), digest)
        (sources / name).write_bytes(data)
    import zstandard
    usb = root / 'libusb-package'
    usb.mkdir()
    with zipfile.ZipFile(sources / 'libusb.conda') as archive:
        for name in archive.namelist():
            if name.endswith('.tar.zst'):
                with zstandard.ZstdDecompressor().stream_reader(io.BytesIO(archive.read(name))) as reader:
                    with tarfile.open(fileobj=reader, mode='r|') as tar:
                        tar.extractall(usb, filter='data')
    patched = sources / 'hackrf-rawio.c'
    patched.write_text(patch_source((sources / 'hackrf.c').read_bytes(), args.transfers), encoding='utf-8', newline='\n')
    runtime = root / 'runtime'
    runtime.mkdir()
    command = [str(compiler), '-shared', '-O2', '-std=gnu11',
        '-DLIBRARY_VERSION="2024.02.1-plc-lab-rawio"', '-DLIBRARY_RELEASE="0.9"',
        '-Isources', '-Ilibusb-package/Library/include/libusb-1.0',
        'sources/hackrf-rawio.c', 'libusb-package/Library/lib/libusb-1.0.lib',
        '-lwinpthread', '-lm', '-o', 'runtime/hackrf-0.dll']
    result = subprocess.run(command, cwd=root, capture_output=True)
    (root / 'build.stdout.log').write_bytes(result.stdout)
    (root / 'build.stderr.log').write_bytes(result.stderr)
    result.check_returncode()
    shutil.copy2(original_tool, runtime / 'hackrf_transfer.exe')
    shutil.copy2(usb / 'Library/bin/libusb-1.0.dll', runtime / 'libusb-1.0.dll')
    for name in ('libwinpthread-1.dll', 'libgcc_s_seh-1.dll'):
        candidate = compiler.parent / name
        if candidate.exists():
            shutil.copy2(candidate, runtime / name)
    if not (runtime / 'libwinpthread-1.dll').is_file():
        raise FileNotFoundError('Compiler-matched libwinpthread-1.dll is required')
    license_dir = root / 'licenses'
    license_dir.mkdir()
    original = (sources / 'hackrf.c').read_text(encoding='utf-8')
    (license_dir / 'hackrf.txt').write_text(original[:original.index('*/') + 2] + '\n', encoding='utf-8', newline='\n')
    shutil.copy2(usb / 'info/licenses/COPYING', license_dir / 'libusb-LGPL-2.1.txt')
    manifest = {'schema': 'plc-phy-lab.rawio-runtime.v1', 'experimental': True,
        'upstream_hackrf_tag': 'v2024.02.1', 'libusb_version': '1.0.30',
        'transfer_count': args.transfers, 'transfer_buffer_bytes': 262144,
        'source_sha256': {name: digest for name, (_, digest) in SOURCES.items()},
        'source_urls': {name: url for name, (url, _) in SOURCES.items()},
        'patched_source_sha256': sha256(patched),
        'compiler_sha256': sha256(compiler),
        'compiler_version': subprocess.check_output([str(compiler), '--version'], text=True).splitlines()[0],
        'build_arguments': command[1:],
        'runtime_files': {p.name: sha256(p) for p in runtime.iterdir() if p.is_file()},
        'note': 'Locally built experiment, not an official HackRF binary distribution. No driver or firmware installation.'}
    (runtime / 'runtime.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8', newline='\n')
    print(json.dumps({'runtime_dir': str(runtime), 'transfer_count': args.transfers}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
