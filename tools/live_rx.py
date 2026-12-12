"""In-memory RX for the pinned Windows libhackrf v2024.02.1 RAW_IO build."""
from __future__ import annotations

import ctypes as c
import os
from pathlib import Path
from queue import Queue, Empty
import time

from tools.ofdm_offset import RATE, CENTER
from tools.record_rawio import verify_runtime

RUNTIME = Path(__file__).resolve().parents[1] / '.cache/hackrf-winusb-lab/runtime-2024-rawio-q32'


class Transfer(c.Structure):
    _fields_ = [('device', c.c_void_p), ('buffer', c.c_void_p), ('buffer_length', c.c_int),
                ('valid_length', c.c_int), ('rx_ctx', c.c_void_p), ('tx_ctx', c.c_void_p)]


class M0State(c.Structure):
    _fields_ = [('requested_mode', c.c_uint16), ('request_flag', c.c_uint16)] + [
        (key, c.c_uint32) for key in ('active_mode', 'm0_count', 'm4_count', 'num_shortfalls',
        'longest_shortfall', 'shortfall_limit', 'threshold', 'next_mode', 'error')]


Callback = c.CFUNCTYPE(c.c_int, c.POINTER(Transfer))


def load_library():
    if os.name != 'nt':
        raise RuntimeError('现场接收需要本机 Windows RAW_IO 环境')
    manifest = verify_runtime(RUNTIME)
    if manifest['upstream_hackrf_tag'] != 'v2024.02.1' or manifest['transfer_count'] != 32:
        raise RuntimeError('不支持的接收运行库')
    os.environ['PLC_LAB_RAW_IO'] = '1'  # This process is dedicated to one monitor.
    with os.add_dll_directory(str(RUNTIME)):
        lib = c.CDLL(str(RUNTIME / 'hackrf-0.dll'))
    dev = c.c_void_p
    params = {'init': [], 'exit': [], 'open': [c.POINTER(dev)], 'close': [dev],
              'set_sample_rate': [dev, c.c_double], 'set_freq': [dev, c.c_uint64],
              'set_amp_enable': [dev, c.c_uint8], 'set_antenna_enable': [dev, c.c_uint8],
              'set_baseband_filter_bandwidth': [dev, c.c_uint32], 'set_lna_gain': [dev, c.c_uint32],
              'set_vga_gain': [dev, c.c_uint32], 'start_rx': [dev, Callback, dev],
              'stop_rx': [dev], 'get_m0_state': [dev, c.POINTER(M0State)], 'is_streaming': [dev]}
    for name, args in params.items():
        getattr(lib, 'hackrf_' + name).argtypes = args
    return lib


class Sampler:
    """Only copy the selected interval. Never join disjoint blocks under load."""
    def __init__(self, period, left, width):
        if not 0 <= left < left + width <= period:
            raise ValueError('Invalid sampling window')
        self.period, self.left, self.width = 2 * period, 2 * left, 2 * width
        self.position = 0
        self.data = bytearray()
        self.latest = Queue(maxsize=1)
        self.error = None

    def receive(self, ptr):
        try:
            x = ptr.contents
            if not x.buffer or not 0 < x.valid_length <= x.buffer_length or x.valid_length % 2:
                raise ValueError('USB 样本不完整')
            last = self.position + x.valid_length
            while self.position < last:
                index, offset = divmod(self.position, self.period)
                end = min(offset + last - self.position, self.period)
                a, b = max(offset, self.left), min(end, self.left + self.width)
                if b > a:
                    start = x.valid_length - (last - self.position) + a - offset
                    self.data.extend(c.string_at(x.buffer + start, b - a))
                    if len(self.data) == self.width:
                        if self.latest.full():
                            try:
                                self.latest.get_nowait()
                            except Empty:
                                pass
                        self.latest.put_nowait((index, self.data, ''))
                        self.data = bytearray()
                self.position += end - offset
            return 0
        except Exception as exc:  # Exceptions must not escape a ctypes callback.
            self.error = str(exc) or '接收缓冲异常'
            return 1


def check(code):
    if code == -5:
        raise RuntimeError('未检测到 HackRF，请检查 USB 数据连接')
    if code == -6:
        raise RuntimeError('HackRF 正被其他程序占用')
    if code != 0:
        raise RuntimeError(f'HackRF 接收失败（{code}）')


def live_blocks(stop, period, left, width):
    lib = load_library()
    device = c.c_void_p()
    sampler = Sampler(period, left, width)
    callback = Callback(sampler.receive)
    state = M0State()
    check(lib.hackrf_init())
    try:
        check(lib.hackrf_open(c.byref(device)))
        try:
            check(lib.hackrf_set_sample_rate(device, RATE))
            check(lib.hackrf_set_baseband_filter_bandwidth(device, 15_000_000))
            check(lib.hackrf_set_freq(device, CENTER))
            check(lib.hackrf_set_amp_enable(device, 0))
            check(lib.hackrf_set_antenna_enable(device, 0))
            check(lib.hackrf_set_lna_gain(device, 32))
            check(lib.hackrf_set_vga_gain(device, 32))
            if stop.is_set():
                return
            check(lib.hackrf_start_rx(device, callback, None))
            try:
                last = time.monotonic()
                while not stop.is_set():
                    if sampler.error:
                        raise RuntimeError(sampler.error)
                    try:
                        block = sampler.latest.get(timeout=.1)
                    except Empty:
                        if time.monotonic() - last > 3:
                            raise RuntimeError('接收超时，请检查 USB 连接')
                        continue
                    last = time.monotonic()
                    check(lib.hackrf_get_m0_state(device, c.byref(state)))
                    if state.num_shortfalls or state.longest_shortfall:
                        raise RuntimeError('USB 溢出，已停止接收')
                    if state.error or lib.hackrf_is_streaming(device) != 1:
                        raise RuntimeError('HackRF 接收中断')
                    yield block
            finally:
                lib.hackrf_stop_rx(device)
        finally:
            lib.hackrf_close(device)
    finally:
        lib.hackrf_exit()
