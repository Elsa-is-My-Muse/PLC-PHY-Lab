"""Offline synthetic fixtures, not recordings or interoperable PLC packets."""
import copy
from types import SimpleNamespace
import unittest

import numpy as np
from scipy import signal

from tools import ofdm_offset as ofdm


def synthetic_iq(hz, seed=1234):
    rng = np.random.default_rng(seed)

    def symbol(n):
        tones = np.fft.fftfreq(n, 1 / 75e6)
        active = (tones > 8e6) & (tones < 21e6)
        return np.fft.ifft(active * 1j ** rng.integers(0, 4, n)) * n / np.sqrt(active.sum())

    waveform = np.zeros(76800, dtype=complex)
    start = 4800 + 192
    waveform[start:start+3456] = np.tile(symbol(384), 9)
    pos = start + 6348
    for guard in [1374, 567, 567] + [417] * 8:
        x = symbol(3072)
        waveform[pos:pos+guard+3072] = np.r_[x[-guard:], x]
        pos += guard + 3072
    baseband = waveform * np.exp(2j * np.pi * (hz - 14e6) * np.arange(len(waveform)) / 75e6)
    iq = signal.resample_poly(baseband, 16, 75)
    noise = rng.normal(size=len(iq)) + 1j * rng.normal(size=len(iq))
    spur = 10 * np.exp(2j * np.pi * 2e6 * np.arange(len(iq)) / 16e6)
    return (iq + .05 * noise + spur) / 20


class OffsetTests(unittest.TestCase):
    def test_end_to_end_sign_zero_and_masked_spur(self):
        for offset in (-320, 0, 290):
            with self.subTest(offset=offset):
                result = ofdm.inspect_block(synthetic_iq(offset))
                self.assertIsNone(result['reason'])
                self.assertAlmostEqual(result['diagnostic_hz'], offset, delta=12)

    def test_slope_and_intercept_are_separate(self):
        rng = np.random.default_rng(20261212)
        q = 1j ** rng.integers(0, 4, (8, len(ofdm.X_MHZ)))
        t = np.arange(8)[:, None] * 3489 / 75e6
        for intercept, slope in ((240, -27), (-330, 5), (0, 22)):
            bins = q * np.exp(2j * np.pi * t * (intercept + ofdm.X_MHZ * slope))
            for lag in (1, 3, 5):
                fit = ofdm.phase_fit(bins, lag)
                self.assertAlmostEqual(fit['hz'], intercept, places=5)
                self.assertEqual(fit['slope_hz_per_mhz'], slope)

    def test_out_of_range_offsets_and_tones_are_not_valid_results(self):
        t = np.arange(ofdm.SIZE) / 16e6
        rng = np.random.default_rng(87)
        inputs = [synthetic_iq(950), synthetic_iq(-1100), synthetic_iq(5660),
                  np.zeros(ofdm.SIZE), rng.normal(size=ofdm.SIZE)]
        for tone in (0, 2e6, 1.79e6, -3.4e6):
            inputs.append(np.exp(2j * np.pi * tone * t))
        for x in inputs:
            self.assertIsNone(ofdm.inspect_block(x)['diagnostic_hz'])
        for invalid in (np.zeros(100), np.full(ofdm.SIZE, np.nan)):
            with self.assertRaises(ValueError):
                ofdm.inspect_block(invalid)

    def test_sparse_or_contaminated_burst_set_is_withheld(self):
        on = ofdm.inspect_block(synthetic_iq(180))
        probe = {'candidate_hz': on['diagnostic_hz'], 'on': on, 'control_hz': [None, None]}
        good = {'ratio_db': 5, 'offset': probe}
        no = {'ratio_db': None, 'offset': None}
        self.assertIsNone(ofdm.summarize([no])['relative_at_14mhz_hz'])
        self.assertIsNone(ofdm.summarize([good] * 7)['relative_at_14mhz_hz'])
        accepted = ofdm.summarize([good] * 8)
        self.assertAlmostEqual(accepted['relative_at_14mhz_hz'], 180, delta=12)
        self.assertIsNone(accepted['absolute_device_hz'])
        self.assertIsNone(accepted['modem_snr_db'])
        contaminated = copy.deepcopy(good)
        contaminated['offset']['control_hz'][0] = 182
        rows = [good] * 10 + [contaminated]
        self.assertIsNone(ofdm.summarize(rows)['relative_at_14mhz_hz'])

    def test_background_event_vetoes_even_a_good_fit(self):
        block = synthetic_iq(-210)
        anchor = 32000
        data = np.zeros(80000, dtype=complex)
        stream = SimpleNamespace(rate=ofdm.RATE, metadata={'center_frequency_hz': ofdm.CENTER},
                                 read=lambda start, stop: data[start:stop])
        start = anchor - ofdm.LEFT
        data[start:start+len(block)] = block
        clean = ofdm.inspect_event(stream, anchor)
        self.assertAlmostEqual(clean['candidate_hz'], -210, delta=12)
        after = start + 22400
        data[after:after+len(block)] = block
        contaminated = ofdm.inspect_event(stream, anchor)
        self.assertIsNone(contaminated['candidate_hz'])
        self.assertEqual(contaminated['reason'], 'control_passed')
        stream.rate = 20_000_000
        with self.assertRaises(ValueError):
            ofdm.inspect_event(stream, anchor)
