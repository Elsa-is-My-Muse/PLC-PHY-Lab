"""Keep nominal field wiring and inherited reader state explicit."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from tools.compare_restored_field import (
    FIELD_ITEMS, READER_STATE, ROLE, run_comparison,
    validate_field_items, validate_restored_setup)


class RestoredFieldTests(unittest.TestCase):
    def setUp(self):
        self.setup = {**FIELD_ITEMS, 'role':ROLE, 'nominal_external_attenuation_db':30,
            'field_rf_chain_disconnected':False, 'rfid_state':READER_STATE,
            'rfid_field_off_independently_verified':False}
        self.observation = {**self.setup, 'nominal_attenuation_db':30,
            'plc_state':'communicating_user_reported', 'state_independently_verified':False}

    def test_wrong_coupler_or_pad_chain_cannot_be_called_restored_field(self):
        validate_restored_setup(self.setup,self.observation)
        for key,value in [('coupler','MICU300A-S-LF'),('attenuator','VAT-10A+'),
                          ('removed_attenuator',None),('nominal_external_attenuation_db',40)]:
            with self.subTest(key=key),self.assertRaises(ValueError):
                validate_field_items({**self.setup,key:value})
        for side in ('setup','observation'):
            setup,obs = deepcopy(self.setup),deepcopy(self.observation)
            (setup if side=='setup' else obs)['field_rf_chain_disconnected'] = True
            with self.subTest(side=side),self.assertRaises(ValueError):
                validate_restored_setup(setup,obs)
        with self.assertRaises(ValueError):
            validate_restored_setup(self.setup,{**self.observation,'limiter':None})

    def test_contextual_communication_and_inherited_reader_state_not_upgraded(self):
        for side in ('setup','observation'):
            for key,value in [('rfid_state','unplugged_user_reported'),
                              ('rfid_field_off_independently_verified',True),('role','pad')]:
                setup,obs = deepcopy(self.setup),deepcopy(self.observation)
                (setup if side=='setup' else obs)[key] = value
                with self.subTest(side=side,key=key),self.assertRaises(ValueError):
                    validate_restored_setup(setup,obs)
        for key,value in [('state_independently_verified',True),
                          ('plc_state','idle_user_reported'),('nominal_attenuation_db',40)]:
            with self.subTest(key=key),self.assertRaises(ValueError):
                validate_restored_setup(self.setup,{**self.observation,key:value})

    def test_previous_results_preserved_before_reading_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            marker = output/'existing.txt'
            marker.write_text('preserve')
            with self.assertRaises(FileExistsError):
                run_comparison({},output)
            self.assertEqual(marker.read_text(),'preserve')


if __name__ == '__main__':
    unittest.main()
