"""Behavior checks for state-average power comparisons and ambiguous idle IQ."""
from copy import deepcopy
import math
import unittest

import numpy as np

from tools.compare_idle_psd import activity_summary, power_comparison, validate_pair


class IdlePSDTests(unittest.TestCase):
    @staticmethod
    def track(powers):
        return [{'start_saved_seconds': i*.002, 'stop_saved_seconds': (i+1)*.002,
                 'masked_common_band_power_unit2': power} for i, power in enumerate(powers)]

    def test_state_power_difference_does_not_claim_packet_snr(self):
        result = power_comparison(2e-3, 1e-3)
        self.assertAlmostEqual(result['active_over_idle_db'], 10*math.log10(2))
        self.assertAlmostEqual(result['active_minus_idle_power_unit2'], .001)
        self.assertFalse(result['ratio_is_packet_snr'])
        lower = power_comparison(.5e-3, 1e-3)
        self.assertLess(lower['active_minus_idle_power_unit2'], 0)
        self.assertLess(lower['active_over_idle_db'], 0)

    def test_zero_power_remains_undefined_and_invalid_powers_rejected(self):
        for pair in ((0,0),(0,.1),(.1,0)):
            self.assertIsNone(power_comparison(*pair)['active_over_idle_db'])
        for pair in ((-1,1),(np.nan,1),(1,np.inf)):
            with self.assertRaises(ValueError):
                power_comparison(*pair)

    def test_excursions_survive_gain_scaling_without_becoming_packet_labels(self):
        # A short 10 dB event within an otherwise stationary trace.
        powers=np.array([.001,.001,.01,.01,.001,.001,.001])
        a=activity_summary(self.track(powers))
        b=activity_summary(self.track(powers*100))
        self.assertEqual(a['elevated_block_count'],2)
        np.testing.assert_allclose(a['elevated_intervals_saved_seconds'],[[.004,.008]])
        self.assertEqual(a['elevated_intervals_saved_seconds'],b['elevated_intervals_saved_seconds'])
        self.assertAlmostEqual(b['median_band_power_db_re_unit2']-a['median_band_power_db_re_unit2'],20)
        self.assertTrue(a['these_are_energy_excursions_not_packets_or_noise_labels'])

    def test_stationary_energy_has_no_excursions_and_invalid_trace_rejected(self):
        self.assertEqual(activity_summary(self.track([.001]*20))['elevated_block_count'],0)
        for powers in ([],[0],[np.nan],[-1]):
            with self.assertRaises(ValueError):
                activity_summary(self.track(powers))

    def test_operator_roles_tuning_runtime_and_capture_integrity_must_match(self):
        active={'receiver_settings':dict(sample_rate_hz=16_000_000,analog_bandwidth_hz=15_000_000,
            if_gain_db=32,vga_gain_db=32,rf_amp=False,antenna_power=False,format='cs8'),
            'center_frequency_hz':14_000_000,'rawio_runtime_identity':{'id':'same'},
            'plc_state':'communicating_user_reported','audit':{'overruns_reported':0},
            'analysis_rail_component_count':0}
        idle=deepcopy(active)
        idle['plc_state']='idle_user_reported'
        self.assertEqual(validate_pair(active,idle),active['receiver_settings'])
        variants=[]
        for key,value in [('center_frequency_hz',15_000_000),('plc_state','unknown'),
                          ('rawio_runtime_identity',{'id':'changed'}),('analysis_rail_component_count',1)]:
            changed=deepcopy(idle); changed[key]=value; variants.append(changed)
        changed=deepcopy(idle); changed['audit']['overruns_reported']=None; variants.append(changed)
        changed=deepcopy(idle); changed['receiver_settings']['vga_gain_db']=30; variants.append(changed)
        for changed in variants:
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                validate_pair(active,changed)


if __name__ == '__main__':
    unittest.main()
