# 用现有硬件测 PSD、条件性 SNR 与频偏

更新：2026-12-12。当前优先测量，暂缓进一步 SLAC／V2GTP 解码。硬件仍为 HackRF One、**MICU300A-S（不是 -S-LF）**、VLM-33W-2W-S+、VAT-30A+；VAT-10A+ 已移除，整根充电电缆含 CP、PE 穿环。

## 三秒测量：看两个数

已有本机测量环境并确认接收链输入量程后，在正常 PLC 通信期间双击桌面 **PLC射频指标测量（3秒）**，或者从仓库运行 [measure_rf_snapshot.ps1](../scripts/measure_rf_snapshot.ps1)。二选一。每次新增 96 MB IQ，保留在 `D:/PLC-PHY-Lab-Captures/`，不循环录制。报告在 `data/processed/rf-metrics-*/report.html`，按页首的录制时间区分新旧数据。已有录制可用 `-Session` 离线重算，不需要接上 HackRF。

1. **信号相对背景有多强**：例如 5.17 dB，表示扣除背景后的信号约为背景的 3.3 倍。背景包括噪声和干扰，不能代替芯片 SNR。
2. **相对频偏**：例如 +279 Hz，指以 14 MHz 为参考，接收波形相对 HackRF 偏高。只报告 ±480 Hz 内通过多项检查的估计，不能归给车或桩。没有数值不等于零。

示例来自 [EXP-0026](../experiments/EXP-0026-relative-offset-sinr/README.md) 对 2026-12-02 历史波形的复算。保留频带共 12 MHz，接收参数、质量检查和局限见实验记录。以下为早期实验和通用操作背景。

此前 [EXP-0013](../experiments/EXP-0013-psd-snr-frequency-offset/README.md) 已从保留的 120 秒 IQ 中，选取此前验证的九个 PLC 事件做测量。原始数字 PSD 已出图；7–21 MHz 排除中心和 16 MHz 各 ±125 kHz 后，条件性信号／背景比 **4.32–5.45 dB，中位数 4.70 dB**。前导／循环前缀频偏估计仍受谱线及方法影响，尚不能报告设备准确频偏或 ppm。PSD 仍未标定为 dBm/Hz。

此前 EXP-0006／0008 的 8.3、8.8、10.6 dB 来自不同录制、频带和选择方法，仅作为历史条件性比值；不能代替本轮结果。当时“PLC 身份未确认”是历史状态，后续已有部分 SLAC 射频事件获得独立验证。

此前 [EXP-0014](../experiments/EXP-0014-psd-tuning-controls/README.md) 的 14／15 MHz 调谐对照显示 16 MHz 与约 13.56 MHz 谱线保留 RF 位置，中心尖峰随调谐移动。最新 [EXP-0015](../experiments/EXP-0015-idle-background-psd/README.md) 已在用户报告空闲后补采 14 MHz 中心 1 秒背景。16 MHz 强线仍占数字全带功率约 98%；相同 [8,21) MHz、排除四段窄频带后的 12 MHz 掩码内，通信／空闲均值功率差约 0.99 dB。用户后续确认 C 的功率模块已停止，A 的功率状态仍未知；C 仍有功率突发，两份录音相隔约 36 分钟。这个对照没有固定功率级状态，该差值不是包内 SNR。未新增真实设备频偏，接收已停止，仅新增 32 MB。

## 1. 电脑与接收链连接

电脑通过 **USB** 连接 HackRF。射频信号只送入 HackRF 的 **ANTENNA** 端口。

```text
MICU300A-S 的 BNC RF 输出
  │  50 Ω，BNC 公 → 普通 SMA 公同轴线
  ▼
VLM-33W-2W-S+：INPUT（SMA 母）→ OUTPUT（SMA 公）
  ▼
VAT-30A+：SMA 母 → SMA 公，标称 30 dB
  │  50 Ω，普通 SMA 母 → SMA 公柔性同轴线
  ▼
HackRF One：ANTENNA（SMA 母）
  │  USB 数据线
  ▼
电脑：GNU Radio Companion
```

核对实物接口、限幅器方向和线缆；器件串用柔性线连接并承托，避免整个串联件的重量压在 HackRF 接头上。用户已报告移除 VAT-10A+，当前图示为标称 30 dB；之前两只串联为标称 40 dB。实际总插损还包含限幅器和线缆，元数据必须按对应采样时的配置填写。

2026-11-30 用户补充：当前是**整根充电电缆连同 CP、PE 一起穿过 MICU300A-S 夹环**。整缆感应是可用的非接触监听思路，不能直接判为接错；夹环主要响应孔内各导体的净高频电流，理想的 CP–PE 差模往返电流会相互抵消，实际仍可能有共模或孔外回流对应的可耦合分量。它不等同于单 CP 电流取样，也不直接测量 CP–PE 差分电压。此前“必须只穿 CP”的通用要求已修正，原理、官方示例与 -S 型号边界见 [整缆取样笔记](reading/WHOLE_CABLE_COUPLING.md)。

先保持完整电缆及现有保护链，核对夹环闭合、安装位置、BNC 连接与 RF 端口方向。未来如需单 CP 对照实验，应在适用的断电隔离台架使用专用接入硬件，并保持 PE 原有保护连接。

随件说明书的安装对象是中压电缆；它不单独证明 CP–PE 接法、隔离条件及输出量程。HackRF 官方最大 RF 输入为 **−5 dBm**；现有串联顺序仍需依据耦合器输出和瞬态验证，不能只凭标称衰减或数字采样未触轨就判断已满足输入限制。软件增益设低不代替该验证，限幅器也不代替隔离。详见 [测量链路](MEASUREMENT_CHAIN.md)。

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

& $py -m tools.capture_metadata "$iq" --source hardware --format cf32_le --sample-rate 20000000 --center-frequency 10000000 --if-gain 0 --vga-gain 0 --rf-amplifier off --analog-bandwidth 20000000 --external-attenuation-db 30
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

当前推荐参考 [EXP-0013 的三窗口实现](../tools/rf_metrics.py)：前背景、突发内部、后背景，并检查总功率和分段频谱变化。[复现脚本](../experiments/EXP-0013-psd-snr-frequency-offset/analyze.py)已固定九个事件位置，读取短窗口；不会再次解码或录制。原始 PSD 不滤波；只在积分时排除声明的频点。具体参数、局限与 CSV 见实验记录。

本项目基础双窗口工具 [estimate_snr.py](../tools/estimate_snr.py) 读取一个 IQ 文件里的两个手选时间区间：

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

## 6. 是否被衰减器或限幅器压低了信号

2026-11-30 用户提出这一排查问题。**当前假设是标称 40 dB 衰减可能不利于整缆弱信号接收，尚未证实它导致本次未识别 PLC；没有证据判定器件损坏。** 接法仍为 MICU300A-S 整缆穿环，不能将 -S/LF 的频响、耦合损耗或输出电平填入预算。

| 器件／配置 | 已核对的资料 | 当前解释 |
| --- | --- | --- |
| VAT-30A+ 串 VAT-10A+ | 分别标称 30 dB、10 dB，频段 DC–6000 MHz，50 Ω | 合计标称 40 dB：匹配条件下信号功率约降为 1/10000；实际插损待测 |
| VLM-33W-2W-S+ | 频段 0.2–3000 MHz；输入小于 +4 dBm 的线性区插损典型 0.2 dB、最大 0.7 dB；典型数据在 10 MHz 为 0.01 dB | 正常、正确连接并处于线性区时，其弱信号损耗远小于 40 dB；不能仅凭型号认为它阻断了 PLC |
| 限幅器端口／实物状态 | 厂家建议 SMA 母 INPUT、SMA 公 OUTPUT；反接需咨询厂家 | 实物方向、接头接触及器件完好仍需核对，现有 IQ 不能排除故障 |

例如，**假设**耦合器输出的某目标信号为 −50 dBm，经过理想 40 dB 衰减后到接收口约为 −90 dBm，尚未计线缆与限幅器插损。这只是电平计算示例，不是对当前耦合器输出或 HackRF 检测门限的测量。

衰减会同时降低上游信号和噪声，但接收机自身的噪声不会随外接衰减同比降低，还需考虑无源器件热噪声。因此前置衰减可能恶化接收链灵敏度；不能把 40 dB 固定解释为现场 SNR 必定减少 40 dB。若已经被接收机噪声淹没，后续增加内部增益也不能恢复原有 SNR。Mini-Circuits 的 AN70-001 说明了前置衰减与接收机噪声系数的关系。

### 把正常插损、接线故障和现场耦合分别验证

1. 有合适的已知电平 RF 源时，先将待测 RF 器件从充电线路耦合器断开，在 50 Ω 台架测量。可从已核对的 8 MHz、−50 dBm 连续单音起步，HackRF 以 10 MHz 为中心避开 DC 伪迹；这是一项拟议测试，没有使用 HackRF 发射。
2. 以同一线缆接收该低电平源为基线，先选择基线不过载的接收增益，再固定采样率、带宽、增益和分析频带。逐项插入限幅器、30 dB、10 dB、两只衰减器，使用线性功率积分比较同一单音；弱到不可分辨时只记录“未分辨”，不硬算插损。
3. 正常限幅器在线性区应只产生很小损耗；30／10 dB 器件应分别接近各自标称值。偏差明显时检查普通 SMA 中心触点、端口方向、接触和器件状态；单一频点不能代替全频带检验。
4. 回到现场之前，确认计划接法在实际启动／通信条件下的峰值和瞬态满足 HackRF 输入限制并留有余量。若可支持减少衰减，第一次仅移除 VAT-10A+，保留限幅器和 VAT-30A+，以固定设置比较 40／30／40 dB；记录夹环位置和通信事件。现有输出未知，暂不将“仅留 10 dB”或“仅留限幅器”列为可直接执行的接法。

减少 10 dB 衰减时，输入目标功率在理想线性条件下增加约 10 dB；现场总噪声底和目标 SNR 不一定同步增加 10 dB。应比较可确认的目标突发与代表性空闲段，并记录是否存在过载。不能把两个不同时间的任意峰值变化直接当成衰减测量或 PLC 身份证明。

**保护边界：** 该限幅器限幅区输出为典型 +13 dBm，最大值栏未给保证值；HackRF 官方最大 RF 输入为 −5 dBm。仅留限幅器不能据此保证输入保护。例如按典型值计算，+13 dBm 减 10 dB 仍为 +3 dBm，超过 −5 dBm；按典型值或平均功率也无法保证瞬态条件。

上述计划建立时尚未改变接线或新增采集。随后用户报告移除 10 dB 衰减器，已执行 [EXP-0005](../experiments/EXP-0005-attenuation-30db-reception/README.md)：标称 30 dB、相同 IF32／VGA32 下看到反复宽带突发，10／20 MHz 最大窗分别高于记录功率中位数约 6.65／9.79 dB。这些是能量描述，不是 SNR；新旧记录不同步，尚未完成受控 40／30／40 dB 对照。PLC SNR 仍为 null，原始历史元数据保持不变。

## 7. 已取得的条件性估算：2026-11-30

[EXP-0006](../experiments/EXP-0006-preamble-and-burst-power/README.md) 对 30 dB、20 MHz 中心、10 MS/s 的无溢出报告记录做离线分析。15 个所选强事件有 5.12 µs 重复特征，与 HomePlug AV 前导时间相符；没有解出 Green PHY 或 SLAC。

最清楚事件中，手选 254.00–254.30 ms 作为突发内部，253.60–253.80 ms 和 254.40–254.60 ms 作为候选背景。频带 16–24 MHz、排除中心 ±50 kHz，用 512 点 Hann Welch 计算前后背景 PSD 的线性平均后，`10 log10((P_on-P_bg)/P_bg)` 约为 **8.35 dB**；改用前／后背景及 256／512／1024 点 FFT 后为 8.23–8.56 dB。

这个结果应称为**该接收链和子频带内的条件性信号／背景比**，可用于学习功率扣除方法；不是芯片端 PLC SNR、完整带宽测量或置信区间。背景仍可能包含目标泄漏、其他干扰和接收机本底；模拟链线性未独立核验。当前 `plc_snr_db`、`modem_snr_db` 仍为空。实验提供确切样本区间、完整输入散列、背景对照和 PSD 图，避免把此前最大能量窗减中位数的 9.79 dB 混为 SNR。

## 8. 频偏的当前测量方法

频偏使用重复波形间的相位差 `angle(sum(conj(x1)*x2))/(2*pi*T)`，先补偿已知接收调谐相位。前导周期 5.12 µs 与 FC 循环前缀间隔 40.96 µs 分别给出两个诊断量；16 MS/s 下不能把分数样本延迟直接取整。当前通过有理重采样至 75 MS/s 和复数上变频处理，已用已知正／负频移验证。

强单音也能产生很高的重复相关度。本轮原始谱中的 16 MHz 线严重影响估计，固定陷波后仍存在前导／CP 不一致；增加中心及 13.56 MHz 附近陷波作为敏感性对照，有改善但尚不构成标定。每个结果记录主值区间、相关度、窗口时移、滤波参数和拒绝理由。

不要把高相关度、QPSK 一致性或固定解码器 `noisevar` 当作 SNR；也不要把拟合相位斜率直接视为发射机时钟误差。实测数字相对频偏包含 TX／RX 振荡器、采样时钟、窗口、信道和干扰影响。完整说明及可复现结果见 [EXP-0013](../experiments/EXP-0013-psd-snr-frequency-offset/README.md)。

下一步先做独立背景和窄谱线来源对照；绝对 dBm/Hz 及设备频率准确度需要明确参考面和已知参考信号，当前保持未标定。

## 方法依据

- [HackRF One 规格与最大输入](https://hackrf.readthedocs.io/en/latest/hackrf_one.html)
- [HackRF 增益设置](https://hackrf.readthedocs.io/en/latest/setting_gain.html)
- [VAT-30A+ 厂家型号页](https://www.minicircuits.com/WebStore/dashboard.html?model=VAT-30A%2B)
- [VAT-10A+ 厂家数据表](https://www.minicircuits.com/pdfs/VAT-10A%2B.pdf)
- [VLM-33W-2W-S+ 典型性能数据](https://www.minicircuits.com/pages/s-params/VLM-33W-2W%2B_VIEW.pdf)
- [Mini-Circuits AN70-001：衰减与接收机噪声系数](https://www.minicircuits.com/appdoc/AN70-001.html)
- [VLM-33W-2W-S+ 厂家数据表与端口方向](https://www.minicircuits.com/pdfs/VLM-33W-2W-S%2B.pdf)
- [SciPy Welch PSD 的 density 归一化](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.welch.html)
- [MathWorks SNR 的功率比定义](https://www.mathworks.com/help/signal/ref/snr.html)
- [整缆取样原理、Vector 官方监听示例及 Fluke／Tekbox 原理来源](reading/WHOLE_CABLE_COUPLING.md)
- [用户随件说明书照片阅读](reading/MICU300A_S_MANUAL.md)

## 11. 统一频率掩码与逐小段筛选：2026-12-01

[EXP-0016](../experiments/EXP-0016-common-mask-event-bands/README.md) 复用同九事件并使用与 EXP-0014／0015 相同的 `[8,21) MHz` 四段排除掩码，保留 12 MHz。条件性比值为 6.70–7.10 dB，中位数 6.93 dB；旧定义逐事件复算一致。只是 RF 频点选择改变，采样、硬件与事件没有改善。FFT 与窗口定义仍区别于状态均值实验，不把统一频点误当成全部测量口径相同。

逐 1 MHz 执行背景筛选，117 个组合中有 11 个被拒绝。通过者在 11–16 MHz 小段中位数约 9–12 dB，18–19 MHz 为 −1.45 dB。比值包含发射谱、线路、耦合及接收链响应，不是逐载波 SNR、S21 或芯片均衡指标。用户已确认没有独立负载；下一项现场操作见 [本底对照方案](TERMINATED_INPUT_CONTROL.md)，用已有 30＋10 dB 衰减器做近似端接定性检查，仍未接线或采样。频偏绝对值继续留空。

## 12. 近似端接背景 D：2026-12-01

[EXP-0017](../experiments/EXP-0017-pad-receiver-background/README.md) 在用户确认两只衰减器串联、远端开路后，接收 1 秒。16 MHz 区域相对历史空闲 C 几乎不变（−0.011 dB），仍占数字全带功率 98.57%；13.56 MHz 区域则低 16.02 dB。2 ms 掩码功率轨迹没有超过自身中位数 +1 dB 的窗口，不能把这个零计数等同于“没有任何信号”。

本轮支持把强窄线与突发分开研究；来源仍不确定，接法未独立检查，实际端口匹配未测，与历史记录相隔较久。D 不升级为纯噪声或已知温度源，不用整段 D 计算包 SNR／接收机噪声系数，不把 16 MHz 最大 FFT bin 解释为设备频偏。当前接收已停止，只增加 32 MB，没有删除 IQ。

## 读卡器拔除对照的边界

[EXP-0018](../experiments/EXP-0018-reader-unplugged-pad/README.md) 在临时双衰减器近似端接下采集读卡器拔除报告后的 IQ，16 MHz 强线仍在。13.56 MHz ±125 kHz 背景区域变化约 −0.038 dB，±5 kHz 窄窗约 −0.389 dB；宽带积分可稀释窄谱线变化，因此同时保留原始局部 PSD。历史参考的读卡器状态未知，现场链断开，不能宣称排除原链 RFID 干扰或改进 PLC SNR。该处原先建议开／关对照；用户 12 月 2 日要求 RFID 持续不供电，后续转向取样路径与 PLC 突发确认。

## 2026-12-02：先确认有用信号，再判断 SNR

[EXP-0019](../experiments/EXP-0019-restored-field-reader-unplugged/README.md) 在用户报告恢复现场链及通信后录一秒。16 MHz／13.56 MHz 区域相对前一天现场 A 分别低约 45.13／22.80 dB，但固定 12 MHz 的 425 个 2 ms 窗未见明显抬升。仅凭背景更低不能报告 SNR 改善，需确认有效 PLC 进入取样链并取得可比的信号／背景窗口。读卡器状态继承前日报告，跨日变化不作为 RFID 因果；包 SNR 和设备绝对频偏仍留空。


## 2026-12-02：128 µs 短窗与移动谱线

[EXP-0020](../experiments/EXP-0020-fine-time-field-diagnostics/README.md) 将 F 细分为 13280 个 128 µs Hann 窗、64 µs 步长，固定 12 MHz 功率最高比自身中位数高 0.614 dB。没有把细窗中各 1 MHz 小带的 +1 dB 抬升数当作报文数，也没有从自身中位数计算 SNR。历史九事件有可见突发，但不构成当前取样状态的灵敏度标定。一条未归因窄谱线的搜索窗最大 bin 从 14.623 移至 14.948 MHz；未识别它是 PLC 载波，所以不能报告为车／桩 CFO。RFID 按用户指示保持不供电，重新供电对照暂停；先确认当前有效 PLC 入链。


## 2026-12-02 16:07：准备完成后的三秒 G

[EXP-0021](../experiments/EXP-0021-reader-off-three-second-capture/README.md) 实际保存 3 秒、96 MB，零报告溢出、全文件零触轨。分析 `[0.10,2.95) s` 的 44530 个 128 µs 短窗，固定 12 MHz 功率最高比自身中位数高 0.664 dB；1425 个 2 ms 窗也没有 +1 dB 抬升。F／G 对比专用各自 `[0.10,0.95) s` 同长窗口，掩码积分差 −0.0415 dB，不当作 SNR 或插损。当前 SNR 与设备频偏继续留空；先确认现场取样路径和实际通信阶段。局部谱线越出固定搜索窗后，窗内最大 bin 不能继续当作同一条线的轨迹。
