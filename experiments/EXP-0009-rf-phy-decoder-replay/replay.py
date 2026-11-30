"""Reproduce a pinned receive-only PHY decoder; publish only selected evidence.

Upstream fixtures are waveforms. Existing user PCAPs are never an input.
The unmodified upstream example runs first, in its documented fixture order.
Local RF probes are optional and never access or transmit through the SDR.
"""
from __future__ import annotations
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import runpy
import sqlite3
import struct
import subprocess
import sys
from fractions import Fraction

ROOT = Path(__file__).resolve().parents[2]
PIN = "bb808003ed110eb63ddc5a9695dd117604ff811f"
EV_FIXTURE = "HPGP-EVCharge-SLAC-Marden2019_736_0.42945175.dat"
LOCAL = [
    ("homeplug_20MHz_10MSps_att30_if32_vga32_20261130_160941_858253.cs8", 20_000_000, 5610008),
    ("homeplug_14MHz_10MSps_att30_if32_vga32_20261130_160946_021338.cs8", 14_000_000, 7749656),
    ("homeplug_26MHz_10MSps_att30_if32_vga32_20261130_160948_104407.cs8", 26_000_000, 17757720),
]

def digest(path):
    with Path(path).open("rb") as stream:
        value = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
        return value.hexdigest()

def write_json(path, value):
    with Path(path).open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(value, indent=2, ensure_ascii=False)+"\n")

def crc24_register(bits):
    """Integer-register cross-check, separate from upstream's list-of-taps circuit."""
    register = 0xFFFFFF
    for bit in bits:
        feedback = (register >> 23) ^ int(bit)
        register = (register << 1) & 0xFFFFFF
        if feedback:
            register ^= 0x800063
    register ^= 0xFFFFFF
    return [(register >> shift) & 1 for shift in range(23, -1, -1)]

def pcap_payloads(path):
    """Read only generated little-endian classic Ethernet PCAP; omit timestamps."""
    data = Path(path).read_bytes()
    if len(data) < 24 or data[:4] != b"\xd4\xc3\xb2\xa1":
        raise ValueError("Unexpected generated PCAP format")
    if struct.unpack_from("<I", data, 20)[0] != 1:
        raise ValueError("Expected Ethernet link type")
    pos, payloads = 24, []
    while pos < len(data):
        if pos+16 > len(data):
            raise ValueError("Truncated PCAP record")
        _, _, included, original = struct.unpack_from("<IIII", data, pos)
        pos += 16
        if included != original or pos+included > len(data):
            raise ValueError("Truncated PCAP packet")
        payloads.append(data[pos:pos+included])
        pos += included
    return payloads

def worker(upstream, output, include_local):
    import numpy as np
    import scipy
    from scipy import signal
    sys.path.insert(0, str(upstream))
    # Legacy alias only in this child interpreter; installed NumPy is unchanged.
    np.complex = complex
    from hpgprx import config
    config.resultsdir = str(output / "reference")
    Path(config.resultsdir).mkdir()
    os.chdir(upstream)
    with (output / "reference.local.log").open("w", encoding="utf-8") as log:
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            runpy.run_path(str(upstream / "receive.py"), run_name="__main__")
    with sqlite3.connect(output / "reference" / "decoded.sqlite3") as conn:
        baseline = [dict(zip(("input", "completed", "frame_control_crc24_ok", "payload_crc32_ok"), row))
                    for row in conn.execute("SELECT p.filename,p.success,f.crc24ok,b.crc32ok FROM processed p JOIN fc f USING(runid,filenum,filename) JOIN payload b USING(runid,filenum,filename)")]
    for row in baseline:
        row["input"] = Path(row["input"]).name
        for key in ("completed", "frame_control_crc24_ok", "payload_crc32_ok"):
            row[key] = bool(row[key])
    from hpgprx.HPAVrxphy import HPAVRXPHY
    from hpgprx.RXEnv import RXEnv
    from hpgprx.SignalSources import SignalSource
    from hpgprx.HPAVrxmac import HPAVRXMAC
    config.resultsdir = str(output / "probes")
    Path(config.resultsdir).mkdir()
    probe_dir = Path(config.resultsdir)
    rows = []
    class ArraySource(SignalSource):
        def __init__(self, name, values):
            self.filename, self.values = name, values
        def read(self):
            return self.values.copy()
        def getValueType(self):
            return self.COMPLEX
    def restore(values, rate, center):
        ratio = Fraction(75_000_000, rate)
        up = signal.resample_poly(values, ratio.numerator, ratio.denominator)
        return (up * np.exp(2j*np.pi*center/75e6*np.arange(len(up)))).astype(np.complex64)
    def probe(name, values, provenance):
        row = {"id": name, **provenance, "frame_control_crc24_ok": False,
               "independent_crc24_ok": False, "payload_crc32_ok": False,
               "accepted_phy_payload": False, "mac_exported": False, "error_class": None}
        with (probe_dir/(name+".local.log")).open("w", encoding="utf-8") as log:
            with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                try:
                    ppdu = HPAVRXPHY(RXEnv()).rx(ArraySource(name, values))
                    rawbits = list(map(int, ppdu.avfc.rawbits))
                    row["frame_control_crc24_ok"] = bool(ppdu.avfc.isChecksumOk())
                    row["independent_crc24_ok"] = len(rawbits) == 128 and crc24_register(rawbits[:104]) == rawbits[104:]
                    row["frame_control_nonconstant"] = len(set(rawbits)) == 2
                    row["frame_control_bits_sha256"] = hashlib.sha256(bytes(rawbits)).hexdigest()
                    # Retain bits for local independent replay only, never in public evidence.
                    write_json(probe_dir/(name+".fc-bits.local.json"), rawbits)
                    row["payload_crc32_ok"] = bool(ppdu.payload is not None and ppdu.payload.isChecksumOk())
                    header_ok = row["frame_control_crc24_ok"] and row["independent_crc24_ok"] and row["frame_control_nonconstant"]
                    row["accepted_phy_payload"] = header_ok and row["payload_crc32_ok"]
                    if header_ok:
                        row["delimiter_type"] = int(ppdu.avfc.delimtype)
                        row["symbol_count"] = int(ppdu.avfc.getSymbolCount())
                        row["robo_mode"] = int(ppdu.avfc.getRoboMode())
                    if row["accepted_phy_payload"]:
                        mac = HPAVRXMAC(name)
                        try:
                            mac.handle(ppdu)
                        finally:
                            mac.pcap.close()
                        row["mac_exported"] = bool(pcap_payloads(probe_dir/(name+".pcap")))
                except Exception as error:
                    row["error_class"] = type(error).__name__
                    print("Failure:", str(error))
        rows.append(row)
    reference = upstream/"example-data"/EV_FIXTURE
    original = np.fromfile(reference, dtype="<c8")
    provenance = {"source_kind": "upstream_published_waveform", "input_sha256": digest(reference),
                  "receiver_state": "fresh_RXEnv_per_probe"}
    # A cold receiver differs from the author's sequential baseline. Record both.
    probe("reference-cold", original, provenance)
    for center, rate, bandwidth in ((15_000_000, 20_000_000, 18_000_000), (20_000_000, 10_000_000, 8_000_000)):
        mixed = original*np.exp(-2j*np.pi*center/75e6*np.arange(len(original)))
        filtered = signal.fftconvolve(mixed, signal.firwin(257, bandwidth/2, fs=75e6), mode="same")
        ratio = Fraction(rate, 75_000_000)
        narrow = signal.resample_poly(filtered, ratio.numerator, ratio.denominator)
        probe(f"reference-{rate//1000000}MSps", restore(narrow, rate, center), {
            **provenance, "source_kind": "filtered_resampled_published_waveform", "center_frequency_hz": center,
            "sample_rate_hz": rate, "nominal_fir_bandwidth_hz": bandwidth,
            "filter": "257-tap Hamming FIR; resample_poly defaults; no ADC, noise or clock error model"})
    if include_local:
        for filename, center, event in LOCAL:
            path = ROOT/"data/raw"/filename
            start, stop = event-4000, event+10000
            raw = np.memmap(path, dtype=np.int8, mode="r", offset=2*start, shape=(stop-start, 2))
            values = (raw[:,0].astype(np.float32)+1j*raw[:,1].astype(np.float32))/128
            probe(f"local-{center//1000000}MHz", restore(values, 10_000_000, center), {
                "source_kind": "local_hackrf_iq", "input_basename": filename, "input_sha256": digest(path),
                "input_interval_samples": [start, stop], "sample_rate_hz": 10_000_000,
                "center_frequency_hz": center, "nominal_analog_bandwidth_hz": 8_000_000,
                "receiver_state": "fresh_RXEnv_per_probe",
                "selection": "EXP-0008 strongest energy candidate, 0.4 ms before to 1 ms after"})
    rng = np.random.default_rng(20261130)
    for index in range(3):
        noise = (rng.normal(size=14000)+1j*rng.normal(size=14000)).astype(np.complex64)*0.1
        probe(f"negative-noise-{index}", restore(noise, 10_000_000, 20_000_000), {
            "source_kind": "synthetic_noise", "seed": 20261130, "sequence_index": index})
    output_pcap = probe_dir/"reference-20MSps.pcap"
    identical = output_pcap.exists() and pcap_payloads(output_pcap) == pcap_payloads(output/"reference/example-data.pcap")
    write_json(output/"worker-summary.json", {
        "python": sys.version.split()[0], "numpy": np.__version__, "scipy": scipy.__version__,
        "reference_sequential": baseline, "probes": rows,
        "filtered_20MSps_packet_identical_to_sequential_reference": identical})

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--tshark", type=Path)
    parser.add_argument("--include-local", action="store_true")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    upstream, output = args.upstream.resolve(), args.output_dir.resolve()
    if args.worker:
        worker(upstream, output, args.include_local)
        return 0
    head = subprocess.check_output(["git", "-C", str(upstream), "rev-parse", "HEAD"], text=True).strip()
    if head != PIN:
        parser.error("Upstream commit does not match the reviewed version")
    if subprocess.check_output(["git", "-C", str(upstream), "status", "--porcelain", "--untracked-files=no"], text=True).strip():
        parser.error("Upstream tracked files have modifications")
    output.mkdir(parents=True, exist_ok=False)
    cmd = [sys.executable, str(Path(__file__).resolve()), "--worker", "--upstream", str(upstream), "--output-dir", str(output)]
    if args.include_local:
        cmd.append("--include-local")
    with (output/"worker.local.log").open("w", encoding="utf-8") as log:
        subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180,
                       env={**os.environ, "MPLBACKEND": "Agg", "PYTHONIOENCODING": "utf-8"})
    summary = json.loads((output/"worker-summary.json").read_text(encoding="utf-8"))
    summary.update({"schema": "plc-phy-lab.phy-receiver-replay.v1", "upstream_commit": PIN,
                    "upstream": "https://gitlab.com/rbaker/hpgp-emis-rx", "script_sha256": digest(__file__),
                    "reference_inputs": [{"file": p.name, "bytes": p.stat().st_size, "sha256": digest(p)}
                                         for p in sorted((upstream/"example-data").glob("*.dat"))],
                    "local_rf_probes_performed": args.include_local,
                    "new_hardware_capture": False, "generated_pcap_timestamps": "decoder processing time; not RF arrival time"})
    local_rows = [row for row in summary["probes"] if row["source_kind"] == "local_hackrf_iq"]
    any_local_mac = any(row["mac_exported"] for row in local_rows)
    summary["local_ethernet_frame_exported"] = any_local_mac if local_rows else None
    # No exported frame means no higher-layer result; otherwise classification is pending.
    summary["local_slac_decoded_from_rf"] = False if local_rows and not any_local_mac else None
    summary["local_v2gtp_decoded_from_rf"] = False if local_rows and not any_local_mac else None
    if args.tshark:
        fields = ["frame.number", "frame.len", "eth.type", "homeplug_av.mmhdr.mmtype"]
        cmd = [str(args.tshark), "-n", "-r", str(output/"reference/example-data.pcap"), "-T", "fields"]
        for field in fields:
            cmd += ["-e", field]
        text = subprocess.check_output(cmd, text=True, timeout=30)
        summary["reference_tshark_packets"] = [dict(zip(fields, line.split("\t"))) for line in text.splitlines()]
    public = output/"summary.json"
    write_json(public, summary)
    print(f"Sanitized evidence: {public}")
    print("Sequential reference CRC checks:", all(row["frame_control_crc24_ok"] and row["payload_crc32_ok"] for row in summary["reference_sequential"]))
    for row in summary["probes"]:
        print(row["id"], "FC:", row["frame_control_crc24_ok"], "independent FC:", row["independent_crc24_ok"], "accepted payload:", row["accepted_phy_payload"])
    return 0

if __name__ == "__main__":
    raise SystemExit(main())