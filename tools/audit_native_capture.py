"""Audit a closed native HackRF capture without claiming RF continuity or SNR."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re

import numpy as np


def audit_session(directory):
    directory = Path(directory)
    metadata = json.loads((directory / "session.json").read_text(encoding="utf-8"))
    status = json.loads((directory / "status.json").read_text(encoding="utf-8"))
    info = json.loads((directory / "stream.json").read_text(encoding="utf-8"))
    if status.get("running") is not False:
        raise ValueError("Capture must be stopped before auditing")
    if metadata.get("transport") != "native_binary_file":
        raise ValueError("Expected native binary capture")
    path = directory / "stream.cs8"
    size = path.stat().st_size
    rate = int(metadata["sample_rate_hz"])
    if rate <= 0 or size % 2 or size != info["byte_count"] or size != status["bytes_received"]:
        raise ValueError("Inconsistent sample rate or byte counts")
    if info["sample_count"] != size // 2:
        raise ValueError("Inconsistent complex sample count")
    digest = hashlib.sha256()
    rows = []
    levels = np.arange(-128, 128, dtype=np.float64)
    first = 0
    with path.open("rb") as stream:
        while data := stream.read(2 * rate):
            digest.update(data)
            raw = np.frombuffer(data, dtype=np.int8).reshape(-1, 2)
            count = len(raw)
            histogram = np.bincount(raw.ravel().astype(np.int16) + 128, minlength=256)
            rails = np.flatnonzero(np.any((raw == -128) | (raw == 127), axis=1))
            power = float(np.dot(histogram, levels**2) / (count * 128.0**2))
            rows.append({"start_saved_sample": first, "complex_samples": count,
                "mean_complex_power_fs": power,
                "rms_complex_dbfs": float(10 * np.log10(power)) if power > 0 else None,
                "rail_component_count": int(histogram[0] + histogram[-1]),
                "rail_complex_sample_count": len(rails),
                "first_rail_sample": first + int(rails[0]) if len(rails) else None,
                "last_rail_sample": first + int(rails[-1]) if len(rails) else None})
            first += count
    if digest.hexdigest() != info["sha256"]:
        raise ValueError("Native IQ SHA256 mismatch")
    log = (directory / "receiver.local.log").read_bytes()
    matches = re.findall(rb"(\d+) overruns, longest (\d+) bytes", log)
    overruns = max(int(m[0]) for m in matches) if matches else None
    longest = max(int(m[1]) for m in matches) if matches else None
    if status.get("overruns_reported") != overruns or status.get("longest_overrun_bytes") != longest:
        raise ValueError("Recorded status disagrees with receiver overrun log")
    rail_count = sum(r["rail_component_count"] for r in rows)
    return {"schema": "plc-phy-lab.native-capture-audit.v2",
        "source_sha256": digest.hexdigest(), "source_hash_verified": True,
        "receiver_log_sha256": hashlib.sha256(log).hexdigest(),
        "capture_started_host_utc": metadata["created_at_utc"],
        "capture_closed_host_utc": info["closed_host_utc"],
        "sample_rate_hz": rate, "center_frequency_hz": metadata["center_frequency_hz"],
        "analog_bandwidth_hz": metadata["analog_bandwidth_hz"],
        "if_gain_db": metadata["if_gain_db"], "vga_gain_db": metadata["vga_gain_db"],
        "rf_amp": metadata["rf_amp"], "antenna_power": metadata["antenna_power"],
        "byte_count": size, "sample_count": size // 2, "saved_sample_seconds": first / rate,
        "requested_seconds": metadata["planned_duration_seconds"],
        "capture_complete_reported": status["capture_complete"],
        "receiver_return_code": status["receiver_return_code"], "stop_reason": status["stop_reason"],
        "overruns_reported": overruns, "longest_overrun_bytes": longest,
        "overrun_statistic_present": bool(matches), "sample_continuity_verified": False,
        "digital_normalization": "I/128 + jQ/128; complex power = E[|IQ|^2]",
        "all_saved_components_scanned": True, "rf_power_calibrated": False,
        "zero_power_dbfs_representation": "null, not a finite noise floor",
        "adc_rail_fraction_is_not_proof_of_analog_linearity": True,
        "total_rail_component_count": rail_count,
        "rail_component_fraction": rail_count / size if size else None,
        "per_second": rows,
        "audit_code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    report = audit_session(args.session)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(json.dumps({k: v for k, v in report.items() if k != "per_second"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
