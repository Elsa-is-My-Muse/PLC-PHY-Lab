"""Small known vectors verify scientific capture audit and integrity gates."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from tools.audit_native_capture import audit_session


class NativeAuditTests(unittest.TestCase):
    def create_capture(self, root, data, log=b""):
        metadata = {"transport": "native_binary_file", "sample_rate_hz": 2,
            "created_at_utc": "2026-12-01T00:00:00Z", "center_frequency_hz": 14_000_000,
            "analog_bandwidth_hz": 8_000_000, "if_gain_db": 32, "vga_gain_db": 32,
            "rf_amp": False, "antenna_power": False, "planned_duration_seconds": 2}
        status = {"running": False, "bytes_received": len(data), "overruns_reported": None,
            "longest_overrun_bytes": None, "capture_complete": True,
            "receiver_return_code": 0, "stop_reason": "requested_samples_complete"}
        info = {"byte_count": len(data), "sample_count": len(data)//2,
            "sha256": hashlib.sha256(data).hexdigest(), "closed_host_utc": "2026-12-01T00:00:02Z"}
        for name, value in [("session", metadata), ("status", status), ("stream", info)]:
            (root / (name + ".json")).write_text(json.dumps(value), encoding="utf-8")
        (root / "stream.cs8").write_bytes(data)
        (root / "receiver.local.log").write_bytes(log)

    def test_known_rails_power_and_missing_statistics(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            self.create_capture(root, bytes([0, 0, 128, 127, 64, 192, 0, 0]))
            result = audit_session(root)
            self.assertEqual(result["total_rail_component_count"], 2)
            self.assertEqual(result["rail_component_fraction"], 0.25)
            self.assertEqual(result["per_second"][0]["first_rail_sample"], 1)
            self.assertAlmostEqual(result["per_second"][0]["mean_complex_power_fs"], (128**2+127**2)/(2*128**2))
            self.assertAlmostEqual(result["per_second"][1]["mean_complex_power_fs"], 0.25)
            self.assertIsNone(result["overruns_reported"])
            self.assertFalse(result["sample_continuity_verified"])

    def test_same_length_tampering_is_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            self.create_capture(root, bytes(8))
            (root / "stream.cs8").write_bytes(bytes([1]) + bytes(7))
            with self.assertRaisesRegex(ValueError, "SHA256"):
                audit_session(root)

    def test_unreported_overrun_is_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            self.create_capture(root, bytes(8), b"2 overruns, longest 16 bytes\n")
            with self.assertRaisesRegex(ValueError, "overrun log"):
                audit_session(root)

    def test_zero_power_is_json_serializable_without_infinity(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            self.create_capture(root, bytes(8))
            result = audit_session(root)
            self.assertIsNone(result["per_second"][0]["rms_complex_dbfs"])
            json.dumps(result, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
