"""Estimate band SNR from manually selected burst and idle intervals in one IQ file."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

from tools.analyze_iq import welch_psd
from tools.common import FORMAT_BYTES, finite_number, load_metadata, positive_finite, write_json_exclusive


def interval_bounds(interval_ms: list[float], sample_rate: float, total_samples: int) -> tuple[int, int]:
    rate = positive_finite(sample_rate, "sample_rate")
    start_ms, stop_ms = (finite_number(value, "interval_ms") for value in interval_ms)
    if not 0 <= start_ms < stop_ms <= total_samples / rate * 1000:
        raise ValueError("Time intervals must be ordered, nonnegative, and inside the IQ file")
    start = math.floor(start_ms * rate / 1000)
    stop = min(total_samples, math.floor(stop_ms * rate / 1000))
    if stop - start < 2:
        raise ValueError("An interval must contain at least two complex samples")
    return start, stop


def read_interval(path: Path, iq_format: str, start: int, stop: int, max_samples: int) -> np.ndarray:
    count = stop - start
    if start < 0 or count < 2 or max_samples < 2 or count > max_samples:
        raise ValueError("Invalid interval or interval exceeds --max-samples; shorten the interval or raise the limit")
    with path.open("rb") as stream:
        stream.seek(start * FORMAT_BYTES[iq_format])
        if iq_format == "cf32_le":
            samples = np.fromfile(stream, dtype="<c8", count=count).astype(np.complex128)
        else:
            pairs = np.fromfile(stream, dtype=np.int8, count=count * 2)
            if len(pairs) != count * 2:
                raise ValueError("IQ file ended inside the selected interval")
            pairs = pairs.reshape(-1, 2)
            samples = (pairs[:, 0].astype(np.float64) + 1j * pairs[:, 1].astype(np.float64)) / 128
    if len(samples) != count or not np.isfinite(samples).all():
        raise ValueError("Selected interval is truncated or contains nonfinite samples")
    return samples


def estimate_band_snr(
    signal_samples: np.ndarray,
    noise_samples: np.ndarray,
    sample_rate: float,
    center_frequency: float,
    band_hz: tuple[float, float],
    nfft: int = 4096,
    exclude_center_hz: float = 25_000,
) -> dict:
    rate = positive_finite(sample_rate, "sample_rate")
    center = finite_number(center_frequency, "center_frequency")
    low, high = (finite_number(value, "band_hz") for value in band_hz)
    exclusion = finite_number(exclude_center_hz, "exclude_center_hz")
    if not center - rate / 2 <= low < high <= center + rate / 2:
        raise ValueError("RF band must be ordered and contained in this capture's sampled bandwidth")
    if exclusion < 0:
        raise ValueError("Center exclusion must not be negative")
    if nfft < 2 or min(len(signal_samples), len(noise_samples)) < nfft:
        raise ValueError("Both intervals must contain at least --nfft samples")
    baseband, on_density = welch_psd(signal_samples, rate, nfft)
    _, noise_density = welch_psd(noise_samples, rate, nfft)
    if not np.isfinite(on_density).all() or not np.isfinite(noise_density).all():
        raise ValueError("PSD contains nonfinite values")
    rf_frequency = baseband + center
    mask = (rf_frequency >= low) & (rf_frequency < high)
    if exclusion > 0:
        mask &= np.abs(baseband) > exclusion
    if not np.any(mask):
        raise ValueError("No FFT bins remain in the selected band after the center exclusion")
    spacing = rate / nfft
    on_power = float(np.sum(on_density[mask]) * spacing)
    noise_power = float(np.sum(noise_density[mask]) * spacing)
    excess = on_power - noise_power
    snr_db = None
    status, reason = "inconclusive", "Noise power is zero; a finite SNR cannot be estimated"
    if noise_power > 0 and excess > 0:
        snr_db = float(10 * (math.log10(excess) - math.log10(noise_power)))
        status, reason = "estimated", "Positive excess power under the stationary-noise assumption"
    elif noise_power > 0:
        reason = "Burst power does not exceed the idle estimate; check intervals, noise changes, and signal visibility"
    return {
        "status": status,
        "reason": reason,
        "snr_db": snr_db,
        "on_to_noise_db": float(10 * (math.log10(on_power) - math.log10(noise_power))) if on_power > 0 and noise_power > 0 else None,
        "burst_signal_plus_noise_power_unit_squared": on_power,
        "idle_noise_power_unit_squared": noise_power,
        "signal_minus_noise_power_unit_squared": excess,
        "requested_rf_band_hz": [low, high],
        "excluded_center_half_width_hz": exclusion,
        "selected_fft_bins": int(np.count_nonzero(mask)),
        "integrated_bandwidth_hz": float(np.count_nonzero(mask) * spacing),
        "fft_length": nfft,
        "fft_bin_spacing_hz": spacing,
        "method": "Integrate two-sided Welch PSD over identical RF bins; 10*log10((P_on-P_idle)/P_idle)",
        "psd_method": "Periodic Hann window, 50 percent overlap, no detrending; average powers, not dB values",
        "rf_power_calibration": "not_applied",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iq", type=Path)
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--noise-ms", nargs=2, type=float, required=True, metavar=("START", "STOP"))
    parser.add_argument("--signal-ms", nargs=2, type=float, required=True, metavar=("START", "STOP"))
    parser.add_argument("--band-mhz", nargs=2, type=float, required=True, metavar=("LOW", "HIGH"))
    parser.add_argument("--exclude-center-khz", type=float, default=25)
    parser.add_argument("--nfft", type=int, default=4096)
    parser.add_argument("--max-samples", type=int, default=2_000_000, help="Maximum complex samples per interval; never silently truncates")
    parser.add_argument("--verify-hash", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        metadata = load_metadata(args.metadata, args.iq, verify_hash=args.verify_hash)
        rate = metadata["sample_rate_hz"]
        on_start, on_stop = interval_bounds(args.signal_ms, rate, metadata["sample_count"])
        noise_start, noise_stop = interval_bounds(args.noise_ms, rate, metadata["sample_count"])
        if max(on_start, noise_start) < min(on_stop, noise_stop):
            raise ValueError("Burst and idle intervals must not overlap")
        on_samples = read_interval(args.iq, metadata["format"], on_start, on_stop, args.max_samples)
        noise_samples = read_interval(args.iq, metadata["format"], noise_start, noise_stop, args.max_samples)
        result = estimate_band_snr(on_samples, noise_samples, rate, metadata["center_frequency_hz"],
                                   tuple(value * 1e6 for value in args.band_mhz), args.nfft,
                                   args.exclude_center_khz * 1000)
        result.update({
            "schema": "plc-phy-lab.band-snr.v1",
            "source": metadata["source"],
            "iq_file": args.iq.name,
            "sample_rate_hz": rate,
            "center_frequency_hz": metadata["center_frequency_hz"],
            "receiver": metadata.get("receiver", {}),
            "input_sha256_from_metadata": metadata["sha256"],
            "input_hash_verified": args.verify_hash,
            "burst_interval": {"start_sample": on_start, "stop_sample_exclusive": on_stop,
                               "start_ms": on_start / rate * 1000, "stop_ms": on_stop / rate * 1000},
            "idle_interval": {"start_sample": noise_start, "stop_sample_exclusive": noise_stop,
                              "start_ms": noise_start / rate * 1000, "stop_ms": noise_stop / rate * 1000},
            "limitations": [
                "Apparent band SNR at the recorded receiver output; not calibrated CP-PE SNR or per-tone modem SNR.",
                "Assumes idle contains no wanted PLC and has representative noise/interference for the burst interval.",
                "Only the wanted signal may change: receiver gain, coupling and other operating conditions must remain fixed.",
                "Both intervals must be linear and free of overload; limiter conduction or clipping invalidates this estimate.",
                "Include burst samples without long idle gaps; this tool does not detect packets or identify transmitters.",
                "Receiver noise, attenuation and interference contribute; no confidence interval or sample-drop verification is provided.",
            ],
        })
        write_json_exclusive(args.output, result)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"SNR error: {error}", file=sys.stderr)
        return 2
    value = f"{result['snr_db']:.2f} dB" if result["snr_db"] is not None else "inconclusive"
    print(f"Apparent band SNR: {value}; source={metadata['source']}; result={args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
