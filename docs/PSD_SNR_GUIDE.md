# 用现有硬件测 PSD 与分频带 SNR

日期：2026-11-30。设备为 HackRF One、MICU300A-S（-S，随件说明书标注 2–40 MHz）、VLM-33W-2W-S+、VAT-30A+ 与 VAT-10A+。下面提供操作方法；已归档真实 HackRF IQ 与 PSD，见 [首次实验](../experiments/EXP-0003-first-archived-iq/README.md)，其中 PLC 身份尚未确认，也没有实测 PLC SNR。

## 1. 电脑与接收链连接

电脑通过 **USB** 连接 HackRF。射频信号只送入 HackRF 的 **ANTENNA** 端口。

```text
MICU300A-S 的 BNC RF 输出
  │  50 Ω，BNC 公 → 普通 SMA 公同轴线
  ▼
VLM-33W-2W-S+：INPUT（SMA 母）→ OUTPUT（SMA 公）
  ▼
VAT-30A+：SMA 母 → SMA 公，标称 30 dB
  ▼
VAT-10A+：SMA 母 → SMA 公，标称 10 dB
  │  50 Ω，普通 SMA 母 → SMA 公柔性同轴线
  ▼
HackRF One：ANTENNA（SMA 母）
  │  USB 数据线
  ▼
电脑：GNU Radio Companion
```

核对实物接口、限幅器方向和线缆；器件串用柔性线连接并承托，避免整个串联件的重量压在 HackRF 接头上。两只衰减器合计标称 40 dB，实际总插损还包含限幅器和线缆。

2026-11-30 用户补充：当前是**整根充电电缆连同 CP、PE 一起穿过 MICU300A-S 夹环**。整缆感应是可用的非接触监听思路，不能直接判为接错；夹环主要响应孔内各导体的净高频电流，理想的 CP–PE 差模往返电流会相互抵消，实际仍可能有共模或孔外回流对应的可耦合分量。它不等同于单 CP 电流取样，也不直接测量 CP–PE 差分电压。此前“必须只穿 CP”的通用要求已修正，原理、官方示例与 -S 型号边界见 [整缆取样笔记](reading/WHOLE_CABLE_COUPLING.md)。

先保持完整电缆及现有保护链，核对夹环闭合、安装位置、BNC 连接与 RF 端口方向。未来如需单 CP 对照实验，应在适用的断电隔离台架使用专用接入硬件，并保持 PE 原有保护连接。

随件说明书的安装对象是中压电缆；它不单独证明 CP–PE 接法、隔离条件及输出量程。HackRF 官方最大 RF 输入为 **−5 dBm**；现有串联顺序仍需依据耦合器输出和瞬态验证，不能只凭标称 40 dB 就判断已满足输入限制。软件增益设低不代替该验证，限幅器也不代替隔离。详见 [测量链路](MEASUREMENT_CHAIN.md)。

## 2. 在 GNU Radio 中先看到突发

打开 [homeplug_spectrum.grc](../sdr/gnuradio/homeplug_spectrum.grc)，同一时间只运行一个占用 HackRF 的程序。

| 参数 | 首次设置 | 用途 |
| --- | --- | --- |
| Sample rate | `20e6`，20 MS/s | 本项目流程的采样率 |
| Analog bandwidth | `20e6` | 显式指定模拟带宽 |
| Center frequency | `10e6`，10 MHz | 先观察约 2–18 MHz；边缘不保证平坦 |
| RF AMP | `False`／关闭 | 起步时保持关闭 |
| IF gain | `0 dB` | 起步增益 |
| VGA gain | `0 dB` | 起步增益 |
| FFT size | `4096` | 实时频谱与瀑布图 |

按 GRC 的运行按钮。使用已有、正常工作的车辆／桩通信台架，在已核对的接收条件下观察 SLAC 等通信阶段有无突发。没有 PLC 发射时不会凭空出现 PLC 波形；插上 USB 只证明可以采集接收机输入。

若信号很弱，完成输入量程检查后先逐级增加 IF 增益（8 dB 步进），再少量增加 VGA（2 dB 步进），每次只改一项。找到可观察且未过载的设置后固定下来，并将实际增益写入元数据。不要因为信号弱就直接移除保护衰减。

再选 `22e6` 中心频率，可另一次观察约 14–30 MHz。HackRF 最高 20 MS/s，无法同时连续采集整个 2–30 MHz；两次分频段采集不是同一帧的完整波形。

实时频谱图用于找频带与突发，当前纵轴是未经标定的相对 dB。它不是接入 CP–PE 的 dBm/Hz。中心频率附近的固定尖峰也可能是接收机 DC／本振伪迹，不能直接认定为 PLC 子载波。

## 3. 保存 IQ，计算 PSD

停止频谱流程，打开 [homeplug_capture.grc](../sdr/gnuradio/homeplug_capture.grc)。保持相同中心频率、采样率、增益和接线；首次将 `capture_seconds` 设为 `0.25`。选择有机会覆盖通信突发的时机运行，若没有捕获到则延长时间或重新安排触发时机。

默认保存到用户目录 `PLC-PHY-Lab-data/`，文件名以 `homeplug_` 开头、扩展名 `.cf32`。20 MS/s、cf32 格式下，0.25 秒文件应为 **40,000,000 字节**；1 秒为 160,000,000 字节。文件大小正确仍不能证明 USB 没有丢样，同时保存控制台的溢出／错误信息。

下面是当前 Windows 环境的命令模板。先把 `$iq` 改为实际文件路径，增益参数改成真实采集值；同一文件的元数据只创建一次。

```powershell
Set-Location 'C:\Users\21925\OneDrive\Desktop\SDR\PLC-PHY-Lab'
$py = 'D:\000_soft\radioconda\python.exe'
$iq = 'C:\Users\21925\PLC-PHY-Lab-data\实际采集文件.cf32'
$meta = [System.IO.Path]::ChangeExtension($iq, '.metadata.json')
$out = Join-Path 'data/processed' ([System.IO.Path]::GetFileNameWithoutExtension($iq))

& $py -m tools.capture_metadata "$iq" --source hardware --format cf32_le --sample-rate 20000000 --center-frequency 10000000 --if-gain 0 --vga-gain 0 --rf-amplifier off --analog-bandwidth 20000000 --external-attenuation-db 40
& $py -m tools.analyze_iq "$iq" --metadata "$meta" --output-dir "$out" --max-samples 5000000 --nfft 4096 --verify-hash
```

`--max-samples 5000000` 覆盖 20 MS/s 下完整的 0.25 秒；若文件更长，工具只分析前 5,000,000 个样本，需要按目标区间调整。输出目录已有结果时选择新目录，工具不会覆盖。

打开输出的 `analysis.png`，可见包络、Welch PSD 和时频图；`summary.json` 保存参数和统计。PSD 使用双边 Welch、周期 Hann 窗与 50% 重叠，线性功率归一到每 Hz，纵轴是 **dB re 1 sample-unit²/Hz**。在 20 MS/s、4096 点下，频率栅格间距约 4.883 kHz；这不等于窗函数的等效噪声带宽。

若需要 **dBm/Hz**，必须用已知电平源标定所选频率和增益下的接收链，说明参考面。填写“外接 40 dB”或把图整体抬高 40 dB，并不会自动得到 CP–PE 的绝对 PSD。

## 3.1 本机首次采集与溢出处理

2026-11-30 已执行 [EXP-0003](../experiments/EXP-0003-first-archived-iq/README.md)。实际使用原生 `hackrf_transfer` 接收 `cs8`，而非上节 GNU Radio 的 `cf32_le`：20 MS/s、20 MHz 模拟带宽、0.25 s 记录了 10,000,000 字节，但日志最终报告 40 次溢出。

随后仅将采样率降到 **10 MS/s**、模拟带宽降到 **8 MHz**，中心仍为 10 MHz，IF／VGA 仍为 0，RF 放大与天线口供电关闭。0.25 s 得到 2,500,000 复样本、5,000,000 字节，日志未报告溢出。可复现命令、两次元数据、完整控制台与 PSD 见实验附件。仓库 GRC 模板仍保留其显式 20 MS/s 默认值，使用时按本机连续性检查结果调整。

10 MS/s、10 MHz 中心频率对应数字采样区间 5–15 MHz；在 8 MHz 模拟滤波设置下先关注约 6–14 MHz，边缘响应未标定。这是更窄的分频段记录，不能用于完整 2–30 MHz 帧恢复。没有溢出报告仍不等于独立验证无丢样。

本次图中主要为噪声底与中心频率处的峰，尚未确认 PLC 突发，未计算 SNR。下一次需要覆盖已知的通信事件；不要直接把这段数据当作 PLC 信号或确认无通信的噪声基线。
## 3.2 用户确认正在通信后的增益与短窗复核

[EXP-0004](../experiments/EXP-0004-active-plc-reception/README.md) 在用户明确报告正在 PLC 通信后，又采集了 1 s 零增益、2 s IF16／VGA16、2 s IF32／VGA32（均中心 10 MHz），以及中心 20 MHz 的 2 s IF32／VGA32 记录。没有改变外接衰减、开启 RF 放大或天线口供电。10 MHz 的两个 2 s 记录未报告溢出；1 s 零增益段报告 1 次，20 MHz 段报告 5 次。

完整 Welch PSD 与稀疏时频概要应分别理解：当前 `analyze_iq` 的平均 PSD 使用全部已分析样本，但时频图最多抽取 256 个短窗，短暂事件可能在概要图里漏掉。实验另附 [连续短窗诊断脚本](../experiments/EXP-0004-active-plc-reception/analyze_continuous.py)，使用相邻 1024 点 FFT 覆盖每个完整时间窗，再按线性功率合并显示；参数、未纳入的末尾样本及能量筛选阈值均写入摘要。

10 MHz、IF32／VGA32 中唯一超过整段带内中位数 +3 dB 的窗出现在 0–0.1024 ms，可能与采集启动有关，不能据此认定 PLC。20 MHz 也有来源未定的短时能量变化，且有溢出。两者目前都未给出 PLC SNR；不得把功率百分位差、最大值减最小值或能量筛选阈值解释为 SNR。
## 4. 用同一记录估计 SNR

本项目新工具 [estimate_snr.py](../tools/estimate_snr.py) 读取一个 IQ 文件里的两个手选时间区间：

- `noise-ms`：保持线路、耦合器及增益相同，选一个没有目标 PLC 突发、且噪声状态能代表信号时刻的邻近区间。
- `signal-ms`：选同一来源的目标 PLC 突发内部，尽量避开突发边缘，不把长空闲段平均进去。它包含信号加噪声。

可先在 `analysis.png` 的包络和时频图找区间。概要图可能漏掉很短的突发；不确定时用更细的 IQ 时间视图核对，不要靠猜测时间。不同方向或不同发送设备的突发分别分析，不能假设它们功率相同。

在**相同 RF 频带**、相同 FFT 参数和相同频率掩码内，以线性单位积分 PSD：

```text
P_on    = 信号段中“信号 + 噪声”的带内平均功率
P_noise = 无目标信号段的带内平均功率
P_signal_est = P_on - P_noise
SNR_est(dB) = 10 log10((P_on - P_noise) / P_noise)
```

`10 log10(P_on / P_noise)` 是 `(S+N)/N`，不能直接当作 SNR。先平均／积分线性功率，再转换 dB；不能先把所有频点的 dB 值取平均当成总功率。

以下 **10–20 ms、80–81 ms 仅为命令格式示例**，必须替换成实际看到的空闲段和突发段。频带 3–8 MHz 也是示例，需按实际信号选择。

```powershell
& $py -m tools.estimate_snr "$iq" --metadata "$meta" --noise-ms 10 20 --signal-ms 80 81 --band-mhz 3 8 --exclude-center-khz 25 --nfft 4096 --verify-hash --output (Join-Path "$out" 'snr.json')
```

结果写入 `snr.json` 并在终端显示。工具会记录时间区间、积分带宽、功率和数据来源；不自动寻找 SLAC 帧，也不自动证明噪声平稳。每个时间区间默认最多 2,000,000 个样本，超限时报错，不默默截断。

两个区间必须不重叠，各有至少 4096 个样本（20 MS/s 下为 0.2048 ms）；需要更短窗口可降低 `--nfft`，同时接受更粗频率分辨率。默认排除中心频率 ±25 kHz 附近，以减少 DC 伪迹；将所需信号一起排除时应调整频带和排除范围，并记录原因。

如果 `P_on <= P_noise` 或噪声功率为零，结果为 `inconclusive`、`snr_db: null`，不会输出虚构的 0 dB 或无穷大。如果信号净功率为正但小于噪声，负 dB 的 SNR 是合法结果。

## 5. 如何解释结果

- 这是 HackRF 接收记录中的**表观分频带 SNR 估计**，包含接收机本底、现场干扰和耦合链影响。当前整缆穿环时，它只对应该安装位置与接收链中的所选频带，不能自动代表调制解调器输入端的 CP–PE SNR，也不是 QCA 芯片的逐子载波 SNR。有干扰时可把空闲段视作噪声加干扰参考。
- 限幅器导通、ADC／模拟前端过载，或信号段和空闲段间增益变化，会使该方法失效；本工具不自动验证这些条件。
- 台架从未通信切换到通信时，如果电源噪声也同时变化，功率差不能全部归因于 PLC。优先使用同一次记录内、工作状态相同的邻近空闲段。
- 使用两只衰减器是候选起步配置；40 dB 也会降低接收机前的信号，使接收机本底对结果更显著。是否调整需同时考虑输入保护与灵敏度。
- 整段文件的 PSD 会混合空闲和突发，不能当作仅发射时的 PSD。工具的 SNR 针对手选区间重新计算 PSD。

## 方法依据

- [HackRF One 规格与最大输入](https://hackrf.readthedocs.io/en/latest/hackrf_one.html)
- [HackRF 增益设置](https://hackrf.readthedocs.io/en/latest/setting_gain.html)
- [VLM-33W-2W-S+ 厂家数据表与端口方向](https://www.minicircuits.com/pdfs/VLM-33W-2W-S%2B.pdf)
- [SciPy Welch PSD 的 density 归一化](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.welch.html)
- [MathWorks SNR 的功率比定义](https://www.mathworks.com/help/signal/ref/snr.html)
- [整缆取样原理、Vector 官方监听示例及 Fluke／Tekbox 原理来源](reading/WHOLE_CABLE_COUPLING.md)
- [用户随件说明书照片阅读](reading/MICU300A_S_MANUAL.md)
