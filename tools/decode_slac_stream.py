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


class FrameDeduplicator:
    """Collapse overlapping decodes, while retaining later retransmissions."""
    def __init__(self, tolerance_samples):
        self.tolerance = tolerance_samples
        self.seen = {}

    def accept(self, digest, sample, event):
        if sample is None:
            return True, None
        for previous, previous_event in self.seen.get(digest, []):
            if abs(previous-sample) <= self.tolerance:
                return False, previous_event
        self.seen.setdefault(digest, []).append((sample, event))
        return True, None


def constrained_preamble_start(values, template, predicted, radius):
    """Use correlation magnitude near ONE detected preamble, not a later frame."""
    import numpy as np
    from scipy import signal
    correlation = signal.fftconvolve(values, template[::-1], mode='full')
    expected_peak = round(predicted) + len(template)-1
    low, high = max(0, expected_peak-radius), min(len(correlation), expected_peak+radius+1)
    if low >= high:
        raise ValueError('Preamble search outside candidate')
    peak = low + int(np.argmax(np.abs(correlation[low:high])))
    # Preserve the pinned receiver's hybrid-preamble alignment convention.
    return peak-3072


def qpsk_common_phase(values, weights, previous=0.0):
    """Blind QPSK common phase estimate, unwrapped modulo pi/2 over symbols.

    Assumes diagonal QPSK, initial phase within pi/4, and inter-symbol drift
    smaller than pi/4. CRC validation remains mandatory; no bits are supplied.
    """
    import numpy as np
    amplitude=np.abs(values)
    valid=np.isfinite(values)&(amplitude>1e-9)&np.isfinite(weights)&(weights>0)
    if np.count_nonzero(valid)<4:
        raise ValueError('Too few usable tones for QPSK phase estimation')
    fourth=np.sum(weights[valid]*(values[valid]/amplitude[valid])**4)
    total=float(np.sum(weights[valid]))
    coherence=float(abs(fourth)/total)
    if coherence < 1e-6:
        raise ValueError('QPSK phase is indeterminate')
    phase=float(np.angle(-fourth)/4)
    phase+=round((previous-phase)/(np.pi/2))*(np.pi/2)
    return phase,coherence


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session',type=Path,required=True)
    parser.add_argument('--output-dir',type=Path,required=True)
    parser.add_argument('--upstream',type=Path,default=ROOT/'.cache/hpgp-emis-rx')
    parser.add_argument('--candidates-json',type=Path)
    parser.add_argument('--preamble-radius-us',type=float,help='Restrict synchronization around a template-detected candidate')
    parser.add_argument('--header-only',action='store_true',help='Classify headers without expensive payload decoding')
    parser.add_argument('--check-encrypted-payload',action='store_true',help='Check PHY CRC only; never send encrypted payload to MAC')
    parser.add_argument('--cpo-mode', choices=['upstream', 'direct', 'fc-cp'], default='upstream')
    parser.add_argument('--payload-cp-refine',action='store_true',help='Refine common CFO using CRC-validated symbol layout and all available cyclic prefixes')
    parser.add_argument('--qpsk-phase-track',action='store_true',help='Experimental payload-only common phase tracking from fourth-order QPSK symmetry')
    parser.add_argument('--keep-symbol-tail',action='store_true',help='Use the received FFT symbol tail instead of replacing it with the cyclic prefix')
    parser.add_argument('--qpsk-affine-phase',action='store_true',help='Experimental payload-only blind common and frequency-linear phase correction')
    parser.add_argument('--payload-channel-power',type=int,choices=[1,2],default=1,help='Experimental payload soft-bit channel weighting exponent; default unchanged')
    parser.add_argument('--payload-llr-scale',type=float,choices=[0.1,0.25,1.0],default=1.0,help='Bounded payload-only soft-bit scale sensitivity; not noise or SNR calibration')
    parser.add_argument('--max-turbo-iterations',type=int,choices=[5,10,20],default=5,help='Retain default decoding checkpoints, optionally append a bounded longer FEC pass')
    parser.add_argument('--fc-cp-adjust-hz',type=float,default=0.0,help='Offline frequency-offset sensitivity check')
    parser.add_argument('--erasure-band-hz', nargs=2, type=float, metavar=('LOW', 'HIGH'))
    parser.add_argument('--first-segment',type=int,default=0)
    parser.add_argument('--max-segments',type=int,default=24)
    parser.add_argument('--per-segment',type=int,default=12)
    parser.add_argument('--pre-ms',type=float,default=0.25)
    parser.add_argument('--post-ms',type=float,default=2.2)
    parser.add_argument('--seconds-limit',type=int,default=300)
    parser.add_argument("--notch-rf-hz", type=float, help="Experimental offline notch; leaves original IQ unchanged")
    args=parser.parse_args()
    if args.qpsk_affine_phase and not args.qpsk_phase_track:
        parser.error('Affine phase requires qpsk-phase-track')
    if args.payload_cp_refine and args.cpo_mode != 'fc-cp':
        parser.error('Payload CP refinement requires fc-cp mode')
    if args.preamble_radius_us is not None and not (0 < args.preamble_radius_us <= 100):
        parser.error('Preamble radius must be >0 and <=100 us')
    if not (0 <= args.pre_ms <= 10 and 0 < args.post_ms <= 20):
        parser.error('Invalid candidate crop; pre-ms 0..10 and post-ms >0..20 required')
    if args.first_segment < 0 or min(args.max_segments,args.per_segment,args.seconds_limit) < 1:
        parser.error('Segment counts and time limit must be positive; first segment must be nonnegative')
    import subprocess
    if subprocess.check_output(['git','-C',str(args.upstream),'rev-parse','HEAD'],text=True).strip()!=PIN:
        raise ValueError('Unreviewed receiver revision')
    if subprocess.check_output(['git','-C',str(args.upstream),'status','--porcelain','--untracked-files=no'],text=True).strip():
        raise ValueError('Receiver tracked files have local modifications')
    decoder_source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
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
    original_correlator = HPAVrxphy.PreambleCorrelator
    class LocatedCorrelator(original_correlator):
        def findPreamble(self, values):
            if args.preamble_radius_us is not None:
                position = constrained_preamble_start(values, self.template,
                    active['predicted_template_start_75mhz'], round(args.preamble_radius_us*75))
            else:
                position = super().findPreamble(values)
            if position is not None:
                active['preamble_stream_sample'] = active['stream_sample_start'] + round(position*rate/75_000_000)
                active['preamble_position_75mhz'] = int(position)
            return position
    HPAVrxphy.PreambleCorrelator = LocatedCorrelator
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
    if args.qpsk_phase_track or args.payload_channel_power != 1 or args.payload_llr_scale != 1.0:
        original_demod = HPAVrxphy.Demodulator.demodulateSymbol
        original_qpsk_soft = HPAVrxphy.Demodulator.softDemodulateQPSKwithBWAndChannel
        tone_indices=np.flatnonzero(HPAVrxphy.MAIN_TONE_MASK)
        tone_hz=tone_indices*75_000_000/3072
        usable=tone_indices[(tone_hz>=center-0.35*rate)&(tone_hz<=center+0.35*rate)]
        def tracking_demod(self, symbol, env, section):
            self._track_payload=section==self.SECTION_PAYLOAD
            if not self._track_payload:
                self._previous_phase=0.0
            return original_demod(self,symbol,env,section)
        def tracking_soft(self, frequencies, noisevar, channel):
            if getattr(self,'_track_payload',False) and args.qpsk_phase_track:
                z=frequencies[usable]
                weights=np.abs(channel[usable])**2
                previous=getattr(self,'_previous_phase',0.0)
                if args.qpsk_affine_phase:
                    from tools.payload_equalizer import qpsk_affine_phase
                    reference=center*3072/75_000_000
                    fit=qpsk_affine_phase(z,weights,usable,reference,previous)
                    phase,coherence=fit['phase_radians'],fit['coherence']
                    slope=2*np.pi*(np.arange(len(frequencies))-reference)/3072*fit['delay_samples_at_75mhz']
                    active.setdefault('payload_affine_phase_fits',[]).append(fit)
                else:
                    phase,coherence=qpsk_common_phase(z,weights,previous)
                    slope=0.0
                self._previous_phase=float(phase)
                active.setdefault('payload_common_phase_radians',[]).append(float(phase))
                active.setdefault('payload_phase_coherence',[]).append(coherence)
                frequencies=frequencies*np.exp(-1j*(phase+slope))
            if getattr(self,'_track_payload',False) and args.payload_channel_power == 2:
                # After equalization, |H|^2 gives matched-filter relative weights.
                # The upstream noise variance remains uncalibrated; not an SNR.
                channel=np.abs(channel)**2
            pairs=original_qpsk_soft(self,frequencies,noisevar,channel)
            if getattr(self,'_track_payload',False) and args.payload_llr_scale != 1.0:
                pairs=list(map(tuple,np.asarray(pairs)*args.payload_llr_scale))
            return pairs
        HPAVrxphy.Demodulator.demodulateSymbol=tracking_demod
        HPAVrxphy.Demodulator.softDemodulateQPSKwithBWAndChannel=tracking_soft
    if args.keep_symbol_tail:
        HPAVrxphy.CyclicPrefixHandler.restoreCyclicPrefix = lambda self, prefix, remainder: remainder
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
                if args.payload_cp_refine and not args.header_only:
                    active['frequency_probe'] = True
                    try:
                        super().rx(src)
                    except HeaderOnly as exc:
                        if str(exc) != 'frequency_probe':
                            raise
                    finally:
                        active.pop('frequency_probe',None)
                    layout_start = active['preamble_position_75mhz'] + self.preamblelen + self.hp1fclen
                    offsets=[(layout_start,self.fcguard)]
                    symbol_start=layout_start+self.hpavfclen
                    for index in range(active['symbol_count']):
                        guard=self.getGuardInterval(active['robo_mode'],index)
                        offsets.append((symbol_start,guard))
                        symbol_start+=self.paySymLen(index,guard)
                    cross=0j;energy_a=0.0;energy_b=0.0;used=0
                    for offset,guard in offsets:
                        if offset < 0 or offset+3072+guard > len(values):
                            continue
                        # Exclude the start of the prefix, which can contain
                        # transients from the preceding OFDM symbol.
                        trim=guard//4
                        prefix=values[offset+trim:offset+guard]
                        repeat=values[offset+3072+trim:offset+3072+guard]
                        cross+=complex(np.vdot(prefix,repeat))
                        energy_a+=float(np.vdot(prefix,prefix).real)
                        energy_b+=float(np.vdot(repeat,repeat).real)
                        used+=1
                    if used < 2 or energy_a*energy_b <= 0:
                        raise ValueError('Insufficient cyclic prefixes for refinement')
                    cpo=np.angle(cross)/3072+args.fc_cp_adjust_hz*2*np.pi/75e6
                    active['burst_cp_frequency_offset_hz']=float(cpo*75e6/(2*np.pi))
                    active['burst_cp_coherence']=float(abs(cross)/np.sqrt(energy_a*energy_b))
                    active['burst_cp_symbols']=used
                    src.values=(values*np.exp(-1j*cpo*np.arange(len(values)))).astype(np.complex64)
                return super().rx(src)
        HPAVrxphy.HPAVRXPHY = FrameCPCorrected
    config.resultsdir=str(output)
    config.turboiterations=[0,1,3,5]+([args.max_turbo_iterations] if args.max_turbo_iterations>5 else [])
    original_fc=HPAVrxphy.AVFrameControl
    active={}
    class HeaderOnly(Exception):
        pass
    class CheckedFC(original_fc):
        def getSymbolCount(self):
            bits=list(map(int,self.rawbits))
            for field in ('source_terminal_id', 'destination_terminal_id', 'encryption_key_select',
                          'symbol_count', 'robo_mode', 'delimiter_type', 'frame_control_bits_sha256'):
                active.pop(field, None)
            active['unencrypted_SOF']=False
            valid=len(bits)==128 and len(set(bits))==2 and self.isChecksumOk() and replay.crc24_register(bits[:104])==bits[104:]
            if not valid:
                active['frame_control_crc24_ok']=False
                active['unencrypted_SOF']=False
                active.pop('encryption_key_select',None)
                raise HeaderOnly('invalid_frame_control')
            active.update(frame_control_crc24_ok=True,delimiter_type=int(self.delimtype))
            active['frame_control_bits_sha256']=hashlib.sha256(bytes(bits)).hexdigest()
            store(output/(f'event-{len(rows):05d}.fc-bits.local.json'),bits)
            if self.delimtype!=self.DT_SOF:
                raise HeaderOnly('non_SOF')
            active['source_terminal_id']=int.from_bytes(self.variant.fields['stei'],'little')
            active['destination_terminal_id']=int.from_bytes(self.variant.fields['dtei'],'little')
            eks=int.from_bytes(self.variant.fields['eks'],'little')
            active['encryption_key_select']=eks
            active['unencrypted_SOF']=eks==15
            if eks!=15 and not args.check_encrypted_payload:
                raise HeaderOnly('encrypted_SOF_skipped_for_SLAC_search')
            count=super().getSymbolCount()
            active['symbol_count']=int(count)
            active['robo_mode']=int(self.getRoboMode())
            if args.header_only:
                raise HeaderOnly('header_only_requested')
            if count<1 or count>40:
                raise HeaderOnly('unsupported_symbol_count')
            if active.get('frequency_probe'):
                raise HeaderOnly('frequency_probe')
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
    if args.preamble_radius_us is not None and (not candidate_manifest or candidate_manifest.get('sample_semantics') != 'preamble_template_start'):
        raise ValueError('Restricted synchronization requires template-start candidate metadata')
    from tools.find_slac_candidates import IQStream
    stream = IQStream(session)
    preprocessing = None
    if args.notch_rf_hz is not None:
        from tools.iq_notch import ComplexNotch, NotchedIQStream
        notch = ComplexNotch(rate, center, args.notch_rf_hz)
        stream = NotchedIQStream(stream, notch)
        preprocessing = notch.description
    selected_preprocessing = candidate_manifest.get("input_preprocessing") if candidate_manifest else None
    if selected_preprocessing is not None and selected_preprocessing != preprocessing:
        raise ValueError("Filtered candidate manifest must use the same documented preprocessing")
    dedup = FrameDeduplicator(max(1, round(rate*10e-6)))
    verified_sources={}
    rows=[];stats=[];started=time.monotonic();stopped=False
    receiver_mac=HPAVRXMAC('decoded-from-waveforms')
    clean_pcap=(output/'validated-management.local.pcap').open('xb')
    clean_pcap.write(struct.pack('<IHHIIII',0xa1b2c3d4,2,4,0,0,65535,1))
    def save(complete=False):
        counts=Counter(row['decode_stage'] for row in rows)
        summary={'schema':'plc-phy-lab.slac-stream-search.v1','source':'local_hackrf_iq','upstream_commit':PIN,'decoder_source_sha256':decoder_source_sha256,'cpo_mode':args.cpo_mode,'preamble_radius_us':args.preamble_radius_us,'header_only':args.header_only,'payload_cp_refine':args.payload_cp_refine,'keep_symbol_tail':args.keep_symbol_tail,'qpsk_phase_track':args.qpsk_phase_track,'fc_cp_adjust_hz':args.fc_cp_adjust_hz,'candidate_crop_ms':[-args.pre_ms,args.post_ms],'erasure_band_hz':args.erasure_band_hz,'encrypted_payload_crc_attempted':args.check_encrypted_payload,
            'input_preprocessing':preprocessing,
            'qpsk_affine_phase':args.qpsk_affine_phase,'payload_channel_power':args.payload_channel_power,
            'payload_llr_scale':args.payload_llr_scale,
            'turbo_iterations':list(config.turboiterations),
            'payload_equalizer_source_sha256':hashlib.sha256((ROOT/'tools/payload_equalizer.py').read_bytes()).hexdigest() if args.qpsk_affine_phase else None,
            'sample_rate_hz':rate,'center_frequency_hz':center,'candidate_detector':candidate_manifest['selection'] if candidate_manifest else '51.2 us energy bins above twice per-second median, merge gaps <0.3ms; strongest N per segment',
            'candidate_manifest_sha256':hashlib.sha256(args.candidates_json.read_bytes()).hexdigest() if args.candidates_json else None,
            'candidate_manifest_sample_interval':candidate_manifest.get('requested_sample_interval') if candidate_manifest else None,
            'candidate_manifest_sample_semantics':candidate_manifest.get('sample_semantics') if candidate_manifest else None,
            'counts_unit':'candidate_windows_not_unique_frames','selection_is_exhaustive':False,'stream_continuity_independently_verified':False,
            'elapsed_seconds':round(time.monotonic()-started,3),'time_limit_reached':stopped,
            'run_complete':complete,'completion_reason':('time_limit' if stopped else 'selected_scope_processed') if complete else None,
            'segments_scanned':stats,'candidates_processed':len(rows),'stage_counts':dict(counts),
            'valid_frame_controls':sum(row.get('frame_control_crc24_ok',False) for row in rows),
            'unencrypted_SOF':sum(row.get('unencrypted_SOF',False) for row in rows),
            'valid_phy_payloads':sum(row.get('payload_crc32_ok',False) for row in rows),
            'valid_unencrypted_payloads':sum(row.get('payload_crc32_ok',False) and row.get('unencrypted_SOF',False) for row in rows),
            'slac_management_frames':sum(row.get('slac_message',False) for row in rows),
            'exported_management_frames':sum(row.get('exported',False) for row in rows),
            'overlapping_duplicate_decodes':sum(row.get('duplicate_of') is not None for row in rows),
            'distinct_ethernet_contents':len({row['ethernet_sha256'] for row in rows if row.get('ethernet_sha256')}),
            'nmk_available_in_memory':receiver_mac.NMK is not None,'nek_available_in_memory':receiver_mac.NEK is not None,
            'v2gtp_reconstruction_attempted':False,'validated_pcap_timestamps':'zero; exact RF timestamps unavailable','results':rows}
        store(output/'summary.tmp.json',summary)
        (output/'summary.tmp.json').replace(output/'summary.json')
        return summary
    try:
        for path,info in files:
            raw=np.memmap(path,dtype=np.int8,mode='r',shape=(path.stat().st_size//2,2))
            if candidate_manifest is not None and not any(row['file']==path.name for row in candidate_manifest['candidates']):
                continue
            events=[]
            binsize=512 if rate==10_000_000 else round(rate*51.2e-6)
            for first in ([] if candidate_manifest is not None else range(0,len(raw),rate)):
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
                absolute_event=info['stream_byte_start']//2+event
                absolute_begin=max(0,absolute_event-int(rate*args.pre_ms/1000))
                absolute_end=min(stream.samples,absolute_event+int(rate*args.post_ms/1000))
                begin=absolute_begin-info['stream_byte_start']//2
                end=absolute_end-info['stream_byte_start']//2
                source_segments=[]
                for source_first,source_last,source_path,source_info in stream.parts:
                    if source_last<=absolute_begin or source_first>=absolute_end:
                        continue
                    if source_path.name not in verified_sources:
                        with source_path.open('rb') as handle:
                            verified_sources[source_path.name]=hashlib.file_digest(handle,'sha256').hexdigest()
                    if verified_sources[source_path.name]!=source_info['sha256']:
                        raise ValueError('Source IQ hash mismatch: '+source_path.name)
                    source_segments.append({'file':source_path.name,'sha256':verified_sources[source_path.name]})
                iq=stream.read(absolute_begin,absolute_end)
                fraction=Fraction(75_000_000,rate)
                restored=signal.resample_poly(iq,fraction.numerator,fraction.denominator)
                restored=(restored*np.exp(2j*np.pi*center/75e6*np.arange(len(restored)))).astype(np.complex64)
                active.clear()
                active.update(file=path.name,source_segments=source_segments,input_interval_samples=[begin,end],stream_sample_start=absolute_begin,
                              candidate_sample=event, candidate_stream_sample=absolute_event,
                              predicted_template_start_75mhz=(absolute_event-absolute_begin)*75_000_000/rate,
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
                                    accepted, duplicate=dedup.accept(active['ethernet_sha256'],active.get('preamble_stream_sample'),name)
                                    active['exported']=accepted
                                    active['duplicate_of']=duplicate
                                    if accepted:
                                        clean_pcap.write(struct.pack('<IIII',0,0,len(ethernet),len(ethernet))+ethernet)
                                        clean_pcap.flush()
                            # Decoded bytes and any keys remain in private local logs/PCAP.
                    except HeaderOnly as exc:
                        active['skip_reason']=str(exc)
                    except Exception as exc:
                        active['error_class']=type(exc).__name__
                        print('Decode error:',exc)
                active['decode_stage'] = (active.get('skip_reason') or
                    ('mac_parse_error' if active.get('error_class') and active.get('payload_crc32_ok') else
                     'phy_decode_error' if active.get('error_class') else
                     'payload_crc_failure' if active.get('frame_control_crc24_ok') and not active.get('payload_crc32_ok') else
                     'overlapping_duplicate' if active.get('duplicate_of') is not None else
                     'management_exported' if active.get('exported') else
                     'payload_valid_other'))
                rows.append(active.copy())
                if active.get('slac_message'):
                    print(json.dumps({'SLAC':active['management_type'],'file':path.name,'interval':[begin,end]}),flush=True)
                if len(rows)%12==0:save()
            save()
            if stopped:break
    finally:
        receiver_mac.pcap.close()
        clean_pcap.close()
    summary=save(complete=True)
    print(json.dumps({k:summary[k] for k in ['candidates_processed','valid_frame_controls','unencrypted_SOF','valid_phy_payloads','valid_unencrypted_payloads','slac_management_frames','time_limit_reached']},indent=2),flush=True)
    return 0

if __name__=='__main__':
    raise SystemExit(main())