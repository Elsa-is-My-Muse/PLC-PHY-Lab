from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from tools.prepare_rawio_receiver import checked_bytes
from tools.record_rawio import main, mode_confirmed, verify_runtime


class RawIoReceiverTests(unittest.TestCase):
    def runtime(self, root):
        directory = root / 'runtime'
        directory.mkdir()
        files = {}
        for name in ('hackrf_transfer.exe', 'hackrf-0.dll', 'libusb-1.0.dll', 'libwinpthread-1.dll'):
            data = ('test-only-' + name).encode()
            (directory / name).write_bytes(data)
            files[name] = hashlib.sha256(data).hexdigest()
        manifest = {'schema': 'plc-phy-lab.rawio-runtime.v1', 'runtime_files': files}
        (directory / 'runtime.json').write_text(json.dumps(manifest), encoding='utf-8')
        return directory

    def test_download_bytes_must_match_pin(self):
        expected = hashlib.sha256(b'expected source').hexdigest()
        self.assertEqual(checked_bytes(b'expected source', expected), b'expected source')
        with self.assertRaises(ValueError):
            checked_bytes(b'changed source', expected)

    def test_runtime_refuses_modified_library_and_escape(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime = self.runtime(root)
            manifest = verify_runtime(runtime)
            (runtime / 'hackrf-0.dll').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                verify_runtime(runtime)
            manifest['runtime_files']['../outside.dll'] = '0' * 64
            manifest['runtime_files']['hackrf-0.dll'] = hashlib.sha256(b'changed').hexdigest()
            (runtime / 'runtime.json').write_text(json.dumps(manifest), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'local filenames'):
                verify_runtime(runtime)

    def test_setting_requires_one_successful_matching_endpoint(self):
        valid = b'PLC_RAW_IO: supported=1 requested=1 set_result=0 endpoint=0x81\n'
        self.assertTrue(mode_confirmed(valid, 1))
        for log in (b'', valid + valid, valid.replace(b'requested=1', b'requested=0'),
                    valid.replace(b'set_result=0', b'set_result=-12'),
                    valid.replace(b'0x81', b'0x02')):
            self.assertFalse(mode_confirmed(log, 1))

    def test_environment_is_restored_when_recorder_raises(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime = self.runtime(root)
            old_argv = sys.argv
            with mock.patch.dict(os.environ, {'PLC_LAB_RAW_IO': 'original'}):
                with mock.patch('tools.record_rawio.record_stream.main', side_effect=RuntimeError('failure')):
                    with self.assertRaisesRegex(RuntimeError, 'failure'):
                        main(['--runtime-dir', str(runtime), '--output-dir', str(root/'capture')])
                self.assertEqual(os.environ['PLC_LAB_RAW_IO'], 'original')
                self.assertIs(sys.argv, old_argv)

    def test_missing_setting_is_not_success_even_with_completed_recorder(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime = self.runtime(root)
            output = root / 'capture'
            def fake_recorder():
                output.mkdir()
                (output / 'receiver.local.log').write_bytes(b'0 overruns, longest 0 bytes\n')
                return 0
            with mock.patch('tools.record_rawio.record_stream.main', side_effect=fake_recorder):
                self.assertEqual(main(['--runtime-dir', str(runtime), '--output-dir', str(output)]), 2)
            report = json.loads((output / 'rawio-configuration.json').read_text(encoding='utf-8'))
            self.assertFalse(report['setting_confirmed_in_receiver_log'])
            self.assertFalse(report['sample_continuity_independently_verified'])


if __name__ == '__main__':
    unittest.main()
