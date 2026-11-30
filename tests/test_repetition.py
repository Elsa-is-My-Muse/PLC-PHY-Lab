from __future__ import annotations

import unittest
import numpy as np
from tools.repetition import lag_scan, sliding_correlation


class RepetitionTests(unittest.TestCase):
    def test_matches_independent_direct_inner_products_and_includes_last_window(self):
        rng = np.random.default_rng(9841)
        z = rng.normal(size=991) + 1j * rng.normal(size=991)
        c = sliding_correlation(z, 64, 128)
        self.assertEqual(len(c), len(z) - 64 - 128 + 1)
        for start in (0, 37, len(c) - 1):
            a, b = z[start:start + 128], z[start + 64:start + 192]
            direct = np.vdot(a, b) / np.sqrt(np.vdot(a, a).real * np.vdot(b, b).real)
            np.testing.assert_allclose(c[start], direct, atol=1e-12)
            np.testing.assert_allclose(abs(c[start]), lag_scan(z, start, np.array([64]), 128)[0], atol=1e-12)

    def test_rotating_repetition_survives_arbitrary_gain_and_phase(self):
        rng = np.random.default_rng(83)
        period = rng.normal(size=64) + 1j * rng.normal(size=64)
        z = np.tile(period, 12) * np.exp(1j * 0.017 * np.arange(768))
        c = sliding_correlation(z, 64, 128)
        np.testing.assert_allclose(c, np.exp(1j * 0.017 * 64), atol=1e-12)
        np.testing.assert_allclose(sliding_correlation(z * (0.003 - 0.002j), 64, 128), c, atol=1e-12)

    def test_tone_is_correlated_at_all_lags_not_a_protocol_identifier(self):
        z = np.exp(2j * np.pi * 0.0713 * np.arange(2048))
        lags = np.arange(50, 79)
        np.testing.assert_allclose(lag_scan(z, 100, lags, 128), 1, atol=1e-12)

    def test_noise_and_invalid_or_zero_energy_inputs(self):
        rng = np.random.default_rng(2269)
        z = rng.normal(size=10000) + 1j * rng.normal(size=10000)
        self.assertLess(float(np.max(abs(sliding_correlation(z, 64, 128)))), 0.5)
        np.testing.assert_array_equal(sliding_correlation(np.zeros(512), 64, 128), 0)
        for value, lag, width in ((np.ones(32), 64, 128), (z, 0, 128), (z, 64, 1),
                                  (np.array([1, np.nan, 2, 3]), 1, 2), (z, 1.5, 128)):
            with self.subTest(lag=lag, width=width), self.assertRaises(ValueError):
                sliding_correlation(value, lag, width)
        with self.assertRaises(ValueError):
            lag_scan(z, len(z) - 64, np.array([64]), 128)


if __name__ == "__main__":
    unittest.main()