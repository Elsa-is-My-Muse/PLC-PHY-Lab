"""Screen every above-threshold J support; no protocol decoding or new IQ."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime,timezone
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))

import numpy as np
from tools.audit_native_capture import audit_session
from tools.burst_windows import select_energy_supports
from tools.common import sha256_file,write_json_exclusive
from tools.find_slac_candidates import IQStream,normalized_correlation,template_at_rate
from tools.inspect_fine_time import scan
from tools.iq_notch import ComplexNotch,NotchedIQStream


def span(values):
    return {'min':float(min(values)),'median':float(np.median(values)),'max':float(max(values))}


def run(stopped,template_path,output):
    if output.exists():
        raise FileExistsError('Use a new residual evidence directory')
    profile_path=Path(__file__).with_name('profile.json')
    config=json.loads(profile_path.read_text(encoding='utf-8'))
    audit=audit_session(stopped)
    if (audit['source_sha256']!=config['source_sha256']['J'] or audit['overruns_reported']!=0
            or not audit['capture_complete_reported'] or sha256_file(template_path)!=config['template_sha256']):
        raise ValueError('Unexpected J or template identity')
    raw=IQStream(stopped)
    start,stop=[round(t*raw.rate) for t in config['analysis_saved_seconds']]
    track=scan(raw,start,stop,nfft=config['short_stft_nfft'],hop=config['short_stft_hop'])
    energy=select_energy_supports(track['start_samples'],track['powers'][:,1],rate=raw.rate,
        nfft=config['short_stft_nfft'],start=start,stop=stop,threshold_db=3,
        merge_gap_us=256,duration_us=(600,1500),strata=10)
    reader=raw
    template=template_at_rate(template_path,raw.rate,14000000)
    for frequency in config['template_notches_hz']:
        notch=ComplexNotch(raw.rate,14000000,frequency)
        reader=NotchedIQStream(reader,notch)
        template=notch.apply(template)
    median=energy['median_power_unit2']
    events=[]
    for group in energy['groups']:
        anchor=group['start_saved_sample']
        searches={}
        for name,offset_us in [('support',0),('before',-1000),('after',1000)]:
            shifted=anchor+round(offset_us*raw.rate/1e6)
            left,right=[shifted+round(t*raw.rate/1e6) for t in config['template_search_start_offsets_us']]
            corr=normalized_correlation(reader.read(left,right+len(template)),template)
            peak=int(np.argmax(corr))
            searches[name]={'maximum_correlation':float(corr[peak]),'peak_saved_sample':left+peak,
                'candidate_starts_searched':len(corr),'anchor_offset_us':offset_us,
                'screen_pass':bool(corr[peak]>=config['template_screen_minimum_correlation'])}
        first,last=group['first_frame_index'],group['stop_frame_index']
        values=track['powers'][first:last]
        mean=values.mean(axis=0)
        events.append({'energy_support':group,'template':searches,
            'maximum_masked_lift_over_J_median_db':float(10*np.log10(values[:,1].max()/median)),
            'mean_original_power_in_support_by_band':{b['name']:float(v) for b,v in zip(track['bands'],mean)}})
    gaps=np.diff([e['energy_support']['start_saved_sample'] for e in events])*1e6/raw.rate
    summary={'energy_supports':len(events),'duration_us':span([e['energy_support']['support_duration_us'] for e in events]),
        'start_spacing_us':span(gaps),'template':{context:{'correlation':span([e['template'][context]['maximum_correlation'] for e in events]),
            'screen_passes':sum(e['template'][context]['screen_pass'] for e in events),
            'searches':len(events)} for context in ('support','before','after')},
        'these_are_not_packet_counts':True}
    report={'schema':'plc-phy-lab.stopped-control-residuals.v1','created_at_utc':datetime.now(timezone.utc).isoformat(),
        'source_sha256':audit['source_sha256'],'profile_sha256':sha256_file(profile_path),
        'summary':summary,'events':events,'energy_rule':{k:v for k,v in energy.items() if k not in ('groups','selected')},
        'selection_note':'All J supports above own masked median +3dB after the established <=256us support-gap merge. No duration or correlation selection.',
        'template_note':'Same three notches and 6145 start positions as frozen H/J ten-window controls; flank searches shifted +/-1000us. Not full-record preamble search.',
        'post_inspection_note':'Residual-support screening added after the main J comparison revealed short energy peaks. This is exploratory follow-up, not preregistered validation.',
        'protocol_decoder_run':False,'new_iq_bytes':0,'reported_plc_packet_snr_db':None,
        'reported_device_frequency_offset_hz':None,
        'limitations':['Energy support width includes STFT smearing and merged gaps; not a PHY packet duration.',
            'Start spacing of energy supports is not a verified protocol interval or hardware timestamp.',
            'Preamble correlation cannot identify beacons, senders, valid frames or protocol content.',
            'No known false-alarm rate for threshold 0.2; flank windows can contain unrecognized traffic.',
            'Stop state is user-reported; these tests do not independently verify silence or pure noise.'],
        'code_sha256':{f.relative_to(ROOT).as_posix():sha256_file(f) for f in (
            Path(__file__),ROOT/'tools/burst_windows.py',ROOT/'tools/find_slac_candidates.py',
            ROOT/'tools/inspect_fine_time.py',ROOT/'tools/iq_notch.py')}}
    output.mkdir(parents=True,exist_ok=False)
    write_json_exclusive(output/'residual-report.json',report)
    with (output/'residual-supports.csv').open('x',encoding='utf-8',newline='') as f:
        writer=csv.writer(f,lineterminator='\n')
        writer.writerow(['energy_index','start_saved_sample','stop_saved_sample','support_duration_us',
            'max_masked_lift_db','support_template_correlation','before_control_correlation','after_control_correlation'])
        for e in events:
            g=e['energy_support']
            writer.writerow([g['energy_group_index'],g['start_saved_sample'],g['stop_saved_sample'],
                g['support_duration_us'],e['maximum_masked_lift_over_J_median_db'],
                *[e['template'][c]['maximum_correlation'] for c in ('support','before','after')]])
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(2,1,figsize=(12,8),layout='constrained')
    ids=np.arange(len(events))
    for context,style in [('support','o-'),('before','x--'),('after','+--')]:
        axes[0].plot(ids,[e['template'][context]['maximum_correlation'] for e in events],style,
                     ms=3,lw=.7,label=context)
    axes[0].axhline(.2,color='gray',ls=':',lw=.8)
    axes[0].set(ylim=(0,1),xlabel='All J above-threshold energy-support indices',
        ylabel='Maximum template correlation',title='J residual supports: same fixed template search; no CRC or protocol identity')
    axes[1].plot(ids,[e['energy_support']['support_duration_us'] for e in events],'o-',ms=3,lw=.7)
    axes[1].set(ylim=(0,650),xlabel='All J above-threshold energy-support indices',
        ylabel='STFT support width (us)',title='STFT support width includes window smearing; not a verified packet duration')
    for ax in axes:
        ax.grid(alpha=.2)
    axes[0].legend(fontsize=8)
    fig.savefig(output/'residual-template-controls.png',dpi=140)
    plt.close(fig)
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stopped',type=Path,required=True)
    parser.add_argument('--template',type=Path,default=ROOT/'.cache/hpgp-emis-rx/hpgprx/ref-data/HPAV1.1HybridPreamble.float')
    parser.add_argument('--output-dir',type=Path,required=True)
    args=parser.parse_args()
    report=run(args.stopped,args.template,args.output_dir)
    print(json.dumps(report['summary'],indent=2))
