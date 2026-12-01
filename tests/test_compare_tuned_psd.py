"""Tests for tuning comparisons: common RF masks, density and receiver identity."""
import unittest

import numpy as np

from tools.analyze_iq import welch_psd
from tools.compare_tuned_psd import matching_receiver_settings, spectral_summary


class TunedPSDTests(unittest.TestCase):
    def setUp(self):
        self.rate = 16_000_000
        self.nfft = 16384
        self.f = np.fft.fftshift(np.fft.fftfreq(self.nfft, 1 / self.rate))
        self.df = self.rate / self.nfft

    def test_flat_density_integrates_same_rf_band_for_both_centers(self):
        for center in (14_000_000, 15_000_000):
            result = spectral_summary(self.f, np.ones(len(self.f)) * 2e-9, center)
            self.assertAlmostEqual(result['full_digital_band_power_unit2'], .032)
            self.assertAlmostEqual(result['common_band_power_unit2'], .026)
            self.assertAlmostEqual(result['masked_common_band_power_unit2'], .024)
            self.assertEqual(result['masked_common_band_integrated_bandwidth_hz'], 12_000_000)

    def test_constant_receiver_bias_moves_rf_peak_with_tuning(self):
        # A constant complex value produces a baseband-zero line at any tuning.
        iq = np.full(4 * self.nfft, .2 + .1j, dtype=np.complex128)
        for center in (14_000_000, 15_000_000):
            f, p = welch_psd(iq, self.rate, self.nfft)
            result = spectral_summary(f, p, center)
            peak = result['feature_windows']['tuned_center']
            self.assertEqual(peak['maximum_bin_baseband_hz'], 0)
            self.assertEqual(peak['maximum_bin_rf_hz'], center)
            self.assertAlmostEqual(result['full_digital_band_power_unit2'], .05)
            self.assertAlmostEqual(result['masked_common_band_power_unit2'], 0)

    def test_fixed_rf_tone_shifts_baseband_and_preserves_power(self):
        time = np.arange(4 * self.nfft) / self.rate
        for center, bb in ((14_000_000, 2_000_000), (15_000_000, 1_000_000)):
            iq = .2 * np.exp(2j * np.pi * bb * time)
            f, p = welch_psd(iq, self.rate, self.nfft)
            result = spectral_summary(f, p, center)
            line = result['feature_windows']['rf_16mhz']
            self.assertEqual(line['maximum_bin_rf_hz'], 16_000_000)
            self.assertEqual(line['maximum_bin_baseband_hz'], bb)
            self.assertAlmostEqual(result['full_digital_band_power_unit2'], .04)
            self.assertAlmostEqual(line['fraction_of_full_digital_band_power'], 1)
            self.assertLess(result['masked_common_band_power_unit2'], 1e-20)

    def test_density_scale_changes_power_not_fractions(self):
        p = np.ones(len(self.f)) * 1e-10
        p[np.argmin(abs(self.f - 2_000_000))] += .1 / self.df
        before = p.copy()
        a = spectral_summary(self.f, p, 14_000_000)
        b = spectral_summary(self.f, p * 4, 14_000_000)
        self.assertAlmostEqual(b['full_digital_band_power_unit2'], 4 * a['full_digital_band_power_unit2'])
        self.assertEqual(a['feature_windows']['rf_16mhz']['fraction_of_full_digital_band_power'],
                         b['feature_windows']['rf_16mhz']['fraction_of_full_digital_band_power'])
        np.testing.assert_array_equal(p, before)

    def test_invalid_and_uncovered_spectra_rejected(self):
        for p in (np.zeros(len(self.f)), np.full(len(self.f), -1), np.full(len(self.f), np.nan)):
            with self.subTest(density=p[0]), self.assertRaises(ValueError):
                spectral_summary(self.f, p, 14_000_000)
        with self.assertRaises(ValueError):
            spectral_summary(self.f, np.ones(len(self.f)), 30_000_000)
        f = self.f.copy()
        f[123] += 10
        with self.assertRaises(ValueError):
            spectral_summary(f, np.ones(len(self.f)), 14_000_000)

    def test_receiver_setting_mismatch_and_missing_field_rejected(self):
        a = dict(sample_rate_hz=16_000_000, analog_bandwidth_hz=15_000_000,
                 if_gain_db=32, vga_gain_db=32, rf_amp=False, antenna_power=False, format='cs8')
        b = dict(a, center_frequency_hz=15_000_000)
        self.assertEqual(matching_receiver_settings(a, b), a)
        for changed in (dict(b, vga_gain_db=30), {k: v for k, v in b.items() if k != 'rf_amp'}):
            with self.assertRaises(ValueError):
                matching_receiver_settings(a, changed)


if __name__ == '__main__':
    unittest.main()
