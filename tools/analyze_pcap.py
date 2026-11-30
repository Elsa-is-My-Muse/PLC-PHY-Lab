"""Read existing PLC PCAPs with TShark; export selected fields and an offline report.

No capture, RF access, key extraction, or network traffic is initiated here.
Wireshark and any V2G/EXI dissectors must already be installed.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from tools.common import sha256_file, write_json_exclusive

SLAC_TYPES = {
    0x6064: "CM_SLAC_PARM.REQ", 0x6065: "CM_SLAC_PARM.CNF",
    0x606A: "CM_START_ATTEN_CHAR.IND", 0x606E: "CM_ATTEN_CHAR.IND",
    0x606F: "CM_ATTEN_CHAR.RSP", 0x6076: "CM_MNBC_SOUND.IND",
    0x6078: "CM_VALIDATE.REQ", 0x6079: "CM_VALIDATE.CNF",
    0x607C: "CM_SLAC_MATCH.REQ", 0x607D: "CM_SLAC_MATCH.CNF",
    0x6080: "CM_SLAC_USER_DATA.REQ", 0x6081: "CM_SLAC_USER_DATA.CNF",
    0x6086: "CM_ATTEN_PROFILE.IND",
}
BASE_FIELDS = ("frame.number", "frame.time_epoch", "frame.time_relative", "frame.protocols")
ATTEN_PREFIX = "homeplug_av.gp.cm_atten_char."
MEASUREMENTS = ("EVTargetVoltage", "EVTargetCurrent", "EVSEPresentVoltage", "EVSEPresentCurrent", "EVRESSSOC")
OPTIONAL_FIELDS = (
    "homeplug_av.mmhdr.mmtype", ATTEN_PREFIX + "groups_count",
    ATTEN_PREFIX + "sounds_count", ATTEN_PREFIX + "aag",
    "v2gtp.protoversion", "v2gtp.inverseprotoversion", "v2gtp.payloadtype", "v2gtp.length",
    "v2gmsg.schema", "v2gmsg.msgname", "v2gmsg.validation",
    *("v2gmsg.xml.iograph." + name for name in MEASUREMENTS),
)
# Never export raw packets, XML, EXI, MAC/IP addresses, RunIDs, NMK, or TLS secrets.


def split_values(row: dict, field: str) -> list[str]:
    value = row.get(field, "")
    return value.split("|") if value else []


def integer_values(row: dict, field: str) -> list[int]:
    return [int(value, 16 if value.lower().startswith("0x") else 10)
            for value in split_values(row, field)]


def finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Nonfinite value in TShark output")
    return result


def decode_row(row: dict) -> dict:
    """Preserve repeated field occurrences without inventing PDU associations."""
    if None in row or any(row.get(name) is None for name in BASE_FIELDS):
        raise ValueError("Unexpected TShark table shape")
    number = int(row["frame.number"])
    if number < 1:
        raise ValueError("Frame numbers must be positive")
    types = integer_values(row, "homeplug_av.mmhdr.mmtype")
    event = {
        "frame_number": number,
        "time_epoch": finite_float(row["frame.time_epoch"]),
        "time_relative_seconds": finite_float(row["frame.time_relative"]),
        "protocols": row["frame.protocols"].split(":"),
        "homeplug_mmtypes": [f"0x{value:04x}" for value in types],
        "slac_messages": [SLAC_TYPES[value] for value in types if value in SLAC_TYPES],
        "v2gtp_payload_types": [f"0x{value:04x}" for value in integer_values(row, "v2gtp.payloadtype")],
        "v2gtp_payload_lengths": integer_values(row, "v2gtp.length"),
        "v2g_message_names": split_values(row, "v2gmsg.msgname"),
        "v2g_schemas": split_values(row, "v2gmsg.schema"),
        "v2g_validation": split_values(row, "v2gmsg.validation"),
        "measurements": {}, "issues": [],
    }
    versions = integer_values(row, "v2gtp.protoversion")
    inverses = integer_values(row, "v2gtp.inverseprotoversion")
    sizes = [len(versions), len(inverses), len(event["v2gtp_payload_types"]), len(event["v2gtp_payload_lengths"])]
    event["v2gtp_header_fields_consistent"] = None
    if any(sizes):
        valid = (len(set(sizes)) == 1 and all(v == 1 and i == 254 for v, i in zip(versions, inverses))
                 and all(0 <= length <= 0xFFFFFFFF for length in event["v2gtp_payload_lengths"]))
        event["v2gtp_header_fields_consistent"] = valid
        if not valid:
            event["issues"].append("Incomplete or inconsistent supported V2GTP header fields")
        if max(sizes) > 1:
            event["issues"].append("Multiple PDU field occurrences; no per-PDU association inferred")
    groups = integer_values(row, ATTEN_PREFIX + "groups_count")
    attenuation = integer_values(row, ATTEN_PREFIX + "aag")
    sounds = integer_values(row, ATTEN_PREFIX + "sounds_count")
    event["attenuation_profile"] = None
    if groups or attenuation:
        valid = (len(groups) == 1 and 1 <= groups[0] <= 255 and groups[0] == len(attenuation)
                 and all(0 <= value <= 255 for value in attenuation))
        event["attenuation_profile"] = {
            "reported_group_counts": groups, "reported_sound_counts": sounds,
            "aag_db": attenuation, "single_profile_length_valid": valid,
            "meaning": "SLAC protocol group attenuation; not SNR or calibrated S21",
        }
        if not valid:
            event["issues"].append("AAG group count mismatch or multiple profiles in one frame")
    for name in MEASUREMENTS:
        values = [finite_float(value) for value in split_values(row, "v2gmsg.xml.iograph." + name)]
        if values:
            event["measurements"][name] = values
    if "_ws.malformed" in event["protocols"]:
        event["issues"].append("Wireshark flagged this frame as malformed")
    return event


def summarize_events(events: list[dict], available_fields: set[str]) -> dict:
    slac_counts, message_counts, validations, payload_counts, schemas = (Counter() for _ in range(5))
    for event in events:
        slac_counts.update(event["slac_messages"])
        message_counts.update(event["v2g_message_names"])
        validations.update(event["v2g_validation"])
        payload_counts.update(event["v2gtp_payload_types"])
        schemas.update(event["v2g_schemas"])
    times = [event["time_epoch"] for event in events]
    has_slac = "homeplug_av.mmhdr.mmtype" in available_fields
    has_v2gtp = "v2gtp.payloadtype" in available_fields
    has_v2g = "v2gmsg.msgname" in available_fields
    return {
        "total_captured_frames": len(events),
        "earliest_packet_time_utc": datetime.fromtimestamp(min(times), timezone.utc).isoformat() if times else None,
        "latest_packet_time_utc": datetime.fromtimestamp(max(times), timezone.utc).isoformat() if times else None,
        "timestamp_span_seconds": max(times) - min(times) if times else 0.0,
        "timestamps_monotonic": all(a <= b for a, b in zip(times, times[1:])),
        "homeplug_frames": sum("homeplug-av" in event["protocols"] for event in events),
        "slac_frames": sum(bool(event["slac_messages"]) for event in events) if has_slac else None,
        "slac_message_counts": dict(slac_counts),
        "v2gtp_frames": sum(bool(event["v2gtp_payload_types"]) for event in events) if has_v2gtp else None,
        "v2gtp_header_occurrences": sum(payload_counts.values()) if has_v2gtp else None,
        "v2gtp_payload_type_counts": dict(payload_counts),
        "v2g_frames_with_message_names": sum(bool(event["v2g_message_names"]) for event in events) if has_v2g else None,
        "v2g_message_name_occurrences": sum(message_counts.values()) if has_v2g else None,
        "v2g_message_counts": dict(message_counts),
        "v2g_schema_counts": dict(schemas), "v2g_validation_counts": dict(validations),
        "tls_frames": sum("tls" in event["protocols"] for event in events),
        "malformed_frames": sum("_ws.malformed" in event["protocols"] for event in events),
        "frames_with_analysis_issues": sum(bool(event["issues"]) for event in events),
        "valid_attenuation_profiles": sum(bool(event["attenuation_profile"] and event["attenuation_profile"]["single_profile_length_valid"]) for event in events),
        "last_decoded_v2g_message": next((event["v2g_message_names"][-1] for event in reversed(events) if event["v2g_message_names"]), None),
        "rf_decode_performed": False, "synchronized_with_rf": False,
        "caveats": [
            "Packet timestamps are taken from the file; clock accuracy and physical origin are unverified.",
            "Counts are captured frames or named field occurrences, not deduplicated transactions.",
            "Dissection and plugin validation do not prove physical CRC, full protocol compliance, or charge completion.",
            "Missing dissectors, TLS, capture position, or partial sessions can hide messages.",
            "AAG is attenuation, not SNR. This PCAP has not been time-aligned with the RF recording.",
        ],
    }


def inspect_tshark(executable: str, timeout: float) -> tuple[dict, set[str]]:
    def run(option):
        result = subprocess.run([executable, *option], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout, check=True)
        return result.stdout
    version = run(["--version"]).splitlines()[0]
    registry = run(["-G", "fields"])
    available = {parts[2] for line in registry.splitlines() if len(parts := line.split("\t")) >= 3 and parts[0] == "F"}
    if not set(BASE_FIELDS).issubset(available):
        raise ValueError("TShark does not expose the required frame fields")
    selected = set(BASE_FIELDS) | (set(OPTIONAL_FIELDS) & available)
    return {"version": version, "selected_fields": sorted(selected),
            "missing_optional_fields": sorted(set(OPTIONAL_FIELDS) - available)}, selected


def analyze_capture(path: Path, executable: str, fields: set[str], max_packets: int, timeout: float, source_kind: str) -> dict:
    before = path.stat()
    digest = sha256_file(path)
    selected = [name for name in (*BASE_FIELDS, *OPTIONAL_FIELDS) if name in fields]
    command = [executable, "-n", "-2", "-r", str(path.resolve()), "-c", str(max_packets + 1),
               "-T", "fields", "-E", "header=y", "-E", "separator=/t", "-E", "quote=d",
               "-E", "occurrence=a", "-E", "aggregator=|"]
    for name in selected:
        command.extend(["-e", name])
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        result = subprocess.run(command, stdout=output, stderr=errors, timeout=timeout)
        errors.seek(0)
        diagnostic = errors.read(8192).decode("utf-8", "replace").strip()
        if result.returncode:
            raise ValueError(f"TShark rejected {path.name}: {diagnostic or result.returncode}")
        output.seek(0)
        reader = csv.DictReader(io.TextIOWrapper(output, encoding="utf-8", errors="strict", newline=""), delimiter="\t")
        if reader.fieldnames != selected:
            raise ValueError("Unexpected TShark field header; no report was created")
        events = []
        for row in reader:
            if len(events) >= max_packets:
                raise ValueError(f"Capture exceeds --max-packets={max_packets}; refusing a misleading partial report")
            events.append(decode_row(row))
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("Capture changed during analysis; use a completed capture file")
    return {"source_kind": source_kind, "input_name": path.name, "input_sha256": digest,
            "input_bytes": before.st_size, "tshark_diagnostic": diagnostic,
            "summary": summarize_events(events, fields), "events": events}


def import_rf_analysis(path: Path) -> dict:
    evidence = json.loads(path.read_text(encoding="utf-8"))
    if evidence.get("schema") != "plc-phy-lab.repetition-analysis.v1":
        raise ValueError("--rf-analysis requires a repetition-analysis.v1 summary")
    primary = evidence["power"]["primary_result"]
    value = finite_float(str(primary["conditional_excess_to_background_db"]))
    return {
        "source": "imported_prior_iq_analysis_not_recomputed_here",
        "evidence_sha256": sha256_file(path),
        "iq_file": evidence["provenance"]["iq_file"],
        "iq_sha256": evidence["provenance"]["input_sha256"],
        "conditional_signal_to_background_db": value,
        "rf_band_hz": evidence["configuration"]["power_rf_band_hz"],
        "excluded_center_half_width_hz": evidence["configuration"]["power_exclude_center_half_width_hz"],
        "integrated_bandwidth_hz": primary["integrated_bandwidth_hz"],
        "psd_unit": "dB re 1 sample-unit^2/Hz", "absolute_rf_calibration": False,
        "plc_snr_db": evidence["plc_snr_db"], "modem_snr_db": evidence["modem_snr_db"],
        "rf_slac_decoded": evidence["slac_decoded"], "green_phy_identity_confirmed": evidence["green_phy_identity_confirmed"],
        "synchronized_with_pcaps": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", type=Path, nargs="+")
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--tshark", default=shutil.which("tshark"))
    parser.add_argument("--rf-analysis", type=Path)
    parser.add_argument("--source-kind", choices=("existing_local_capture_unverified", "published_example", "synthetic"), default="existing_local_capture_unverified")
    parser.add_argument("--max-packets", type=int, default=100000)
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()
    try:
        if args.output_dir.exists():
            raise ValueError("Output directory already exists; choose a new one")
        if not args.tshark:
            raise ValueError("TShark not found; provide --tshark with its executable path")
        if not 1 <= args.max_packets <= 1000000 or not math.isfinite(args.timeout) or args.timeout <= 0:
            raise ValueError("Use a positive finite timeout and 1..1000000 max packets")
        for path in args.captures:
            if not path.is_file():
                raise ValueError(f"Capture file not found: {path}")
        tool, fields = inspect_tshark(args.tshark, args.timeout)
        rf = import_rf_analysis(args.rf_analysis) if args.rf_analysis else None
        captures = [analyze_capture(path, args.tshark, fields, args.max_packets, args.timeout, args.source_kind) for path in args.captures]
        report = {"schema": "plc-phy-lab.protocol-report.v1", "created_at_utc": datetime.now(timezone.utc).isoformat(),
                  "mode": "offline_existing_capture_analysis", "tshark": tool, "captures": captures,
                  "rf_analysis": rf, "network_capture_started": False, "rf_hardware_accessed": False,
                  "raw_packet_data_exported": False, "pcap_iq_time_alignment_verified": False}
        from tools.protocol_report import render_report, plot_protocols
        args.output_dir.mkdir(parents=True, exist_ok=False)
        plot_protocols(report, args.output_dir / "protocols.png")
        rf_image = args.rf_analysis.parent / "burst_psd_and_power.png" if args.rf_analysis else None
        html = render_report(report, args.output_dir / "protocols.png", rf_image)
        write_json_exclusive(args.output_dir / "summary.json", report)
        with (args.output_dir / "report.html").open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(html)
        for item in captures:
            counts = item["summary"]
            print(f"{item['input_name']}: {counts['slac_frames']} SLAC frames; {counts['v2gtp_frames']} V2GTP frames; {counts['v2g_message_name_occurrences']} V2G names")
        print(f"Offline report: {args.output_dir / 'report.html'}")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, csv.Error) as error:
        print(f"PCAP analysis error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
