"""Find preamble candidates in bounded IQ intervals, including file boundaries.

A template match is only a candidate: it is not evidence of a valid PLC frame.
Offsets are positions in the saved sample stream, not guaranteed RF timestamps.
"""
from __future__ import annotations

import argparse
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import time

import numpy as np
from scipy import signal

ROOT = Path(__file__).resolve().parents[1]


class IQStream:
    """Read contiguous, even-aligned cs8 segments without copying the recording."""

    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.metadata = json.loads((self.directory / "session.json").read_text())
        self.rate = int(self.metadata["sample_rate_hz"])
        self.parts = []
        paths = sorted(self.directory.glob("segment-*.cs8"))
        if (self.directory / "stream.cs8").exists():
            if paths:
                raise ValueError("Ambiguous session: both stream and segments exist")
            paths = [self.directory / "stream.cs8"]
        expected = 0
        for path in paths:
            info = json.loads(path.with_suffix(".json").read_text())
            size = path.stat().st_size
            start = int(info["stream_byte_start"])
            if size != info["byte_count"] or start != expected or start % 2:
                raise ValueError("Missing, changed, or unaligned segment: " + path.name)
            self.parts.append((start // 2, (start + size) // 2, path, info))
            expected += size
        if not self.parts:
            raise ValueError("No completed IQ segments")
        self.samples = expected // 2

    def read(self, start, stop):
        if not 0 <= start < stop <= self.samples:
            raise ValueError("Sample interval is outside the saved stream")
        result = np.empty(stop - start, dtype=np.complex64)
        copied = 0
        for first, last, path, _ in self.parts:
            low, high = max(first, start), min(last, stop)
            if low >= high:
                continue
            raw = np.memmap(path, dtype=np.int8, mode="r", offset=2*(low-first), shape=(high-low, 2))
            result[low-start:high-start].real = raw[:, 0]
            result[low-start:high-start].imag = raw[:, 1]
            copied += high-low
            del raw
        if copied != stop-start:
            raise ValueError("Noncontiguous sample interval")
        return result / 128.0

    def locate(self, sample):
        for first, last, path, _ in self.parts:
            if first <= sample < last:
                return path.name, sample-first
        raise ValueError("Sample does not belong to the stream")


def normalized_correlation(values, template):
    """Phase-invariant normalized matched-filter amplitude at each valid start."""
    if len(values) < len(template):
        return np.empty(0)
    correlation = signal.fftconvolve(values, template[::-1].conj(), mode="valid")
    energy = np.concatenate(([0.0], np.cumsum(np.abs(values)**2, dtype=np.float64)))
    energy = energy[len(template):] - energy[:-len(template)]
    denominator = np.sqrt(np.maximum(energy, 0) * float(np.vdot(template, template).real))
    return np.divide(np.abs(correlation), denominator, out=np.zeros(len(correlation)), where=denominator > 1e-12)


def template_at_rate(path, rate, center):
    source = np.fromstring(Path(path).read_text(), sep=" ")
    if len(source) != 3456:
        raise ValueError("Unexpected pinned preamble template length")
    analytic = signal.hilbert(source)
    analytic *= np.exp(-2j*np.pi*center/75_000_000*np.arange(len(source)))
    ratio = Fraction(rate, 75_000_000)
    return signal.resample_poly(analytic, ratio.numerator, ratio.denominator).astype(np.complex64)


def find_candidates(stream, template, start, stop, threshold=0.2, prominence=0.05,
                    distance=300, chunk_samples=1_000_000, on_progress=None):
    """Scan every requested sample start; overlap chunks to retain edge peaks."""
    rows = []
    guard = max(distance*2, len(template))
    for first in range(start, stop, chunk_samples):
        end = min(stop, first+chunk_samples)
        low = max(0, first-guard)
        high = min(stream.samples, end+guard+len(template))
        rho = normalized_correlation(stream.read(low, high), template)
        peaks, _ = signal.find_peaks(rho, height=threshold, prominence=prominence, distance=distance)
        for peak in peaks:
            absolute = low+int(peak)
            if first <= absolute < end:
                name, local = stream.locate(absolute)
                rows.append({"file": name, "sample": local, "stream_sample": absolute,
                             "correlation": float(rho[peak])})
        if on_progress:
            on_progress(end, len(rows))
    # Resolve distance competition at chunk boundaries with the same score rule.
    accepted = []
    occupied = {}
    for row in sorted(rows, key=lambda row: row["correlation"], reverse=True):
        sample = row["stream_sample"]
        bucket = sample // distance
        if any(abs(sample-old) < distance for b in (bucket-1, bucket, bucket+1) for old in occupied.get(b, [])):
            continue
        accepted.append(row)
        occupied.setdefault(bucket, []).append(sample)
    return sorted(accepted, key=lambda row: row["stream_sample"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--start-seconds", type=float, required=True)
    parser.add_argument("--stop-seconds", type=float, required=True)
    parser.add_argument("--threshold", type=float, default=0.20)
    parser.add_argument("--prominence", type=float, default=0.05)
    parser.add_argument("--distance-us", type=float, default=30.0)
    parser.add_argument("--template", type=Path, default=ROOT/".cache/hpgp-emis-rx/hpgprx/ref-data/HPAV1.1HybridPreamble.float")
    parser.add_argument("--notch-rf-hz", type=float, help="Experimental offline notch; leaves original IQ unchanged")
    args = parser.parse_args()
    if not (0 <= args.start_seconds < args.stop_seconds and 0 < args.threshold <= 1 and args.prominence >= 0 and args.distance_us > 0):
        parser.error("Invalid interval or detection parameters")
    if args.output.exists():
        raise FileExistsError(args.output)
    stream = IQStream(args.session)
    start, stop = round(args.start_seconds*stream.rate), round(args.stop_seconds*stream.rate)
    if stop > stream.samples:
        parser.error("Requested interval exceeds saved samples")
    template = template_at_rate(args.template, stream.rate, int(stream.metadata["center_frequency_hz"]))
    preprocessing = None
    if args.notch_rf_hz is not None:
        from tools.iq_notch import ComplexNotch, NotchedIQStream
        notch = ComplexNotch(stream.rate, stream.metadata["center_frequency_hz"], args.notch_rf_hz)
        stream = NotchedIQStream(stream, notch)
        template = notch.apply(template)
        preprocessing = notch.description
    started = time.monotonic()
    last_report = [started]
    def progress(position, count):
        if time.monotonic()-last_report[0] >= 5:
            print(json.dumps({"sample_seconds_scanned_to": position/stream.rate, "candidates": count}), flush=True)
            last_report[0] = time.monotonic()
    rows = find_candidates(stream, template, start, stop, args.threshold, args.prominence,
                           max(1, round(args.distance_us*stream.rate/1e6)), on_progress=progress)
    sources = []
    for first, last, path, info in stream.parts:
        if last <= start or first >= stop:
            continue
        with path.open("rb") as handle:
            actual = hashlib.file_digest(handle, "sha256").hexdigest()
        if actual != info["sha256"]:
            raise ValueError("Source hash mismatch: " + path.name)
        sources.append({"file": path.name, "sha256": actual, "source_hash_verified": True})
    result = {"schema": "plc-phy-lab.template-candidates.v1",
              "selection": "Phase-invariant normalized native-rate preamble correlation; every sample start in declared interval searched",
              "sample_semantics": "preamble_template_start", "selection_is_exhaustive": False,
              "requested_sample_interval": [start, stop], "sample_rate_hz": stream.rate,
              "center_frequency_hz": stream.metadata["center_frequency_hz"],
              "threshold": args.threshold, "prominence": args.prominence,
              "distance_us": args.distance_us, "template_sha256": hashlib.sha256(args.template.read_bytes()).hexdigest(),
              "scan_complete": True, "sources": sources, "candidates": rows,
              "input_preprocessing": preprocessing,
              "elapsed_seconds": round(time.monotonic()-started, 3),
              "note": "Complete sample scan does not guarantee every RF frame is detected; offsets are saved-sample positions."}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(result, handle, indent=2, allow_nan=False)
        handle.write("\n")
    print(json.dumps({"candidates": len(rows), "elapsed_seconds": result["elapsed_seconds"]}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
