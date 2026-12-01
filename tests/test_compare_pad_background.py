"""Controls for mismatched topology, capture integrity, and power-ratio semantics."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

import numpy as np

from tools.compare_pad_background import (
    PAD_ROLE, power_change, run_comparison, validate_pad_setup, validate_results)


class PadBackgroundTests(unittest.TestCase):
    def setUp(self):
        self.setup = {'role': PAD_ROLE, 'attenuators': ['VAT-30A+', 'VAT-10A+'],
            'far_end': 'open', 'field_rf_chain_disconnected': True,
            'independent_50ohm_load': False, 'actual_match_verified': False,
            'nominal_external_attenuation_db': 40, 'coupler_connected': False,
            'limiter_connected': False}
        self.observation = {**self.setup, 'nominal_attenuation_db': 40,
                            'state_independently_verified': False}

    def test_lower_power_is_negative_ratio_without_snr_claim(self):
        result = power_change(.01, .1)
        self.assertAlmostEqual(result['target_over_reference_db'], -10)
        self.assertAlmostEqual(result['target_minus_reference_power_unit2'], -.09)
        self.assertFalse(result['is_packet_snr'])
        self.assertAlmostEqual(power_change(10, 100)['target_over_reference_db'], -10)

    def test_zero_power_is_undefined_and_invalid_powers_rejected(self):
        for a, b in ((0, 0), (0, 1), (1, 0)):
            self.assertIsNone(power_change(a, b)['target_over_reference_db'])
        for a, b in ((-1, 1), (1, np.inf), (np.nan, 1)):
            with self.assertRaises(ValueError):
                power_change(a, b)

    def test_field_chain_or_misdeclared_match_cannot_pass_as_pad_control(self):
        validate_pad_setup(self.setup, self.observation)
        for entry_name in ('setup', 'observation'):
            for key, value in [('field_rf_chain_disconnected', False),
                               ('independent_50ohm_load', True),
                               ('actual_match_verified', True), ('role', 'field'),
                               ('far_end', 'coupler'), ('attenuators', ['VAT-10A+'])]:
                setup, observation = deepcopy(self.setup), deepcopy(self.observation)
                (setup if entry_name == 'setup' else observation)[key] = value
                with self.subTest(entry=entry_name, key=key), self.assertRaises(ValueError):
                    validate_pad_setup(setup, observation)
        setup = {**self.setup, 'nominal_external_attenuation_db': 30}
        with self.assertRaises(ValueError):
            validate_pad_setup(setup, self.observation)
        with self.assertRaises(ValueError):
            validate_pad_setup({**self.setup, 'limiter_connected': True}, self.observation)

    @staticmethod
    def results():
        report = {'receiver_settings': {'sample_rate_hz': 16_000_000,
            'analog_bandwidth_hz': 15_000_000, 'if_gain_db': 32, 'vga_gain_db': 32,
            'rf_amp': False, 'antenna_power': False, 'format': 'cs8'},
            'center_frequency_hz': 14_000_000, 'rawio_runtime_identity': {'id': 'same'},
            'audit': {'overruns_reported': 0}, 'analysis_rail_component_count': 0,
            'rawio_on_confirmed_in_receiver_log': True}
        result = {key: [deepcopy(report), np.arange(8), None, None] for key in ('A', 'C', 'D')}
        result['A'][0]['plc_state'] = 'communicating_user_reported'
        result['C'][0]['plc_state'] = 'idle_user_reported'
        return result

    def test_receiver_mismatch_overrun_unknown_or_rails_rejected(self):
        validate_results(self.results())
        variants = [('center_frequency_hz', 15_000_000),
                    ('rawio_runtime_identity', {'id': 'changed'}),
                    ('analysis_rail_component_count', 1),
                    ('rawio_on_confirmed_in_receiver_log', False)]
        for key, value in variants:
            results = self.results()
            results['D'][0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_results(results)
        for value in (None, 1):
            results = self.results()
            results['D'][0]['audit']['overruns_reported'] = value
            with self.assertRaises(ValueError):
                validate_results(results)
        results = self.results()
        results['D'][0]['receiver_settings']['vga_gain_db'] = 30
        with self.assertRaises(ValueError):
            validate_results(results)

    def test_frequency_bins_and_historical_roles_must_match(self):
        results = self.results()
        results['D'][1] = np.arange(8)+1
        with self.assertRaises(ValueError):
            validate_results(results)
        results = self.results()
        results['C'][0]['plc_state'] = 'unknown'
        with self.assertRaises(ValueError):
            validate_results(results)

    def test_existing_output_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            marker = output/'existing.txt'
            marker.write_text('preserve')
            with self.assertRaises(FileExistsError):
                run_comparison({}, output)
            self.assertEqual(marker.read_text(), 'preserve')


if __name__ == '__main__':
    unittest.main()
