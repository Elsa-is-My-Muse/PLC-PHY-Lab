import unittest
import numpy as np
from tools.iq_notch import ComplexNotch, NotchedIQStream
from tools.find_slac_candidates import normalized_correlation


class NotchTests(unittest.TestCase):
    def test_rejects_invalid_frequencies(self):
        for values in [(0, 14e6, 16e6), (16e6, 14e6, float("nan")), (16e6, 14e6, 22e6)]:
            with self.subTest(values=values), self.assertRaises(ValueError):
                ComplexNotch(*values)

    def test_rejects_positive_tone_without_notching_negative_mirror(self):
        n = np.arange(20000)
        notch = ComplexNotch(16e6, 14e6, 16e6)
        positive = np.exp(2j*np.pi*2e6/16e6*n)
        negative = positive.conj()
        self.assertLess(np.max(abs(notch.apply(positive)[8192:])), 1e-6)
        self.assertGreater(np.mean(abs(notch.apply(negative)[8192:])**2), .99)

    def test_window_warmup_matches_full_filter_and_keeps_original(self):
        rng = np.random.default_rng(15)
        values = (rng.normal(size=20000)+1j*rng.normal(size=20000)).astype(np.complex64)
        original = values.copy()
        class Raw:
            rate, samples, metadata, parts = 16000000, len(values), {}, []
            def read(self, start, stop): return values[start:stop]
            def locate(self, sample): return "test.cs8", sample
        notch = ComplexNotch(16e6, 14e6, 16e6)
        stream = NotchedIQStream(Raw(), notch)
        np.testing.assert_allclose(stream.read(15000, 15500), notch.apply(values)[15000:15500], atol=1e-6)
        np.testing.assert_array_equal(values, original)
        self.assertEqual(stream.locate(15000), ("test.cs8", 15000))
        with self.assertRaises(ValueError): stream.read(-1, 50)

    def test_matched_template_recovers_known_burst_under_tone(self):
        rng = np.random.default_rng(4)
        template = (rng.normal(size=400)+1j*rng.normal(size=400)).astype(np.complex64)
        values = 20*np.exp(2j*np.pi*2e6/16e6*np.arange(20000))
        # Include a fixed noise floor so numerical roundoff is not normalized as a signal.
        values += .001*(rng.normal(size=20000)+1j*rng.normal(size=20000))
        values[12000:12400] += template
        notch = ComplexNotch(16e6, 14e6, 16e6)
        filtered = notch.apply(values)
        rho = normalized_correlation(filtered[10000:14000], notch.apply(template))
        self.assertEqual(10000+int(np.argmax(rho)), 12000)
        self.assertGreater(float(max(rho)), .99)


if __name__ == "__main__": unittest.main()
