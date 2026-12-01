"""Bounded offline test: use saved blind QPSK phase slope to refine coarse CFO.

No packet bits or endpoint logs are inputs. One fixed hypothesis per candidate;
CRC acceptance and protected controls remain unchanged. Not an SNR estimator.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import numpy as np

ROOT = Path(__file__).resolve().parents[2]


def phase_fit(phases, coherences, robo_mode):
    phase = np.asarray(phases, dtype=float)
    coherence = np.asarray(coherences, dtype=float)
    if phase.ndim != 1 or len(phase) < 4 or phase.shape != coherence.shape:
        raise ValueError("Need matching phase/coherence vectors with at least four symbols")
    if robo_mode not in (0, 1, 2) or not np.all(np.isfinite(phase)) or not np.all(np.isfinite(coherence)):
        raise ValueError("Unsupported layout or nonfinite observations")
    if np.any(coherence <= 0) or np.any(coherence > 1+1e-12):
        raise ValueError("Invalid coherence")
    # FFT-centre locations from pinned HPAVrxphy.paySymLen/getGuardInterval.
    guards = np.array([567 if robo_mode == 2 or i < 2 else 417 for i in range(len(phase))])
    starts = np.r_[0, np.cumsum(3072+guards)[:-1]]
    times = (starts+guards+1536)/75_000_000
    weights = coherence**2
    centred = times-np.average(times, weights=weights)
    slope = float(np.sum(weights*centred*(phase-np.average(phase, weights=weights)))/np.sum(weights*centred**2))
    residual = phase-(np.average(phase, weights=weights)+slope*centred)
    return {"residual_cfo_hypothesis_hz": slope/(2*np.pi),
            "phase_fit_rms_degrees": float(np.degrees(np.sqrt(np.average(residual**2, weights=weights)))),
            "max_adjacent_phase_step_degrees": float(np.degrees(np.max(np.abs(np.diff(phase)))))}


def probe_candidate(baseline, row):
    """Preserve source/preprocessing provenance for a one-candidate replay."""
    candidate = {"selection": "One baseline candidate; phase-slope CFO hypothesis; no expected bits",
        "sample_semantics": "preamble_template_start", "selection_is_exhaustive": False,
        "sample_rate_hz": baseline["sample_rate_hz"],
        "center_frequency_hz": baseline["center_frequency_hz"],
        "sources": row["source_segments"],
        "candidates": [{"file": row["file"], "sample": row["candidate_sample"],
                        "stream_sample": row["candidate_stream_sample"],
                        "correlation": row["candidate_score"]}]}
    options = []
    preprocessing = baseline.get("input_preprocessing")
    if preprocessing is not None:
        from tools.iq_notch import ComplexNotch
        expected = ComplexNotch(baseline["sample_rate_hz"], baseline["center_frequency_hz"],
                                preprocessing["rf_frequency_hz"]).description
        if preprocessing != expected:
            raise ValueError("Probe cannot reproduce baseline preprocessing exactly")
        candidate["input_preprocessing"] = preprocessing
        options = ["--notch-rf-hz", str(preprocessing["rf_frequency_hz"])]
    return candidate, options


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    baseline_bytes = args.baseline.read_bytes()
    baseline = json.loads(baseline_bytes)
    decoder = ROOT/"tools/decode_slac_stream.py"
    digest = hashlib.sha256(decoder.read_bytes()).hexdigest()
    if not baseline.get("run_complete") or baseline.get("time_limit_reached") or not baseline.get("qpsk_phase_track") or baseline.get("decoder_source_sha256") != digest:
        raise ValueError("Require a completed phase-tracked baseline with this exact decoder")
    if baseline["cpo_mode"] != "fc-cp" or baseline.get("payload_cp_refine") or baseline.get("keep_symbol_tail") or baseline.get("erasure_band_hz") or baseline.get("qpsk_affine_phase") or baseline.get("payload_channel_power", 1) != 1 or baseline.get("payload_llr_scale", 1.0) != 1.0 or baseline.get("turbo_iterations", [0, 1, 3, 5]) != [0, 1, 3, 5]:
        raise ValueError("This probe expects the baseline receiver settings")
    args.output_dir.mkdir(parents=True, exist_ok=False)
    # All failed payloads plus every verified SLAC control; no selective omission.
    controls = [i for i,r in enumerate(baseline["results"]) if r.get("slac_message") and r.get("payload_crc32_ok")]
    selected = [i for i,r in enumerate(baseline["results"]) if r.get("decode_stage") == "payload_crc_failure"]
    selected += controls
    records = []
    for index in sorted(set(selected)):
        row = baseline["results"][index]
        fit = phase_fit(row["payload_common_phase_radians"], row["payload_phase_coherence"], row["robo_mode"])
        adjustment = baseline.get("fc_cp_adjust_hz", 0)+fit["residual_cfo_hypothesis_hz"]
        if abs(adjustment) > 5000 or fit["max_adjacent_phase_step_degrees"] >= 44:
            raise ValueError("Phase hypothesis outside bounded probe assumptions")
        candidate, preprocessing_options = probe_candidate(baseline, row)
        manifest = args.output_dir/f"candidate-{index:05d}.json"
        manifest.write_text(json.dumps(candidate, indent=2)+"\n", encoding="utf-8", newline="\n")
        output = args.output_dir/f"event-{index:05d}"
        command = [sys.executable, "-u", "-m", "tools.decode_slac_stream", "--session", str(args.session),
            "--output-dir", str(output), "--candidates-json", str(manifest), "--cpo-mode", "fc-cp",
            "--qpsk-phase-track", "--fc-cp-adjust-hz", str(adjustment), "--preamble-radius-us", "8",
            "--max-segments", "1000", "--per-segment", "1", "--seconds-limit", "60", "--pre-ms", "0.08", "--post-ms", "1.5"] + preprocessing_options
        with (args.output_dir/f"event-{index:05d}.console.local.log").open("wb") as log:
            subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=90)
        summary = json.loads((output/"summary.json").read_text())
        if not summary.get("run_complete") or summary.get("time_limit_reached") or summary["candidates_processed"] != 1:
            raise ValueError("Probe incomplete")
        result = summary["results"][0]
        record = {"baseline_candidate_index": index, "source_terminal_id": row["source_terminal_id"],
            "source_segments": row["source_segments"], "candidate_stream_sample": row["candidate_stream_sample"],
            "baseline_payload_valid": row["payload_crc32_ok"], "fit": fit, "fc_cp_adjust_hz": adjustment,
            "stage": result["decode_stage"], "frame_control_crc24_ok": result["frame_control_crc24_ok"],
            "payload_crc32_ok": result["payload_crc32_ok"], "management_type": result.get("management_type"),
            "ethernet_sha256": result.get("ethernet_sha256"), "output_name": output.name}
        records.append(record)
        print(json.dumps({k:record[k] for k in ["baseline_candidate_index", "baseline_payload_valid", "fc_cp_adjust_hz", "stage", "management_type"]}), flush=True)
    report = {"schema": "plc-phy-lab.blind-phase-cfo-probe.v1", "run_complete": True,
        "baseline_summary_sha256": hashlib.sha256(baseline_bytes).hexdigest(),
        "decoder_sha256": digest, "probe_script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "input": "saved blind-QPSK phase estimates plus original IQ; no endpoint logs or expected bits",
        "hypothesis_is_measured_oscillator_cfo": False,
        "input_preprocessing": baseline.get("input_preprocessing"), "records": records,
        "failed_baseline_candidates": sum(not r["baseline_payload_valid"] for r in records),
        "new_valid_payloads": sum(not r["baseline_payload_valid"] and r["payload_crc32_ok"] for r in records),
        "controls": sum(r["baseline_payload_valid"] for r in records),
        "controls_retained": sum(r["baseline_payload_valid"] and r["payload_crc32_ok"] for r in records)}
    (args.output_dir/"probe-report.json").write_text(json.dumps(report,indent=2)+"\n", encoding="utf-8", newline="\n")
    print(json.dumps({k:v for k,v in report.items() if k != "records"}, indent=2))


if __name__ == "__main__":
    main()
