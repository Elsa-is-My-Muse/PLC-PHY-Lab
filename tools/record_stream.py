"""Receive-only HackRF recording to a bounded native binary file.

Avoid stdout IQ on Windows: text conversion can insert CR bytes into samples.
Transport diagnostics are recorded; continuous samples are not presumed.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time


def utc():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    os.replace(temporary, path)


class SegmentWriter:
    """Keep all received bytes in order; never overwrite or delete an old segment."""
    def __init__(self, directory, segment_bytes, sample_rate):
        if segment_bytes < 2 or segment_bytes % 2:
            raise ValueError("segment_bytes must be positive and even")
        self.directory = Path(directory)
        self.limit = segment_bytes
        self.rate = sample_rate
        self.total = 0
        self.index = 0
        self.stream = None
        self.path = None
        self.size = 0
        self.digest = None
        self.records = []

    def write(self, data):
        view = memoryview(data)
        while view:
            if self.stream is None:
                self.path = self.directory / f"segment-{self.index:06d}.cs8"
                self.stream = self.path.open("xb", buffering=4*1024*1024)
                self.digest = hashlib.sha256()
                self.size = 0
                self.opened_at = utc()
            amount = min(len(view), self.limit-self.size)
            part = view[:amount]
            self.stream.write(part)
            self.digest.update(part)
            self.size += amount
            self.total += amount
            view = view[amount:]
            if self.size == self.limit:
                self.close_segment()

    def close_segment(self):
        if self.stream is None:
            return
        self.stream.close()
        record = {"file": self.path.name, "byte_count": self.size,
                  "stream_byte_start": self.total-self.size,
                  "sample_count": self.size//2, "trailing_incomplete_sample_bytes": self.size%2,
                  "duration_from_sample_count_seconds": (self.size//2)/self.rate,
                  "opened_host_utc": self.opened_at, "closed_host_utc": utc(),
                  "sha256": self.digest.hexdigest(), "format": "cs8",
                  "note": "Host timestamps are not RF hardware timestamps."}
        atomic_json(self.path.with_suffix(".json"), record)
        self.records.append(record)
        self.stream = None
        self.index += 1

    def close(self):
        self.close_segment()


def record(args):
    destination = args.output_dir.resolve()
    destination.mkdir(parents=True, exist_ok=False)
    rate = args.sample_rate
    requested_samples = int(rate*args.seconds)
    command = [str(args.hackrf_transfer.resolve()), "-r", "-", "-f", str(args.center_hz),
               "-s", str(rate), "-b", str(args.bandwidth), "-l", str(args.if_gain),
               "-g", str(args.vga_gain), "-a", "0", "-p", "0", "-B", "-n", str(requested_samples)]
    metadata = {"schema": "plc-phy-lab.continuous-rx.v1", "source": "hardware",
        "created_at_utc": utc(), "planned_stop_utc": (datetime.now(timezone.utc)+timedelta(seconds=args.seconds)).isoformat(),
        "planned_duration_seconds": args.seconds, "requested_complex_samples": requested_samples,
        "planned_max_iq_bytes": requested_samples*2, "sample_rate_hz": rate,
        "center_frequency_hz": args.center_hz, "analog_bandwidth_hz": args.bandwidth,
        "if_gain_db": args.if_gain, "vga_gain_db": args.vga_gain, "rf_amp": False, "antenna_power": False,
        "format": "cs8", "min_free_bytes": args.min_free_bytes,
        "command": ["hackrf_transfer", *command[1:]],
        "setup": {"coupler": "MICU300A-S", "limiter": "VLM-33W-2W-S+", "attenuator": "VAT-30A+",
            "nominal_external_attenuation_db": 30, "removed_attenuator": "VAT-10A+",
            "geometry": "whole charging cable including CP and PE through clamp",
            "evidence": "last user report; not physically reverified"},
        "capture_clock": "host wall clock, not RF timestamps", "sample_continuity_independently_verified": False,
        "plc_state_at_start": "user reports charging; no synchronized protocol log",
        "stop_control": "Create a STOP file in this session directory; do not unplug the SDR to stop."}
    atomic_json(destination/"session.json", metadata)
    if shutil.disk_usage(destination).free < args.min_free_bytes + min(requested_samples*2, rate*20):
        raise OSError("Insufficient storage headroom for recording")
    # Native file output uses fopen(..., "wb") in hackrf_transfer. Its stdout
    # path does not force binary mode on the tested Windows build.
    native = destination / "stream.cs8"
    command[2] = str(native)
    metadata["transport"] = "native_binary_file"
    metadata["command"] = ["hackrf_transfer", *command[1:]]
    metadata["segment_seconds"] = None
    metadata["storage"] = "One bounded native file; no live file rotation."
    atomic_json(destination/"session.json", metadata)
    state = {"running": True, "phase": "starting", "updated_at_utc": utc(), "pid": os.getpid(),
        "bytes_received": 0, "sample_seconds_received": 0,
        "overruns_reported": None, "longest_overrun_bytes": None, "stop_reason": None,
        "center_frequency_hz": args.center_hz, "sample_rate_hz": rate,
        "if_gain_db": args.if_gain, "vga_gain_db": args.vga_gain,
        "transport": "native_binary_file", "current_file": native.name,
        "planned_stop_utc": metadata["planned_stop_utc"], "sample_continuity_independently_verified": False}
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    started = time.monotonic()
    last_data = started
    previous_size = 0
    error = None
    with (destination/"stdout.local.log").open("wb") as outlog, (destination/"receiver.local.log").open("wb") as errlog:
        child = subprocess.Popen(command, stdout=outlog, stderr=errlog, creationflags=flags)
        state["receiver_pid"] = child.pid
        try:
            while child.poll() is None:
                now = time.monotonic()
                size = native.stat().st_size if native.exists() else 0
                if size != previous_size:
                    last_data = now
                    previous_size = size
                logtext = (destination/"receiver.local.log").read_bytes()
                matches = re.findall(rb"(\d+) overruns, longest (\d+) bytes", logtext)
                if matches:
                    state["overruns_reported"] = max(int(m[0]) for m in matches)
                    state["longest_overrun_bytes"] = max(int(m[1]) for m in matches)
                state.update(updated_at_utc=utc(), phase="recording", bytes_received=size,
                             sample_seconds_received=size/2/rate, host_elapsed_seconds=now-started,
                             data_age_seconds=now-last_data, disk_free_bytes=shutil.disk_usage(destination).free)
                reason = None
                if (destination/"STOP").exists():
                    reason = "user_stop_file"
                elif now-started > args.seconds+10:
                    reason = "wall_time_limit"
                elif now-last_data > 15:
                    reason = "no_data_timeout"
                elif state["disk_free_bytes"] < args.min_free_bytes:
                    reason = "disk_free_reserve"
                elif args.stop_on_overrun and (state["overruns_reported"] or 0) > 0:
                    reason = "pilot_reported_overrun"
                atomic_json(destination/"status.json", state)
                if reason:
                    state["stop_reason"] = reason
                    child.terminate()
                    break
                # Short poll keeps the watchdog responsive without a long wait.
                time.sleep(0.25)
            child.wait(timeout=5)
        except Exception as exc:
            error = type(exc).__name__ + ": " + str(exc)
            state["stop_reason"] = "recorder_error"
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)
    size = native.stat().st_size if native.exists() else 0
    matches = re.findall(rb"(\d+) overruns, longest (\d+) bytes", (destination/"receiver.local.log").read_bytes())
    if matches:
        state["overruns_reported"] = max(int(m[0]) for m in matches)
        state["longest_overrun_bytes"] = max(int(m[1]) for m in matches)
    stopped_at = utc()
    # Hash only after closing the hardware writer; do not imply continuity.
    record_info = None
    if native.exists():
        with native.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        record_info = {"file": native.name, "byte_count": size, "stream_byte_start": 0,
                       "sample_count": size//2, "trailing_incomplete_sample_bytes": size%2,
                       "duration_from_sample_count_seconds": size//2/rate,
                       "sha256": digest, "format": "cs8", "closed_host_utc": stopped_at}
        atomic_json(native.with_suffix(".json"), record_info)
    complete = size == requested_samples*2 and child.returncode == 0 and error is None
    state.update(running=False, phase="stopped", updated_at_utc=stopped_at,
                 receiver_return_code=child.returncode, bytes_received=size,
                 sample_seconds_received=size//2/rate, capture_complete=complete, error=error)
    if state["stop_reason"] is None:
        state["stop_reason"] = "requested_samples_complete" if complete else "receiver_ended_early"
    atomic_json(destination/"segments.json", {"segments": [record_info] if record_info else []})
    atomic_json(destination/"status.json", state)
    return 0 if complete else 2


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hackrf-transfer", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--seconds", type=int, default=1200, choices=range(1,3601))
    parser.add_argument("--sample-rate", type=int, default=10_000_000, choices=[10_000_000,16_000_000,18_000_000,20_000_000])
    parser.add_argument("--center-hz", type=int, default=14_000_000, choices=range(10_000_000,23_000_001))
    parser.add_argument("--bandwidth", type=int, default=8_000_000, choices=[8_000_000,15_000_000,20_000_000])
    parser.add_argument("--if-gain", type=int, default=32, choices=range(0,41,8))
    parser.add_argument("--vga-gain", type=int, default=32, choices=range(0,63,2))
    parser.add_argument("--min-free-bytes", type=int, default=20*1024**3)
    parser.add_argument("--stop-on-overrun", action="store_true")
    args=parser.parse_args()
    if args.min_free_bytes < 0 or args.bandwidth > args.sample_rate:
        parser.error("Invalid storage reserve or analog bandwidth")
    return record(args)

if __name__ == "__main__":
    raise SystemExit(main())