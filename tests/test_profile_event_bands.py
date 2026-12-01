"""Checks for band-specific rejection, signed weak signals and source safeguards."""
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from tools.profile_event_bands import analyze_session, analyze_windows, ratio_db, summarize


class EventBandTests(unittest.TestCase):
    def setUp(self):
        self.profile = {
            'band_hz': [7_000_000, 21_000_000],
            'excluded_bands_hz': [[13_875_000, 14_125_000], [15_875_000, 16_125_000]],
            'max_background_difference_db': 1.0,
            'max_background_subband_difference_db': 3.0,
            'nfft_sensitivity': [512, 1024, 2048],
        }
        rng = np.random.default_rng(1631)
        self.noise = .01*(rng.normal(size=32768) + 1j*rng.normal(size=32768))

    def test_negative_db_and_nonpositive_excess(self):
        self.assertAlmostEqual(ratio_db(1.5, 1), -3.01029995664)
        for on, bg in [(0, 0), (1, 1), (.5, 1)]:
            self.assertIsNone(ratio_db(on, bg))

    def test_weak_flat_signal_and_actual_selected_bandwidths(self):
        result, _, _ = analyze_windows(
            {'on': np.sqrt(1.5)*self.noise, 'before': self.noise, 'after': self.noise},
            16_000_000, 14_000_000, self.profile)
        common = result['masks']['common_12mhz']
        self.assertEqual(common['integrated_bandwidth_hz'], 12_000_000)
        self.assertAlmostEqual(common['conditional_signal_to_background_db'], -3.01029995664)
        # These subbands retain different bandwidths after the same exclusions.
        by_name = {b['label_mhz']: b['metric'] for b in result['subbands']}
        self.assertEqual(by_name['13-14']['integrated_bandwidth_hz'], 625000)
        self.assertEqual(by_name['14-15']['integrated_bandwidth_hz'], 750000)
        for band in result['subbands']:
            self.assertAlmostEqual(band['metric']['conditional_signal_to_background_db'], -3.01029995664)
        for key in ('on_power_unit_squared', 'before_power_unit_squared', 'after_power_unit_squared'):
            self.assertAlmostEqual(sum(b['metric'][key] for b in result['subbands']), common[key])
        summary = summarize([dict(id='synthetic', **result)])
        self.assertEqual(summary['subband_cells_rejected'], 0)
        self.assertIsNone(summary['modem_snr_db'])

    def test_local_background_drift_can_fail_when_whole_band_passes(self):
        t = np.arange(len(self.noise))/16_000_000
        after = self.noise + .003*np.exp(2j*np.pi*(9_500_000-14_000_000)*t)
        result, _, _ = analyze_windows(
            {'on': 2*self.noise, 'before': self.noise, 'after': after},
            16_000_000, 14_000_000, self.profile)
        self.assertEqual(result['masks']['common_12mhz']['status'], 'conditional_estimate')
        affected = next(b['metric'] for b in result['subbands'] if b['label_mhz'] == '9-10')
        self.assertEqual(affected['status'], 'rejected')
        self.assertIn('background_total_changed', affected['rejection_reasons'])
        self.assertIsNone(affected['conditional_signal_to_background_db'])

    def test_existing_output_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            marker = output/'untouched.txt'
            marker.write_text('existing result')
            with self.assertRaises(FileExistsError):
                analyze_session(Path('unused'), Path('unused'), output)
            self.assertEqual(marker.read_text(), 'existing result')

    def test_changed_source_is_rejected_before_event_positions_are_used(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            session = root/'capture'
            session.mkdir()
            (session/'stream.cs8').write_bytes(b'\x01\x02'*64)
            (session/'session.json').write_text(json.dumps({
                'sample_rate_hz': 16_000_000, 'center_frequency_hz': 14_000_000,
                'format': 'cs8'}))
            (session/'stream.json').write_text(json.dumps({
                'stream_byte_start': 0, 'byte_count': 128, 'sha256': '0'*64}))
            profile = root/'profile.json'
            profile.write_text(json.dumps({
                'nfft': 1024, 'events': [{'id': 'original', 'preamble_sample': 0}],
                'sample_rate_hz': 16_000_000, 'center_frequency_hz': 14_000_000,
                'source_byte_count': 128, 'source_sha256': '0'*64}))
            output = root/'new-output'
            with self.assertRaisesRegex(ValueError, 'Source hash differs'):
                analyze_session(session, profile, output)
            self.assertFalse(output.exists())

    def test_empty_or_duplicate_event_profiles_rejected_before_iq_access(self):
        with tempfile.TemporaryDirectory() as temp:
            profile = Path(temp)/'profile.json'
            for events in ([], [{'id': 'same'}, {'id': 'same'}]):
                profile.write_text(json.dumps({'nfft': 1024, 'events': events}))
                with self.assertRaisesRegex(ValueError, 'distinct event'):
                    analyze_session(Path('unused'), profile, Path(temp)/'new-output')


if __name__ == '__main__':
    unittest.main()
