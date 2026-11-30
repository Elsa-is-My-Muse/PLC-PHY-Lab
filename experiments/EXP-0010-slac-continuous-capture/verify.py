"""Independently verify local decoded PHY bits and the exported Ethernet frames.

Input IQ, bits and PCAP remain private. Only hashes, counts and message types
are written to the public evidence report. Requires the local RF files.
"""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0,str(ROOT))
from tools.decode_slac_stream import crc32_register,management_ethernet
spec=importlib.util.spec_from_file_location("replay",ROOT/"experiments/EXP-0009-rf-phy-decoder-replay/replay.py")
replay=importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--decode-dir",type=Path,required=True)
    parser.add_argument("--session",type=Path,required=True)
    parser.add_argument("--tshark",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    directory=args.decode_dir
    summary=json.loads((directory/"summary.json").read_text())
    frames=[]
    packets=[]
    hashes={}
    for i,row in enumerate(summary["results"]):
        if not row.get("payload_crc32_ok") or not row.get("ethernet_sha256"):
            continue
        name=f"event-{i:05d}"
        fc=json.loads((directory/(name+".fc-bits.local.json")).read_text())
        payload=json.loads((directory/(name+".payload-bits.local.json")).read_text())
        assert replay.crc24_register(fc[:104])==fc[104:]
        assert crc32_register(payload[:-32])==payload[-32:]
        assert hashlib.sha256(bytes(fc)).hexdigest()==row["frame_control_bits_sha256"]
        assert hashlib.sha256(bytes(payload)).hexdigest()==row["payload_bits_sha256"]
        # All single-bit corruptions rejected, including transmitted CRC bits.
        for bit in range(len(payload)):
            changed=payload.copy();changed[bit]^=1
            assert crc32_register(changed[:-32])!=changed[-32:]
        ethernet=management_ethernet(payload)
        packets.append(ethernet)
        digest=hashlib.sha256(ethernet).hexdigest()
        assert digest==row["ethernet_sha256"]
        assert len(ethernet)==row["ethernet_length"]
        mmtype=f"0x{int.from_bytes(ethernet[15:17],'little'):04x}"
        assert mmtype==row["management_type"]
        if row["file"] not in hashes:
            with (args.session/row["file"]).open("rb") as source:
                hashes[row["file"]]=hashlib.file_digest(source,"sha256").hexdigest()
            declared=json.loads((args.session/Path(row["file"]).with_suffix(".json")).read_text())
            assert hashes[row["file"]]==declared["sha256"]
        frames.append({"candidate":name,"source_file":row["file"],"input_interval_samples":row["input_interval_samples"],
            "source_sha256":hashes[row["file"]],"frame_control_crc24_ok":True,"payload_crc32_ok":True,
            "payload_single_bit_mutations_rejected":len(payload),"ethernet_sha256":digest,
            "ethernet_bytes":len(ethernet),"management_type":mmtype})
    pcap=directory/"validated-management.local.pcap"
    assert replay.pcap_payloads(pcap)==packets
    fields=["frame.number","frame.len","eth.type","homeplug_av.mmhdr.mmtype","_ws.malformed"]
    command=[str(args.tshark),"-n","-r",str(pcap),"-T","fields"]
    for field in fields:command.extend(["-e",field])
    output=subprocess.check_output(command,text=True,timeout=30)
    tshark=[dict(zip(fields,line.split("\t"))) for line in output.splitlines()]
    assert len(tshark)==len(packets)
    for packet,frame in zip(tshark,frames):
        assert packet["eth.type"]=="0x88e1"
        assert int(packet["homeplug_av.mmhdr.mmtype"],16)==int(frame["management_type"],16)
        assert not packet["_ws.malformed"]
    result={"schema":"plc-phy-lab.local-slac-verification.v1","source":"local_recovered_HackRF_IQ",
        "status":"passed","input_source":"waveforms; no old PCAP input",
        "verified_candidate_windows":len(frames),"distinct_ethernet_contents":len(set(packets)),
        "types":sorted(set(f["management_type"] for f in frames)),"frames":frames,"tshark":tshark,
        "pcap_timestamps":"zero; precise RF times unavailable","stream_continuity_verified":False,
        "v2gtp_decoded":False,"nmk_obtained":summary["nmk_available_in_memory"],"nek_obtained":summary["nek_available_in_memory"],
        "decoder_script_sha256":hashlib.sha256((ROOT/"tools/decode_slac_stream.py").read_bytes()).hexdigest()}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in result.items() if k not in ("frames","tshark")},indent=2))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
