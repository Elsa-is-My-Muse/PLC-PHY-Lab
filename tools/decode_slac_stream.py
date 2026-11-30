"""Offline, bounded SLAC search in a recorded stream; no SDR or network access.

Only valid PHY headers are classified. Only valid unencrypted payloads are
passed to the MAC parser. Secrets and packet bytes remain in local output.
"""
from __future__ import annotations
import argparse
from collections import Counter
import contextlib
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import sys
import struct
import time
from fractions import Fraction

ROOT = Path(__file__).resolve().parents[1]
PIN = 'bb808003ed110eb63ddc5a9695dd117604ff811f'
SLAC_TYPES = {0x6064,0x6065,0x606a,0x606e,0x606f,0x6076,0x6078,0x6079,0x607c,0x607d,0x6080,0x6081,0x6086}


def crc32_register(bits):
    """Independent integer implementation of HomePlug PHY CRC-32."""
    register = 0xFFFFFFFF
    for bit in bits:
        feedback = (register >> 31) ^ int(bit)
        register = (register << 1) & 0xFFFFFFFF
        if feedback:
            register ^= 0x04C11DB7
    register ^= 0xFFFFFFFF
    return [(register >> shift) & 1 for shift in range(31, -1, -1)]


def management_ethernet(payload_bits):
    """Extract a complete first management MAC frame; omit PHY padding/ICV."""
    if len(payload_bits) not in (136*8,520*8):
        raise ValueError('Unsupported PHY block size')
    data=bytes(sum(payload_bits[j+k]<<k for k in range(8)) for j in range(0,len(payload_bits),8))
    mac=data[4:-4]
    header=int.from_bytes(mac[:2],'little')
    frame_type=header&3
    length=(header>>2)+1
    if frame_type != 3 or length < 23 or 2+length+4 > len(mac):
        raise ValueError('Incomplete or unsupported management MAC frame')
    ethernet=mac[6:6+length-4]
    if ethernet[12:14] != b'\x88\xe1':
        raise ValueError('Not HomePlug Ethernet')
    return ethernet


def store(path,value):
    with Path(path).open('w',encoding='utf-8',newline='\n') as stream:
        json.dump(value,stream,indent=2,allow_nan=False)
        stream.write('\n')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session',type=Path,required=True)
    parser.add_argument('--output-dir',type=Path,required=True)
    parser.add_argument('--upstream',type=Path,default=ROOT/'.cache/hpgp-emis-rx')
    parser.add_argument('--candidates-json',type=Path)
    parser.add_argument('--check-encrypted-payload',action='store_true',help='Check PHY CRC only; never send encrypted payload to MAC')
    parser.add_argument('--cpo-mode', choices=['upstream', 'direct', 'fc-cp'], default='upstream')
    parser.add_argument('--fc-cp-adjust-hz',type=float,default=0.0,help='Offline frequency-offset sensitivity check')
    parser.add_argument('--erasure-band-hz', nargs=2, type=float, metavar=('LOW', 'HIGH'))
    parser.add_argument('--first-segment',type=int,default=0)
    parser.add_argument('--max-segments',type=int,default=24)
    parser.add_argument('--per-segment',type=int,default=12)
    parser.add_argument('--pre-ms',type=float,default=0.25)
    parser.add_argument('--post-ms',type=float,default=2.2)
    parser.add_argument('--seconds-limit',type=int,default=300)
    args=parser.parse_args()
    if not (0 <= args.pre_ms <= 10 and 0 < args.post_ms <= 20):
        parser.error('Invalid candidate crop; pre-ms 0..10 and post-ms >0..20 required')
    if args.first_segment < 0 or min(args.max_segments,args.per_segment,args.seconds_limit) < 1:
        parser.error('Segment counts and time limit must be positive; first segment must be nonnegative')
    import subprocess
    if subprocess.check_output(['git','-C',str(args.upstream),'rev-parse','HEAD'],text=True).strip()!=PIN:
        raise ValueError('Unreviewed receiver revision')
    if subprocess.check_output(['git','-C',str(args.upstream),'status','--porcelain','--untracked-files=no'],text=True).strip():
        raise ValueError('Receiver tracked files have local modifications')
    output=args.output_dir.resolve()
    output.mkdir(parents=True,exist_ok=False)
    session=args.session.resolve()
    metadata=json.loads((session/'session.json').read_text())
    rate=int(metadata['sample_rate_hz']);center=int(metadata['center_frequency_hz'])
    os.environ['MPLBACKEND']='Agg'
    import numpy as np
    from scipy import signal
    np.complex=complex
    sys.path.insert(0,str(args.upstream.resolve()))
    spec=importlib.util.spec_from_file_location('replay',ROOT/'experiments/EXP-0009-rf-phy-decoder-replay/replay.py')
    replay=importlib.util.module_from_spec(spec);spec.loader.exec_module(replay)
    with (output/'import.local.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log):
        from hpgprx import HPAVrxphy,config
        from hpgprx.RXEnv import RXEnv
        from hpgprx.SignalSources import SignalSource
        from hpgprx.HPAVrxmac import HPAVRXMAC
    if args.cpo_mode == 'direct':
        def direct_cpo(self, value):
            self.cpoestimate = value
        RXEnv.updateCPO = direct_cpo
    if args.erasure_band_hz:
        low, high = args.erasure_band_hz
        if not (0 < low < high < 37_500_000):
            raise ValueError('Invalid erasure band')
        original_soft = HPAVrxphy.Demodulator.softDemodulateQPSKwithBWAndChannel
        frequencies = np.flatnonzero(HPAVrxphy.MAIN_TONE_MASK)[slice(*HPAVrxphy.usableBW)] * 75_000_000 / 3072
        unavailable = (frequencies < low) | (frequencies > high)
        def masked_soft(self, frequencies, noisevar, channel):
            pairs = np.asarray(original_soft(self, frequencies, noisevar, channel))
            pairs[unavailable] = 0.0
            return list(map(tuple, pairs))
        HPAVrxphy.Demodulator.softDemodulateQPSKwithBWAndChannel = masked_soft
    if args.cpo_mode == 'fc-cp':
        # Estimate the common frequency offset from the known FC cyclic prefix.
        # Apply it once to the entire candidate. Disable upstream's smoothed
        # preamble estimate and per-symbol residual correction for this mode.
        RXEnv.updateCPO = lambda self, value: setattr(self, 'cpoestimate', 0.0)
        HPAVrxphy.CPOEstimator.estimateCarrierPhaseOffsetFromCP = lambda self, cp, values: 0.0
        original_phy = HPAVrxphy.HPAVRXPHY
        class FrameCPCorrected(original_phy):
            def rx(self, src):
                values = src.read()
                start = self.precorr.findPreamble(values)
                if start is None:
                    raise ValueError('No preamble')
                fcstart = start + self.preamblelen + self.hp1fclen
                if fcstart < 0 or fcstart+self.hpavfclen > len(values):
                    raise ValueError('Incomplete frame control')
                prefix = values[fcstart:fcstart+self.fcguard]
                repeat = values[fcstart+3072:fcstart+3072+self.fcguard]
                cpo = np.angle(np.vdot(prefix, repeat))/3072 + args.fc_cp_adjust_hz*2*np.pi/75e6
                active['fc_cp_frequency_offset_hz'] = float(cpo*75e6/(2*np.pi))
                src.values = (values*np.exp(-1j*cpo*np.arange(len(values)))).astype(np.complex64)
                return super().rx(src)
        HPAVrxphy.HPAVRXPHY = FrameCPCorrected
    config.resultsdir=str(output)
    config.turboiterations=[0,1,3,5]
    original_fc=HPAVrxphy.AVFrameControl
    active={}
    class HeaderOnly(Exception):
        pass
    class CheckedFC(original_fc):
        def getSymbolCount(self):
            bits=list(map(int,self.rawbits))
            valid=len(bits)==128 and len(set(bits))==2 and self.isChecksumOk() and replay.crc24_register(bits[:104])==bits[104:]
            if not valid:
                raise HeaderOnly('invalid_frame_control')
            active.update(frame_control_crc24_ok=True,delimiter_type=int(self.delimtype))
            active['frame_control_bits_sha256']=hashlib.sha256(bytes(bits)).hexdigest()
            store(output/(f'event-{len(rows):05d}.fc-bits.local.json'),bits)
            if self.delimtype!=self.DT_SOF:
                raise HeaderOnly('non_SOF')
            eks=int.from_bytes(self.variant.fields['eks'],'little')
            active['encryption_key_select']=eks
            active['unencrypted_SOF']=eks==15
            if eks!=15 and not args.check_encrypted_payload:
                raise HeaderOnly('encrypted_SOF_skipped_for_SLAC_search')
            count=super().getSymbolCount()
            active['symbol_count']=int(count)
            active['robo_mode']=int(self.getRoboMode())
            if count<1 or count>40:
                raise HeaderOnly('unsupported_symbol_count')
            return count
    HPAVrxphy.AVFrameControl=CheckedFC
    class ArraySource(SignalSource):
        def __init__(self,name,values):self.filename,self.values=name,values
        def getValueType(self):return self.COMPLEX
        def read(self):return self.values.copy()
    files=[]
    for path in sorted(session.glob('segment-*.cs8')):
        manifest=path.with_suffix('.json')
        if manifest.exists():
            info=json.loads(manifest.read_text())
            if path.stat().st_size==info['byte_count']:
                files.append((path,info))
    native=session/'stream.cs8'
    if native.exists() and native.with_suffix('.json').exists():
        info=json.loads(native.with_suffix('.json').read_text(encoding='utf-8'))
        if native.stat().st_size==info['byte_count']:
            files.append((native,info))
    files=files[args.first_segment:args.first_segment+args.max_segments]
    candidate_manifest=json.loads(args.candidates_json.read_text()) if args.candidates_json else None
    rows=[];stats=[];started=time.monotonic();stopped=False
    receiver_mac=HPAVRXMAC('decoded-from-waveforms')
    clean_pcap=(output/'validated-management.local.pcap').open('xb')
    clean_pcap.write(struct.pack('<IHHIIII',0xa1b2c3d4,2,4,0,0,65535,1))
    def save():
        counts=Counter(row.get('skip_reason') or ('payload_valid' if row.get('payload_crc32_ok') else 'payload_invalid_or_error') for row in rows)
        summary={'schema':'plc-phy-lab.slac-stream-search.v1','source':'local_hackrf_iq','upstream_commit':PIN,'cpo_mode':args.cpo_mode,'fc_cp_adjust_hz':args.fc_cp_adjust_hz,'candidate_crop_ms':[-args.pre_ms,args.post_ms],'erasure_band_hz':args.erasure_band_hz,'encrypted_payload_crc_attempted':args.check_encrypted_payload,
            'sample_rate_hz':rate,'center_frequency_hz':center,'candidate_detector':candidate_manifest['selection'] if candidate_manifest else '51.2 us energy bins above twice per-second median, merge gaps <0.3ms; strongest N per segment',
            'counts_unit':'candidate_windows_not_unique_frames','selection_is_exhaustive':False,'stream_continuity_independently_verified':False,
            'elapsed_seconds':round(time.monotonic()-started,3),'time_limit_reached':stopped,
            'segments_scanned':stats,'candidates_processed':len(rows),'stage_counts':dict(counts),
            'valid_frame_controls':sum(row.get('frame_control_crc24_ok',False) for row in rows),
            'unencrypted_SOF':sum(row.get('unencrypted_SOF',False) for row in rows),
            'valid_phy_payloads':sum(row.get('payload_crc32_ok',False) for row in rows),
            'valid_unencrypted_payloads':sum(row.get('payload_crc32_ok',False) and row.get('unencrypted_SOF',False) for row in rows),
            'slac_management_frames':sum(row.get('slac_message',False) for row in rows),
            'nmk_available_in_memory':receiver_mac.NMK is not None,'nek_available_in_memory':receiver_mac.NEK is not None,
            'v2gtp_reconstruction_attempted':False,'validated_pcap_timestamps':'zero; exact RF timestamps unavailable','results':rows}
        store(output/'summary.json',summary)
        return summary
    try:
        for path,info in files:
            raw=np.memmap(path,dtype=np.int8,mode='r',shape=(path.stat().st_size//2,2))
            if candidate_manifest is not None and not any(row['file']==path.name for row in candidate_manifest['candidates']):
                continue
            events=[]
            binsize=512 if rate==10_000_000 else round(rate*51.2e-6)
            for first in range(0,len(raw),rate):
                if time.monotonic()-started > args.seconds_limit:
                    stopped=True
                    break
                stop=min(first+rate,len(raw))
                usable=(stop-first)//binsize*binsize
                vals=raw[first:first+usable].astype(np.float32)
                power=np.mean(np.sum(vals.reshape(-1,binsize,2)**2,axis=2),axis=1)
                if not len(power):continue
                floor=float(np.median(power))
                indices=np.flatnonzero(power>max(2*floor,1.0))
                if not len(indices):continue
                split=np.flatnonzero(np.diff(indices)>round(0.0003*rate/binsize))+1
                for group in np.split(indices,split):
                    local=int(group[0])*binsize+first
                    score=float(np.max(power[group])/max(floor,1e-12))
                    events.append((score,local))
            if stopped:
                break
            if candidate_manifest is not None:
                events=[(float(row['correlation']),int(row['sample'])) for row in candidate_manifest['candidates'] if row['file']==path.name]
                if not events:
                    continue
            chosen=sorted(sorted(events,reverse=True)[:args.per_segment],key=lambda item:item[1])
            stats.append({'file':path.name,'sha256':info['sha256'],'detected_candidates':len(events),'selected':len(chosen),
                          'stream_byte_start':info['stream_byte_start'],'byte_count':info['byte_count']})
            print(json.dumps({'segment':path.name,'detected_candidates':len(events),'selected':len(chosen)}),flush=True)
            for score,event in chosen:
                if time.monotonic()-started>args.seconds_limit:
                    stopped=True;break
                begin=max(0,event-int(rate*args.pre_ms/1000));end=min(len(raw),event+int(rate*args.post_ms/1000))
                iq=(raw[begin:end,0].astype(np.float32)+1j*raw[begin:end,1].astype(np.float32))/128
                fraction=Fraction(75_000_000,rate)
                restored=signal.resample_poly(iq,fraction.numerator,fraction.denominator)
                restored=(restored*np.exp(2j*np.pi*center/75e6*np.arange(len(restored)))).astype(np.complex64)
                active.clear()
                active.update(file=path.name,input_interval_samples=[begin,end],stream_sample_start=info['stream_byte_start']//2+begin,
                              candidate_score=score,frame_control_crc24_ok=False,payload_crc32_ok=False,slac_message=False)
                name=f'event-{len(rows):05d}'
                with (output/(name+'.local.log')).open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
                    try:
                        ppdu=HPAVrxphy.HPAVRXPHY(RXEnv()).rx(ArraySource(name,restored))
                        active['upstream_payload_crc32_ok']=bool(ppdu.payload is not None and ppdu.payload.isChecksumOk())
                        if ppdu.payload is not None:
                            payload_bits=list(map(int,ppdu.payload.rawbits))
                            active['independent_payload_crc32_ok']=crc32_register(payload_bits[:-32])==payload_bits[-32:]
                            if active['independent_payload_crc32_ok']:
                                store(output/(name+'.payload-bits.local.json'),payload_bits)
                                active['payload_bits_sha256']=hashlib.sha256(bytes(payload_bits)).hexdigest()
                        active['payload_crc32_ok']=active['upstream_payload_crc32_ok'] and active.get('independent_payload_crc32_ok',False)
                        if active['frame_control_crc24_ok'] and active['payload_crc32_ok'] and active.get('unencrypted_SOF'):
                            mpdu,keys=receiver_mac.handle(ppdu)
                            if mpdu is not None and getattr(mpdu,'mftype',None)==3:
                                mmtype=int.from_bytes(mpdu.mm.mmtype,'little')
                                active['management_type']=f'0x{mmtype:04x}'
                                active['slac_message']=mmtype in SLAC_TYPES
                                if ppdu.payload.mfbo==0:
                                    ethernet=management_ethernet(payload_bits)
                                    if int.from_bytes(ethernet[15:17],'little')!=mmtype:
                                        raise ValueError('Management type mismatch')
                                    active['ethernet_length']=len(ethernet)
                                    active['ethernet_sha256']=hashlib.sha256(ethernet).hexdigest()
                                    clean_pcap.write(struct.pack('<IIII',0,0,len(ethernet),len(ethernet))+ethernet)
                                    clean_pcap.flush()
                            # Decoded bytes and any keys remain in private local logs/PCAP.
                    except HeaderOnly as exc:
                        active['skip_reason']=str(exc)
                    except Exception as exc:
                        active['error_class']=type(exc).__name__
                        print('Decode error:',exc)
                rows.append(active.copy())
                if active.get('slac_message'):
                    print(json.dumps({'SLAC':active['management_type'],'file':path.name,'interval':[begin,end]}),flush=True)
                if len(rows)%12==0:save()
            save()
            if stopped:break
    finally:
        receiver_mac.pcap.close()
        clean_pcap.close()
    summary=save()
    print(json.dumps({k:summary[k] for k in ['candidates_processed','valid_frame_controls','unencrypted_SOF','valid_phy_payloads','valid_unencrypted_payloads','slac_management_frames','time_limit_reached']},indent=2),flush=True)
    return 0

if __name__=='__main__':
    raise SystemExit(main())