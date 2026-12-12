"""Live receive-only full-band swept spectrum; not simultaneous IQ or SLAC decoding."""
from __future__ import annotations

import argparse
from collections import deque
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('PYQTGRAPH_QT_LIB', 'PyQt5')
from PyQt5 import QtCore, QtGui, QtWidgets
import pyqtgraph as pg
import numpy as np
from tools.sweep_data import SweepAssembler, parse_row
from sdr.live.metrics_panel import MetricsPanel


class LiveSweep(QtWidgets.QMainWindow):
    def __init__(self, args: argparse.Namespace):
        super().__init__()
        self.args = args
        self.setWindowTitle('PLC-PHY-Lab | HackRF 全频段扫频（接收）')
        self.resize(1250, 880)
        self.process = QtCore.QProcess(self)
        self.process.setProcessChannelMode(QtCore.QProcess.SeparateChannels)
        self.process.readyReadStandardOutput.connect(self.read_stdout)
        self.process.readyReadStandardError.connect(self.read_stderr)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.process_error)
        self.kill_timer = QtCore.QTimer(self)
        self.kill_timer.setSingleShot(True)
        self.kill_timer.timeout.connect(self.force_stop)
        self.refresh_timer = QtCore.QTimer(self)
        self.refresh_timer.setInterval(100)
        self.refresh_timer.timeout.connect(self.refresh)
        self.refresh_timer.start()
        self.buffer = b''
        self.errors = deque(maxlen=25)
        self.latest = None
        self.interval_peak = None
        self.max_hold = None
        self.interval_sweeps = 0
        self.invalid_rows = 0
        self.display_updates = 0
        self.update_times = deque(maxlen=200)
        self.last_frame_time = None
        self.first_frame_time = None
        self.start_time = time.monotonic()
        self.assembler = SweepAssembler(2e6, args.high_mhz * 1e6)
        self.waterfall = None
        self.last_error = ''
        self.stopping = False
        self.snapshot_taken = False
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        self.session_dir = ROOT / 'data/processed' / f'live-sweep-{stamp}-{os.getpid()}'
        self.session_dir.mkdir(parents=True, exist_ok=False)

        main = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(main)
        explanation = QtWidgets.QLabel('全频段分时扫频 · 短突发可能漏采 · 未解码 HomePlug / SLAC · 电平未标定')
        explanation.setStyleSheet('font-size: 15px; padding: 6px; color: #28364a;')
        layout.addWidget(explanation)
        controls = QtWidgets.QHBoxLayout()
        controls.addWidget(QtWidgets.QLabel('显示范围'))
        self.band = QtWidgets.QComboBox()
        self.band.addItem('2–30 MHz | PLC 观察', 30)
        self.band.addItem('2–40 MHz | 耦合器标注范围', 40)
        self.band.setCurrentIndex(0 if args.high_mhz == 30 else 1)
        controls.addWidget(self.band)
        self.button = QtWidgets.QPushButton('开始接收')
        self.button.clicked.connect(self.toggle)
        controls.addWidget(self.button)
        reset = QtWidgets.QPushButton('清除峰值保持')
        reset.clicked.connect(self.clear_max)
        controls.addWidget(reset)
        autoscale = QtWidgets.QPushButton('自动色阶')
        autoscale.clicked.connect(self.autoscale)
        controls.addWidget(autoscale)
        snapshot = QtWidgets.QPushButton('保存画面')
        snapshot.clicked.connect(self.snapshot)
        controls.addWidget(snapshot)
        controls.addStretch()
        controls.addWidget(QtWidgets.QLabel(f'IF {args.if_gain} dB / VGA {args.vga_gain} dB · RF AMP OFF · 端口供电 OFF'))
        layout.addLayout(controls)
        self.status = QtWidgets.QLabel('等待开始')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        pg.setConfigOptions(antialias=False)
        self.graphs = pg.GraphicsLayoutWidget()
        self.graphs.setBackground('#111827')
        layout.addWidget(self.graphs, 1)
        self.spectrum = self.graphs.addPlot(row=0, col=0)
        self.spectrum.setLabel('left', '相对电平（dB，未标定）')
        self.spectrum.setLabel('bottom', '频率', units='MHz')
        self.spectrum.showGrid(x=True, y=True, alpha=.25)
        self.spectrum.addLegend(offset=(10, 10))
        self.current_curve = self.spectrum.plot(pen=pg.mkPen('#6ee7b7', width=1.2), name='最近一轮扫频')
        self.hold_curve = self.spectrum.plot(pen=pg.mkPen('#fbbf24', width=1), name='启动／清除后的峰值保持')
        self.spectrum.setYRange(-100, -20)
        self.waterplot = self.graphs.addPlot(row=1, col=0)
        self.waterplot.setLabel('left', '显示刷新帧（0 = 最新，每帧目标 0.1 s）')
        self.waterplot.setLabel('bottom', '频率', units='MHz')
        self.waterplot.setTitle('瀑布图：每次刷新间隔内逐频点取最大值；不同频率并非同一时刻')
        self.waterplot.setXLink(self.spectrum)
        self.waterplot.invertY(True)
        self.waterplot.setYRange(0, 200, padding=0)
        self.image = pg.ImageItem(axisOrder='row-major')
        self.image.setLookupTable(pg.colormap.get('viridis').getLookupTable())
        self.image.setLevels([-95, -35])
        self.waterplot.addItem(self.image)
        self.footer = QtWidgets.QLabel('当前链路记录：MICU300A-S（整缆穿环）→ 限幅器 → VAT-30A+ → HackRF。关闭窗口会停止本窗口的接收。')
        self.footer.setWordWrap(True)
        layout.addWidget(self.footer)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.addTab(main, '全频段扫频与瀑布图')
        self.metrics = MetricsPanel()
        self.tabs.addTab(self.metrics, '射频指标  ·  PSD / 信号背景比 / 相对频偏')
        self.setCentralWidget(self.tabs)
        self.tabs.currentChanged.connect(self.change_mode)
        self.configure_band()
        if args.replay or args.metrics:
            self.tabs.setCurrentIndex(1)
            if args.replay:
                QtCore.QTimer.singleShot(100, lambda: self.metrics.start(args.replay))
        elif args.autostart:
            QtCore.QTimer.singleShot(200, self.start)
        if args.stop_after > 0:
            QtCore.QTimer.singleShot(round(args.stop_after * 1000), self.close)

    def change_mode(self, index):
        if index == 1:
            if self.process.state() != QtCore.QProcess.NotRunning:
                self.stop()
                if not self.process.waitForFinished(1200):
                    self.force_stop()
                    self.process.waitForFinished(1000)
            self.setWindowTitle('PLC-PHY-Lab | HackRF 射频指标（接收）')
        else:
            self.metrics.shutdown()
            self.setWindowTitle('PLC-PHY-Lab | HackRF 全频段扫频（接收）')

    def configure_band(self):
        self.high_mhz = int(self.band.currentData())
        self.spectrum.setXRange(2, self.high_mhz, padding=0)

    def toggle(self):
        if self.process.state() == QtCore.QProcess.NotRunning:
            self.start()
        else:
            self.stop()

    def start(self):
        if self.tabs.currentIndex() != 0 or self.process.state() != QtCore.QProcess.NotRunning:
            return
        self.configure_band()
        self.assembler = SweepAssembler(2e6, self.high_mhz * 1e6)
        self.buffer = b''
        self.latest = self.max_hold = self.interval_peak = self.waterfall = None
        self.interval_sweeps = self.invalid_rows = self.display_updates = 0
        self.last_frame_time = self.first_frame_time = None
        self.last_error = ''
        self.errors.clear()
        self.update_times.clear()
        self.stopping = False
        self.current_curve.setData([], [])
        self.hold_curve.setData([], [])
        self.image.clear()
        self.start_time = time.monotonic()
        self.command = ['-f', f'2:{self.high_mhz}', '-w', str(self.args.bin_width),
                        '-l', str(self.args.if_gain), '-g', str(self.args.vga_gain),
                        '-a', '0', '-p', '0', '-P', 'estimate', '-n']
        self.process.setProgram(self.args.hackrf_sweep)
        self.process.setArguments(self.command)
        self.process.start()
        self.band.setEnabled(False)
        self.button.setText('停止接收')
        self.status.setText('正在启动接收……')
        self.write_status()

    def stop(self):
        if self.process.state() == QtCore.QProcess.NotRunning:
            return
        self.stopping = True
        self.button.setEnabled(False)
        self.process.terminate()
        self.kill_timer.start(1200)

    def force_stop(self):
        if self.process.state() != QtCore.QProcess.NotRunning:
            self.process.kill()

    def accept(self, frame):
        if frame is None:
            return
        now = time.monotonic()
        self.last_frame_time = now
        if self.first_frame_time is None:
            self.first_frame_time = now
        self.latest = frame
        p = frame['power_db']
        self.interval_peak = p.copy() if self.interval_peak is None else np.maximum(self.interval_peak, p)
        self.max_hold = p.copy() if self.max_hold is None else np.maximum(self.max_hold, p)
        self.interval_sweeps += 1

    def read_stdout(self):
        self.buffer += bytes(self.process.readAllStandardOutput())
        lines = self.buffer.split(b'\n')
        self.buffer = lines.pop()
        if len(self.buffer) > 2_000_000:
            self.last_error = '输出格式异常；已停止接收'
            self.stop()
            return
        for line in lines:
            if not line.strip():
                continue
            try:
                self.accept(self.assembler.add(parse_row(line)))
            except (ValueError, UnicodeError):
                self.invalid_rows += 1

    def read_stderr(self):
        text = bytes(self.process.readAllStandardError()).decode('utf8', errors='replace')
        for line in text.splitlines():
            if re.search('serial|part id', line, re.I):
                continue
            if line.strip():
                self.errors.append(line.strip())
                if any(word in line.lower() for word in ('fail', 'error', 'not found', 'busy')):
                    self.last_error = line.strip()

    def process_error(self, _error):
        self.last_error = self.process.errorString()
        self.status.setText('接收进程状态：' + self.last_error)
        if self.process.state() == QtCore.QProcess.NotRunning:
            self.band.setEnabled(True)
            self.button.setEnabled(True)
            self.button.setText('开始接收')
        self.write_status()

    def finished(self, code, _status):
        self.kill_timer.stop()
        self.read_stdout()
        self.read_stderr()
        self.accept(self.assembler.finish())
        self.refresh()
        self.band.setEnabled(True)
        self.button.setEnabled(True)
        self.button.setText('开始接收')
        label = '已停止接收' if self.stopping else f'接收进程已结束（返回码 {code}）'
        self.status.setText(label + (f' | {self.last_error}' if self.last_error and not self.stopping else ''))
        self.write_status()

    def clear_max(self):
        self.max_hold = None
        self.hold_curve.setData([], [])

    def autoscale(self):
        if self.latest is None:
            return
        values = self.latest['power_db']
        lo, hi = np.percentile(values, [5, 95])
        self.image.setLevels([float(lo - 5), float(max(lo + 15, hi + 8))])
        top = float(np.max(self.max_hold)) if self.max_hold is not None else float(hi)
        self.spectrum.setYRange(float(lo - 10), max(top + 5, float(lo + 25)))

    def refresh(self):
        now = time.monotonic()
        if self.latest is None:
            if self.process.state() != QtCore.QProcess.NotRunning and now - self.start_time > 4:
                self.status.setText('等待有效扫频数据……' + (f' | {self.last_error}' if self.last_error else ''))
            return
        if self.interval_peak is not None:
            f, p = self.latest['frequencies_hz'], self.latest['power_db']
            self.current_curve.setData(f / 1e6, p)
            if self.max_hold is not None:
                self.hold_curve.setData(f / 1e6, self.max_hold)
            if self.waterfall is None:
                self.waterfall = np.full((200, len(p)), np.nan)
            self.waterfall[1:] = self.waterfall[:-1].copy()
            self.waterfall[0] = self.interval_peak
            self.image.setImage(self.waterfall, autoLevels=False)
            delta = self.latest['bin_width_hz']
            self.image.setRect(QtCore.QRectF((f[0] - delta / 2) / 1e6, 0, len(f) * delta / 1e6, 200))
            self.interval_peak = None
            self.interval_sweeps = 0
            self.display_updates += 1
            self.update_times.append(now)
            if self.display_updates == 1:
                self.autoscale()
        elapsed = max(now - self.start_time, .001)
        age = now - self.last_frame_time
        state = '接收中' if self.process.state() != QtCore.QProcess.NotRunning else '已停止'
        if age > 1:
            state += ' / 数据暂未更新'
        approx_history = self.update_times[-1] - self.update_times[0] if len(self.update_times) > 1 else 0
        self.status.setText(
            f'{state} | 显示 2–{self.high_mhz} MHz | {self.assembler.complete} 轮完整范围输出 '
            f'| 平均 {self.assembler.complete / elapsed:.0f} 轮/s | FFT 间隔 {self.latest["bin_width_hz"] / 1000:.1f} kHz '
            f'| 瀑布历史约 {approx_history:.1f} s | 不完整轮 {self.assembler.incomplete} / 格式异常 {self.invalid_rows}'
        )
        if self.display_updates % 10 == 0 or age > 1:
            self.write_status()
        if self.args.snapshot_after > 0 and not self.snapshot_taken and elapsed >= self.args.snapshot_after:
            self.snapshot()
            self.snapshot_taken = True

    def write_status(self):
        now = time.monotonic()
        latest_age = None if self.last_frame_time is None else now - self.last_frame_time
        report = {
            'schema': 'plc-phy-lab.live-sweep-session.v1',
            'source': 'hardware_swept_spectrum', 'updated_at_utc': datetime.now(timezone.utc).isoformat(),
            'running': self.process.state() != QtCore.QProcess.NotRunning,
            'command': [Path(self.args.hackrf_sweep).name] + getattr(self, 'command', []),
            'display_band_hz': [2e6, self.high_mhz * 1e6],
            'actual_output_range_hz': [self.assembler.actual_low_hz, self.assembler.actual_high_hz],
            'complete_sweeps': self.assembler.complete, 'incomplete_sweeps': self.assembler.incomplete,
            'duplicate_rows': self.assembler.duplicate_rows, 'malformed_rows': self.invalid_rows,
            'elapsed_seconds': now - self.start_time, 'last_frame_age_seconds': latest_age,
            'display_updates': self.display_updates,
            'actual_bin_width_hz': self.latest['bin_width_hz'] if self.latest is not None else None,
            'display_unit': 'uncalibrated hackrf_sweep FFT-bin dB; not dBm or PSD density',
            'waterfall': 'Per-bin maximum across sweeps received between GUI refreshes; not simultaneous',
            'sample_continuity_verified': False, 'traffic_identity_confirmed': False,
            'slac_decoded': False, 'recent_console_lines': list(self.errors),
        }
        temp = self.session_dir / 'status.json.tmp'
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
        os.replace(temp, self.session_dir / 'status.json')

    def snapshot(self):
        stamp = datetime.now().strftime('%H%M%S_%f')
        path = self.session_dir / f'spectrum_{stamp}.png'
        self.grab().save(str(path))
        self.write_status()
        if self.latest is not None:
            np.savez_compressed(self.session_dir / f'spectrum_{stamp}.npz',
                                frequency_hz=self.latest['frequencies_hz'],
                                last_sweep_db=self.latest['power_db'],
                                max_hold_db=self.max_hold if self.max_hold is not None else self.latest['power_db'])
        self.footer.setText(f'画面已保存到：{path}（本地）')

    def closeEvent(self, event):
        self.metrics.shutdown()
        self.stopping = True
        self.refresh_timer.stop()
        if self.process.state() != QtCore.QProcess.NotRunning:
            self.process.terminate()
            if not self.process.waitForFinished(1000):
                self.process.kill()
                self.process.waitForFinished(1000)
        self.write_status()
        event.accept()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hackrf-sweep', default=shutil.which('hackrf_sweep') or 'hackrf_sweep')
    parser.add_argument('--high-mhz', type=int, choices=[30, 40], default=30)
    parser.add_argument('--if-gain', type=int, choices=range(0, 41, 8), default=32)
    parser.add_argument('--vga-gain', type=int, choices=range(0, 63, 2), default=32)
    parser.add_argument('--bin-width', type=int, default=50000)
    parser.add_argument('--autostart', action='store_true')
    parser.add_argument('--metrics', action='store_true', help='Open RF metrics tab without starting RX')
    parser.add_argument('--replay', type=Path, help='Replay a closed three-second snapshot, no device access')
    parser.add_argument('--stop-after', type=float, default=0, help='Bounded smoke check, seconds; 0 keeps GUI open')
    parser.add_argument('--snapshot-after', type=float, default=0)
    args = parser.parse_args()
    if not 2445 <= args.bin_width <= 5_000_000:
        parser.error('bin-width must be between 2445 and 5000000 Hz')
    app = QtWidgets.QApplication(sys.argv[:1])
    font_path = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts/msyh.ttc'
    if sys.platform == 'win32' and font_path.is_file():
        QtGui.QFontDatabase.addApplicationFont(str(font_path))
        app.setFont(QtGui.QFont('Microsoft YaHei', 9))
    window = LiveSweep(args)
    window.show()
    return app.exec_()


if __name__ == '__main__':
    raise SystemExit(main())
