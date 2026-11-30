"""Reproduce this experiment's relative PSD/power comparison; offline, no PLC decoder."""
from pathlib import Path
import argparse
import json
import sys
import numpy as np
from scipy import fft, signal
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.common import load_metadata, write_json_exclusive


def analyze(iq_path, metadata, summary):
    """Use the same complete 1024-sample frames as the archived diagnostics."""
    fs = float(metadata["sample_rate_hz"])
    nfft = int(summary["nfft"])
    count = int(metadata["sample_count"])
    frames = count // nfft
    raw = np.memmap(iq_path, dtype=np.int8, mode="r", shape=(count, 2))
    f = np.fft.fftshift(np.fft.fftfreq(nfft, 1 / fs))
    mask = (np.abs(f) <= 4e6) & (np.abs(f) >= 50e3)
    window = signal.get_window("hann", nfft).astype(np.float32)
    scale = fs * float(np.sum(window ** 2))
    powers = np.empty(frames, dtype=np.float64)
    density_sum = np.zeros(nfft, dtype=np.float64)
    for start in range(0, frames, 1000):
        stop = min(start + 1000, frames)
        chunk = raw[start*nfft:stop*nfft]
        z = (chunk[:, 0].astype(np.float32) + 1j*chunk[:, 1].astype(np.float32)) / 128.0
        density = np.abs(np.fft.fftshift(fft.fft(z.reshape(-1, nfft)*window, axis=1), axes=1)) ** 2 / scale
        powers[start:stop] = np.sum(density[:, mask], axis=1) * fs / nfft
        density_sum += np.sum(density, axis=0, dtype=np.float64)
    power_db = 10*np.log10(np.maximum(powers, 1e-30))
    starts_ms = np.arange(frames)*nfft/fs*1000
    post = power_db[starts_ms >= 5]
    median = float(np.median(post))
    maximum = float(np.max(post))
    original = summary["energy_candidates"]
    if abs(median - original["post_startup_median_db_re_unit_squared"]) > 1e-4:
        raise ValueError("Post-startup median disagrees with archived diagnostic")
    if abs(maximum - original["post_startup_maximum_db_re_unit_squared"]) > 1e-4:
        raise ValueError("Post-startup maximum disagrees with archived diagnostic")
    frame_count = int(np.count_nonzero(post > median + 3))
    if frame_count != original["post_startup_frames_above_own_median_plus_3db"]:
        raise ValueError("Energy-window count disagrees with archived diagnostic")
    stats = {
        "analyzed_complete_frame_samples": frames*nfft,
        "trailing_unanalyzed_samples": count-frames*nfft,
        "post_startup_begin_ms": 5,
        "post_startup_median_db_re_unit_squared": median,
        "post_startup_maximum_db_re_unit_squared": maximum,
        "post_startup_maximum_above_median_db": maximum-median,
        "post_startup_frames_above_own_median_plus_3db": frame_count,
        "raw_component_min_counts": int(raw.min()),
        "raw_component_max_counts": int(raw.max()),
        "digital_rail_component_count": int(np.count_nonzero((raw == -128) | (raw == 127))),
        "analog_linearity_verified": False,
        "snr_db": None,
    }
    del raw
    return {"stats":stats, "frequency_hz":f+metadata["center_frequency_hz"], "mean_psd":density_sum/frames,
            "mask":mask, "time_ms":starts_ms+nfft/fs*500, "power_db":power_db, "metadata":metadata}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path(__file__).with_name("comparison_inputs.json"))
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    names = ["comparison_summary.json", "comparison_psd_and_power.png", "20MHz_burst_detail.png"]
    args.output_dir.mkdir(parents=True, exist_ok=True)
    if any((args.output_dir / name).exists() for name in names):
        raise FileExistsError("Comparison outputs already exist")
    results = {}
    records = []
    for entry in manifest["records"]:
        mp = ROOT / entry["metadata"]
        m = json.loads(mp.read_text(encoding="utf-8"))
        iq = ROOT / manifest["raw_iq_directory"] / m["iq_file"]
        m = load_metadata(mp, iq, verify_hash=True)
        summary = json.loads((ROOT/entry["continuous_summary"]).read_text(encoding="utf-8"))
        if m["format"] != "cs8" or m["sample_rate_hz"] != 10e6 or summary["input_sha256"] != m["sha256"]:
            raise ValueError("Unexpected IQ parameters or archived hash")
        result = analyze(iq, m, summary)
        results[entry["id"]] = result
        records.append({"id":entry["id"], "label":entry["label"], "iq_file":m["iq_file"],
                        "input_sha256":m["sha256"], "input_hash_verified":True,
                        "capture_started_at_utc":m["capture_started_at_utc"], "receiver":m["receiver"],
                        "capture_quality":m["capture_quality"], "statistics":result["stats"]})
    comparisons = []
    for pair in manifest["comparisons"]:
        before, after = results[pair["before"]], results[pair["after"]]
        bm, am = before["metadata"], after["metadata"]
        for key in ("sample_rate_hz", "center_frequency_hz"):
            if bm[key] != am[key]:
                raise ValueError("Receiver comparison mismatch")
        for key in ("if_gain_db", "vga_gain_db", "analog_bandwidth_hz", "rf_amplifier", "antenna_port_power"):
            if bm["receiver"][key] != am["receiver"][key]:
                raise ValueError("Receiver gain/filter comparison mismatch")
        comparisons.append({**pair,
            "background_median_change_db":after["stats"]["post_startup_median_db_re_unit_squared"]-before["stats"]["post_startup_median_db_re_unit_squared"],
            "maximum_window_power_change_db":after["stats"]["post_startup_maximum_db_re_unit_squared"]-before["stats"]["post_startup_maximum_db_re_unit_squared"],
            "controlled_before_after_test":False,
            "same_target_burst_verified":False,
            "attenuator_loss_measured_db":None,
            "plc_snr_db":None})
    fig, axes = plt.subplots(2, 2, figsize=(13, 7.5), constrained_layout=True)
    for col, fc in enumerate((10, 20)):
        for key, label, color in ((f"{fc}MHz-before-40db", "Earlier: 40 dB external", "#777777"),
                                  (f"{fc}MHz-if32-vga32", "Now: 30 dB external", "#0072B2")):
            r = results[key]
            density_db = 10*np.log10(np.maximum(r["mean_psd"],1e-30))
            density_db[~r["mask"]] = np.nan
            axes[0,col].plot(r["frequency_hz"]/1e6, density_db, label=label, color=color, lw=1)
            select = (r["time_ms"] >= 100) & (r["time_ms"] <= 150)
            axes[1,col].plot(r["time_ms"][select], r["power_db"][select], color=color, lw=.7, label=label)
        axes[0,col].set(title=f"fc {fc} MHz, IF32 / VGA32; full-record mean PSD", xlabel="RF frequency (MHz)", ylabel="dB re 1 unit^2/Hz", xlim=(fc-4, fc+4), ylim=(-110,-87))
        axes[1,col].set(title="Independent 100-150 ms excerpts; not aligned events", xlabel="Nominal sample time (ms)", ylabel="Band power (dB re 1 unit^2)", xlim=(100,150), ylim=(-39,-22))
    for ax in axes.flat:
        ax.grid(alpha=.25)
        ax.legend(fontsize=8)
    fig.suptitle("30 dB vs earlier 40 dB | same receiver settings, different times and unverified traffic\n1024-point Hann, no overlap; center +/-50 kHz excluded; uncalibrated; not SNR", fontsize=11)
    fig.savefig(args.output_dir/names[1], dpi=140)
    plt.close(fig)

    # Inspect one energy-selected event in the new 20 MHz recording, without a protocol label.
    r = results["20MHz-if32-vga32"]
    m = r["metadata"]
    fs, fc = m["sample_rate_hz"], m["center_frequency_hz"]
    eligible = np.flatnonzero(r["time_ms"] >= 5)
    peak = int(eligible[np.argmax(r["power_db"][eligible])])
    peak_time_ms = float(r["time_ms"][peak])
    begin = max(0, int((peak_time_ms-2)*fs/1000))
    end = min(m["sample_count"], int((peak_time_ms+2)*fs/1000))
    raw = np.memmap(ROOT/manifest["raw_iq_directory"]/m["iq_file"], dtype=np.int8, mode="r", shape=(m["sample_count"],2))
    block = raw[begin:end]
    z = (block[:,0].astype(np.float64)+1j*block[:,1].astype(np.float64))/128
    del block, raw
    nfft, hop = 512, 128
    starts = np.arange(0,len(z)-nfft+1,hop)
    window = signal.get_window("hann",nfft)
    transform = np.fft.fftshift(fft.fft(z[starts[:,None]+np.arange(nfft)]*window,axis=1),axes=1)
    density = np.abs(transform)**2/(fs*np.sum(window**2))
    f = np.fft.fftshift(np.fft.fftfreq(nfft,1/fs))
    mask = (np.abs(f)<=4e6)&(np.abs(f)>=50e3)
    power = 10*np.log10(np.maximum(np.sum(density[:,mask],axis=1)*fs/nfft,1e-30))
    t = (begin+starts+nfft/2)/fs*1000
    image = 10*np.log10(np.maximum(density,1e-30))
    image[:,~mask] = np.nan
    fig, axes = plt.subplots(2,1,figsize=(11,7),constrained_layout=True)
    axes[0].plot(t,power,lw=.8)
    axes[0].set(xlabel="Nominal sample time (ms)",ylabel="Band power (dB re 1 unit^2)")
    axes[0].grid(alpha=.25)
    view = axes[1].pcolormesh((fc+f)/1e6,t,image,shading="auto",cmap="viridis",vmin=-106,vmax=-90)
    axes[1].set(xlabel="RF frequency (MHz)",ylabel="Nominal sample time (ms)",xlim=(16,24))
    fig.colorbar(view,ax=axes[1],label="dB re 1 unit^2/Hz")
    fig.suptitle("20 MHz / 30 dB external | energy-selected burst; PLC identity unconfirmed\n512-point Hann, 128-sample hop; 51.2 us windows / 12.8 us hop; uncalibrated",fontsize=11)
    fig.savefig(args.output_dir/names[2],dpi=140)
    plt.close(fig)
    output = {
        "schema":"plc-phy-lab.attenuation-comparison.v1", "source":"hardware",
        "psd_method":"Linear average of all complete 1024-point periodic Hann periodograms; no overlap",
        "integration_band":"center +/-4 MHz excluding center +/-50 kHz",
        "time_excluded_for_statistics_ms":5, "rf_calibration":"not_applied",
        "records":records,"comparisons":comparisons,
        "detail_event":{"iq_file":m["iq_file"],"selection":"largest post-5ms 1024-point integrated-power window", "selected_window_midpoint_ms":peak_time_ms,"detail_start_sample":begin,"detail_stop_sample_exclusive":end,"nfft":512,"hop_samples":128,"plc_identity_confirmed":False},
        "limitations":[
            "Earlier and current recordings were made at different times; current PLC traffic was not synchronized with modem logs.",
            "There is no same-session 40/30/40 dB control or identified matching transmitter/event.",
            "Maximum-minus-median and threshold-window counts are energy diagnostics, not SNR or decoded packet counts.",
            "10 MHz current IF32/VGA32 recordings and 20 MHz earlier recording reported overruns; nominal time is not independently verified wall time.",
            "No ADC rail hits does not establish analog linearity or RF input protection.",
            "A reduction of nominal external attenuation is not a calibration of coupler output or absolute RF PSD."
        ],"plc_snr_db":None}
    write_json_exclusive(args.output_dir/names[0],output)
    print(json.dumps({"records_checked":len(records),"comparisons":comparisons,"detail_event":output["detail_event"]},indent=2))


if __name__ == "__main__":
    main()