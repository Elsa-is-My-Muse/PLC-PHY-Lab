"""Do not promote contaminated ratios or unstable offsets into RF results."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.measure_rf_snapshot import make_html, offset_candidate, ratio_qualified, run, summarize_events


def example():
    def frequency(hz=120):
        return {'status': 'crosscheck_pass_diagnostic_only',
                'preamble': {'principal_offset_hz': hz},
                'frame_control_cp': {'principal_offset_hz': hz+20}}
    return {'id': 'example',
        'power': {'status': 'conditional_estimate',
                  'conditional_signal_to_background_db': 5.0,
                  'before_after_difference_db': .1},
        'template': {'on': {'maximum_correlation': .6},
                     'before': {'maximum_correlation': .1},
                     'after': {'maximum_correlation': .1}},
        'frequency': {'on': {'raw': frequency(), 'notch16': frequency(), 'notch3': frequency()},
                      'before': {'notch3': {'status': 'inconclusive_low_coherence'}},
                      'after': {'notch3': {'status': 'inconclusive_estimator_disagreement'}}}}


class SnapshotQualityTests(unittest.TestCase):
    def test_background_traffic_does_not_become_qualified_snr(self):
        good = example()
        contaminated = copy.deepcopy(good)
        contaminated['template']['before']['maximum_correlation'] = .4
        rejected = copy.deepcopy(good)
        rejected['power']['status'] = 'rejected'
        weak = copy.deepcopy(good)
        weak['template']['on']['maximum_correlation'] = .19
        self.assertTrue(ratio_qualified(good))
        for bad in (contaminated, rejected, weak):
            self.assertFalse(ratio_qualified(bad))
            self.assertIsNone(offset_candidate(bad))
        summary = summarize_events([good, contaminated, rejected, weak])
        self.assertEqual(summary['conditional_signal_to_background_db']['count'], 1)
        self.assertIsNone(summary['reported_device_frequency_offset_hz'])

    def test_filter_disagreement_and_coherent_controls_reject_offset(self):
        good = example()
        self.assertAlmostEqual(offset_candidate(good), 130)
        unstable = copy.deepcopy(good)
        unstable['frequency']['on']['notch3']['preamble']['principal_offset_hz'] = 5000
        missing = copy.deepcopy(good)
        missing['frequency']['on']['notch3']['frame_control_cp']['principal_offset_hz'] = None
        low = copy.deepcopy(good)
        low['frequency']['on']['notch16']['status'] = 'inconclusive_low_coherence'
        coherent_background = copy.deepcopy(good)
        coherent_background['frequency']['before']['notch3']['status'] = 'crosscheck_pass_diagnostic_only'
        for bad in (unstable, missing, low, coherent_background):
            self.assertIsNone(offset_candidate(bad))
        self.assertEqual(summarize_events([unstable, missing, low, coherent_background])['screened_relative_offset_candidates_hz'], [])

    def test_report_hides_unqualified_ratio_even_when_power_check_passes(self):
        bad = example()
        bad['power']['conditional_signal_to_background_db'] = 99.0
        bad['template']['after']['maximum_correlation'] = .5
        bad['relative_offset_candidate_hz'] = None
        report = {'session_name': 'example', 'summary': summarize_events([bad])}
        self.assertNotIn('99.00', make_html(report, [bad]))

    def test_no_selected_support_does_not_fabricate_metric(self):
        summary = summarize_events([])
        self.assertEqual(summary['conditional_signal_to_background_db'], {'count': 0})
        self.assertEqual(summary['screened_relative_offset_candidates_hz'], [])
        self.assertIsNone(summary['reported_device_frequency_offset_hz'])

    def test_extended_html_shows_capture_time_and_all_window_results(self):
        stats = {'duration_qualified': 15,
                 'signal_background_db': {'count': 14, 'median': 5.17, 'p10': 4.88, 'p90': 5.47},
                 'offset_candidates_hz': {'count': 12, 'median': 279.3}, 'offset_probes': 14,
                 'relative_at_14mhz_hz': 279.3, 'control_passes': 0}
        report = {'session_name': 'example', 'summary': summarize_events([]), 'extended': {'all': stats},
                  'capture': {'audit': {'capture_started_host_utc': '2026-12-02T10:21:38+00:00'}}}
        html = make_html(report, [])
        for value in ('2026-12-02 18:21:38', '5.17 dB', '3.3 份', '+279 Hz', '14 MHz', '±480 Hz'):
            self.assertIn(value, html)
        stats.update(relative_at_14mhz_hz=None, control_passes=1)
        html = make_html(report, [])
        self.assertNotIn('+279 Hz', html)
        self.assertIn('相邻背景', html)
        self.assertIn('5.17 dB', html)

    def test_empty_extended_html_never_falls_back_to_old_estimates(self):
        from tools.ofdm_offset import summarize
        report = {'session_name': 'example', 'summary': summarize_events([example()]),
                  'extended': {'all': summarize([])}}
        html = make_html(report, [])
        self.assertIn('没有找到符合时长要求', html)
        self.assertIn('未估算频偏', html)
        self.assertNotIn('5.00 dB', html)
        self.assertNotIn('+0 Hz', html)

    def test_transport_overrun_rejects_before_writing_rf_report(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)/'report'
            base = {'audit': {'overruns_reported': 1, 'overrun_statistic_present': True}}
            with patch('tools.measure_rf_snapshot.sha256_file') as digest, patch('tools.measure_rf_snapshot.analyze_capture', return_value=(base,None,None,None)):
                from tools.measure_rf_snapshot import TEMPLATE_HASH
                digest.return_value = TEMPLATE_HASH
                with self.assertRaisesRegex(ValueError, 'overruns'):
                    run(Path(directory), output, Path(directory)/'template')
            self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
