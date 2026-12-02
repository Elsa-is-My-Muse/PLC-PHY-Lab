"""Reproduce EXP-0022 offline; energy bursts are not protocol identity."""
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
from tools.common import sha256_file, write_json_exclusive
from tools.compare_reader_background import validate_pair
from tools.compare_tuned_psd import analyze_capture, db, COMMON_BAND, EXCLUSIONS
from tools.find_slac_candidates import IQStream
from tools.inspect_fine_time import scan, summarize
from tools.rf_metrics import psd_metadata, rf_mask, signal_background_metrics


def write_csv(path, fields, rows):
    with path.open('x', encoding='utf-8', newline='') as handle:
        writer = csv.writer(handle, lineterminator='\n')
        writer.writerow(fields)
        writer.writerows(rows)


def rail_positions(stream):
    positions = []
    # Bounded 1-second memmaps; never materialize a full floating-point recording.
    for first, last, path, _ in stream.parts:
        for low in range(first, last, stream.rate):
            raw = np.memmap(path, dtype=np.int8, mode='r', offset=2*(low-first),
                            shape=(min(last-low,stream.rate),2))
            selected = np.any((raw == -128) | (raw == 127), axis=1)
            positions.extend((low + np.flatnonzero(selected)).tolist())
            del raw
    return positions


def run(session, previous, output):
    if output.exists():
        raise FileExistsError('Use a new evidence directory')
    profile_path = Path(__file__).with_name('profile.json')
    profile = json.loads(profile_path.read_text(encoding='utf-8'))
    begin, end = profile['analysis_saved_seconds']
    current = analyze_capture(session, begin, end, 16384)
    reference = analyze_capture(previous, begin, end, 16384)
    validate_pair(reference, current)
    obs = json.loads((session/'operator-observations.local.json').read_text(encoding='utf-8'))
    if (current[0]['audit']['source_sha256'] != profile['source_sha256']
            or reference[0]['audit']['source_sha256'] != profile['reference_sha256']
            or current[0]['audit']['saved_sample_seconds'] != 3
            or current[0]['audit']['byte_count'] != 96000000
            or current[0]['analysis_rail_component_count'] != 0
            or obs['rfid_state'] != 'unpowered_by_user_instruction_inherited'
            or obs['plc_state'] != 'startup_user_reported_actual_plc_traffic_not_independently_verified'
            or obs['state_independently_verified'] is not False):
        raise ValueError('Capture identity, bounded analysis or declared startup state differs')
    stream = IQStream(session)
    rails = rail_positions(stream)
    fine = scan(stream, round(begin*stream.rate), round(end*stream.rate))
    bands = summarize(fine)
    windows = profile['windows_saved_seconds']
    samples = {k:stream.read(round(a*stream.rate),round(b*stream.rate))
               for k,(a,b) in windows.items()}
    metric, rf_event, spectra = signal_background_metrics(
        samples['on'],samples['before'],samples['after'],stream.rate,
        stream.metadata['center_frequency_hz'],profile['band_hz'],profile['excluded_bands_hz'],
        nfft=profile['nfft'],max_background_difference_db=profile['max_background_difference_db'],
        max_background_subband_difference_db=profile['max_background_subband_difference_db'])
    zbegin,zend = profile['zoom_saved_seconds']
    zoom = scan(stream, round(zbegin*stream.rate),round(zend*stream.rate),nfft=1024,hop=256)
    blocks = [(i,min(i+16,len(fine['powers']))) for i in range(0,len(fine['powers']),16)]
    compact = np.array([fine['powers'][i:j].mean(axis=0) for i,j in blocks])
    density = np.array([fine['coarse_density'][i:j].mean(axis=0) for i,j in blocks])
    times = np.array([fine['center_seconds'][i:j].mean() for i,j in blocks])
    comparison = {}
    for key in ('full_digital_band_power_unit2','common_band_power_unit2','masked_common_band_power_unit2'):
        a,b = current[0]['spectrum_summary'][key],reference[0]['spectrum_summary'][key]
        comparison[key] = {'H_power_unit2':a,'G_power_unit2':b,'H_over_G_db':float(10*np.log10(a/b))}
    provenance = {name:sha256_file(session/name) for name in (
        'session.json','session-recorder-defaults.local.json',
        'operator-observations.local.json','rawio-configuration.json')}
    report = {
        'schema':'plc-phy-lab.startup-bursts.v1',
        'created_at_utc':datetime.now(timezone.utc).isoformat(),
        'capture_H':current[0],'comparison_G':reference[0],
        'operator_state':{'plc_state':obs['plc_state'],'source':obs['source'],
            'state_independently_verified':False,'reader_state':obs['rfid_state'],
            'reader_rf_off_independently_verified':False,'power_stage_state':obs['power_stage_state'],
            'connections_independently_verified':False,'clamp_closure_independently_verified':False},
        'metadata_provenance_sha256':provenance,'profile':profile,
        'full_record_rail_complex_sample_positions':rails,
        'full_record_rail_saved_seconds':[i/stream.rate for i in rails],
        'all_rail_samples_outside_analysis':all(i < round(begin*stream.rate) or i >= round(end*stream.rate) for i in rails),
        'mean_psd':psd_metadata(stream.rate,16384),
        'equal_duration_H_G_comparison':comparison,
        'fine_time_psd':psd_metadata(stream.rate,2048),
        'fine_time_window_us':128,'fine_time_hop_us':64,
        'fine_time_frame_count':len(fine['powers']),
        'fine_time_trailing_unanalyzed_samples':fine['trailing_unanalyzed_samples'],
        'fine_time_bands':bands,
        'compact_track':{'group_frames':16,'groups':len(blocks),
            'full_group_hop_us':1024,'last_group_frames':blocks[-1][1]-blocks[-1][0],
            'group_mean_is_linear':True,'maximum_masked_frame_power_per_group_exported':True,
            'display_frequency_spacing_hz':125000},
        'illustrative_unclassified_burst':{'selected_windows_saved_seconds':windows,
            'selection':profile['selection'],'signal_background':metric,
            'waveform_protocol_identity':'unconfirmed_no_protocol_decoder_run'},
        'reported_plc_packet_snr_db':None,'reported_absolute_psd_dbm_per_hz':None,
        'reported_device_frequency_offset_hz':None,
        'limitations':[
            'Startup is user reported; PLC traffic, power stage and physical connections were not independently observed.',
            'Strong 16 MHz region dominates raw digital power; origin and analog linearity remain unverified.',
            'Eight full-record rail components are outside the fixed analysis interval; do not describe the entire record as rail-free.',
            'Excursions are waveform energy, not packet counts, SLAC or V2GTP identification.',
            'Temporal median is not independently verified noise power; maximum lift is not SNR.',
            'Illustrative excess/background ratio is conditional and selected after inspection, not confirmed PLC or modem SNR.',
            'Background includes receiver noise, ambient interference and any missed traffic.',
            'H/G changes compare separate recordings, not insertion loss, calibrated gain or a controlled RFID experiment.',
            'Original IQ and raw PSD retain all narrow lines; exclusions apply only to integrations.',
            'Zero reported overruns does not prove uninterrupted samples; absence of analysis rail codes does not prove analog linearity.',
            'Observed band is 8-21 MHz for these metrics; no complete 2-30 MHz instantaneous recording or calibrated device CFO is claimed.'],
        'code_sha256':{str(p.relative_to(ROOT)).replace('\\','/'):sha256_file(p) for p in (
            Path(__file__),profile_path,ROOT/'tools/inspect_fine_time.py',
            ROOT/'tools/compare_tuned_psd.py',ROOT/'tools/rf_metrics.py')}}
    output.mkdir(parents=True,exist_ok=False)
    write_csv(output/'mean-psd.csv',['rf_hz','G_psd_unit2_per_hz','H_psd_unit2_per_hz'],
              zip(current[1]+stream.metadata['center_frequency_hz'],reference[2],current[2]))
    fields = ['first_frame_saved_sample','frame_count','mean_center_saved_seconds',
              'maximum_masked_frame_power_unit2']+[b['name']+'_mean_power_unit2' for b in bands]
    write_csv(output/'power-short-window-grouped.csv',fields,
        ([int(fine['start_samples'][i]),j-i,float(times[k]),float(fine['powers'][i:j,1].max()),*compact[k]]
         for k,(i,j) in enumerate(blocks)))
    write_csv(output/'event-psd.csv',['rf_hz','before_psd_unit2_per_hz','on_psd_unit2_per_hz',
              'after_psd_unit2_per_hz'],zip(rf_event,spectra['before'],spectra['on'],spectra['after']))
    write_csv(output/'event-power.csv',['center_saved_seconds','raw_8_21mhz_power_unit2',
              'masked_12mhz_power_unit2'],zip(zoom['center_seconds'],zoom['powers'][:,0],zoom['powers'][:,1]))
    write_json_exclusive(output/'report.json',report)

    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes = plt.subplots(3,1,figsize=(13,10),layout='constrained')
    coarse_rf = fine['rf_hz'].reshape(-1,16).mean(axis=1)
    selected = (coarse_rf>=8e6)&(coarse_rf<21e6)
    image=axes[0].imshow(db(density[:,selected]).T,origin='lower',aspect='auto',
        extent=(times[0],times[-1],8,21),vmin=-112,vmax=-75,cmap='viridis')
    axes[0].set(title='H: original PSD; display averages 16 frames and 16 frequency bins',
                xlabel='Saved-sample time (s)',ylabel='RF (MHz)')
    fig.colorbar(image,ax=axes[0],label='dB re 1 unit^2/Hz; uncalibrated')
    masked=fine['powers'][:,1]
    axes[1].plot(fine['center_seconds'],db(masked/np.median(masked)),lw=.4)
    axes[1].axhline(3,color='gray',ls='--',lw=.7)
    axes[1].set(title='128 us windows / 64 us hop; fixed 12 MHz mask; lift is not SNR',
                xlabel='Saved-sample time (s)',ylabel='Power / own median (dB)')
    axes[1].grid(alpha=.25)
    for label,result in [('G: earlier three-second record',reference),('H: startup reported',current)]:
        axes[2].plot((result[1]+14e6)/1e6,db(result[2]),lw=.8,label=label)
    axes[2].set(title='Both mean intervals [0.10,2.95) s; separate times, not SNR',
                xlabel='RF (MHz)',ylabel='dB re 1 unit^2/Hz',xlim=(8,21))
    axes[2].grid(alpha=.25)
    axes[2].legend(fontsize=8)
    fig.savefig(output/'startup-psd.png',dpi=140)
    plt.close(fig)

    fig,axes=plt.subplots(3,1,figsize=(12,10),layout='constrained')
    zrf=zoom['rf_hz'].reshape(-1,16).mean(axis=1)
    selected=(zrf>=8e6)&(zrf<21e6)
    image=axes[0].pcolormesh(zoom['center_seconds']*1e3,zrf[selected]/1e6,
        db(zoom['coarse_density'][:,selected]).T,shading='auto',vmin=-112,vmax=-75,cmap='viridis')
    axes[0].set(title='First inspected energy cluster: raw short-window PSD; identity unconfirmed',
                xlabel='Saved-sample time (ms)',ylabel='RF (MHz)')
    fig.colorbar(image,ax=axes[0],label='dB re 1 unit^2/Hz; uncalibrated')
    axes[1].plot(zoom['center_seconds']*1e3,db(zoom['powers'][:,1]),lw=.8)
    colors={'before':'tab:green','on':'tab:orange','after':'tab:purple'}
    for name,(low,high) in windows.items():
        axes[1].axvspan(low*1e3,high*1e3,color=colors[name],alpha=.3,label=name)
        axes[2].plot(rf_event/1e6,db(spectra[name]),lw=.8,label=name,color=colors[name])
    axes[1].set(title='Exploratory 400 us measurement windows; same-file background',
                xlabel='Saved-sample time (ms)',ylabel='Masked power (dB re unit^2)')
    axes[1].legend(fontsize=8)
    axes[1].grid(alpha=.25)
    for low,high in EXCLUSIONS:
        axes[2].axvspan(low/1e6,high/1e6,color='grey',alpha=.18)
    axes[2].set(title='Unfiltered Welch PSD; shaded exclusions apply only to power integration',
                xlabel='RF (MHz)',ylabel='dB re 1 unit^2/Hz',xlim=(8,21))
    axes[2].legend(fontsize=8)
    axes[2].grid(alpha=.25)
    fig.savefig(output/'illustrative-burst.png',dpi=140)
    plt.close(fig)
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session',type=Path,required=True)
    parser.add_argument('--previous',type=Path,required=True)
    parser.add_argument('--output-dir',type=Path,required=True)
    args=parser.parse_args()
    r=run(args.session,args.previous,args.output_dir)
    print(json.dumps({'masked':r['fine_time_bands'][1],
        'conditional_metric':r['illustrative_unclassified_burst']['signal_background'],
        'comparison':r['equal_duration_H_G_comparison']},indent=2))
