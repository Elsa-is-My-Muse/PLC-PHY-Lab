"""Offline H/J comparison after user-reported PLC stop; audit failed I too."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np
from tools.audit_native_capture import audit_session
from tools.burst_windows import select_energy_supports
from tools.common import sha256_file, write_json_exclusive
from tools.compare_pad_background import power_change
from tools.compare_reader_background import validate_pair
from tools.compare_tuned_psd import analyze_capture, db
from tools.find_slac_candidates import IQStream, normalized_correlation, template_at_rate
from tools.inspect_fine_time import scan, summarize
from tools.iq_notch import ComplexNotch, NotchedIQStream
from tools.rf_metrics import psd_metadata, rf_mask, signal_background_metrics


def write_csv(path, fields, rows):
    with path.open('x', encoding='utf-8', newline='') as handle:
        writer = csv.writer(handle, lineterminator='\n')
        writer.writerow(fields)
        writer.writerows(rows)


def span(values):
    return {'min': float(min(values)), 'median': float(np.median(values)),
            'max': float(max(values))}


def state(directory):
    obs = json.loads((directory/'operator-observations.local.json').read_text(encoding='utf-8'))
    return {key: obs[key] for key in ('plc_state', 'state_independently_verified',
        'rfid_state', 'rfid_field_off_independently_verified', 'power_stage_state',
        'connections_independently_verified', 'clamp_closure_independently_verified')}


def windows(stream, anchor, config):
    positions = {name: [anchor+round(us*stream.rate/1e6) for us in interval]
        for name, interval in config['intervals_from_energy_support_start_us'].items()}
    iq = {name: stream.read(*bounds) for name, bounds in positions.items()}
    result, _, _ = signal_background_metrics(iq['on'], iq['before'], iq['after'],
        stream.rate, stream.metadata['center_frequency_hz'], config['band_hz'],
        config['excluded_bands_hz'], nfft=config['window_power_nfft'],
        max_background_difference_db=config['background_total_threshold_db'],
        max_background_subband_difference_db=config['background_quarter_threshold_db'])
    return result, positions


def template_search(reader, template, anchor, config):
    start, stop = [anchor+round(us*reader.rate/1e6)
                  for us in config['template_search_start_offsets_us']]
    values = reader.read(start, stop+len(template))
    correlation = normalized_correlation(values, template)
    peak = int(np.argmax(correlation))
    return {'candidate_starts_searched': len(correlation),
        'peak_saved_sample': start+peak, 'maximum_correlation': float(correlation[peak]),
        'screen_pass': bool(correlation[peak] >= config['template_screen_minimum_correlation']),
        'screen_is_not_protocol_validation': True}


def run(started, failed, stopped, template_path, output):
    if output.exists():
        raise FileExistsError('Use a new output directory')
    profile_path = Path(__file__).with_name('profile.json')
    config = json.loads(profile_path.read_text(encoding='utf-8'))
    prior_path = ROOT/config['prior_report_path']
    if sha256_file(prior_path) != config['prior_report_sha256']:
        raise ValueError('Frozen H anchor report differs')
    prior = json.loads(prior_path.read_text(encoding='utf-8'))
    locations = {'H': started, 'I': failed, 'J': stopped}
    audits = {name: audit_session(path) for name, path in locations.items()}
    for name, audit in audits.items():
        if (audit['source_sha256'] != config['source_sha256'][name]
                or audit['byte_count'] != 96000000 or audit['receiver_return_code'] != 0
                or not audit['capture_complete_reported']):
            raise ValueError('Unexpected capture identity or completeness')
    if audits['I']['overruns_reported'] != 1:
        raise ValueError('Expected failed I with one reported overrun')
    begin, end = config['analysis_saved_seconds']
    results = {name: analyze_capture(locations[name], begin, end, config['mean_psd_nfft'])
               for name in ('H', 'J')}
    receiver = validate_pair(results['H'], results['J'])
    states = {name: state(path) for name, path in locations.items()}
    for name, obs in states.items():
        if (obs['state_independently_verified'] is not False or
                obs['rfid_state'] != 'unpowered_by_user_instruction_inherited'):
            raise ValueError('Unexpected physical-state evidence')
        if name in ('I', 'J') and obs['plc_state'] != 'stopped_user_reported_actual_rf_silence_not_independently_verified':
            raise ValueError('A stopped control must have an explicit user report')
    streams = {name: IQStream(locations[name]) for name in ('H', 'J')}
    rate = receiver['sample_rate_hz']
    tracks = {name: scan(stream, round(begin*rate), round(end*rate),
        nfft=config['short_stft_nfft'], hop=config['short_stft_hop'])
        for name, stream in streams.items()}
    fine = {name: summarize(track) for name, track in tracks.items()}
    energy = {}
    for name, track in tracks.items():
        s = select_energy_supports(track['start_samples'], track['powers'][:,1],
            rate=rate, nfft=config['short_stft_nfft'], start=round(begin*rate),
            stop=round(end*rate), threshold_db=3, merge_gap_us=256,
            duration_us=(600,1500), strata=10)
        energy[name] = {key: value for key, value in s.items() if key not in ('groups', 'selected')}
        energy[name]['duration_qualified_groups'] = sum(g['qualifies_duration'] for g in s['groups'])
    if sha256_file(template_path) != config['template_sha256']:
        raise ValueError('Preamble template differs')
    template = template_at_rate(template_path, rate, 14000000)
    readers = streams.copy()
    for frequency in config['template_notches_hz']:
        template = ComplexNotch(rate, 14000000, frequency).apply(template)
        readers = {name: NotchedIQStream(reader, ComplexNotch(rate,14000000,frequency))
                   for name, reader in readers.items()}
    events = []
    for old in prior['events']:
        anchor = old['energy_selection']['start_saved_sample']
        metrics = {name: windows(stream, anchor, config) for name, stream in streams.items()}
        h, j = metrics['H'][0], metrics['J'][0]
        if not np.isclose(h['conditional_signal_to_background_db'],
                old['power']['conditional_signal_to_background_db'], rtol=0, atol=1e-10):
            raise ValueError('H fixed-window reproduction differs')
        searches = {name: template_search(reader, template, anchor, config)
                    for name, reader in readers.items()}
        if not np.isclose(searches['H']['maximum_correlation'],
                old['template_correlation']['H_on']['notch3']['maximum_correlation'],
                rtol=0, atol=1e-7):
            raise ValueError('Frozen H template result differs')
        h_background = (h['before_power_unit_squared']+h['after_power_unit_squared'])/2
        j_background = (j['before_power_unit_squared']+j['after_power_unit_squared'])/2
        cross_ratio = 10*np.log10((h['on_power_unit_squared']-j_background)/j_background)
        events.append({'id': old['id'], 'anchor_saved_sample': anchor,
            'windows_saved_samples': metrics['H'][1], 'H_local_power': h,
            'J_background_window_powers': {key: j[key] for key in (
                'on_power_unit_squared','before_power_unit_squared','after_power_unit_squared',
                'on_to_background_db','before_after_difference_db','background_quarter_band_differences_db')},
            'J_background_windows_are_not_known_signal_on_off': True,
            'H_local_background_over_J_background_db': float(10*np.log10(h_background/j_background)),
            'H_on_over_J_background_db': float(10*np.log10(h['on_power_unit_squared']/j_background)),
            'diagnostic_H_excess_over_separate_J_background_db': float(cross_ratio),
            'separate_record_subtraction_is_not_validated_packet_snr': True,
            'template': searches})
    captures = {name: result[0] for name, result in results.items()}
    comparison = {key: power_change(captures['J']['spectrum_summary'][key],
                                   captures['H']['spectrum_summary'][key]) for key in (
        'full_digital_band_power_unit2','common_band_power_unit2','masked_common_band_power_unit2')}
    comparison['features'] = {key: power_change(
        captures['J']['spectrum_summary']['feature_windows'][key]['integrated_power_unit2'],
        captures['H']['spectrum_summary']['feature_windows'][key]['integrated_power_unit2'])
        for key in captures['H']['spectrum_summary']['feature_windows']}
    subbands = []
    for index, band in enumerate(tracks['H']['bands']):
        hp = float(tracks['H']['mean_psd'] @ (rf_mask(tracks['H']['rf_hz'],
            band['band_hz'], band['excluded_bands_hz']).astype(float))*rate/config['short_stft_nfft'])
        jp = float(tracks['J']['powers'][:,index].mean())
        subbands.append({**band, 'H_mean_power_unit2': hp,'J_mean_power_unit2': jp,
                        'J_over_H_db': float(10*np.log10(jp/hp))})
    summary = {'masked_short_window': {name: fine[name][1] for name in fine},
        'H_local_conditional_ratio_db': span([e['H_local_power']['conditional_signal_to_background_db'] for e in events]),
        'H_local_background_over_separate_J_db': span([e['H_local_background_over_J_background_db'] for e in events]),
        'J_local_window_over_its_flanks_db': span([e['J_background_window_powers']['on_to_background_db'] for e in events]),
        'separate_record_diagnostic_H_excess_over_J_db': span([e['diagnostic_H_excess_over_separate_J_background_db'] for e in events]),
        'template': {name: {'correlation': span([e['template'][name]['maximum_correlation'] for e in events]),
                          'passes': sum(e['template'][name]['screen_pass'] for e in events),
                          'searches': len(events)} for name in streams}}
    report = {'schema':'plc-phy-lab.stopped-control.v1',
        'created_at_utc':datetime.now(timezone.utc).isoformat(),'profile':config,
        'capture_audits':audits,'failed_attempt_I_excluded_from_all_rf_analysis':True,
        'captures':captures,'operator_state':states,'receiver_settings':receiver,
        'mean_psd':psd_metadata(rate,config['mean_psd_nfft']),
        'short_stft':{**psd_metadata(rate,config['short_stft_nfft']),
            'hop_samples':config['short_stft_hop'],
            'trailing_unanalyzed_samples':{name:tracks[name]['trailing_unanalyzed_samples'] for name in tracks}},
        'summary':summary,'J_over_H_mean_psd_comparison':comparison,
        'energy_support_counts':energy,'short_window_bands':fine,'short_window_mean_band_powers':subbands,
        'events':events,'new_iq_bytes':config['new_iq_bytes'],'all_recorders_stopped':True,
        'absolute_psd_dbm_per_hz':None,'reported_plc_packet_snr_db':None,
        'reported_device_frequency_offset_hz':None,'protocol_decoder_run':False,
        'capture_start_separation_host_seconds':(datetime.fromisoformat(audits['J']['capture_started_host_utc'])-
            datetime.fromisoformat(audits['H']['capture_started_host_utc'])).total_seconds(),
        'metadata_provenance_sha256':{name:{file:sha256_file(path/file) for file in (
            'session.json','session-recorder-defaults.local.json',
            'operator-observations.local.json','rawio-configuration.json')} for name,path in locations.items()},
        'limitations':[
            'Stop is user-reported, not independently observed RF silence or calibrated pure noise.',
            'H and J are separate, unsynchronized recordings about an hour apart; same saved time is not paired traffic.',
            'RF wiring, clamp, power stage, environment and analog linearity are unverified.',
            'J has no reported overrun, but sample continuity is not independently verified.',
            'I has one reported overrun at unknown position and is excluded; no unflagged crop is inferred.',
            'All power uses original IQ; fixed notches only aid template comparison and may bias it.',
            'Ten J template windows do not prove absence of HomePlug everywhere in the recording.',
            'A correlation candidate is not a decoded or CRC-validated frame; no source or protocol identity.',
            'Own-median lift, averaged PSD, local background subtraction and separate-record subtraction have different meanings.',
            'No absolute power calibration, modem SNR or validated frequency offset; no protocol decoding.'],
        'code_sha256':{p.relative_to(ROOT).as_posix():sha256_file(p) for p in (
            Path(__file__),profile_path,ROOT/'tools/compare_tuned_psd.py',
            ROOT/'tools/compare_reader_background.py',ROOT/'tools/inspect_fine_time.py',
            ROOT/'tools/burst_windows.py',ROOT/'tools/rf_metrics.py',ROOT/'tools/iq_notch.py',
            ROOT/'tools/find_slac_candidates.py',ROOT/'tools/audit_native_capture.py')}}
    output.mkdir(parents=True,exist_ok=False)
    write_json_exclusive(output/'report.json',report)
    f=results['H'][1]+14000000
    write_csv(output/'mean-original-psd.csv',['rf_hz','H_density_unit2_per_hz','J_density_unit2_per_hz'],
        zip(f,results['H'][2],results['J'][2]))
    write_csv(output/'selected-window-controls.csv',
        ['id','anchor_saved_sample','H_local_conditional_ratio_db','H_local_background_over_J_db',
         'H_excess_over_separate_J_db','J_window_over_its_flanks_db','H_template','J_template'],
        ([e['id'],e['anchor_saved_sample'],e['H_local_power']['conditional_signal_to_background_db'],
          e['H_local_background_over_J_background_db'],e['diagnostic_H_excess_over_separate_J_background_db'],
          e['J_background_window_powers']['on_to_background_db'],e['template']['H']['maximum_correlation'],
          e['template']['J']['maximum_correlation']] for e in events))
    keys=list(subbands[0])
    write_csv(output/'short-window-mean-bands.csv',keys,([row[key] for key in keys] for row in subbands))
    write_csv(output/'power-short-window-grouped.csv',
        ['capture','first_frame_start_saved_sample','complete_frame_count','mean_masked_power_unit2','max_masked_power_unit2'],
        ([name,int(track['start_samples'][i]),min(16,len(track['powers'])-i),
          float(track['powers'][i:i+16,1].mean()),float(track['powers'][i:i+16,1].max())]
         for name,track in tracks.items() for i in range(0,len(track['powers']),16)))
    make_plots(output,results,tracks,events,config)
    return report


def make_plots(output,results,tracks,events,config):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(3,1,figsize=(13,11),layout='constrained')
    for name,result in results.items():
        axes[0].plot((result[1]+14000000)/1e6,db(result[2]),lw=.8,label=name)
    for low,high in config['excluded_bands_hz']:
        axes[0].axvspan(low/1e6,high/1e6,color='gray',alpha=.18)
    axes[0].set(xlim=(8,21),xlabel='RF (MHz)',ylabel='dB re 1 unit^2/Hz',
        title='Original IQ mean PSD: H startup / J user-reported stop; not calibrated dBm/Hz')
    for name,ax in zip(('H','J'),axes[1:]):
        track=tracks[name]
        axes_values=10*np.log10(track['powers'][:,1])
        ax.plot(track['center_seconds'],axes_values,lw=.5,label=name)
        ax.set(ylim=(-33,-19),xlabel='Saved-sample time within each separate recording (s)',
            ylabel='Masked power (dB re 1 unit^2)',
            title=f'{name}: 128 us windows / 64 us hop; same 12 MHz mask, original IQ')
    for ax in axes:
        ax.grid(alpha=.2)
        ax.legend(fontsize=8)
    fig.savefig(output/'stopped-versus-started-psd.png',dpi=140)
    plt.close(fig)
    fig,axes=plt.subplots(2,1,figsize=(12,8),layout='constrained')
    ids=np.arange(len(events))
    for name in ('H','J'):
        axes[0].plot(ids,[e['template'][name]['maximum_correlation'] for e in events],'o-',label=name)
    axes[0].axhline(.2,color='gray',ls='--',lw=.8)
    axes[0].set(ylim=(0,1),xlabel='Frozen H time-stratum index',ylabel='Maximum template correlation',
        title='Equal 6145-start searches; same three notches; J windows are not synchronized RF events')
    axes[1].plot(ids,[e['H_local_power']['conditional_signal_to_background_db'] for e in events],
        'o-',label='H excess / H local background (conditional)')
    axes[1].plot(ids,[e['diagnostic_H_excess_over_separate_J_background_db'] for e in events],
        's--',label='H excess / separate J background (diagnostic only)')
    axes[1].set(xlabel='Frozen H time-stratum index',ylabel='Conditional ratio (dB)',
        title='Same original-IQ H windows, two background choices; neither is validated modem SNR')
    for ax in axes:
        ax.grid(alpha=.2)
        ax.legend(fontsize=8)
    fig.savefig(output/'stopped-template-and-background-controls.png',dpi=140)
    plt.close(fig)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--started',type=Path,required=True)
    parser.add_argument('--failed-attempt',type=Path,required=True)
    parser.add_argument('--stopped',type=Path,required=True)
    parser.add_argument('--template',type=Path,default=ROOT/'.cache/hpgp-emis-rx/hpgprx/ref-data/HPAV1.1HybridPreamble.float')
    parser.add_argument('--output-dir',type=Path,required=True)
    args=parser.parse_args()
    report=run(args.started,args.failed_attempt,args.stopped,args.template,args.output_dir)
    print(json.dumps({'summary':report['summary'],'J_over_H':report['J_over_H_mean_psd_comparison'],
                     'energy':report['energy_support_counts']},indent=2))
