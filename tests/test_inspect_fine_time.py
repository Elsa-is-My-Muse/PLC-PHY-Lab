"""DSP normalization, short-burst sensitivity, and chunk-boundary invariance."""
from pathlib import Path
import tempfile
import unittest

import numpy as np
from scipy import signal

from tools.inspect_fine_time import scan, summarize, frame_region, feature_window_maxima, run


class ArrayStream:
    rate = 16_000_000
    metadata = {'center_frequency_hz': 14_000_000}

    def __init__(self, values):
        self.values = np.asarray(values, dtype=np.complex64)
        self.samples = len(self.values)
        self.maximum_read_samples = 0

    def read(self, start, stop):
        self.maximum_read_samples = max(self.maximum_read_samples, stop - start)
        return self.values[start:stop].copy()


class FineTimeTests(unittest.TestCase):
    def test_hann_density_integrates_to_known_complex_tone_power(self):
        n = np.arange(16384)
        result = scan(ArrayStream(.2 * np.exp(2j * np.pi * 3_000_000 / 16_000_000 * n)), 0, len(n))
        integrated = result['mean_psd'].sum() * 16_000_000 / 2048
        self.assertAlmostEqual(integrated, .04, places=7)
        self.assertTrue(np.allclose(result['powers'][:, 1], .04, atol=1e-8))
        self.assertEqual(result['bands'][1]['integrated_bandwidth_hz'], 12_000_000)
        self.assertTrue(np.allclose(result['powers'][:, 2:15].sum(axis=1), result['powers'][:, 1]))

    def test_chunk_boundaries_neither_drop_nor_duplicate_windows(self):
        rng = np.random.default_rng(4)
        values = .02 * (rng.normal(size=42005) + 1j * rng.normal(size=42005))
        a_stream = ArrayStream(values)
        a = scan(a_stream, 17, 42000, frames_per_chunk=3)
        b = scan(ArrayStream(values), 17, 42000, frames_per_chunk=256)
        np.testing.assert_array_equal(a['start_samples'], b['start_samples'])
        np.testing.assert_allclose(a['powers'], b['powers'], rtol=1e-12, atol=1e-15)
        np.testing.assert_allclose(a['mean_psd'], b['mean_psd'], rtol=1e-12, atol=1e-15)
        self.assertLessEqual(a_stream.maximum_read_samples, 2048 + 2 * 1024)
        self.assertLess(a['trailing_unanalyzed_samples'], 1024)

    def test_short_burst_can_be_diluted_by_two_ms_mean(self):
        rng = np.random.default_rng(810)
        count = 160_000
        values = .01 * (rng.normal(size=count) + 1j * rng.normal(size=count))
        # 32 us at 10x power, far shorter than the old 2 ms track.
        first, stop = 79_872, 80_384
        values[first:stop] *= np.sqrt(10)
        result = scan(ArrayStream(values), 0, count)
        masked = summarize(result)[1]
        self.assertGreater(masked['max_lift_over_own_median_db'], 3)
        # Independently evaluate the surrounding two-ms Welch interval.
        f, p = signal.welch(values[64_000:96_000], fs=16_000_000, window='hann',
            nperseg=2048, noverlap=1024, return_onesided=False, detrend=False, scaling='density')
        baseline = np.mean(np.abs(values[:32_000]) ** 2)
        self.assertLess(10 * np.log10(p.sum() * 16_000_000 / 2048 / baseline), 1)

    def test_chirp_maximum_stays_inside_its_block_frequency_sweep(self):
        rate = 16_000_000
        n = np.arange(480_000)
        start_hz, slope_hz_s = 650_000, 4_000_000
        t = n / rate
        values = .1 * np.exp(2j * np.pi * (start_hz * t + slope_hz_s * t ** 2 / 2))
        rows = feature_window_maxima(ArrayStream(values), 0, len(n))
        self.assertEqual(len(rows), 3)
        for row in rows:
            lower = 14_000_000 + start_hz + slope_hz_s * row['start_saved_sample'] / rate
            upper = 14_000_000 + start_hz + slope_hz_s * row['stop_saved_sample'] / rate
            self.assertGreaterEqual(row['maximum_bin_rf_hz'], lower - 2 * rate / 16384)
            self.assertLessEqual(row['maximum_bin_rf_hz'], upper + 2 * rate / 16384)
        self.assertGreater(rows[-1]['maximum_bin_rf_hz'], rows[0]['maximum_bin_rf_hz'])

    def test_regions_require_whole_windows_and_output_never_overwrites(self):
        result = scan(ArrayStream(np.full(8192, .1 + .1j)), 0, 8192)
        selected = frame_region(result, 0, (64, 192))
        np.testing.assert_array_equal(result['start_samples'][selected], [1024])
        with self.assertRaises(ValueError):
            frame_region(result, 0, (0, 10))
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(FileExistsError):
            run(Path('missing'), Path('missing'), Path('missing'), Path('missing'), Path(tmp))

    def test_rails_are_rejected_and_zero_energy_does_not_become_snr(self):
        with self.assertRaises(ValueError):
            scan(ArrayStream(np.ones(8192) * (-1 + .1j)), 0, 8192)
        zero = summarize(scan(ArrayStream(np.zeros(8192)), 0, 8192))[1]
        self.assertIsNone(zero['max_lift_over_own_median_db'])
        self.assertIsNone(zero['frames_above_own_median']['1db'])


if __name__ == '__main__':
    unittest.main()
