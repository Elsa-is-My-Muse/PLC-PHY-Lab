"""Qt front end to the isolated, receive-only tools.live_rf worker."""
from collections import deque
import json
from pathlib import Path
import sys

import numpy as np
from PyQt5 import QtCore, QtWidgets
import pyqtgraph as pg

from tools.compare_tuned_psd import EXCLUSIONS

ROOT = Path(__file__).resolve().parents[2]
COLORS = ('#60caff', '#62e7ad', '#ffbf65')


class MetricsPanel(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.worker = QtCore.QProcess(self)
        self.worker.setWorkingDirectory(str(ROOT))
        env = QtCore.QProcessEnvironment.systemEnvironment()
        for key in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
            env.insert(key, '1')
        self.worker.setProcessEnvironment(env)
        self.worker.readyReadStandardOutput.connect(self.read_frames)
        self.worker.finished.connect(self.finished)
        self.worker.errorOccurred.connect(self.process_error)
        self.timeout = QtCore.QTimer(self, singleShot=True)
        self.timeout.timeout.connect(lambda: self.fail('数据超时，已清空读数'))
        self.kill_timer = QtCore.QTimer(self, singleShot=True)
        self.kill_timer.timeout.connect(self.worker.kill)
        self.history = deque(maxlen=120)
        self.last_folder = None
        self.failed = self.stopping = self.replaying = False
        self.buffer = b''
        self.stamp = ''
        self.setObjectName('metrics')
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        self.setStyleSheet('''
            QWidget#metrics { background: #101923; }
            QLabel { color: #c3cfd9; font-size: 13px; }
            QPushButton { background: #253648; color: #f0f5fa; border: 1px solid #435261;
                          border-radius: 4px; padding: 6px 13px; }
            QPushButton:hover { background: #30485d; }
            QPushButton:disabled { background: #1b2632; color: #8895a1; }
            QPushButton#start:enabled { background: #087554; border-color: #0a9067; }
            QPushButton#start:hover { background: #06956b; }
        ''')
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        bar = QtWidgets.QHBoxLayout()
        layout.addLayout(bar)
        style = self.style()
        self.live = QtWidgets.QPushButton(style.standardIcon(style.SP_MediaPlay), '开始现场接收')
        self.live.setObjectName('start')
        self.live.setToolTip('固定 14 MHz · 16 MS/s · 不保存 IQ')
        self.live.clicked.connect(lambda: self.start())
        self.open = QtWidgets.QPushButton(style.standardIcon(style.SP_DirOpenIcon), '打开回放')
        self.open.setToolTip('选择含 stream.cs8 和元数据的三秒快照目录')
        self.open.clicked.connect(self.browse)
        self.again = QtWidgets.QPushButton(style.standardIcon(style.SP_BrowserReload), '重播')
        self.again.clicked.connect(lambda: self.start(self.last_folder))
        self.halt = QtWidgets.QPushButton(style.standardIcon(style.SP_MediaStop), '停止')
        self.halt.clicked.connect(self.stop)
        for button in (self.live, self.open, self.again, self.halt):
            bar.addWidget(button)
        bar.addStretch()
        bar.addWidget(QtWidgets.QLabel('14 MHz  ·  16 MS/s  ·  IF 32 / VGA 32  ·  AMP OFF  ·  端口供电 OFF'))
        self.status = QtWidgets.QLabel('等待接收')
        self.status.setTextFormat(QtCore.Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        strip = QtWidgets.QGridLayout()
        self.values, self.notes = [], []
        for i, title in enumerate(('PSD 峰值  /  8–21 MHz', '信号／背景比  /  12 MHz 有效带宽', '相对频偏  /  14 MHz 参考')):
            strip.setColumnStretch(i, 1)
            strip.addWidget(QtWidgets.QLabel(title), 0, i)
            value = QtWidgets.QLabel('···')
            value.setStyleSheet(f'font-size: 25px; font-weight: 600; color: {COLORS[i]}')
            strip.addWidget(value, 1, i)
            note = QtWidgets.QLabel(' ')
            strip.addWidget(note, 2, i)
            self.values.append(value)
            self.notes.append(note)
        layout.addLayout(strip)
        self.graphs = pg.GraphicsLayoutWidget()
        self.graphs.setBackground('#101923')
        layout.addWidget(self.graphs, 1)
        self.spectrum = self.graphs.addPlot(row=0, col=0, colspan=2)
        self.spectrum.setLabel('left', 'PSD (dB re 1 unit²/Hz)')
        self.spectrum.setLabel('bottom', '射频频率', units='MHz')
        self.spectrum.setXRange(8, 21, padding=0)
        self.spectrum.setYRange(-130, -40, padding=0)
        self.spectrum.showGrid(x=True, y=True, alpha=.25)
        for lo, hi in EXCLUSIONS:
            band = pg.LinearRegionItem((lo/1e6, hi/1e6), movable=False, pen=None,
                                      brush=pg.mkBrush(255, 191, 101, 25))
            band.setZValue(-1)
            self.spectrum.addItem(band)
        self.curve = self.spectrum.plot(pen=pg.mkPen(COLORS[0], width=1.2))
        self.trends = []
        for col, (title, unit) in enumerate((('信号／背景比', 'dB'), ('相对频偏', 'Hz'))):
            plot = self.graphs.addPlot(row=1, col=col)
            plot.setLabel('left', title, units=unit)
            plot.setLabel('bottom', '接收时间', units='s')
            plot.setXRange(0, 3, padding=0)
            plot.showGrid(x=True, y=True, alpha=.25)
            self.trends.append(plot.plot(pen=pg.mkPen(COLORS[col+1], width=1.6), symbol='o',
                symbolBrush=COLORS[col+1], symbolPen=None, symbolSize=5, connect='finite'))
        self.graphs.ci.layout.setRowStretchFactor(0, 3)
        self.graphs.ci.layout.setRowStretchFactor(1, 2)
        layout.addWidget(QtWidgets.QLabel('PSD 未标定为 dBm/Hz    ·    阴影频段不计入功率比    ·    背景含干扰，非芯片 SNR    ·    频偏相对 HackRF，估计范围 ±480 Hz'))
        self.busy(False)

    def busy(self, active):
        self.live.setEnabled(not active)
        self.open.setEnabled(not active)
        self.again.setEnabled(not active and self.last_folder is not None)
        self.halt.setEnabled(active)

    def browse(self):
        root = self.last_folder.parent if self.last_folder else Path('D:/PLC-PHY-Lab-Captures')
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, '选择三秒快照目录', str(root))
        if folder:
            self.start(Path(folder))

    def clear_values(self):
        for value, note in zip(self.values, self.notes):
            value.setText('···')
            note.setText(' ')
        self.curve.clear()

    def start(self, folder=None):
        if self.worker.state() != QtCore.QProcess.NotRunning or not self.isVisible():
            return
        self.replaying = folder is not None
        if folder:
            self.last_folder = folder
        self.stopping = self.failed = False
        self.stamp = ''
        self.buffer = b''
        self.history.clear()
        self.clear_values()
        for trend in self.trends:
            trend.clear()
        self.busy(True)
        self.status.setText('历史回放  ·  校验录制中' if folder else '正在连接 HackRF…')
        exe = Path(sys.executable)
        if exe.name.lower() == 'pythonw.exe':
            exe = exe.with_name('python.exe')
        mode = ['--replay', str(folder)] if folder else ['--live']
        self.worker.start(str(exe), ['-u', '-m', 'tools.live_rf', '--watch-stdin', *mode])
        self.timeout.start(12000)

    def read_frames(self):
        self.buffer += bytes(self.worker.readAllStandardOutput())
        while b'\n' in self.buffer:
            line, self.buffer = self.buffer.split(b'\n', 1)
            if self.stopping:
                continue
            try:
                frame = json.loads(line)
                if 'error' in frame:
                    self.fail(frame['error'])
                else:
                    self.render_frame(frame)
                    self.timeout.start(2500)
            except (KeyError, TypeError, ValueError, IndexError):
                self.fail('无法读取测量数据')

    def render_frame(self, frame):
        index = frame['index']
        t = .5 * index + .2
        self.stamp = frame['recorded']
        source = f'历史回放  ·  {self.stamp} (UTC+8)' if self.replaying else '现场接收  ·  内存模式'
        self.status.setText(f'{source}    |    {t-.1:.1f} 至 {t+.1:.1f} s    |    每 0.5 s 取 0.2 s')
        ratio, offset = frame.get('ratio_db'), frame.get('offset_hz')
        if 'reason' in frame:
            self.clear_values()
            self.notes[0].setText(frame['reason'])
        else:
            psd = np.asarray(frame['psd'])
            freq = np.linspace(8, 21, len(psd), endpoint=False)
            peak = int(np.argmax(psd))
            self.curve.setData(freq, psd)
            self.values[0].setText(f'{psd[peak]:.1f} dB/Hz')
            self.notes[0].setText(f'{freq[peak]:.4f} MHz  ·  归一化数字功率')
            self.values[1].setText('···' if ratio is None else f'{ratio:.2f} dB')
            self.notes[1].setText('无合格突发' if ratio is None else
                f"{frame['ratio_count']} 个窗口  ·  信号约为背景的 {10**(ratio/10):.1f} 倍")
            self.values[2].setText('···' if offset is None else f'{offset:+.0f} Hz')
            count = frame['offset_count']
            note = '无合格突发' if ratio is None else f'{count} 个候选  ·  未通过一致性检查'
            if frame['control_passes']:
                note = '背景中也有类似波形'
            elif offset is not None:
                note = f'{count} 个窗口  ·  相对频偏中位数'
            self.notes[2].setText(note)
        if self.history and self.history[-1][0] < t - .75:
            self.history.append((t-.5, None, None))
        self.history.append((t, ratio, offset))
        items = np.asarray(self.history, dtype=float)
        for i, trend in enumerate(self.trends, 1):
            if np.isfinite(items[:, i]).any():
                trend.setData(items[:, 0], items[:, i])
            else:
                trend.clear()
            trend.getViewBox().setXRange(max(0, t-59.7), max(3, t+.3), padding=0)

    def stop(self):
        self.timeout.stop()
        self.stopping = True
        self.clear_values()
        if not self.failed:
            self.status.setText('接收已停止' if not self.replaying else '历史回放已停止')
        if self.worker.state() != QtCore.QProcess.NotRunning:
            self.halt.setEnabled(False)
            self.worker.closeWriteChannel()
            self.kill_timer.start(2000)

    def fail(self, message):
        self.failed = True
        self.status.setText(('历史回放' if self.replaying else '现场接收') + '  |  ' + message)
        self.stop()

    def process_error(self, error):
        if error == QtCore.QProcess.FailedToStart:
            self.fail('测量进程未能启动')
            self.busy(False)

    def finished(self, code, status):
        self.read_frames()
        self.timeout.stop()
        self.kill_timer.stop()
        self.busy(False)
        if not self.stopping:
            if code == 0 and status == QtCore.QProcess.NormalExit and self.replaying and self.history:
                self.status.setText(self.status.text() + '    |    回放结束，已停在最后一帧')
            else:
                self.fail('测量进程意外结束')

    def shutdown(self):
        self.stop()
        if self.worker.state() != QtCore.QProcess.NotRunning and not self.worker.waitForFinished(2000):
            self.worker.kill()
            self.worker.waitForFinished(1000)
