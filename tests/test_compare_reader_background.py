"""Guard against inferring a reader-on baseline or accepting mismatched captures."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

import numpy as np

from tools.compare_reader_background import (
    declared_reader_state, run_comparison, validate_pair, validate_unplug_report)
from tools.compare_pad_background import PAD_ROLE


class ReaderBackgroundTests(unittest.TestCase):
    def test_absent_historical_reader_state_remains_unknown(self):
        self.assertEqual(declared_reader_state({}), 'not_recorded_at_capture_time')
        self.assertEqual(declared_reader_state({'rfid_state':'unplugged_user_reported'}),
                         'unplugged_user_reported')

    def test_unplug_is_not_independent_rf_off_verification(self):
        setup = {'role':PAD_ROLE, 'attenuators':['VAT-30A+','VAT-10A+'],
            'far_end':'open', 'field_rf_chain_disconnected':True,
            'independent_50ohm_load':False, 'actual_match_verified':False,
            'nominal_external_attenuation_db':40, 'coupler_connected':False,
            'limiter_connected':False, 'rfid_state':'unplugged_user_reported',
            'rfid_field_off_independently_verified':False}
        obs = {**setup, 'nominal_attenuation_db':40, 'state_independently_verified':False}
        validate_unplug_report(setup,obs)
        for field, value in [('rfid_state','on'), ('rfid_field_off_independently_verified',True)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_unplug_report(setup,{**obs,field:value})
        with self.assertRaises(ValueError):
            validate_unplug_report({**setup,'coupler_connected':True},obs)

    @staticmethod
    def pair():
        report = {'receiver_settings':{'sample_rate_hz':16_000_000,
            'analog_bandwidth_hz':15_000_000, 'if_gain_db':32, 'vga_gain_db':32,
            'rf_amp':False, 'antenna_power':False, 'format':'cs8'},
            'center_frequency_hz':14_000_000, 'rawio_runtime_identity':{'id':'same'},
            'audit':{'overruns_reported':0}, 'analysis_rail_component_count':0,
            'rawio_on_confirmed_in_receiver_log':True}
        return [[deepcopy(report), np.arange(8),None,None] for _ in range(2)]

    def test_receiver_identity_and_bins_must_match(self):
        a,b = self.pair()
        validate_pair(a,b)
        for key,value in [('center_frequency_hz',15_000_000),
                          ('rawio_runtime_identity',{'id':'different'})]:
            a,b = self.pair()
            b[0][key] = value
            with self.subTest(key=key),self.assertRaises(ValueError):
                validate_pair(a,b)
        a,b = self.pair()
        b[1] = np.arange(8)+1
        with self.assertRaises(ValueError):
            validate_pair(a,b)
        a,b = self.pair()
        b[0]['receiver_settings']['vga_gain_db'] = 30
        with self.assertRaises(ValueError):
            validate_pair(a,b)

    def test_unknown_overruns_or_analysis_rails_rejected_on_either_record(self):
        for side in range(2):
            for field,value in [('analysis_rail_component_count',1),
                                ('rawio_on_confirmed_in_receiver_log',False)]:
                pair = self.pair()
                pair[side][0][field] = value
                with self.subTest(side=side,field=field),self.assertRaises(ValueError):
                    validate_pair(*pair)
            for value in (None,1):
                pair = self.pair()
                pair[side][0]['audit']['overruns_reported'] = value
                with self.assertRaises(ValueError):
                    validate_pair(*pair)

    def test_existing_results_are_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            marker = output/'existing.txt'
            marker.write_text('preserve')
            with self.assertRaises(FileExistsError):
                run_comparison(None,None,output)
            self.assertEqual(marker.read_text(),'preserve')


if __name__ == '__main__':
    unittest.main()
