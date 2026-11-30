"""Offline continuous FFT diagnostic; no hardware access or PLC identification."""
from pathlib import Path
import argparse
import json
import sys
import numpy as np
from scipy import fft, signal
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.common import load_metadata, write_json_exclusive

parser = argparse.ArgumentParser()
parser.add_argument('iq', type=Path)
parser.add_argument('--metadata', type=Path, required=True)
parser.add_argument('--output-dir', type=Path, required=True)
args = parser.parse_args()
meta = load_metadata(args.metadata, args.iq, verify_hash=True)
if meta['format'] != 'cs8':
    raise ValueError('This diagnostic expects cs8')
fs = float(meta['sample_rate_hz'])
if fs != 10_000_000:
    raise ValueError('This recorded-experiment diagnostic expects 10 MS/s')
fc = float(meta['center_frequency_hz'])
nfft = 1024
nframes = meta['sample_count'] // nfft
if nframes < 10:
    raise ValueError('At least 10 complete FFT frames are required')
args.output_dir.mkdir(parents=True, exist_ok=True)
for name in ['continuous_diagnostic.png', 'continuous_summary.json']:
    if (args.output_dir / name).exists():
        raise FileExistsError(name)
raw = np.memmap(args.iq, dtype=np.int8, mode='r', shape=(meta['sample_count'], 2))
f = np.fft.fftshift(np.fft.fftfreq(nfft, 1 / fs))
rf = f + fc
band = (np.abs(f) <= 4e6) & (np.abs(f) >= 50e3)
window = signal.get_window('hann', nfft).astype(np.float32)
scale = fs * float(np.sum(window ** 2))
df = fs / nfft
powers = np.empty(nframes, dtype=np.float64)
averages = []
average_counts = []
for first in range(0, nframes, 1000):
    last = min(nframes, first + 1000)
    chunk = raw[first*nfft:last*nfft]
    z = (chunk[:, 0].astype(np.float32) + 1j * chunk[:, 1].astype(np.float32)) / 128.0
    frames = z.reshape(last-first, nfft)
    spectra = np.fft.fftshift(fft.fft(frames * window, axis=1), axes=1)
    density = (np.abs(spectra) ** 2) / scale
    powers[first:last] = np.sum(density[:, band], axis=1) * df
    for start in range(0, len(density), 10):
        group = density[start:start+10]
        averages.append(np.mean(group, axis=0))
        average_counts.append(len(group))
del raw
averaged = np.asarray(averages)
counts = np.asarray(average_counts)
time_edges = np.r_[0, np.cumsum(counts)] * nfft / fs * 1000
frame_times = (np.arange(nframes) + .5) * nfft / fs * 1000
power_db = 10 * np.log10(np.maximum(powers, 1e-30))
image_db = 10 * np.log10(np.maximum(averaged, 1e-30))
image_db[:, ~band] = np.nan
vmin, vmax = np.nanpercentile(image_db, [2, 99])
freq_edges = (fc + f[0] - df/2 + np.arange(nfft+1)*df) / 1e6
fig, axes = plt.subplots(2, 1, figsize=(11, 7.5), constrained_layout=True)
gain = meta['receiver']
fig.suptitle(f"{meta['source'].upper()} RX | fc={fc/1e6:g} MHz | IF {gain['if_gain_db']:g} / VGA {gain['vga_gain_db']:g} dB\nContinuous FFT windows; uncalibrated; no PLC identity claim", fontsize=11)
axes[0].plot(frame_times, power_db, linewidth=.5)
axes[0].set(xlabel='Nominal sample time (ms)', ylabel='Band power (dB re 1 unit^2)', xlim=(0, time_edges[-1]))
axes[0].grid(alpha=.25)
axes[0].set_title(f'{(fc-4e6)/1e6:g}-{(fc+4e6)/1e6:g} MHz; center +/-50 kHz excluded; 102.4 us FFT windows')
image = axes[1].pcolormesh(freq_edges, time_edges, image_db, shading='flat', cmap='viridis', vmin=vmin, vmax=vmax, rasterized=True)
axes[1].set(xlabel='RF frequency (MHz)', ylabel='Nominal sample time (ms)', xlim=((fc-4e6)/1e6, (fc+4e6)/1e6))
axes[1].set_title('Linear PSD averaged over 10 adjacent FFT windows (1.024 ms); adaptive colors')
fig.colorbar(image, ax=axes[1], label='dB re 1 unit^2/Hz')
fig.savefig(args.output_dir / 'continuous_diagnostic.png', dpi=130)
plt.close(fig)
quantiles = {f'p{q:g}': float(np.percentile(power_db, q)) for q in [0, 1, 10, 50, 90, 99, 100]}
median_db = float(np.median(power_db))
candidate_indices = np.flatnonzero(power_db > median_db + 3.0)
candidate_runs = (np.split(candidate_indices, np.flatnonzero(np.diff(candidate_indices) != 1) + 1)
                  if len(candidate_indices) else [])
candidates = []
for run in candidate_runs:
    peak = int(run[np.argmax(power_db[run])])
    candidates.append({
        'start_sample': int(run[0]) * nfft,
        'stop_sample_exclusive': (int(run[-1]) + 1) * nfft,
        'start_ms': float(run[0] * nfft / fs * 1000),
        'stop_ms': float((run[-1] + 1) * nfft / fs * 1000),
        'fft_frames': len(run),
        'peak_db_re_unit_squared': float(power_db[peak]),
        'peak_above_record_median_db': float(power_db[peak] - median_db),
    })
candidates.sort(key=lambda item: item['peak_db_re_unit_squared'], reverse=True)
post_startup = power_db[np.arange(nframes) * nfft / fs >= .005]
candidate_summary = {
    'threshold_above_record_median_db': 3.0,
    'above_threshold_frame_count': int(len(candidate_indices)),
    'above_threshold_run_count': len(candidate_runs),
    'strongest_candidates_maximum_15': candidates[:15],
    'post_startup_start_ms': 5.0,
    'post_startup_frame_count': int(len(post_startup)),
    'post_startup_median_db_re_unit_squared': float(np.median(post_startup)) if len(post_startup) else None,
    'post_startup_maximum_db_re_unit_squared': float(np.max(post_startup)) if len(post_startup) else None,
    'post_startup_frames_above_own_median_plus_3db': int(np.sum(post_startup > np.median(post_startup) + 3)) if len(post_startup) else None,
    'note': 'Diagnostic energy threshold only; weak or shorter bursts can be missed; not a PLC detector or SNR.',
}
summary = {
    'schema': 'plc-phy-lab.continuous-diagnostic.v1',
    'source': meta['source'],
    'iq_file': args.iq.name,
    'input_sha256': meta['sha256'],
    'input_hash_verified': True,
    'sample_rate_hz': fs,
    'center_frequency_hz': fc,
    'nfft': nfft,
    'window': 'periodic Hann',
    'overlap_samples': 0,
    'fft_frame_count': nframes,
    'analyzed_complete_frame_samples': nframes * nfft,
    'trailing_unanalyzed_samples': meta['sample_count'] - nframes * nfft,
    'frame_duration_seconds': nfft / fs,
    'display_frames_per_average': 10,
    'last_display_average_frames': int(counts[-1]),
    'rf_band_hz': [fc - 4e6, fc + 4e6],
    'exclude_center_hz': 50000,
    'integrated_fft_bin_bandwidth_hz': int(band.sum()) * df,
    'band_power_db_re_unit_squared_percentiles': quantiles,
    'display_density_unit': 'dB re 1 sample-unit squared per Hz; uncalibrated',
    'display_density_color_limits': [float(vmin), float(vmax)],
    'capture_quality_from_metadata': meta.get('capture_quality'),
    'traffic_state_from_metadata': meta.get('plc_traffic_state'),
    'snr_db': None,
    'energy_candidates': candidate_summary,
    'limitations': [
        'Power percentiles and max/min changes are not SNR.',
        'No modem event correlation or PLC protocol identification.',
        'Time is derived from sample indices; capture overruns break correspondence to wall time.',
        'Trailing samples fewer than one FFT frame are explicitly omitted.',
        'Color limits adapt to each recording; colors cannot directly compare recordings.',
    ],
}
write_json_exclusive(args.output_dir / 'continuous_summary.json', summary)
print(json.dumps({'iq_file': args.iq.name, 'fft_frames': nframes, 'power_db_percentiles': quantiles, 'output': str(args.output_dir)}, indent=2))