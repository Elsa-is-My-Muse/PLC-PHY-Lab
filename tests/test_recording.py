from __future__ import annotations
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from tools.decode_slac_stream import crc32_register, management_ethernet
from tools.record_stream import SegmentWriter, record
from tools.recover_text_iq import TextStdoutInverse


class ByteIntegrityTests(unittest.TestCase):
    def test_chunked_rotation_preserves_every_byte_and_hash(self):
        data = bytes(range(256))*5 + b"x"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            writer = SegmentWriter(root, 100, 1000)
            for i in range(0, len(data), 13):
                writer.write(data[i:i+13])
            writer.close()
            self.assertEqual(b"".join((root/r["file"]).read_bytes() for r in writer.records), data)
            self.assertEqual(writer.total, len(data))
            offset = 0
            for item in writer.records:
                piece = (root/item["file"]).read_bytes()
                self.assertEqual(item["stream_byte_start"], offset)
                self.assertEqual(item["sha256"], hashlib.sha256(piece).hexdigest())
                offset += len(piece)
            self.assertEqual(writer.records[-1]["trailing_incomplete_sample_bytes"], 1)

    def test_rotation_does_not_overwrite_existing_samples(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root/"segment-000000.cs8"
            target.write_bytes(b"original")
            writer = SegmentWriter(root, 10, 1000)
            with self.assertRaises(FileExistsError):
                writer.write(b"replacement")
            self.assertEqual(target.read_bytes(), b"original")

    def test_inverse_handles_all_values_and_chunk_boundaries(self):
        data = bytes(range(256))*3 + b"\r\n\r\r\n\n\r"
        expanded = data.replace(b"\n", b"\r\n")
        for size in [1, 2, 3, 17, 257, 4096]:
            with self.subTest(chunk=size):
                inverse = TextStdoutInverse()
                parts = [inverse.feed(expanded[i:i+size]) for i in range(0,len(expanded),size)]
                parts.append(inverse.feed(b"",final=True))
                self.assertEqual(b"".join(parts), data)
                self.assertEqual(inverse.removed, data.count(b"\n"))
                self.assertEqual(inverse.input_bytes, len(expanded))
                self.assertEqual(inverse.output_bytes, len(data))
                self.assertTrue(inverse.ambiguous_terminal_cr)

    def test_inverse_refuses_normal_binary_with_bare_lf(self):
        with self.assertRaises(ValueError):
            TextStdoutInverse().feed(bytes(range(256)), final=True)

    def test_inverse_does_not_remove_original_carriage_returns(self):
        original = b"\r\r\r\n\r\x00"
        self.assertEqual(TextStdoutInverse().feed(original.replace(b"\n",b"\r\n"),final=True),original)


class PHYBoundaryTests(unittest.TestCase):
    def test_crc32_non_reflected_published_check_value(self):
        # CRC-32/BZIP2 parameter check: poly=04C11DB7, init/xorout=FFFFFFFF.
        bits=[(byte>>shift)&1 for byte in b"123456789" for shift in range(7,-1,-1)]
        result=crc32_register(bits)
        self.assertEqual(int("".join(map(str,result)),2),0xFC891918)

    def test_management_export_respects_length_and_rejects_truncation(self):
        ethernet=bytes(12)+b"\x88\xe1\x01\x64\x60\x00\x00"+bytes(41)
        length=len(ethernet)+4
        header=(((length-1)<<2)|3).to_bytes(2,'little')
        data=bytes(4)+header+bytes(4)+ethernet+bytes(4)
        data=data.ljust(516,b"\xa5")+bytes(4)
        bits=[(byte>>shift)&1 for byte in data for shift in range(8)]
        self.assertEqual(management_ethernet(bits),ethernet)
        with self.assertRaises(ValueError):management_ethernet(bits[:-8])
        damaged=bytearray(data);damaged[4:6]=b"\xff\xff"
        bits=[(byte>>shift)&1 for byte in damaged for shift in range(8)]
        with self.assertRaises(ValueError):management_ethernet(bits)


class NativeRecorderTests(unittest.TestCase):
    def args(self, output):
        return SimpleNamespace(output_dir=output,hackrf_transfer=Path(sys.executable),seconds=1,
            sample_rate=1000,center_hz=14_000_000,bandwidth=800,if_gain=32,vga_gain=32,
            min_free_bytes=0,stop_on_overrun=False)

    def test_native_binary_file_and_finite_receive_command(self):
        original_popen = subprocess.Popen
        commands = []
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)/"capture"
            def fake_receiver(command, **kwargs):
                commands.append(command)
                self.assertNotIn("-t", command)
                path = command[command.index("-r")+1]
                self.assertNotEqual(path, "-")
                count = int(command[command.index("-n")+1])*2
                code = ("from pathlib import Path;import sys;"
                        "Path(sys.argv[1]).write_bytes((bytes(range(256))*100)[:int(sys.argv[2])]);"
                        "print('0 overruns, longest 0 bytes',file=sys.stderr)")
                return original_popen([sys.executable,"-c",code,path,str(count)],**kwargs)
            with mock.patch("tools.record_stream.subprocess.Popen", side_effect=fake_receiver):
                self.assertEqual(record(self.args(output)),0)
            self.assertEqual(len(commands),1)
            self.assertEqual((output/"stream.cs8").read_bytes(), (bytes(range(256))*100)[:2000])
            status = json.loads((output/"status.json").read_text())
            self.assertTrue(status["capture_complete"])
            self.assertFalse(status["sample_continuity_independently_verified"])
            self.assertEqual(status["overruns_reported"],0)
            self.assertEqual(status["bytes_received"],2000)

    def test_stop_file_ends_only_the_owned_receiver(self):
        original_popen = subprocess.Popen
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)/"capture"
            def fake_receiver(command, **kwargs):
                (output/"STOP").touch()
                return original_popen([sys.executable,"-c","import time;time.sleep(3)"],**kwargs)
            with mock.patch("tools.record_stream.subprocess.Popen", side_effect=fake_receiver):
                self.assertEqual(record(self.args(output)),2)
            status=json.loads((output/"status.json").read_text())
            self.assertFalse(status["running"])
            self.assertFalse(status["capture_complete"])
            self.assertEqual(status["stop_reason"],"user_stop_file")

if __name__ == "__main__":
    unittest.main()
