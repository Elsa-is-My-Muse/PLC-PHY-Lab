from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from tools.common import build_metadata, write_json_exclusive
from tools.estimate_snr import estimate_band_snr, interval_bounds, read_interval

ROOT = Path(__file__).resolve().parents[1]


class BandSNRTests(unittest.TestCase):
    def setUp(self):
        self.rate = 1_024_000
        self.center = 10_000_000
        self.count = 131_072
        rng = np.random.default_rng(451)
        self.noise = (rng.normal(size=self.count) + 1j * rng.normal(size=self.count)) / np.sqrt(2)
        burst_noise = (rng.normal(size=self.count) + 1j * rng.normal(size=self.count)) / np.sqrt(2)
        self.tone = np.exp(2j * np.pi * 128_000 * np.arange(self.count) / self.rate)
        self.burst = 2 * self.tone + burst_noise
        self.band = (self.center - self.rate / 2, self.center + self.rate / 2)

    def test_known_snr_subtracts_noise_from_total_power(self):
        result = estimate_band_snr(self.burst, self.noise, self.rate, self.center, self.band, exclude_center_hz=0)
        self.assertEqual(result["status"], "estimated")
        self.assertAlmostEqual(result["snr_db"], 10 * np.log10(4), delta=0.12)
        self.assertAlmostEqual(result["on_to_noise_db"], 10 * np.log10(5), delta=0.12)

    def test_band_integration_rejects_out_of_band_interference(self):
        other_tone = 20 * np.exp(-2j * np.pi * 256_000 * np.arange(self.count) / self.rate)
        result = estimate_band_snr(self.burst + other_tone, self.noise, self.rate, self.center,
                                   (self.center + 100_000, self.center + 160_000), exclude_center_hz=0)
        expected_noise = result["integrated_bandwidth_hz"] / self.rate
        self.assertAlmostEqual(result["snr_db"], 10 * np.log10(4 / expected_noise), delta=0.3)

    def test_dc_exclusion_removes_receiver_center_spike(self):
        result = estimate_band_snr(self.burst + 20, self.noise + 20, self.rate, self.center,
                                   self.band, exclude_center_hz=25_000)
        expected_noise = result["integrated_bandwidth_hz"] / self.rate
        self.assertAlmostEqual(result["snr_db"], 10 * np.log10(4 / expected_noise), delta=0.15)

    def test_negative_snr_is_valid_when_excess_power_is_positive(self):
        noise = np.ones(8192, dtype=complex)
        on = noise + np.sqrt(0.1) * np.exp(2j * np.pi * np.arange(8192) / 8)
        result = estimate_band_snr(on, noise, self.rate, self.center, self.band, exclude_center_hz=0)
        self.assertAlmostEqual(result["snr_db"], -10, places=5)

    def test_zero_noise_and_nonpositive_excess_are_inconclusive(self):
        for noise in (np.zeros_like(self.noise), self.burst):
            result = estimate_band_snr(self.burst, noise, self.rate, self.center, self.band)
            self.assertEqual(result["status"], "inconclusive")
            self.assertIsNone(result["snr_db"])
            json.dumps(result, allow_nan=False)

    def test_invalid_band_short_intervals_and_empty_mask_are_rejected(self):
        for band, nfft, exclusion in ((self.band, self.count * 2, 0),
                                      ((self.center, self.center + self.rate), 4096, 0),
                                      ((self.center - 1000, self.center + 1000), 4096, 2000)):
            with self.subTest(band=band, nfft=nfft, exclusion=exclusion), self.assertRaises(ValueError):
                estimate_band_snr(self.burst, self.noise, self.rate, self.center, band, nfft, exclusion)

    def test_interval_bounds_reject_outside_file_and_nonfinite_times(self):
        self.assertEqual(interval_bounds([1, 3], 1000, 10), (1, 3))
        for interval in ([-1, 1], [3, 2], [0, 11], [0, float("nan")]):
            with self.subTest(interval=interval), self.assertRaises(ValueError):
                interval_bounds(interval, 1000, 10)

    def test_cs8_interval_keeps_iq_order_and_applies_sample_offset(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "capture.cs8"
            path.write_bytes(np.array([1, 2, -128, 64, 32, -64, 3, 4], dtype=np.int8).tobytes())
            np.testing.assert_array_equal(read_interval(path, "cs8", 1, 3, 2), [-1 + 0.5j, 0.25 - 0.5j])
            with self.assertRaises(ValueError):
                read_interval(path, "cs8", 0, 4, 2)

    def test_cli_preserves_source_validates_intervals_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            iq = directory / "burst.cf32"
            iq.write_bytes(np.r_[self.noise, self.burst].astype("<c8").tobytes())
            metadata_path = directory / "burst.metadata.json"
            write_json_exclusive(metadata_path, build_metadata(iq, iq_format="cf32_le", sample_rate=self.rate,
                                                               center_frequency=self.center, source="synthetic"))
            output = directory / "snr.json"
            command = [sys.executable, "-m", "tools.estimate_snr", str(iq), "--metadata", str(metadata_path),
                       "--noise-ms", "0", "128", "--signal-ms", "128", "256", "--band-mhz", "9.488", "10.512",
                       "--exclude-center-khz", "0", "--verify-hash", "--output", str(output)]
            result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            summary = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(summary["source"], "synthetic")
            self.assertTrue(summary["input_hash_verified"])
            self.assertAlmostEqual(summary["snr_db"], 10 * np.log10(4), delta=0.12)
            repeated = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=30)
            self.assertNotEqual(repeated.returncode, 0)
            unchanged = output.read_bytes()
            overlapping = command.copy()
            overlapping[overlapping.index("--signal-ms") + 1] = "100"
            invalid = subprocess.run(overlapping, cwd=ROOT, text=True, capture_output=True, timeout=30)
            self.assertNotEqual(invalid.returncode, 0)
            self.assertIn("overlap", invalid.stderr)
            self.assertEqual(output.read_bytes(), unchanged)
