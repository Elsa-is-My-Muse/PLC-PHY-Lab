"""Compare a restored field-chain capture with historical field and pad records.

Physical states are operator reports. No reader causality, PLC detection, SNR,
absolute RF calibration or carrier-frequency-offset result is inferred.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np

from tools.common import sha256_file, write_json_exclusive
from tools.compare_idle_psd import activity_summary
from tools.compare_pad_background import power_change
from tools.compare_reader_background import validate_pair, validate_unplug_report
from tools.compare_tuned_psd import COMMON_BAND, EXCLUSIONS, analyze_capture, db
from tools.rf_metrics import psd_metadata, rf_mask

ROOT = Path(__file__).resolve().parents[1]
FIELD_ITEMS = {'coupler':'MICU300A-S', 'limiter':'VLM-33W-2W-S+',
               'attenuator':'VAT-30A+', 'removed_attenuator':'VAT-10A+'}
ROLE = 'restored_field_reader_unplugged'
READER_STATE = 'unplugged_user_reported_inherited'


def validate_field_items(setup):
    if (any(setup.get(k) != v for k, v in FIELD_ITEMS.items())
            or setup.get('nominal_external_attenuation_db') != 30):
        raise ValueError('Expected declared MICU300A-S, limiter and nominal 30 dB field chain')


def validate_restored_setup(setup, observation):
    validate_field_items(setup)
    if any(observation.get(k) != v for k, v in FIELD_ITEMS.items()):
        raise ValueError('Field observation disagrees with setup')
    for entry in (setup, observation):
        if (entry.get('role') != ROLE or entry.get('field_rf_chain_disconnected') is not False
                or entry.get('rfid_state') != READER_STATE
                or entry.get('rfid_field_off_independently_verified') is not False):
            raise ValueError('Need restored field chain and explicitly inherited reader-unplug report')
    if (observation.get('nominal_attenuation_db') != 30
            or observation.get('plc_state') != 'communicating_user_reported'
            or observation.get('state_independently_verified') is not False):
        raise ValueError('Expected contextual communication report, without independent verification')


def plot_results(results, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(2, 2, figsize=(14, 8), layout='constrained')
    labels = {'A':'A: Dec 1 field, communication report',
              'C':'C: Dec 1 field, idle report',
              'E':'E: Dec 1 pads, reader-unplug report',
              'F':'F: Dec 2 restored field, reader state inherited'}
    colors = {'A':'#0072B2', 'C':'#777777', 'E':'#D55E00', 'F':'#009E73'}
    for key, (report, f, p, track) in results.items():
        rf = (f+report['center_frequency_hz'])/1e6
        style = '--' if key == 'C' else '-'
        for ax in (axes[0, 0], axes[0, 1], axes[1, 0]):
            ax.plot(rf, db(p), lw=.9, color=colors[key], ls=style, label=labels[key])
        axes[1, 1].plot([row['start_saved_seconds'] for row in track],
            db([row['masked_common_band_power_unit2'] for row in track]),
            lw=.8, color=colors[key], ls=style)
    axes[0, 0].set(title='Original mean PSD; no filtering or absolute RF calibration', xlabel='RF (MHz)')
    axes[0, 0].legend(fontsize=8)
    axes[0, 1].set(title='13.56 MHz neighborhood', xlim=(13.53, 13.59), xlabel='RF (MHz)')
    axes[1, 0].set(title='16 MHz neighborhood', xlim=(15.975, 16.025), xlabel='RF (MHz)')
    axes[1, 1].set(title='2 ms masked power; energy is not PLC identity',
                   xlabel='Saved-sample time within each separate record (s)', ylabel='dB re 1 unit^2')
    for ax in (axes[0, 0], axes[0, 1], axes[1, 0]):
        ax.set_ylabel('PSD (dB re 1 unit^2/Hz)')
    for ax in axes.flat:
        ax.grid(alpha=.25)
        ax.ticklabel_format(axis='x', style='plain', useOffset=False)
    fig.suptitle('Different days and input networks; this is not a reader on/off causal control')
    fig.savefig(output/'restored-field-psd.png', dpi=145)
    plt.close(fig)


def run_comparison(sessions, output):
    if output.exists():
        raise FileExistsError('Use a new output directory')
    metadata = {k: json.loads((p/'session.json').read_text(encoding='utf-8')) for k,p in sessions.items()}
    observations = {k: json.loads((p/'operator-observations.local.json').read_text(encoding='utf-8'))
                    for k,p in sessions.items()}
    for key in ('A','C'):
        validate_field_items(metadata[key]['setup'])
    validate_unplug_report(metadata['E']['setup'], observations['E'])
    validate_restored_setup(metadata['F']['setup'], observations['F'])
    results = {k: analyze_capture(p,.1,.95,16384) for k,p in sessions.items()}
    for key in results:
        settings = validate_pair(results['F'],results[key])
    if (results['A'][0]['plc_state'] != 'communicating_user_reported'
            or results['C'][0]['plc_state'] != 'idle_user_reported'):
        raise ValueError('Historical field roles differ')
    captures = {k:v[0] for k,v in results.items()}
    for key in captures:
        captures[key]['physical_setup_declared'] = metadata[key]['setup']
        captures[key]['reader_state_declared'] = observations[key].get('rfid_state','not_recorded_at_capture_time')
    target = captures['F']['spectrum_summary']
    comparisons = {}
    for key in ('A','C','E'):
        source = captures[key]['spectrum_summary']
        separation = (datetime.fromisoformat(captures['F']['audit']['capture_started_host_utc'])
                      - datetime.fromisoformat(captures[key]['audit']['capture_started_host_utc'])).total_seconds()
        comparisons['F_over_'+key] = {
            'capture_start_separation_host_seconds': separation,
            'band_powers': {name:power_change(target[name],source[name]) for name in (
                'full_digital_band_power_unit2','common_band_power_unit2','masked_common_band_power_unit2')},
            'feature_band_powers': {name:power_change(
                target['feature_windows'][name]['integrated_power_unit2'],
                source['feature_windows'][name]['integrated_power_unit2'])
                for name in ('rf_16mhz','rf_13_56mhz','tuned_center')},
            'is_reader_causal_effect':False, 'is_insertion_loss':False}
    narrow = {}
    for key,(capture,f,p,_) in results.items():
        mask = rf_mask(f+capture['center_frequency_hz'],(13_555_000,13_565_000))
        narrow[key] = float(p[mask].sum()*(f[1]-f[0]))
    report = {'schema':'plc-phy-lab.restored-field-psd.v1',
        'created_at_utc':datetime.now(timezone.utc).isoformat(),
        'captures':captures, 'receiver_settings':settings,
        'mean_psd':psd_metadata(settings['sample_rate_hz'],16384),
        'analysis_saved_seconds':[.1,.95], 'common_band_hz':list(COMMON_BAND),
        'excluded_bands_hz':[list(b) for b in EXCLUSIONS], 'comparisons':comparisons,
        'rf_13_56mhz_narrow_window':{'requested_band_hz':[13_555_000,13_565_000],
            'integrated_bin_bandwidth_hz':int(mask.sum())*float(f[1]-f[0]),
            'power_unit2':narrow, 'is_carrier_identification':False},
        'energy_excursions':{k:activity_summary(v[3]) for k,v in results.items()},
        'target_communication_context':observations['F']['plc_state_evidence'],
        'target_reader_state_evidence':observations['F']['rfid_state_evidence'],
        'metadata_provenance':{k:{
            'session_sha256':sha256_file(p/'session.json'),
            'operator_observation_sha256':sha256_file(p/'operator-observations.local.json'),
            'original_session_sha256':sha256_file(p/'session-recorder-defaults.local.json')
                if (p/'session-recorder-defaults.local.json').exists() else None,
            'recorder_defaults_augmented': 'setup_metadata_correction' in metadata[k]}
            for k,p in sessions.items()},
        'rf_power_calibrated':False, 'packet_snr_db':None, 'device_frequency_offset_hz':None,
        'plc_packet_presence_verified':False, 'reader_causality_established':False,
        'spectral_line_physical_source_identified':False, 'reader_on_off_on_control_completed':False,
        'limits':[
            'Dec 2 target is separated from Dec 1 references; physical input networks differ for E/F',
            'Field restoration and communication are contextual operator reports, not inspected or decoded',
            'Reader-unplug state is inherited from the prior day and keep-unplugged instruction, not freshly verified',
            'Reader state in A/C was not recorded; do not relabel these as reader-on',
            'USB port, power-stage state, clamp placement and receiver thermal state are not independently controlled',
            'Ratios are receiver PSD differences, not RFID causal effects, coupling loss, packet SNR or frequency offset',
            'Zero elevated 2 ms windows does not prove absence of PLC, packets or interference',
            'Unchanged receiver center spike does not prove complete chain gain stability or calibration',
            'Zero reported overruns and no rail codes do not prove sample continuity or analog linearity'],
        'analysis_code_sha256':{p.relative_to(ROOT).as_posix():sha256_file(p) for p in (
            Path(__file__),ROOT/'tools/compare_tuned_psd.py',ROOT/'tools/compare_pad_background.py',
            ROOT/'tools/compare_reader_background.py',ROOT/'tools/compare_idle_psd.py',
            ROOT/'tools/audit_native_capture.py',ROOT/'tools/analyze_iq.py',ROOT/'tools/rf_metrics.py')}}
    output.mkdir(parents=True,exist_ok=False)
    write_json_exclusive(output/'report.json',report)
    with (output/'mean-psd.csv').open('x',encoding='utf-8',newline='') as stream:
        writer = csv.writer(stream,lineterminator='\n')
        writer.writerow(['rf_hz',*[key+'_psd_unit2_per_hz' for key in results]])
        for i,f in enumerate(results['F'][1]):
            writer.writerow([float(f+captures['F']['center_frequency_hz']),
                             *[float(v[2][i]) for v in results.values()]])
    with (output/'bandpower.csv').open('x',encoding='utf-8',newline='') as stream:
        writer = csv.DictWriter(stream,fieldnames=['capture',*results['F'][3][0]],lineterminator='\n')
        writer.writeheader()
        for key,result in results.items():
            writer.writerows(dict(capture=key,**row) for row in result[3])
    plot_results(results,output)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--active-session',type=Path,required=True)
    parser.add_argument('--idle-session',type=Path,required=True)
    parser.add_argument('--pad-session',type=Path,required=True)
    parser.add_argument('--field-session',type=Path,required=True)
    parser.add_argument('--output-dir',type=Path,required=True)
    args = parser.parse_args()
    report = run_comparison({'A':args.active_session,'C':args.idle_session,
        'E':args.pad_session,'F':args.field_session},args.output_dir)
    print(json.dumps({'comparisons':report['comparisons'],
        'target_energy':report['energy_excursions']['F'],
        'packet_snr_db':None,'device_frequency_offset_hz':None},indent=2,allow_nan=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
