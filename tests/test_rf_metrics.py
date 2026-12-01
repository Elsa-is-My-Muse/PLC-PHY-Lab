"""Behavioral checks against known power/offsets, drift and false-coherence cases."""
import json
import unittest

import numpy as np

from tools.analyze_iq import welch_psd
from tools.rf_metrics import (HPAV_RATE, cs8_rail_count, homeplug_frequency_diagnostics,
                              psd_metadata, repeated_frequency_offset, restore_rf_reference,
                              rf_mask, signal_background_metrics)


class RFMetricsTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(3013)
        self.fs = 1_024_000
        self.center = 14_000_000
        self.count = 131072

    def noise(self, n=None, power=.001):
        n=self.count if n is None else n
        return (self.rng.standard_normal(n)+1j*self.rng.standard_normal(n))*np.sqrt(power/2)

    def metric(self, on, before, after, **kw):
        return signal_background_metrics(on,before,after,self.fs,self.center,
            (self.center-self.fs/2,self.center+self.fs/2),**kw)[0]

    def test_psd_density_integrates_to_power_independent_of_fs_and_nfft(self):
        x=self.noise(power=.02)
        for fs,nfft in ((self.fs,512),(self.fs,4096),(2*self.fs,4096)):
            f,d=welch_psd(x,fs,nfft)
            self.assertAlmostEqual(np.sum(d)*(f[1]-f[0]),.02,delta=.0005)
        a=psd_metadata(self.fs,1024)
        self.assertEqual(a['fft_bin_spacing_hz'],1000)
        self.assertAlmostEqual(a['equivalent_noise_bandwidth_hz'],1500)

    def test_known_positive_and_negative_signal_background_ratio(self):
        for snr in (6,-6):
            before,after=self.noise(),self.noise()
            tone=np.sqrt(.001*10**(snr/10))*np.exp(2j*np.pi*128000*np.arange(self.count)/self.fs)
            result=self.metric(self.noise()+tone,before,after)
            self.assertEqual(result['status'],'conditional_estimate')
            self.assertAlmostEqual(result['conditional_signal_to_background_db'],snr,delta=.25)
            json.dumps(result,allow_nan=False)

    def test_same_gain_changes_digital_power_but_not_ratio(self):
        noise=self.noise()
        on=noise+.08*np.exp(2j*np.pi*np.arange(self.count)/8)
        a=self.metric(on,noise,noise)
        b=self.metric(on*2,noise*2,noise*2)
        self.assertAlmostEqual(a['conditional_signal_to_background_db'],b['conditional_signal_to_background_db'],places=10)
        self.assertAlmostEqual(b['on_power_unit_squared']/a['on_power_unit_squared'],4)

    def test_background_drift_rejects_even_with_positive_excess(self):
        before=self.noise();after=self.noise()*2
        on=self.noise()+.2*np.exp(2j*np.pi*np.arange(self.count)/8)
        result=self.metric(on,before,after)
        self.assertIn('background_total_changed',result['rejection_reasons'])
        self.assertIsNone(result['conditional_signal_to_background_db'])

    def test_equal_total_background_with_different_spectrum_is_rejected(self):
        t=np.arange(self.count)/self.fs
        before=self.noise(power=.00001)+.1*np.exp(-2j*np.pi*256000*t)
        after=self.noise(power=.00001)+.1*np.exp(2j*np.pi*256000*t)
        result=self.metric(self.noise(power=.04),before,after)
        self.assertLess(abs(result['before_after_difference_db']),.1)
        self.assertIn('background_spectrum_changed',result['rejection_reasons'])

    def test_zero_or_nonpositive_excess_does_not_fabricate_snr(self):
        for on,bg in ((self.noise(),np.zeros(self.count)),(np.zeros(self.count),self.noise())):
            result=self.metric(on,bg,bg)
            self.assertEqual(result['status'],'rejected')
            self.assertIsNone(result['conditional_signal_to_background_db'])
            json.dumps(result,allow_nan=False)

    def test_rail_codes_and_invalid_inputs(self):
        self.assertEqual(cs8_rail_count(np.array([-1+1j*127/128,.2+.2j])),2)
        noise=self.noise();on=noise.copy();on[100]=127/128+0j
        result=self.metric(on,noise,noise)
        self.assertIn('cs8_rail_codes_present',result['rejection_reasons'])
        for bad in (np.zeros(10),np.array([np.nan]*self.count)):
            with self.assertRaises(ValueError): self.metric(bad,noise,noise)
        with self.assertRaises(ValueError):
            rf_mask(np.arange(10),(1,4),[(0,10)])

    def test_tone_exclusion_changes_metric_without_editing_samples(self):
        noise=self.noise();t=np.arange(self.count)/self.fs
        spur=.3*np.exp(2j*np.pi*256000*t)
        on=noise+spur+.08*np.exp(-2j*np.pi*128000*t)
        background=noise+spur
        saved=on.copy()
        raw=self.metric(on,background,background)
        selected=self.metric(on,background,background,excluded_bands_hz=[(self.center+240000,self.center+272000)])
        self.assertLess(raw['conditional_signal_to_background_db'],-10)
        self.assertGreater(selected['conditional_signal_to_background_db'],7)
        np.testing.assert_array_equal(on,saved)

    def test_frequency_sign_and_fractional_lags_at_16_msps(self):
        fs=16_000_000
        for lag in (384,3072):
            tones=np.array([40,55,70,100])*HPAV_RATE/384
            t=np.arange(8192)/fs
            for offset in (-2300,1700):
                for center in (14_000_000,14_500_000):
                    x=sum(np.exp(2j*np.pi*(f+offset-center)*t) for f in tones)
                    restored=restore_rf_reference(x,fs,center)
                    result=repeated_frequency_offset(restored,HPAV_RATE,2000,8000,lag)
                    self.assertAlmostEqual(result['principal_offset_hz'],offset,delta=1)
                    self.assertGreater(result['coherence'],.999)

    def test_frequency_alias_range_is_explicit(self):
        fs=75_000_000;lag=3072;offset=15000
        x=np.exp(2j*np.pi*offset*np.arange(12000)/fs)
        result=repeated_frequency_offset(x,fs,100,1000,lag)
        self.assertAlmostEqual(result['principal_offset_hz'],offset-fs/lag,places=6)
        self.assertEqual(result['principal_interval_hz'],[-fs/(2*lag),fs/(2*lag)])

    def test_noise_only_and_zero_have_low_coherence(self):
        for x in (self.noise(12000),np.zeros(12000)):
            result=repeated_frequency_offset(x,HPAV_RATE,500,5000,3072)
            self.assertEqual(result['status'],'low_coherence')
            json.dumps(result,allow_nan=False)

    def test_strong_16mhz_tone_is_coherent_but_disagrees_between_lags(self):
        x=np.exp(2j*np.pi*16_000_000*np.arange(13000)/HPAV_RATE)
        result=homeplug_frequency_diagnostics(x,1000)
        self.assertEqual(result['status'],'inconclusive_estimator_disagreement')
        self.assertGreater(result['preamble']['coherence'],.999)
        self.assertGreater(result['frame_control_cp']['coherence'],.999)
        self.assertAlmostEqual(result['preamble']['principal_offset_hz'],-15625,places=5)
        self.assertAlmostEqual(result['frame_control_cp']['principal_offset_hz'],8789.0625,places=5)
        self.assertIsNone(result['reported_absolute_offset_hz'])

    def test_synthetic_preamble_and_cp_agree_with_known_offset(self):
        # Synthetic repeated structure; not an interoperable HomePlug packet.
        origin=1000
        x=np.zeros(13000,dtype=complex)
        repeated=self.noise(384,power=1)
        x[origin:origin+3456]=np.tile(repeated,9)
        data=self.noise(3072,power=1)
        a=origin+6348
        x[a:a+4446]=np.r_[data[-1374:],data]
        for offset in (-1300,750):
            shifted=x*np.exp(2j*np.pi*offset*np.arange(len(x))/HPAV_RATE)
            shifted+=self.noise(len(x),power=.0001)
            result=homeplug_frequency_diagnostics(shifted,origin)
            self.assertEqual(result['status'],'crosscheck_pass_diagnostic_only')
            for key in ('preamble','frame_control_cp'):
                self.assertAlmostEqual(result[key]['principal_offset_hz'],offset,delta=40)


if __name__=='__main__':
    unittest.main()
