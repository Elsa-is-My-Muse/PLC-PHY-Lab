"""Reproduce EXP-0013 from retained cs8 IQ; read-only, no RF device or decoder."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from scipy import signal

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.common import sha256_file, write_json_exclusive
from tools.find_slac_candidates import IQStream
from tools.iq_notch import ComplexNotch, NotchedIQStream
from tools.rf_metrics import (homeplug_frequency_diagnostics, psd_metadata, restore_rf_reference,
                              rf_mask, signal_background_metrics)


def db(x):
    return 10*np.log10(np.maximum(x, 1e-30))


def frequency_at(reader, position, center, config):
    # 20 us of left context avoids polyphase boundary effects. Left index maps
    # exactly to 1500 samples at 75 MS/s for this 16 MS/s recording.
    left, right = round(20e-6*reader.rate), round(170e-6*reader.rate)
    values = reader.read(position-left, position+right)
    up = restore_rf_reference(values, reader.rate, center)
    origin = round(left*75_000_000/reader.rate)
    return homeplug_frequency_diagnostics(up, origin, config['cfo_min_coherence'],
                                         config['cfo_max_estimator_difference_hz'])


def summarize(records):
    def span(values):
        values = [v for v in values if v is not None]
        return {'count': len(values), 'min': min(values), 'median': float(np.median(values)), 'max': max(values)} if values else {'count': 0}
    return {
        'events': len(records),
        'conditional_masked_ratio_db': span([r['power']['masked']['conditional_signal_to_background_db'] for r in records]),
        'dc_only_ratio_db': span([r['power']['dc_only']['conditional_signal_to_background_db'] for r in records]),
        'absolute_background_difference_db': span([abs(r['power']['masked']['before_after_difference_db']) for r in records]),
        'maximum_background_quarter_band_difference_db': max(abs(v) for r in records for v in r['power']['masked']['background_quarter_band_differences_db'] if v is not None),
        'total_cs8_rail_components_in_measurement_windows': sum(sum(r['power']['masked']['cs8_rail_component_counts'].values()) for r in records),
        'notched_preamble_diagnostic_hz': span([r['frequency']['notched']['preamble']['principal_offset_hz'] for r in records]),
        'notched_cp_diagnostic_hz': span([r['frequency']['notched']['frame_control_cp']['principal_offset_hz'] for r in records]),
        'additional_notches_preamble_diagnostic_hz': span([r['frequency']['additional_notches']['preamble']['principal_offset_hz'] for r in records]),
        'additional_notches_cp_diagnostic_hz': span([r['frequency']['additional_notches']['frame_control_cp']['principal_offset_hz'] for r in records]),
        'additional_notches_crosscheck_pass_diagnostic_only': sum(r['frequency']['additional_notches']['status']=='crosscheck_pass_diagnostic_only' for r in records),
        'idle_additional_notches_low_coherence_count': sum(r['frequency']['idle_additional_notches']['status']=='inconclusive_low_coherence' for r in records),
        'notched_crosscheck_pass_diagnostic_only': sum(r['frequency']['notched']['status']=='crosscheck_pass_diagnostic_only' for r in records),
        'idle_notched_low_coherence_count': sum(r['frequency']['idle_notched']['status']=='inconclusive_low_coherence' for r in records),
        'absolute_frequency_offset_status': 'not_established',
        'contaminated_background_controls_rejected': sum(r['contaminated_background_control']['status']=='rejected' for r in records),
        'max_ratio_span_across_nfft_db': max(max(v['conditional_signal_to_background_db'] for v in r['fft_sensitivity'] if v['conditional_signal_to_background_db'] is not None)-min(v['conditional_signal_to_background_db'] for v in r['fft_sensitivity'] if v['conditional_signal_to_background_db'] is not None) for r in records),
        'max_ratio_span_across_background_window_shifts_db': max(max(v['conditional_signal_to_background_db'] for v in r['background_window_sensitivity'] if v['conditional_signal_to_background_db'] is not None)-min(v['conditional_signal_to_background_db'] for v in r['background_window_sensitivity'] if v['conditional_signal_to_background_db'] is not None) for r in records),
        'scope': 'Nine success-selected events; same receiver gain and recording. Not full-band SNR or oscillator calibration.',
    }


def plot_outputs(output, records, densities, frequencies, temporal, config):
    # Equal average over nine events, not an average of dB values.
    averages = {key: np.mean([d[key] for d in densities], axis=0) for key in ('on','before','after')}
    mask = rf_mask(frequencies, config['band_hz'], config['excluded_bands_hz'])
    with (output/'mean_psd.csv').open('x',newline='',encoding='utf-8') as file:
        writer=csv.writer(file,lineterminator='\n')
        writer.writerow(['rf_frequency_hz','on_unit2_per_hz','before_unit2_per_hz','after_unit2_per_hz','selected_for_masked_ratio'])
        writer.writerows(zip(frequencies,averages['on'],averages['before'],averages['after'],mask.astype(int)))
    fig,axes=plt.subplots(2,1,figsize=(12,9),layout='constrained')
    for name,d in averages.items():
        axes[0].plot(frequencies/1e6,db(d),label=name,lw=1)
    for a,b in config['excluded_bands_hz']:
        axes[0].axvspan(a/1e6,b/1e6,color='grey',alpha=.25)
    for a,b in [(6,7),(21,22)]:
        axes[0].axvspan(a,b,color='grey',alpha=.12)
    axes[0].set(xlim=(6,22),xlabel='RF frequency (MHz)',ylabel='PSD (dB re 1 unit^2/Hz)',
                title='Original IQ PSD: nine-event linear mean; shaded bins excluded only from masked ratio')
    axes[0].legend();axes[0].grid(alpha=.25)
    t,f,d=temporal[0]
    image=axes[1].pcolormesh(t,f/1e6,db(d),shading='auto',vmin=-110,vmax=-82,cmap='viridis')
    axes[1].set(xlabel='Saved-sample time from event-00 preamble (ms)',ylabel='RF frequency (MHz)',
                title='Original IQ waterfall; display scale clips strong line, original data retained')
    fig.colorbar(image,ax=axes[1],label='dB re 1 unit^2/Hz')
    fig.suptitle('Uncalibrated receiver PSD | 16 MS/s, center 14 MHz | not CP-PE dBm/Hz')
    fig.savefig(output/'psd.png',dpi=145);plt.close(fig)

    fig,axes=plt.subplots(3,3,figsize=(15,10),layout='constrained')
    colors={'before':'tab:green','on':'tab:orange','after':'tab:purple'}
    for ax,row,(t,f,d) in zip(axes.flat,records,temporal):
        m=rf_mask(f,config['band_hz'],config['excluded_bands_hz'])
        p=np.sum(d[m],axis=0)*(f[1]-f[0])
        ax.plot(t,db(p),lw=.8)
        for name,(a,b) in config['intervals_relative_us'].items():
            ax.axvspan(a/1000,b/1000,color=colors[name],alpha=.3,label=name)
        value=row['power']['masked']['conditional_signal_to_background_db']
        title=f"{row['id']}: {value:.2f} dB conditional" if value is not None else f"{row['id']}: REJECTED"
        ax.set(title=title,xlabel='ms from preamble',ylabel='Masked band power (dB re unit^2)',ylim=(-30,-19))
        ax.grid(alpha=.25)
    axes.flat[0].legend(fontsize=8)
    fig.suptitle('Same selected windows for all nine events | 7-21 MHz, 14/16 MHz exclusions | no noise-only reference')
    fig.savefig(output/'measurement_windows.png',dpi=140);plt.close(fig)

    fig,axes=plt.subplots(2,1,figsize=(12,9),layout='constrained')
    ids=np.arange(len(records))
    for mode,label in [('dc_only','DC excluded; 16 MHz interference retained'),('masked','DC and 16 MHz bands excluded')]:
        values=[r['power'][mode]['conditional_signal_to_background_db'] for r in records]
        axes[0].plot(ids,[np.nan if v is None else v for v in values],'o-',label=label)
    axes[0].set(xlabel='Selected event index',ylabel='Conditional S/background (dB)',
                title='Different frequency masks define different ratios; neither is modem SNR')
    axes[0].legend();axes[0].grid(alpha=.25)
    for key,label in [('preamble','Preamble 5.12 us'),('frame_control_cp','FC CP 40.96 us')]:
        values=[r['frequency']['notched'][key]['principal_offset_hz'] for r in records]
        axes[1].plot(ids,values,'o-',label=label)
        lower=[min(x[key]['principal_offset_hz'] for x in r['frequency']['notched']['timing_sensitivity']) for r in records]
        upper=[max(x[key]['principal_offset_hz'] for x in r['frequency']['notched']['timing_sensitivity']) for r in records]
        axes[1].vlines(ids,lower,upper,alpha=.5)
    axes[1].axhline(0,color='black',lw=.5)
    axes[1].set(xlabel='Selected event index',ylabel='Principal relative offset diagnostic (Hz)',
                title='After labeled 16 MHz notch: estimator disagreement remains; bars are timing sensitivity, NOT confidence intervals')
    axes[1].legend();axes[1].grid(alpha=.25)
    fig.suptitle('Conditional power measurements and unvalidated frequency-offset diagnostics')
    fig.savefig(output/'metrics.png',dpi=145);plt.close(fig)

    fig,grid=plt.subplots(2,2,figsize=(13,9),layout='constrained')
    axes=list(grid.flat)
    for method,label in [('preamble','Preamble'),('frame_control_cp','FC CP')]:
        axes[0].plot(ids,[r['frequency']['raw'][method]['principal_offset_hz'] for r in records],'o-',label=label)
        axes[1].plot(ids,[r['frequency']['raw'][method]['coherence'] for r in records],'o-',label=label+' raw')
        axes[1].plot(ids,[r['frequency']['idle_additional_notches'][method]['coherence'] for r in records],'x--',label=label+' idle, 3 notches')
        axes[2].plot(ids,[r['frequency']['additional_notches'][method]['principal_offset_hz'] for r in records],'o-',label=label)
    for mode,label in [('notched','16 MHz only'),('additional_notches','16, 14, 13.56 MHz')]:
        axes[3].plot(ids,[abs(r['frequency'][mode]['preamble_minus_cp_hz']) for r in records],'o-',label=label)
    axes[0].set(title='Raw strong tone dominates frequency estimates',ylabel='Principal offset diagnostic (Hz)',xlabel='Event index')
    axes[1].set(title='High lag coherence alone is not validity',ylabel='Normalized lag coherence',xlabel='Event index',ylim=(0,1.05))
    axes[1].axhline(config['cfo_min_coherence'],color='grey',ls=':')
    axes[2].set(title='Additional 14 / 13.56 MHz notch sensitivity',ylabel='Principal offset diagnostic (Hz)',xlabel='Event index')
    axes[3].set(title='Nominal preamble vs CP disagreement',ylabel='Absolute difference (Hz)',xlabel='Event index')
    axes[3].axhline(config['cfo_max_estimator_difference_hz'],color='grey',ls=':',label='500 Hz diagnostic screen')
    for ax in axes: ax.legend(fontsize=8);ax.grid(alpha=.25)
    fig.suptitle('Frequency diagnostics: filter-sensitive estimates, no calibrated oscillator error')
    fig.savefig(output/'frequency_controls.png',dpi=145);plt.close(fig)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session',type=Path,required=True)
    parser.add_argument('--output-dir',type=Path,required=True)
    parser.add_argument('--verify-source',action='store_true')
    args=parser.parse_args()
    config_path=Path(__file__).with_name('profile.json')
    config=json.loads(config_path.read_text(encoding='utf-8'))
    reader=IQStream(args.session)
    center=reader.metadata['center_frequency_hz']
    if reader.rate!=config['sample_rate_hz'] or center!=config['center_frequency_hz']:
        raise ValueError('Recording settings differ from the experiment profile')
    if len(reader.parts)!=1 or reader.samples*2!=config['source_byte_count']:
        raise ValueError('Expected the retained 120-second source file')
    source=reader.parts[0][2]
    if reader.parts[0][3]['sha256']!=config['source_sha256']:
        raise ValueError('Source metadata hash differs from this experiment')
    if args.output_dir.exists():
        raise FileExistsError('Use a new output directory; existing results are never overwritten')
    if args.verify_source and sha256_file(source)!=config['source_sha256']:
        raise ValueError('Source SHA256 verification failed')
    args.output_dir.mkdir(parents=True,exist_ok=False)
    notch=ComplexNotch(reader.rate,center,config['cfo_notch_rf_hz'])
    filtered=NotchedIQStream(reader,notch)
    additional=filtered
    additional_description=[]
    for rf in config['cfo_additional_notch_sensitivity_rf_hz']:
        extra=ComplexNotch(reader.rate,center,rf)
        additional=NotchedIQStream(additional,extra)
        additional_description.append(extra.description)
    records=[]; densities=[]; temporal=[]
    for event in config['events']:
        position=event['preamble_sample']
        bounds={k:[position+round(a*reader.rate/1e6),position+round(b*reader.rate/1e6)]
                for k,(a,b) in config['intervals_relative_us'].items()}
        windows={k:reader.read(*v) for k,v in bounds.items()}
        def power(band,excluded,nfft):
            return signal_background_metrics(windows['on'],windows['before'],windows['after'],reader.rate,center,
                band,excluded,nfft,config['max_background_difference_db'],config['max_background_subband_difference_db'])
        modes={}
        for mode,band,excluded in [('all_bins',config['band_hz'],[]),('dc_only',config['band_hz'],config['excluded_bands_hz'][:1]),
                                    ('masked',config['band_hz'],config['excluded_bands_hz']),
                                    ('central_10_18_masked',[10e6,18e6],config['excluded_bands_hz'])]:
            modes[mode],frequencies,spectra=power(band,excluded,config['nfft'])
        densities.append(spectra)
        sensitivity=[dict(nfft=n,**power(config['band_hz'],config['excluded_bands_hz'],n)[0]) for n in config['nfft_sensitivity']]
        def alternate_background(interval, shift_us=0):
            a,b=interval
            earlier=reader.read(position+round((a+shift_us)*reader.rate/1e6),position+round((b+shift_us)*reader.rate/1e6))
            a,b=config['intervals_relative_us']['after']
            later=reader.read(position+round((a+shift_us)*reader.rate/1e6),position+round((b+shift_us)*reader.rate/1e6))
            return signal_background_metrics(windows['on'],earlier,later,reader.rate,center,config['band_hz'],
                config['excluded_bands_hz'],config['nfft'],config['max_background_difference_db'],config['max_background_subband_difference_db'])[0]
        bad_background=alternate_background(config['contaminated_background_control_relative_us'])
        background_sensitivity=[dict(shift_us=shift,**alternate_background(config['intervals_relative_us']['before'],shift))
                                for shift in config['background_window_shift_sensitivity_us']]
        frequency={name:frequency_at(stream,position,center,config) for name,stream in [('raw',reader),('notched',filtered),('additional_notches',additional)]}
        idle_position=position+round(config['cfo_idle_anchor_relative_us']*reader.rate/1e6)
        frequency['idle_notched']=frequency_at(filtered,idle_position,center,config)
        frequency['idle_additional_notches']=frequency_at(additional,idle_position,center,config)
        fraction={}
        for name,d in spectra.items():
            spur=(frequencies>=15.875e6)&(frequencies<16.125e6)
            fraction[name]=float(np.sum(d[spur])/np.sum(d))
        row={'id':event['id'],'preamble_sample':position,'saved_sample_seconds':position/reader.rate,
             'intervals_original_samples':bounds,'power':modes,'fft_sensitivity':sensitivity,'frequency':frequency,
             'raw_full_spectrum_power_fraction_in_16mhz_exclusion':fraction,
             'contaminated_background_control':bad_background,'background_window_sensitivity':background_sensitivity}
        records.append(row)
        # Six milliseconds per event; no full-record copy or dense time trace.
        values=reader.read(position-round(.002*reader.rate),position+round(.004*reader.rate))
        f,t,d=signal.spectrogram(values,fs=reader.rate,window='hann',nperseg=512,noverlap=256,
                              detrend=False,return_onesided=False,scaling='density',mode='psd')
        temporal.append((t*1000-2,np.fft.fftshift(f)+center,np.fft.fftshift(d,axes=0)))
        print(json.dumps({'event':event['id'],'masked_ratio_db':modes['masked']['conditional_signal_to_background_db'],
                          'frequency_status':frequency['notched']['status']}),flush=True)
    report={'schema':'plc-phy-lab.rf-measurements.v1','source':'hardware','created_at_utc':datetime.now(timezone.utc).isoformat(),
            'source_sha256':config['source_sha256'],'source_hash_verified_this_run':args.verify_source,
            'profile_sha256':sha256_file(config_path),
            'code_sha256':{p.relative_to(ROOT).as_posix():sha256_file(p) for p in [Path(__file__),ROOT/'tools/rf_metrics.py',ROOT/'tools/iq_notch.py',ROOT/'tools/analyze_iq.py']},
            'recording_settings':{k:reader.metadata[k] for k in ['sample_rate_hz','center_frequency_hz','analog_bandwidth_hz','if_gain_db','vga_gain_db','rf_amp','antenna_power','setup']},
            'psd':psd_metadata(reader.rate,config['nfft']),'frequency_preprocessing':notch.description,
            'additional_frequency_notch_sensitivity':additional_description,
            'profile':config,'summary':summarize(records),'events':records,
            'limits':['Success-selected events, not a population estimate or full recording scan',
                      'Background windows visually selected; no independent transmitter-off/terminated-input reference',
                      'PSD and power are digital receiver units, not calibrated dBm or CP-PE power',
                      'CFO diagnostics do not separate TX/RX oscillator, sampling-clock, channel or interference effects',
                      'No new IQ recording, decoded payload, key processing or RF transmission']}
    plot_outputs(args.output_dir,records,densities,frequencies,temporal,config)
    write_json_exclusive(args.output_dir/'report.json',report)
    with (args.output_dir/'events.csv').open('x',newline='',encoding='utf-8') as file:
        writer=csv.writer(file,lineterminator='\n')
        writer.writerow(['event','preamble_sample','saved_seconds','masked_conditional_db','dc_only_conditional_db',
                         'background_before_after_db','notched_preamble_hz','notched_cp_hz','frequency_status'])
        for r in records:
            writer.writerow([r['id'],r['preamble_sample'],r['saved_sample_seconds'],r['power']['masked']['conditional_signal_to_background_db'],
                             r['power']['dc_only']['conditional_signal_to_background_db'],r['power']['masked']['before_after_difference_db'],
                             r['frequency']['notched']['preamble']['principal_offset_hz'],r['frequency']['notched']['frame_control_cp']['principal_offset_hz'],
                             r['frequency']['notched']['status']])
    print(json.dumps(report['summary'],indent=2),flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
