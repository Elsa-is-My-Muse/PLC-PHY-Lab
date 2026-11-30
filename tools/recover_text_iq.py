"""Offline inverse for confirmed Windows stdout text expansion in saved IQ.

Never apply to normal binary IQ. Raw files are preserved. Recovery restores the
byte format, not USB samples lost to overruns or absent RF bandwidth.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
from tools.record_stream import SegmentWriter, atomic_json


class TextStdoutInverse:
    def __init__(self):
        self.pending = b""
        self.removed = 0
        self.input_bytes = 0
        self.output_bytes = 0
        self.ambiguous_terminal_cr = False

    def feed(self, data, *, final=False):
        self.input_bytes += len(data)
        block = self.pending + data
        self.pending = b""
        if not final and block.endswith(b"\r"):
            self.pending = b"\r"
            block = block[:-1]
        restored = block.replace(b"\r\n", b"\n")
        # A bare LF rules out this transform. Check each block by independently
        # reapplying the claimed forward conversion before accepting its bytes.
        if restored.replace(b"\n", b"\r\n") != block:
            raise ValueError("Not a Windows text-expanded stream: bare LF found")
        self.removed += len(block)-len(restored)
        self.output_bytes += len(restored)
        if final:
            self.ambiguous_terminal_cr = block.endswith(b"\r")
        return restored


def recover(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    metadata = json.loads((source/"session.json").read_text(encoding="utf-8"))
    files = sorted(source.glob("segment-*.cs8"))
    if not files:
        raise ValueError("No segmented source recording")
    manifests = []
    expected_start = 0
    for path in files:
        info = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        if info["stream_byte_start"] != expected_start or path.stat().st_size != info["byte_count"]:
            raise ValueError("Incomplete or unordered source segments")
        expected_start += info["byte_count"]
        manifests.append(info)
    destination.mkdir(parents=True, exist_ok=False)
    rate = int(metadata["sample_rate_hz"])
    metadata["source"] = "recovered_local_hackrf_iq"
    metadata["recovery"] = {"transform": "Windows stdout CRLF-to-LF inverse", "raw_preserved": True,
        "sample_counts_in_original_metadata_invalid": True, "source_directory": str(source),
        "limitations": "Does not restore USB loss. Host times do not give exact RF event times."}
    atomic_json(destination/"session.json", metadata)
    inverse = TextStdoutInverse()
    writer = SegmentWriter(destination, 10*rate, rate)
    sources = []
    try:
        for path, info in zip(files, manifests):
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                while data := stream.read(4*1024*1024):
                    digest.update(data)
                    writer.write(inverse.feed(data))
            if digest.hexdigest() != info["sha256"]:
                raise ValueError("Source SHA-256 mismatch: " + path.name)
            sources.append({"file":path.name,"sha256":digest.hexdigest(),"bytes":info["byte_count"]})
        writer.write(inverse.feed(b"", final=True))
    finally:
        writer.close()
    report = {"schema":"plc-phy-lab.iq-text-recovery.v1", "input_bytes":inverse.input_bytes,
        "output_bytes":inverse.output_bytes, "removed_cr_bytes":inverse.removed,
        "forward_roundtrip_verified":True, "source_hashes_verified":True,
        "ambiguous_terminal_cr":inverse.ambiguous_terminal_cr,
        "trailing_incomplete_sample_bytes":inverse.output_bytes%2,
        "corrected_sample_seconds":(inverse.output_bytes//2)/rate,
        "sample_continuity_independently_verified":False, "sources":sources, "segments":writer.records}
    atomic_json(destination/"recovery.json", report)
    atomic_json(destination/"segments.json", {"segments":writer.records})
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--confirmed-text-stdout",action="store_true",required=True,
                        help="Required acknowledgement: source used the affected Windows stdout path")
    args=parser.parse_args()
    report=recover(args.source,args.output_dir)
    print(json.dumps({k:v for k,v in report.items() if k not in ("sources","segments")},indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
