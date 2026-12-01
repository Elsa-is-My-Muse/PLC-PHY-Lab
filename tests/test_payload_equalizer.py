"""Independent synthetic constellation checks for blind affine phase fitting."""
import unittest
import numpy as np
from tools.payload_equalizer import qpsk_affine_phase


class PayloadEqualizerTests(unittest.TestCase):
    def test_unknown_bits_known_frequency_phase_gradient(self):
        rng = np.random.default_rng(1221)
        tones = np.arange(350, 800)
        reference = 573.44
        for delay in (-2.7, -0.8, 0.0, 0.9, 2.5):
            bits = rng.integers(0, 2, (len(tones), 2))
            symbols = (2*bits[:,0]-1 + 1j*(2*bits[:,1]-1))/np.sqrt(2)
            expected_phase = 0.21
            corruption = expected_phase+2*np.pi*(tones-reference)*delay/3072
            received = symbols*np.exp(1j*corruption)
            fit = qpsk_affine_phase(received, np.ones(len(tones)), tones, reference)
            self.assertAlmostEqual(fit['delay_samples_at_75mhz'], delay, places=5)
            self.assertAlmostEqual(fit['phase_radians'], expected_phase, places=5)
            self.assertGreater(fit['coherence'], 0.999999)
            self.assertFalse(fit['bound_fallback'])

    def test_phase_branch_tracks_previous_and_ignores_erased_tones(self):
        tones = np.arange(350, 800)
        phase = 1.15
        delay = 0.6
        x = (1+1j)*np.exp(1j*(phase+2*np.pi*(tones-570)*delay/3072))
        weights = np.ones(len(x))
        x[:12] = complex(float('nan'), 0)
        weights[20:80] = 0
        fit = qpsk_affine_phase(x, weights, tones, 570, previous=1.0)
        self.assertAlmostEqual(fit['phase_radians'], phase, places=5)
        self.assertAlmostEqual(fit['delay_samples_at_75mhz'], delay, places=5)

    def test_outside_bound_falls_back_to_common_phase(self):
        tones = np.arange(400, 700)
        x = (1+1j)*np.exp(1j*2*np.pi*(tones-550)*5/3072)
        fit = qpsk_affine_phase(x, np.ones(len(x)), tones, 550)
        self.assertTrue(fit['bound_fallback'])
        self.assertEqual(fit['delay_samples_at_75mhz'], 0)

    def test_bad_or_insufficient_data_rejected(self):
        for x,w,k in [(np.ones(7),np.ones(7),np.arange(7)*8),
                      (np.ones(20),np.zeros(20),np.arange(20)*8),
                      (np.ones(20),np.ones(20),np.arange(20)),
                      (np.ones(20),np.ones(19),np.arange(20)*8)]:
            with self.assertRaises(ValueError):
                qpsk_affine_phase(x,w,k,500)


if __name__ == '__main__':
    unittest.main()
