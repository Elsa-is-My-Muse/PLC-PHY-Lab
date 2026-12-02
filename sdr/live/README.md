# 实时查看全频段

本窗口显示 HackRF 收到的全频段扫频频谱与瀑布图。默认范围为 2–30 MHz，可在停止接收后切换为 2–40 MHz。当前增益采用已用过的 IF32／VGA32，RF 放大及天线口供电明确关闭；链路记录为 MICU300A-S、限幅器、VAT-30A+。

## 启动

已有 radioconda、PyQt5 和 pyqtgraph 时，从项目根目录运行：

```powershell
.\scripts\start_live_sweep.ps1 -RadiocondaRoot 'D:/000_soft/radioconda'
```

也可以直接运行脚本：

```powershell
python sdr/live/homeplug_sweep.py --hackrf-sweep /path/to/hackrf_sweep --autostart
```

单独安装环境需要本目录的 [可选依赖](requirements.txt)，以及系统中的 HackRF 工具。离线实验和基本测试不要求安装 GUI 依赖。

## 画面和按钮

- 绿色线：最近收到的一整轮扫频。该轮内部也由不同时间的频率片段组成。
- 黄色线：从启动或最近一次清除以来，每个频点出现过的最大值。
- 下方瀑布图：每次 GUI 刷新间隔内，跨多轮扫频逐频点取最大值；新数据在顶部。保留最近 200 次有效显示刷新，目标约 20 秒，实际历史时长显示在状态栏。时间轴是显示刷新帧，不能读作报文时间戳。
- “自动色阶”：根据当前数据重新设置纵轴和颜色范围。
- “保存画面”：将窗口截图、当前频谱和峰值保持的数值保存到本地 `data/processed/live-sweep-时间戳/`；不会连续写入 IQ。
- “停止接收”：释放本窗口占用的设备；之后可选择 2–40 MHz 并重新开始。关闭窗口也会停止该接收进程。

同一时刻只有一个程序可以占用当前 HackRF。使用 GNU Radio 或 IQ 采集工具前先停止该窗口接收；本工具不会自动关闭其他软件。

## “全频段”与“同时接收”

HackRF One 的采样率最高 20 MS/s，单台设备不能同时连续记录 2–30 MHz 的 28 MHz 复采样带宽。当前采用 `hackrf_sweep` 的分时调谐与拼接来刷新全景，适用于观察频段活动、窄带干扰及反复出现的突发。短报文可能发生在接收机正在看其他频率时，因此峰值保持和约 200 轮／秒的扫频速度都不能保证捕获一帧。

如果要同时记录同一突发的完整 2–30 MHz，应选择**实际可用瞬时接收带宽至少 28 MHz，并有滤波边缘余量**的接收机；2–40 MHz 则至少需要 38 MHz 并留余量。还需匹配采样率、USB／网络吞吐和存储能力。扫频画面不能转换成同一时刻的全带宽 IQ，也不是已解码的 SLAC／Wireshark 报文。

## 电平和频率标记

纵轴显示 `hackrf_sweep` 的 FFT 频点相对 dB，**没有转换为 dBm 或 dBm/Hz，也没有归一化成 PSD density**。FFT 长度、窗和增益改变会影响读数，不应与离线 Welch PSD 纵轴直接比较或从画面自动读出 SNR。

请求 FFT 间隔 50 kHz 时，本机 2024.02.1 工具实际使用 404 点 FFT，间隔约 49.50495 kHz。该工具把请求的 2–30／2–40 MHz 范围扩展到 2–42 MHz 扫描，窗口只显示所选频段；超出耦合器标注范围的片段不用于 2–40 MHz 显示。这不表示耦合器在 40 MHz 以上的性能已知。

输入为交错顺序的 5 MHz 片段。程序按频率排序并检查显示频带是否完整，缺段时丢弃该轮，绝不拿上一轮的频点补齐。CSV 的 `-n` 主机时间戳在 Windows 可能重复，因此以起始频段的再次出现作为新一轮边界。状态栏的“不完整轮／格式异常”只是输出拼接检查，不是硬件无丢样证明。频率显示坐标按 CSV 区间推定频点中心，未做仪器频率标定。

## 当前验证

2026-11-30 已在现有 HackRF One／固件 2024.02.1 上接收验证，并打开交互窗口。实测摘要和截图见 [EXP-0007](../../experiments/EXP-0007-live-fullband-sweep/README.md)。解析测试覆盖交错频段排序、裁剪、缺段、结束时残片、重复时间戳和损坏数据。

实现参考 [HackRF 2024.02.1 的 hackrf_sweep.c](https://github.com/greatscottgadgets/hackrf/blob/v2024.02.1/host/hackrf-tools/src/hackrf_sweep.c)，参数可用 `hackrf_sweep -h` 核对；硬件范围见 [HackRF One 官方说明](https://hackrf.readthedocs.io/en/latest/hackrf_one.html)。本项目没有移植其 C 实现，而是读取已安装程序输出。
## 三秒快照：PSD、条件信号／背景比与频偏检查

本机已另配桌面入口“PLC射频指标测量（3秒）”。每次双击执行一次有限时长测量，自动打开包含图表和数值的本地 HTML 报告：

1. 暂时关闭本项目正在运行的扫频窗口并释放 HackRF。
2. 保持 IF32／VGA32、RF AMP 与端口供电关闭，以 14 MHz 中心、16 MS/s、15 MHz 模拟带宽录制 3 秒。
3. 采集完成后恢复原来正在接收的本项目扫频窗口，再离线计算指标。
4. 每次保留一个 **96 MB IQ 文件**，默认在 `D:/PLC-PHY-Lab-Captures/rf-metrics-current-14mhz-时间戳/`；报告在 `data/processed/rf-metrics-时间戳/report.html`。不会自动循环，也不会自动删除旧会话。

```powershell
.\scripts\measure_rf_snapshot.ps1
```

当前脚本使用本机已验证的 `.cache/hackrf-winusb-lab/runtime-2024-rawio-q32` 与已固定哈希的 HomePlug 前导模板；这些本地依赖不随仓库发布。缺失时会报错，不自动更换接收运行库或驱动。

已有 IQ 可以重算，不再占用设备或增加原始 IQ：

```powershell
.\scripts\measure_rf_snapshot.ps1 -Session 'D:/PLC-PHY-Lab-Captures/你的会话目录'
```

当前分析配置固定为 16 MS/s、14 MHz 中心、`[0.10,2.95) s`，用于本项目的三秒会话。PSD 纵轴为归一化样本单位平方／Hz，尚未标定为 dBm/Hz；图中重点是 8–21 MHz。条件信号／背景比只积分排除四处强线后保留的 12 MHz，并对突发前后背景及模板控制位置进行筛查；不能作为整带或调制解调器真实 SNR。频偏只有跨重复结构、滤波模式与背景控制均通过时才列为每个突发的相对候选；设备绝对 CFO／ppm 保持未确认。

本次实测结果与方法见 [EXP-0025](../../experiments/EXP-0025-current-psd-snr-offset/README.md)。