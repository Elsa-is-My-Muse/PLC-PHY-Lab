"""Reproduce PSD, rail checks and conditional burst/background ratios from recorded IQ."""
from pathlib import Path
import argparse
import json
import sys

import numpy as np
from scipy import fft, signal
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.analyze_iq import welch_psd
from tools.common import load_metadata, sha256_file, write_json_exclusive
from tools.estimate_snr import estimate_band_snr, read_interval


def periodograms(path, meta):
    """1024-point nonoverlapping Hann periodograms, excluding the first 5 ms."""
    size, first = 1024, 50_000
    count = meta['sample_count']
    raw = np.memmap(path, dtype=np.int8, mode='r', shape=(count, 2))
    rails_all = int(np.count_nonzero((raw == -128) | (raw == 127)))
    rails_post = int(np.count_nonzero((raw[first:] == -128) | (raw[first:] == 127)))
    nframes = (count - first) // size
    window = signal.get_window('hann', size).astype(np.float32)
    f = np.fft.fftshift(np.fft.fftfreq(size, 1/meta['sample_rate_hz']))
    scale = meta['sample_rate_hz'] * np.sum(window**2, dtype=np.float64)
    mask = (f >= -4e6) & (f < 4e6) & (np.abs(f) > 50e3)
    density_sum = np.zeros(size)
    power = np.empty(nframes)
    for a in range(0, nframes, 1000):
        b = min(nframes, a + 1000)
        values = raw[first+a*size:first+b*size]
        z = (values[:, 0].astype(np.float32) + 1j*values[:, 1].astype(np.float32)) / 128
        density = np.abs(np.fft.fftshift(fft.fft(z.reshape(-1, size)*window, axis=1), axes=1))**2 / scale
        density_sum += density.sum(axis=0, dtype=np.float64)
        power[a:b] = density[:, mask].sum(axis=1) * meta['sample_rate_hz']/size
    del raw
    return {'frequency_hz': f + meta['center_frequency_hz'], 'density': density_sum/nframes,
            'power_db': 10*np.log10(np.maximum(power, 1e-30)),
            'times_ms': (first + (np.arange(nframes)+.5)*size)/meta['sample_rate_hz']*1000,
            'mask': mask,
            'quality': {'rail_component_count_all': rails_all, 'rail_component_count_after_5ms': rails_post,
                        'rail_component_fraction_after_5ms': rails_post/((count-first)*2),
                        'startup_samples_excluded': first, 'fft_length': size, 'fft_overlap': 0,
                        'analyzed_samples': nframes*size, 'trailing_unanalyzed_samples': count-first-nframes*size,
                        'analog_linearity_independently_verified': False}}


def burst_analysis(path, meta, intervals):
    rate, center = meta['sample_rate_hz'], meta['center_frequency_hz']
    z = {key: read_interval(path, 'cs8', *bounds, 500_000) for key, bounds in intervals.items()}
    estimates = []
    for length in (256, 512, 1024):
        before = estimate_band_snr(z['on'], z['before'], rate, center, (center-4e6, center+4e6), nfft=length, exclude_center_hz=50e3)
        after = estimate_band_snr(z['on'], z['after'], rate, center, (center-4e6, center+4e6), nfft=length, exclude_center_hz=50e3)
        on = before['burst_signal_plus_noise_power_unit_squared']
        background = (before['idle_noise_power_unit_squared'] + after['idle_noise_power_unit_squared'])/2
        excess = on-background
        estimates.append({'nfft': length, 'on_power_unit_squared': on,
                          'background_power_unit_squared': background,
                          'conditional_ratio_db': float(10*np.log10(excess/background)) if excess > 0 and background > 0 else None,
                          'before_only_ratio_db': before['snr_db'], 'after_only_ratio_db': after['snr_db'],
                          'before_after_background_difference_db': float(10*np.log10(before['idle_noise_power_unit_squared']/after['idle_noise_power_unit_squared'])),
                          'integrated_bandwidth_hz': before['integrated_bandwidth_hz'],
                          'selected_fft_bins': before['selected_fft_bins']})
    primary = estimates[1]
    # An explicit diagnostic screen, not proof of noise stationarity or a calibrated tolerance.
    stable = abs(primary['before_after_background_difference_db']) <= 1.0
    if not stable:
        status = 'inconclusive_background_changed'
    elif primary['conditional_ratio_db'] is None:
        status = 'inconclusive_nonpositive_excess'
    else:
        status = 'conditional_estimate'
    result = {'intervals_input_samples': intervals, 'sample_rate_hz': rate,
              'window_selection': 'Post-selected strongest energy candidate after 5 ms; 0.2 ms on; 0.2 ms backgrounds separated from candidate by 0.2 ms',
              'method': 'Welch Hann, 50% overlap, no detrend; equal mean of before/after linear PSD; 10log10((P_on-P_bg)/P_bg)',
              'status': status, 'background_consistency_screen_db': 1.0,
              'conditional_signal_to_background_db': primary['conditional_ratio_db'] if stable else None,
              'diagnostic_primary': primary, 'fft_sensitivity': estimates,
              'background_target_absence_verified': False, 'signal_identity_confirmed': False,
              'plc_snr_db': None, 'modem_snr_db': None}
    frequencies, on_psd = welch_psd(z['on'], rate, 512)
    _, before_psd = welch_psd(z['before'], rate, 512)
    _, after_psd = welch_psd(z['after'], rate, 512)
    return result, (frequencies+center, on_psd, before_psd, after_psd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, default=Path(__file__).with_name('inputs.json'))
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error('Output directory already exists; choose a new one')
    config = json.loads(args.inputs.read_text(encoding='utf-8'))
    if config.get('schema') != 'plc-phy-lab.rf-recheck-analysis-inputs.v1':
        raise ValueError('Unsupported recheck input manifest')
    records, prepared = [], []
    for entry in config['records']:
        metadata_path = ROOT/entry['metadata']
        original = json.loads(metadata_path.read_text(encoding='utf-8'))
        path = ROOT/'data/raw'/original['iq_file']
        meta = load_metadata(metadata_path, path, verify_hash=True)
        if meta['format'] != 'cs8' or meta['sample_rate_hz'] != 10e6:
            raise ValueError('This recheck requires 10 MS/s cs8 data')
        spectra = periodograms(path, meta)
        record = {'id': entry['id'], 'iq_file': path.name, 'input_sha256': meta['sha256'], 'input_hash_verified': True,
                  'started_at_utc': meta['capture_started_at_utc'], 'center_frequency_hz': meta['center_frequency_hz'],
                  'receiver': meta['receiver'], 'capture_quality': meta['capture_quality'], 'sample_rate_hz': meta['sample_rate_hz'],
                  'sample_count': meta['sample_count'], 'duration_seconds': meta['duration_seconds_from_sample_count'],
                  'plc_traffic_state': meta.get('plc_traffic_state'), 'analysis_quality': spectra['quality'],
                  'psd_unit': 'dB re 1 sample-unit squared per Hz; not dBm/Hz',
                  'psd_status': 'rejected_digital_saturation' if spectra['quality']['rail_component_count_after_5ms'] else 'relative_psd_analog_linearity_unverified',
                  'conditional_power': None, 'plc_snr_db': None, 'modem_snr_db': None, 'slac_decoded': False, 'v2gtp_decoded': False}
        detail = None
        if entry.get('intervals') and not spectra['quality']['rail_component_count_after_5ms']:
            record['conditional_power'], detail = burst_analysis(path, meta, entry['intervals'])
        elif not entry.get('intervals'):
            record['snr_unavailable_reason'] = entry['snr_unavailable_reason']
        records.append(record)
        prepared.append((record, spectra, detail, entry, path, meta))
    args.output_dir.mkdir(parents=True, exist_ok=False)
    summary = {'schema': 'plc-phy-lab.rf-recheck-results.v1', 'source': 'hardware_iq',
               'inputs_sha256': sha256_file(args.inputs), 'analysis_script_sha256': sha256_file(Path(__file__)),
               'sample_startup_exclusion_ms': 5, 'records': records,
               'simultaneous_fullband_capture': False, 'absolute_psd_calibrated': False,
               'slac_decoded_from_rf': False, 'v2gtp_decoded_from_rf': False,
               'limitations': ['Sequential partial-band recordings, not one full-band waveform.',
                              'The 5 ms startup exclusion is a stated analysis choice, not a measured settling-time guarantee.',
                              'Strong events post-selected, no packet identity or synchronized modem logs.',
                              'Whole-cable coupling, receiver noise and interference contribute to every power estimate.',
                              'Different gains are not corrected to a common RF reference; no absolute dBm/Hz calibration.',
                              'No overruns reported does not prove continuous sampling or analog linearity.']}
    write_json_exclusive(args.output_dir/'summary.json', summary)
    fig, axes = plt.subplots(len(prepared), 2, figsize=(13, len(prepared)*2.6), constrained_layout=True)
    for index, (record, spectrum, _, _, _, _) in enumerate(prepared):
        f, density, mask = spectrum['frequency_hz'], spectrum['density'], spectrum['mask']
        axes[index, 0].plot(f[mask]/1e6, 10*np.log10(np.maximum(density[mask],1e-30)), lw=.8)
        gain = record['receiver']
        rejected = record['psd_status'].startswith('rejected')
        label = f"fc={record['center_frequency_hz']/1e6:g} MHz | IF{gain['if_gain_db']}/VGA{gain['vga_gain_db']}"
        axes[index, 0].set(title=label+(' | SATURATED: REJECTED' if rejected else ''), xlabel='RF frequency (MHz)', ylabel='PSD (dB re unit^2/Hz)')
        axes[index, 1].plot(spectrum['times_ms'], spectrum['power_db'], lw=.45, color='#b34a40' if rejected else '#2374ac')
        axes[index, 1].set(xlabel='Nominal sample time (ms)', ylabel='Band power (dB re unit^2)', title='After first 5 ms; not SNR')
        for axis in axes[index]:
            axis.grid(alpha=.25)
        np.savetxt(args.output_dir/(record['id']+'_psd.csv'),np.column_stack((f[mask],density[mask])),delimiter=',',header='frequency_hz,psd_sample_unit_squared_per_hz',comments='')
    fig.suptitle('HackRF new IQ | sequential subbands | uncalibrated | no SLAC/V2GTP decode', fontsize=13)
    fig.savefig(args.output_dir/'psd_and_power.png',dpi=140)
    plt.close(fig)
    details = [item for item in prepared if item[2] is not None]
    fig, axes = plt.subplots(len(details),2,figsize=(13,3.5*len(details)),constrained_layout=True)
    for index,(record,_,detail,entry,path,meta) in enumerate(details):
        intervals = entry['intervals']
        start = intervals['before'][0]-2000
        stop = intervals['after'][1]+2000
        z = read_interval(path, 'cs8', start, stop, 500_000)
        smooth = signal.convolve(np.abs(z)**2, np.ones(100)/100, mode='valid')
        times = (start+np.arange(len(smooth))+49.5)/meta['sample_rate_hz']*1000
        axes[index,0].plot(times,10*np.log10(np.maximum(smooth,1e-30)),lw=.8)
        for key,color in [('on','#f6c85f'),('before','#7ab5dc'),('after','#7ab5dc')]:
            a,b = intervals[key]
            axes[index,0].axvspan(a/meta['sample_rate_hz']*1000,b/meta['sample_rate_hz']*1000,color=color,alpha=.35,label=key)
        value = record['conditional_power']['conditional_signal_to_background_db']
        title = f"{record['center_frequency_hz']/1e6:g} MHz center: "+(f'conditional {value:.1f} dB' if value is not None else 'INCONCLUSIVE: background changed')
        axes[index,0].set(title=title,xlabel='Nominal sample time (ms)',ylabel='Sample power (dB re unit^2)')
        axes[index,0].legend(fontsize=8)
        f,on,before,after=detail
        for name,values in [('on',on),('before',before),('after',after)]:
            axes[index,1].plot(f/1e6,10*np.log10(np.maximum(values,1e-30)),lw=.9,label=name)
        c=meta['center_frequency_hz']/1e6
        axes[index,1].set(xlim=(c-4,c+4),xlabel='RF frequency (MHz)',ylabel='PSD (dB re unit^2/Hz)',title='512-point Welch PSD; backgrounds not independently verified')
        axes[index,1].legend(fontsize=8)
        for axis in axes[index]: axis.grid(alpha=.25)
    fig.suptitle('Selected bursts and adjacent backgrounds | no confirmed PLC/modem SNR',fontsize=13)
    fig.savefig(args.output_dir/'conditional_power.png',dpi=140)
    plt.close(fig)
    for record in records:
        power=record['conditional_power']
        print(json.dumps({'id':record['id'],'psd_status':record['psd_status'],'power_status':power['status'] if power else None,'conditional_db':power['conditional_signal_to_background_db'] if power else None}),flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
