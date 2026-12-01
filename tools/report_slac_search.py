"""Reverify locally decoded PHY bits, deduplicate overlapping RF events, export.

Packet bytes and keys stay in the local PCAP. The JSON contains only counts,
message types, temporary terminal IDs, direction labels, sample locations and hashes. Identical retransmissions at later
sample locations are retained, while content uniqueness is counted separately.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import struct
from statistics import median
import subprocess

from tools.decode_slac_stream import FrameDeduplicator, SLAC_TYPES, crc32_register, management_ethernet

ROOT = Path(__file__).resolve().parents[1]
TYPES = {0x0030: "CC_ASSOC.REQ", 0x6064: "CM_SLAC_PARM.REQ", 0x6065: "CM_SLAC_PARM.CNF",
         0x606a: "CM_START_ATTEN_CHAR.IND", 0x606e: "CM_ATTEN_CHAR.IND",
         0x606f: "CM_ATTEN_CHAR.RSP", 0x6076: "CM_MNBC_SOUND.IND",
         0x607c: "CM_SLAC_MATCH.REQ", 0x607d: "CM_SLAC_MATCH.CNF",
         0x6006: "CM_ENCRYPTED_PAYLOAD.IND"}


def merge_verified(records, rate):
    """Return accepted records and overlap count; do not merge by content alone."""
    dedup = FrameDeduplicator(max(1, round(rate*10e-6)))
    accepted = []
    duplicates = 0
    for row in sorted(records, key=lambda item: item["preamble_stream_sample"]):
        keep, previous = dedup.accept(row["ethernet_sha256"], row["preamble_stream_sample"], row["candidate"])
        if keep:
            accepted.append(row)
        else:
            duplicates += 1
    return accepted, duplicates


def require_complete(summary):
    """Reject progress snapshots, including legacy files without a finish marker."""
    if summary.get("run_complete") is not True:
        raise ValueError("Decoder has not marked this run complete; wait for completion or replay legacy output")
    processed = summary["candidates_processed"]
    selected = sum(row["selected"] for row in summary["segments_scanned"])
    if processed != len(summary["results"]) or processed > selected:
        raise ValueError("Completed summary has inconsistent candidate counts")
    if processed != selected and not summary["time_limit_reached"]:
        raise ValueError("Completed summary is missing selected candidates")


def sof_terminal_fields(bits):
    """Extract SOF fields after the caller has independently verified FC CRC-24.

    LSB-first offsets match the pinned receiver's PPDU.AVFrameControlVariant.
    These are temporary terminal identifiers, not verified physical identities.
    """
    if len(bits) != 128 or any(bit not in (0, 1) for bit in bits):
        raise ValueError("Invalid frame-control bits")
    def integer(first, count):
        return sum(int(bits[first+i]) << i for i in range(count))
    if integer(0, 3) != 1:
        return {}
    return {"source_terminal_id": integer(8, 8), "destination_terminal_id": integer(16, 8),
            "encryption_key_select": integer(36, 4)}


def audit_directions(parsed, records, attempts):
    """Compare addresses only in memory; export roles and counts, never addresses.

    A valid MATCH.REQ links its Ethernet endpoints to embedded PEV/EVSE fields.
    Other source addresses remain unknown, regardless of their message types.
    """
    if len(parsed) != len(records):
        raise ValueError("Direction audit requires one dissection per packet")
    def address(value):
        value = value.lower().replace(":", "").replace("-", "")
        return value if len(value) == 12 and all(c in "0123456789abcdef" for c in value) else None
    endpoints = [(address(item.get("eth.src", "")), address(item.get("eth.dst", ""))) for item in parsed]
    pairs = set()
    matched = 0
    for item, row, (source, destination) in zip(parsed, records, endpoints):
        if row["management_type"] != "0x607c":
            continue
        pev = address(item.get("homeplug_av.gp.cm_slac_match.pev_mac", ""))
        evse = address(item.get("homeplug_av.gp.cm_slac_match.evse_mac", ""))
        if pev and evse and pev != evse and source == pev and destination == evse:
            pairs.add((pev, evse))
            matched += 1
    pev_sources, evse_sources = {pair[0] for pair in pairs}, {pair[1] for pair in pairs}
    for row, (source, destination) in zip(records, endpoints):
        role = "PEV" if source in pev_sources-evse_sources else "EVSE" if source in evse_sources-pev_sources else "unknown"
        direction = "unknown"
        if role == "PEV" and (source, destination) in pairs:
            direction = "PEV_to_EVSE"
        elif role == "EVSE" and (destination, source) in pairs:
            direction = "EVSE_to_PEV"
        elif role != "unknown" and destination == "ffffffffffff":
            direction = role+"_to_broadcast"
        row.update(sender_role=role, direction=direction)
    slac = [row for row in records if row["is_slac"]]
    sources = {source for row, (source, _) in zip(records, endpoints) if row["is_slac"] and source}
    groups = []
    for terminal in sorted({row["source_terminal_id"] for row in attempts if "source_terminal_id" in row}):
        selected = [row for row in attempts if row.get("source_terminal_id") == terminal]
        groups.append({"source_terminal_id": terminal, "candidate_attempts": len(selected),
            "destination_terminal_ids": sorted({row["destination_terminal_id"] for row in selected}),
            "valid_payload_attempts": sum(row["payload_crc32_ok"] for row in selected),
            "payload_crc_failures": sum(row["stage"] == "payload_crc_failure" for row in selected),
            "exported_slac_records": sum(row.get("source_terminal_id") == terminal for row in slac)})
    return {"identity_basis": "MATCH.REQ embedded PEV/EVSE fields compared with Ethernet endpoints; no independent endpoint log",
        "validated_match_request_records": matched, "distinct_peer_pairs": len(pairs),
        "unique_slac_ethernet_sources": len(sources),
        "all_slac_share_one_source": bool(slac) and len(sources) == 1 and all(source for row, (source, _) in zip(records, endpoints) if row["is_slac"]),
        "slac_by_sender_role": dict(Counter(row["sender_role"] for row in slac)),
        "slac_by_direction": dict(Counter(row["direction"] for row in slac)),
        "other_management_by_sender_role": dict(Counter(row["sender_role"] for row in records if not row["is_slac"])),
        "header_groups": groups, "header_group_counts_unit": "candidate attempts; overlapping runs can count the same RF event",
        "failed_payload_message_types_and_physical_devices_identified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--decode-dirs", type=Path, nargs="+", required=True)
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--tshark", type=Path, required=True)
    args = parser.parse_args()
    summaries = []
    for directory in args.decode_dirs:
        summary = json.loads((directory/"summary.json").read_text())
        require_complete(summary)
        summaries.append((directory, summary))
    args.output_dir.mkdir(parents=True, exist_ok=False)
    spec = importlib.util.spec_from_file_location("replay", ROOT/"experiments/EXP-0009-rf-phy-decoder-replay/replay.py")
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)
    metadata = json.loads((args.session/"session.json").read_text())
    rate = int(metadata["sample_rate_hz"])
    records, attempts, runs = [], [], []
    source_hashes = {}
    for directory, summary in summaries:
        if summary["sample_rate_hz"] != rate or summary["center_frequency_hz"] != metadata["center_frequency_hz"]:
            raise ValueError("Cannot merge different receiver configurations")
        runs.append({"name": directory.name, "run_complete": True, "completion_reason": summary.get("completion_reason"), "candidates_processed": summary["candidates_processed"],
                     "stage_counts": summary["stage_counts"], "time_limit_reached": summary["time_limit_reached"],
                     "preamble_radius_us": summary.get("preamble_radius_us"),
                     "cpo_mode": summary.get("cpo_mode"), "fc_cp_adjust_hz": summary.get("fc_cp_adjust_hz", 0),
                     "candidate_manifest_sha256": summary.get("candidate_manifest_sha256"),
                     "input_preprocessing": summary.get("input_preprocessing"),
                     "decoder_source_sha256": summary.get("decoder_source_sha256"), "payload_cp_refine": summary.get("payload_cp_refine", False),
                     "keep_symbol_tail": summary.get("keep_symbol_tail", False),
                     "qpsk_phase_track": summary.get("qpsk_phase_track", False),
                     "qpsk_affine_phase": summary.get("qpsk_affine_phase", False),
                     "payload_channel_power": summary.get("payload_channel_power", 1),
                     "payload_llr_scale": summary.get("payload_llr_scale", 1.0),
                     "turbo_iterations": summary.get("turbo_iterations", [0, 1, 3, 5]),
                     "payload_equalizer_source_sha256": summary.get("payload_equalizer_source_sha256"),
                     "nmk_available_in_memory": summary["nmk_available_in_memory"],
                     "nek_available_in_memory": summary["nek_available_in_memory"]})
        declared_sources = {row["file"]: row["sha256"] for row in summary["segments_scanned"]}
        for index, row in enumerate(summary["results"]):
            name = f"event-{index:05d}"
            event_id = directory.name+"/"+name
            position = row.get("preamble_stream_sample")
            if position is None:
                log = (directory/(name+".local.log")).read_text(errors="replace")
                starts = re.findall(r"PPDU Start: (-?\d+)", log)
                if starts:
                    position = row["stream_sample_start"]+round(int(starts[-1])*rate/75_000_000)
            for source in row.get("source_segments", []):
                source_name = source["file"]
                if source_name not in source_hashes:
                    with (args.session/source_name).open("rb") as stream:
                        source_hashes[source_name] = hashlib.file_digest(stream,"sha256").hexdigest()
                if source_hashes[source_name] != source["sha256"]:
                    raise ValueError("Cross-segment IQ hash mismatch")
            filename = row["file"]
            if filename not in source_hashes:
                with (args.session/filename).open("rb") as stream:
                    source_hashes[filename] = hashlib.file_digest(stream, "sha256").hexdigest()
            if source_hashes[filename] != declared_sources[filename]:
                raise ValueError("IQ source mismatch")
            terminal_fields = {}
            if row.get("frame_control_crc24_ok"):
                fc = json.loads((directory/(name+".fc-bits.local.json")).read_text())
                if len(fc) != 128 or replay.crc24_register(fc[:104]) != fc[104:]:
                    raise ValueError("Independent frame-control CRC failed")
                if hashlib.sha256(bytes(fc)).hexdigest() != row["frame_control_bits_sha256"]:
                    raise ValueError("Decoded frame-control bits have changed")
                terminal_fields = sof_terminal_fields(fc)
                if any(row.get(key) != value for key, value in terminal_fields.items()):
                    raise ValueError("Frame-control terminal or encryption fields disagree")
            attempts.append({"candidate": event_id, **terminal_fields, "preamble_stream_sample": position,
                "frame_control_crc24_ok": row.get("frame_control_crc24_ok", False),
                "unencrypted_SOF": row.get("unencrypted_SOF", False),
                "payload_crc32_ok": row.get("payload_crc32_ok", False),
                "stage": row.get("decode_stage", row.get("skip_reason", "legacy_payload_attempt")),
                "error_class": row.get("error_class"),
                "candidate_score": row.get("candidate_score"),
                "candidate_score_method": summary["candidate_detector"],
                "payload_phase_coherence_median": median(row["payload_phase_coherence"]) if row.get("payload_phase_coherence") else None})
            if not row.get("payload_crc32_ok") or not row.get("ethernet_sha256"):
                continue
            if position is None:
                raise ValueError("Validated packet lacks a recoverable sample location")
            if not row.get("frame_control_crc24_ok") or not row.get("unencrypted_SOF") or terminal_fields.get("encryption_key_select") != 15:
                raise ValueError("Management export requires a verified unencrypted SOF")
            payload = json.loads((directory/(name+".payload-bits.local.json")).read_text())
            if crc32_register(payload[:-32]) != payload[-32:]:
                raise ValueError("Independent payload CRC failed")
            if hashlib.sha256(bytes(payload)).hexdigest() != row["payload_bits_sha256"]:
                raise ValueError("Decoded payload bits have changed")
            ethernet = management_ethernet(payload)
            digest = hashlib.sha256(ethernet).hexdigest()
            mmtype = int.from_bytes(ethernet[15:17], "little")
            if digest != row["ethernet_sha256"] or mmtype != int(row["management_type"], 16):
                raise ValueError("Decoded Ethernet content mismatch")
            records.append({"candidate": event_id, **terminal_fields, "source_file": filename,
                "source_sha256": source_hashes[filename], "preamble_stream_sample": position,
                "saved_sample_seconds": position/rate, "management_type": f"0x{mmtype:04x}",
                "message_name": TYPES.get(mmtype, "OTHER"), "is_slac": mmtype in SLAC_TYPES,
                "ethernet_sha256": digest, "ethernet_length": len(ethernet),
                "frame_control_crc24_ok": True, "payload_crc32_ok": True, "packet": ethernet})
    accepted, duplicates = merge_verified(records, rate)
    pcap = args.output_dir/"deduplicated-management.local.pcap"
    with pcap.open("xb") as stream:
        stream.write(struct.pack("<IHHIIII", 0xa1b2c3d4, 2, 4, 0, 0, 65535, 1))
        for row in accepted:
            packet = row["packet"]
            stream.write(struct.pack("<IIII", 0, 0, len(packet), len(packet))+packet)
    command = [str(args.tshark), "-n", "-r", str(pcap), "-T", "fields"]
    fields = ["frame.number", "frame.len", "eth.type", "homeplug_av.mmhdr.mmtype", "_ws.malformed",
              "eth.src", "eth.dst", "homeplug_av.gp.cm_slac_match.pev_mac", "homeplug_av.gp.cm_slac_match.evse_mac"]
    for field in fields:
        command.extend(["-e", field])
    tshark = subprocess.check_output(command, text=True, timeout=30)
    parsed = [dict(zip(fields, line.split("\t"))) for line in tshark.splitlines()]
    if len(parsed) != len(accepted):
        raise ValueError("TShark packet count mismatch")
    for decoded, row in zip(parsed, accepted):
        if decoded["eth.type"] != "0x88e1" or int(decoded["homeplug_av.mmhdr.mmtype"], 16) != int(row["management_type"], 16) or decoded["_ws.malformed"]:
            raise ValueError("TShark rejected exported management packet")
    directions = audit_directions(parsed, accepted, attempts)
    with (args.output_dir/"packet-sample-index.csv").open("x",encoding="utf-8",newline="") as stream:
        writer=csv.writer(stream)
        writer.writerow(["pcap_frame","saved_sample_seconds","preamble_stream_sample","message_name","mmtype","ethernet_sha256"])
        for number,row in enumerate(accepted,1):
            writer.writerow([number,row["saved_sample_seconds"],row["preamble_stream_sample"],row["message_name"],row["management_type"],row["ethernet_sha256"]])
    def type_counts(rows):
        counts = Counter(row["message_name"] for row in rows)
        return [{"message_name": name, "rf_event_records": count,
                 "distinct_contents": len({row["ethernet_sha256"] for row in rows if row["message_name"] == name})}
                for name, count in sorted(counts.items())]
    result = {"schema": "plc-phy-lab.expanded-slac-search.v1", "source": "local_HackRF_IQ",
        "sample_rate_hz": rate, "runs": runs, "candidate_attempts": len(attempts),
        "verified_management_decodes": len(records), "overlapping_decodes_removed": duplicates,
        "exported_management_records": len(accepted), "exported_slac_records": sum(row["is_slac"] for row in accepted),
        "distinct_ethernet_contents": len({row["ethernet_sha256"] for row in accepted}),
        "distinct_slac_contents": len({row["ethernet_sha256"] for row in accepted if row["is_slac"]}),
        "by_type": type_counts(accepted), "frames": [{k:v for k,v in row.items() if k != "packet"} for row in accepted],
        "attempts": attempts, "direction_audit": directions, "quality_metrics_are_snr": False, "tshark_validated": True, "selection_is_exhaustive": False,
        "stream_continuity_verified": False, "pcap_timestamps": "zero; sample positions in sidecar are not exact RF times",
        "v2gtp_decoded": False,
        "code_sha256": {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in [ROOT/"tools/decode_slac_stream.py", ROOT/"tools/find_slac_candidates.py", Path(__file__)]}}
    (args.output_dir/"report.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8", newline="\n")
    print(json.dumps({k:v for k,v in result.items() if k not in ("runs", "frames", "attempts", "code_sha256")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
