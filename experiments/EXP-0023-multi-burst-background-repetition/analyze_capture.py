"""Offline exploratory multi-burst power and repetition controls; no decoder."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))

import numpy as np
from tools.audit_native_capture import audit_session
from tools.burst_windows import select_energy_supports
from tools.common import sha256_file,write_json_exclusive
from tools.compare_tuned_psd import matching_receiver_settings,db
from tools.find_slac_candidates import IQStream,normalized_correlation,template_at_rate
from tools.inspect_fine_time import scan
from tools.iq_notch import ComplexNotch,NotchedIQStream
from tools.record_rawio import mode_confirmed
from tools.rf_metrics import (homeplug_frequency_diagnostics,psd_metadata,
    restore_rf_reference,signal_background_metrics)


def write_csv(path,fields,rows):
    with path.open('x',encoding='utf-8',newline='') as handle:
        writer=csv.writer(handle,lineterminator='\n')
        writer.writerow(fields)
        writer.writerows(rows)


def span(values):
    good=[float(v) for v in values if v is not None]
    return {'count':len(good),'min':min(good),'median':float(np.median(good)),
            'max':max(good)} if good else {'count':0}


def filtered_reader(raw,frequencies):
    reader=raw
    for frequency in frequencies:
        reader=NotchedIQStream(reader,ComplexNotch(raw.rate,
            raw.metadata['center_frequency_hz'],frequency))
    return reader


def template_peak(reader,template,anchor,config):
    start,stop=(anchor+round(t*reader.rate/1e6)
                for t in config['template_search_start_offsets_us'])
    values=reader.read(start,stop+len(template))
    correlations=normalized_correlation(values,template)
    peak=int(np.argmax(correlations))
    return {'sample':start+peak,'maximum_correlation':float(correlations[peak]),
        'candidate_start_interval_saved_samples':[start,stop+1],
        'candidate_starts_searched':len(correlations),
        'relative_to_control_anchor_us':peak*1e6/reader.rate+
            config['template_search_start_offsets_us'][0],
        'screen_pass':bool(correlations[peak]>=config['template_screen_minimum_correlation']),
        'screen_is_not_protocol_or_crc_validation':True}


def frequency_at(reader,position,config):
    left=round(config['cfo_anchor_left_us']*reader.rate/1e6)
    right=round(config['cfo_anchor_right_us']*reader.rate/1e6)
    values=reader.read(position-left,position+right)
    restored=restore_rf_reference(values,reader.rate,reader.metadata['center_frequency_hz'])
    return homeplug_frequency_diagnostics(restored,round(left*75000000/reader.rate),
        config['cfo_min_coherence'],config['cfo_max_estimator_difference_hz'])


def measurement(stream,anchor,config,*,nfft=None,shift_us=0,band=None):
    intervals=config['intervals_from_energy_support_start_us']
    windows={name:[anchor+round((t+(shift_us if name!='on' else 0))*stream.rate/1e6)
                   for t in bounds] for name,bounds in intervals.items()}
    values={name:stream.read(*bounds) for name,bounds in windows.items()}
    result,rf,spectra=signal_background_metrics(values['on'],values['before'],values['after'],
        stream.rate,stream.metadata['center_frequency_hz'],band or config['band_hz'],
        config['excluded_bands_hz'],nfft=nfft or config['power_nfft'],
        max_background_difference_db=config['max_background_difference_db'],
        max_background_subband_difference_db=config['max_background_subband_difference_db'])
    return result,windows,rf,spectra


def compact_band(result):
    keys=('status','rejection_reasons','conditional_signal_to_background_db',
          'diagnostic_unqualified_ratio_db','on_to_background_db',
          'on_power_unit_squared','before_power_unit_squared','after_power_unit_squared',
          'before_after_difference_db','background_quarter_band_differences_db',
          'integrated_bandwidth_hz','requested_band_hz')
    return {key:result[key] for key in keys}


def run(session,previous,template_path,output):
    if output.exists():
        raise FileExistsError('Use a new output directory')
    profile_path=Path(__file__).with_name('profile.json')
    config=json.loads(profile_path.read_text(encoding='utf-8'))
    audits={'H':audit_session(session),'G':audit_session(previous)}
    streams={'H':IQStream(session),'G':IQStream(previous)}
    matching_receiver_settings(streams['H'].metadata,streams['G'].metadata)
    runtime={}
    for label,path in [('H',session),('G',previous)]:
        audit=audits[label]
        expected=config['source_sha256' if label=='H' else 'reference_sha256']
        if (audit['source_sha256']!=expected or audit['byte_count']!=96000000
                or audit['receiver_return_code']!=0 or audit['overruns_reported']!=0
                or not audit['capture_complete_reported']
                or streams[label].metadata['center_frequency_hz']!=14000000
                or not mode_confirmed((path/'receiver.local.log').read_bytes(),1)):
            raise ValueError('Capture identity or transport differs')
        runtime[label]=json.loads((path/'rawio-configuration.json').read_text(encoding='utf-8'))['runtime']
    if runtime['H']!=runtime['G'] or sha256_file(template_path)!=config['template_sha256']:
        raise ValueError('Runtime identities or template hash differ')
    rate=streams['H'].rate
    start,stop=(round(t*rate) for t in config['analysis_saved_seconds'])
    tracks={label:scan(stream,start,stop) for label,stream in streams.items()}
    settings=config['selection']
    if settings['nfft']!=2048 or settings['hop']!=1024:
        raise ValueError('This profile requires the established short-STFT settings')
    selected=select_energy_supports(tracks['H']['start_samples'],tracks['H']['powers'][:,1],
        rate=rate,nfft=settings['nfft'],start=start,stop=stop,
        threshold_db=settings['threshold_db_over_own_masked_median'],
        merge_gap_us=settings['merge_support_gaps_us'],duration_us=settings['support_duration_us'],
        strata=settings['time_strata'])
    if len(selected['selected'])!=settings['time_strata']:
        raise ValueError('Expected one energy support in each declared time stratum')
    readers={label:{mode:filtered_reader(stream,frequencies)
                   for mode,frequencies in config['frequency_notch_configurations'].items()}
             for label,stream in streams.items()}
    raw_template=template_at_rate(template_path,rate,14000000)
    templates={}
    for mode,frequencies in config['frequency_notch_configurations'].items():
        template=raw_template.copy()
        for frequency in frequencies:
            template=ComplexNotch(rate,14000000,frequency).apply(template)
        templates[mode]=template
    records=[]
    spectra_sum={label:{name:None for name in ('before','on','after')} for label in ('H','G')}
    for number,group in enumerate(selected['selected']):
        anchor=group['start_saved_sample']
        record={'id':f'event-{number:02d}','energy_selection':group}
        main,windows,rf,spectra=measurement(streams['H'],anchor,config)
        record['measurement_windows_saved_samples']=windows
        record['power']=main
        for label in ('H','G'):
            if label=='G':
                _,_,_,spectra=measurement(streams[label],anchor,config)
            for name,p in spectra.items():
                spectra_sum[label][name]=p.copy() if spectra_sum[label][name] is None else spectra_sum[label][name]+p
        record['fft_sensitivity']=[{'nfft':nfft,'metric':measurement(streams['H'],anchor,config,nfft=nfft)[0]}
            for nfft in config['power_nfft_sensitivity']]
        record['background_window_sensitivity']=[{'shift_us':shift,
            'metric':measurement(streams['H'],anchor,config,shift_us=shift)[0]}
            for shift in config['background_shift_sensitivity_us']]
        record['subbands']=[compact_band(measurement(streams['H'],anchor,config,
            band=(low,low+1000000))[0]) for low in range(*config['band_hz'],1000000)]
        controls={'H_on':('H',anchor), 'G_same_saved_time':('G',anchor)}
        controls.update({f'H_{name}':('H',anchor+round(offset*rate/1e6))
            for name,offset in config['same_file_control_anchor_offsets_us'].items()})
        record['template_correlation']={name:{mode:template_peak(readers[label][mode],templates[mode],position,config)
            for mode in templates} for name,(label,position) in controls.items()}
        refined=record['template_correlation']['H_on']['notch3']['sample']
        record['common_frequency_anchor_saved_sample']=refined
        # Identical anchor across preprocessing modes; no selection by frequency success.
        frequency_controls={'H_on':('H',refined),'G_same_saved_time':('G',refined)}
        frequency_controls.update({f'H_{name}':('H',refined+round(offset*rate/1e6))
            for name,offset in config['same_file_control_anchor_offsets_us'].items()})
        record['frequency']={name:{mode:frequency_at(readers[label][mode],position,config)
            for mode in templates} for name,(label,position) in frequency_controls.items()}
        records.append(record)
    count=len(records)
    spectra_mean={label:{name:p/count for name,p in spectra.items()} for label,spectra in spectra_sum.items()}
    summary={
        'events':count,'conditional_power_ratio_db':span([r['power']['conditional_signal_to_background_db'] for r in records]),
        'main_power_rejections':sum(r['power']['status']=='rejected' for r in records),
        'absolute_main_background_difference_db':span([abs(r['power']['before_after_difference_db']) for r in records]),
        'maximum_main_background_quarter_band_difference_db':max(abs(v) for r in records
            for v in r['power']['background_quarter_band_differences_db'] if v is not None),
        'subband_combinations':sum(len(r['subbands']) for r in records),
        'subband_rejections':sum(b['status']=='rejected' for r in records for b in r['subbands']),
        'fft_sensitivity_rejections':sum(v['metric']['status']=='rejected' for r in records for v in r['fft_sensitivity']),
        'background_shift_rejections':sum(v['metric']['status']=='rejected' for r in records for v in r['background_window_sensitivity']),
        'max_accepted_fft_ratio_span_db':max(max(v['metric']['conditional_signal_to_background_db'] for v in r['fft_sensitivity']
            if v['metric']['status']!='rejected')-min(v['metric']['conditional_signal_to_background_db'] for v in r['fft_sensitivity']
            if v['metric']['status']!='rejected') for r in records),
        'max_accepted_background_shift_ratio_span_db':max(max(v['metric']['conditional_signal_to_background_db'] for v in r['background_window_sensitivity']
            if v['metric']['status']!='rejected')-min(v['metric']['conditional_signal_to_background_db'] for v in r['background_window_sensitivity']
            if v['metric']['status']!='rejected') for r in records),
        'template':{},'frequency':{}}
    for context in records[0]['template_correlation']:
        summary['template'][context]={mode:span([r['template_correlation'][context][mode]['maximum_correlation'] for r in records])
            for mode in templates}
    for context in records[0]['frequency']:
        summary['frequency'][context]={}
        for mode in templates:
            rows=[r['frequency'][context][mode] for r in records]
            statuses={status:sum(row['status']==status for row in rows) for status in sorted(set(row['status'] for row in rows))}
            summary['frequency'][context][mode]={'statuses':statuses,
                'preamble_principal_diagnostic_hz':span([row['preamble']['principal_offset_hz'] for row in rows]),
                'cp_principal_diagnostic_hz':span([row['frame_control_cp']['principal_offset_hz'] for row in rows]),
                'median_absolute_estimator_difference_hz':float(np.median([abs(row['preamble_minus_cp_hz']) for row in rows]))}
    report={'schema':'plc-phy-lab.multiburst-background-repetition.v1',
        'created_at_utc':datetime.now(timezone.utc).isoformat(),'profile':config,'capture_audits':audits,
        'summary':summary,'energy_selection':selected,'events':records,
        'psd':psd_metadata(rate,config['power_nfft']),
        'new_iq_bytes':0,'protocol_decoder_run':False,'absolute_psd_dbm_per_hz':None,
        'reported_plc_packet_snr_db':None,'reported_device_frequency_offset_hz':None,
        'operator_state':json.loads((session/'operator-observations.local.json').read_text(encoding='utf-8')),
        'metadata_provenance_sha256':{label:{name:sha256_file(stream.directory/name) for name in (
            'session.json','session-recorder-defaults.local.json','operator-observations.local.json','rawio-configuration.json')}
            for label,stream in streams.items()},
        'limitations':[
            'Selection, masks and windows are exploratory after inspecting H; groups are energy supports, not verified packets.',
            'Background includes receiver noise, ambient interference and potentially missed traffic; analog linearity not established.',
            'Power metrics use original IQ and declared integration exclusions; notches are only for repetition diagnostics.',
            'Template maximum is a screened candidate, not CRC validation, SLAC/V2GTP decoding, source identity or packet count.',
            'Same-file flank controls can contain missed traffic; same-saved-time G is a separate, unsynchronized recording.',
            'Template controls use equal numbers of candidate sample starts, but matched anchors remain success-selected within search windows.',
            'Frequency estimators share the notch3-aligned anchor; filtering removes desired energy and may bias both methods.',
            'Principal-frequency diagnostics are aliased and include receiver clock, sample clock, channel and interference effects.',
            'Passing a coherence/disagreement screen does not validate absolute CFO; every rejection retained.',
            'H has eight rail components near 69 us, outside the fixed analysis interval; zero reported overruns does not prove continuity.',
            'User startup and inherited RFID-off instructions are context, not independently observed physical activity.'],
        'code_sha256':{str(p.relative_to(ROOT)).replace('\\','/'):sha256_file(p) for p in (
            Path(__file__),profile_path,ROOT/'tools/burst_windows.py',ROOT/'tools/rf_metrics.py',
            ROOT/'tools/iq_notch.py',ROOT/'tools/find_slac_candidates.py',ROOT/'tools/inspect_fine_time.py')}}
    # Publish only declared non-sensitive operator state, never the machine path.
    report['operator_state']={key:report['operator_state'][key] for key in (
        'plc_state','state_independently_verified','rfid_state','rfid_field_off_independently_verified',
        'power_stage_state','connections_independently_verified','clamp_closure_independently_verified')}
    output.mkdir(parents=True,exist_ok=False)
    write_json_exclusive(output/'report.json',report)
    write_csv(output/'selected-events.csv',['id','stratum','energy_start_saved_sample','energy_stop_saved_sample',
        'common_frequency_anchor_saved_sample','conditional_ratio_db','background_before_after_db','power_status'],
        ([r['id'],r['energy_selection']['stratum_index'],r['energy_selection']['start_saved_sample'],
          r['energy_selection']['stop_saved_sample'],r['common_frequency_anchor_saved_sample'],
          r['power']['conditional_signal_to_background_db'],r['power']['before_after_difference_db'],r['power']['status']]
         for r in records))
    write_csv(output/'subband-metrics.csv',['id','rf_low_hz','rf_high_hz','integrated_bandwidth_hz',
        'conditional_ratio_db','unqualified_diagnostic_ratio_db','background_before_after_db','status','rejection_reasons'],
        ([r['id'],*b['requested_band_hz'],b['integrated_bandwidth_hz'],b['conditional_signal_to_background_db'],
          b['diagnostic_unqualified_ratio_db'],b['before_after_difference_db'],b['status'],';'.join(b['rejection_reasons'])]
         for r in records for b in r['subbands']))
    write_csv(output/'mean-selected-psd.csv',['rf_hz']+[f'{label}_{name}_psd_unit2_per_hz'
        for label in ('H','G') for name in ('before','on','after')],
        zip(rf,*(spectra_mean[label][name] for label in ('H','G') for name in ('before','on','after'))))
    fields=['id','context','mode','maximum_template_correlation','template_maximum_saved_sample',
        'frequency_status','preamble_principal_hz','preamble_coherence','cp_principal_hz','cp_coherence','estimator_difference_hz']
    write_csv(output/'repetition-diagnostics.csv',fields,
        ([r['id'],context,mode,r['template_correlation'][context][mode]['maximum_correlation'],
          r['template_correlation'][context][mode]['sample'],f['status'],
          f['preamble']['principal_offset_hz'],f['preamble']['coherence'],
          f['frame_control_cp']['principal_offset_hz'],f['frame_control_cp']['coherence'],f['preamble_minus_cp_hz']]
         for r in records for context in r['frequency'] for mode,f in r['frequency'][context].items()))
    make_plots(output,records,tracks,rf,spectra_mean,config)
    return report


def make_plots(output,records,tracks,rf,spectra_mean,config):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(2,1,figsize=(13,8),layout='constrained')
    ids=np.arange(len(records))
    ratios=[r['power']['conditional_signal_to_background_db'] for r in records]
    axes[0].plot(ids,ratios,'o-',label='Conditional excess/background; 12 MHz mask')
    axes[0].set(xlabel='Selected time-stratum index',ylabel='Conditional ratio (dB)',ylim=(0,8),
        title='H: first qualifying energy support per stratum; not protocol-verified SNR')
    axes[0].grid(alpha=.25)
    axes[0].legend(fontsize=8)
    values=np.array([[b['conditional_signal_to_background_db'] if b['status']!='rejected' else np.nan
                       for b in r['subbands']] for r in records])
    image=axes[1].imshow(values.T,origin='lower',aspect='auto',vmin=-5,vmax=12,cmap='viridis',
        extent=(-.5,len(records)-.5,7.5,20.5))
    axes[1].set(xlabel='Selected time-stratum index',ylabel='1 MHz band lower edge (MHz)',
        title='Same raw-IQ windows; fixed exclusions retained; rejected estimates left blank',yticks=np.arange(8,21))
    fig.colorbar(image,ax=axes[1],label='Conditional excess/background (dB)')
    fig.savefig(output/'multi-burst-power.png',dpi=140)
    plt.close(fig)

    fig,axes=plt.subplots(2,1,figsize=(13,8),layout='constrained')
    for label,style in [('H','-'),('G','--')]:
        for name,color in [('before','tab:green'),('on','tab:orange'),('after','tab:purple')]:
            axes[0].plot(rf/1e6,db(spectra_mean[label][name]),style,color=color,lw=.8,label=f'{label} {name}')
    for low,high in config['excluded_bands_hz']:
        axes[0].axvspan(low/1e6,high/1e6,color='gray',alpha=.18)
    axes[0].set(xlim=(8,21),xlabel='RF (MHz)',ylabel='dB re 1 unit^2/Hz',
        title='Ten-window linear mean of ORIGINAL IQ PSD; G uses same saved-time windows')
    axes[0].legend(ncol=3,fontsize=8)
    axes[0].grid(alpha=.25)
    contexts=['H_on','H_before','H_after','G_same_saved_time']
    for context,shift in zip(contexts,(-.24,-.08,.08,.24)):
        axes[1].plot(ids+shift,[r['template_correlation'][context]['notch3']['maximum_correlation'] for r in records],
            'o',ms=5,label=context)
    axes[1].axhline(config['template_screen_minimum_correlation'],color='gray',ls='--',lw=.8)
    axes[1].set(ylim=(0,1),xlabel='Selected time-stratum index',ylabel='Maximum normalized correlation',
        title='Fixed 16/14/13.56 MHz notches; equal search widths; correlation is not a decoded frame')
    axes[1].legend(fontsize=8)
    axes[1].grid(alpha=.25)
    fig.savefig(output/'psd-template-controls.png',dpi=140)
    plt.close(fig)

    fig,axes=plt.subplots(2,2,figsize=(13,9),layout='constrained')
    for mode,ax in zip(('raw','notch16','notch3'),axes.flat):
        for key,label in [('preamble','5.12 us repetition'),('frame_control_cp','40.96 us CP')]:
            rows=[r['frequency']['H_on'][mode] for r in records]
            ax.plot(ids,[row[key]['principal_offset_hz'] for row in rows],'o-',label=label)
        passed=[r['frequency']['H_on'][mode]['status']=='crosscheck_pass_diagnostic_only' for r in records]
        ax.set(title=f'{mode}: {sum(passed)}/10 pass existing screen; not validated CFO',
            xlabel='Selected time-stratum index',ylabel='Principal diagnostic (Hz)')
        ax.legend(fontsize=8)
        ax.grid(alpha=.25)
    ax=axes.flat[3]
    for context,style in [('H_on','o-'),('H_before','x--'),('H_after','+--'),('G_same_saved_time','s--')]:
        ax.plot(ids,[r['frequency'][context]['notch3']['preamble']['coherence'] for r in records],style,label=context)
    ax.axhline(config['cfo_min_coherence'],color='gray',ls=':',lw=.8)
    ax.set(ylim=(0,1.05),title='Preamble coherence after three fixed notches; context controls',
        xlabel='Selected time-stratum index',ylabel='Normalized lag coherence')
    ax.legend(fontsize=8)
    ax.grid(alpha=.25)
    fig.suptitle('Same refined anchor in all modes; failures retained; absolute device CFO unreported')
    fig.savefig(output/'frequency-controls.png',dpi=140)
    plt.close(fig)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session',type=Path,required=True)
    parser.add_argument('--previous',type=Path,required=True)
    parser.add_argument('--template',type=Path,default=ROOT/'.cache/hpgp-emis-rx/hpgprx/ref-data/HPAV1.1HybridPreamble.float')
    parser.add_argument('--output-dir',type=Path,required=True)
    args=parser.parse_args()
    result=run(args.session,args.previous,args.template,args.output_dir)
    print(json.dumps(result['summary'],indent=2))
