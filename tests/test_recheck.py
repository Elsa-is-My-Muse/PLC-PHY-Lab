"""Independent power accounting and background rejection for EXP-0008."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

import numpy as np
from scipy import signal

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('recheck', ROOT/'experiments/EXP-0008-hackrf-psd-snr-recheck/analyze.py')
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class RecheckTests(unittest.TestCase):
    def test_psd_integral_matches_window_weighted_time_power_and_tracks_rails(self):
        rng = np.random.default_rng(813)
        raw = rng.integers(-20, 21, size=(120000, 2), dtype=np.int8)
        raw[10] = [-128, 127]
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)/'input.cs8'
            raw.tofile(path)
            meta = {'sample_count':len(raw),'sample_rate_hz':10e6,'center_frequency_hz':20e6}
            result = MODULE.periodograms(path, meta)
        count = (len(raw)-50000)//1024
        z=(raw[50000:50000+count*1024,0].astype(float)+1j*raw[50000:50000+count*1024,1].astype(float))/128
        window=signal.get_window('hann',1024)
        expected=float(np.mean(np.sum(np.abs(z.reshape(-1,1024)*window)**2,axis=1)/np.sum(window**2)))
        measured=float(np.sum(result['density'])*10e6/1024)
        self.assertAlmostEqual(measured,expected,places=8)
        self.assertEqual(result['quality']['rail_component_count_all'],2)
        self.assertEqual(result['quality']['rail_component_count_after_5ms'],0)

    def test_changed_background_suppresses_reported_ratio(self):
        rng = np.random.default_rng(814)
        noise = (rng.normal(size=32768)+1j*rng.normal(size=32768))*.02
        t=np.arange(len(noise))
        on=noise+.06*np.exp(2j*np.pi*.1*t)
        intervals={'before':[0,32768],'on':[32768,65536],'after':[65536,98304]}
        meta={'sample_rate_hz':10e6,'center_frequency_hz':20e6}
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'input.cs8'
            for scale,expected_status in [(1,'conditional_estimate'),(2,'inconclusive_background_changed')]:
                z=np.concatenate([noise,on,noise*scale])
                raw=np.column_stack([np.rint(z.real*128),np.rint(z.imag*128)]).astype(np.int8)
                raw.tofile(path)
                result,_=MODULE.burst_analysis(path,meta,intervals)
                self.assertEqual(result['status'],expected_status)
                if scale==2:
                    self.assertIsNone(result['conditional_signal_to_background_db'])
                else:
                    self.assertIsNotNone(result['conditional_signal_to_background_db'])
                self.assertIsNone(result['plc_snr_db'])
                self.assertFalse(result['signal_identity_confirmed'])


if __name__=='__main__':
    unittest.main()
