"""Offline RF monitor checks; no Qt, USB device or external template needed."""
import ctypes as c
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import Mock, patch

import numpy as np

from tools import live_rf, live_rx
from tools.analyze_iq import welch_psd


def feed(callback, data):
    block = c.create_string_buffer(data)
    x = live_rx.Transfer(None, c.addressof(block), len(data), len(data), None, None)
    return callback(c.pointer(x))


class ReceiveTests(unittest.TestCase):
    def test_fragmented_callback_preserves_raw_iq_and_boundaries(self):
        sampler = live_rx.Sampler(16, 3, 10)
        data = bytes(range(96))
        for a, b in [(0, 4), (4, 16), (16, 38)]:
            self.assertEqual(feed(sampler.receive, data[a:b]), 0)
        index, raw, stamp = sampler.latest.get_nowait()
        self.assertEqual((index, raw, stamp), (0, data[6:26], ''))
        self.assertEqual(feed(sampler.receive, data[38:]), 0)
        self.assertEqual(sampler.latest.get_nowait(), (2, data[70:90], ''))
        self.assertTrue(sampler.latest.empty())
        self.assertEqual(feed(sampler.receive, b'x'), 1)
        self.assertTrue(sampler.error)

    @patch('tools.live_rx.load_library')
    def test_overrun_stops_and_closes_receiver(self, load):
        lib = Mock()
        load.return_value = lib
        for name in ('init', 'open', 'set_sample_rate', 'set_freq', 'set_amp_enable',
                     'set_antenna_enable', 'set_lna_gain', 'set_vga_gain', 'set_baseband_filter_bandwidth'):
            getattr(lib, 'hackrf_' + name).return_value = 0

        def status(_, ptr):
            c.cast(ptr, c.POINTER(live_rx.M0State)).contents.num_shortfalls = 1
            return 0

        lib.hackrf_start_rx.side_effect = lambda dev, cb, ctx: feed(cb, bytes(32))
        lib.hackrf_get_m0_state.side_effect = status
        with self.assertRaisesRegex(RuntimeError, 'USB'):
            next(live_rx.live_blocks(Event(), 16, 0, 16))
        self.assertEqual(lib.hackrf_set_amp_enable.call_args.args[1], 0)
        self.assertEqual(lib.hackrf_set_antenna_enable.call_args.args[1], 0)
        lib.hackrf_stop_rx.assert_called_once()
        lib.hackrf_close.assert_called_once()
        lib.hackrf_exit.assert_called_once()

    @patch('tools.live_rx.load_library')
    def test_missing_device_never_starts_reception(self, load):
        lib = load.return_value
        lib.hackrf_init.return_value = 0
        lib.hackrf_open.return_value = -5
        with self.assertRaisesRegex(RuntimeError, 'HackRF'):
            next(live_rx.live_blocks(Event(), 16, 1, 10))
        lib.hackrf_start_rx.assert_not_called()
        lib.hackrf_exit.assert_called_once()


class MeasurementTests(unittest.TestCase):
    def test_tone_has_psd_but_no_ratio_or_offset(self):
        raw = np.tile(np.array([30, 0, 0, 30, -30, 0, 0, -30], dtype=np.int8), live_rf.WIDTH // 4)
        block = live_rf.IQBlock(raw)
        _, reference = welch_psd(block.read(0, 2048), live_rf.RATE, 2048)
        result = live_rf.analyze(raw, None)
        peak = np.argmax(result['psd'])
        self.assertEqual(live_rf.SPECTRUM[live_rf.DISPLAY][peak], 18e6)
        self.assertAlmostEqual(result['psd'][peak], 10*np.log10(reference.max()), delta=.001)
        self.assertIsNone(result['ratio_db'])
        self.assertIsNone(result['offset_hz'])

    def test_zero_clipped_and_short_iq_do_not_make_readings(self):
        data = bytearray(live_rf.WIDTH * 2)
        for code in (0, 127, 128):
            data[0] = code
            self.assertEqual(set(live_rf.analyze(data, None)), {'reason'})
        with self.assertRaises(ValueError):
            live_rf.analyze(data[:-2], None)

    @patch('tools.live_rf.audit_session')
    def test_replay_rejects_missing_or_bad_transport_statistics(self, audit):
        for count in (1, None):
            audit.return_value = {'capture_complete_reported': True, 'receiver_return_code': 0,
                                  'overruns_reported': count, 'overrun_statistic_present': count is not None}
            with self.assertRaisesRegex(ValueError, 'USB'):
                live_rf.check_replay(Path('not-read'))
