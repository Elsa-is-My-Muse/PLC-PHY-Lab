# EXP-0004：PLC 通信期间的增益与分频段接收

- 状态：`inconclusive`：已完成接收与分析，但尚未确认目标 PLC 突发或得到可解释的 PLC SNR。
- 记录／执行日期：2026-11-30，时区 Asia/Shanghai（UTC+08:00）。
- 数据来源：真实 HackRF One 接收，`source: hardware`。
- 通信状态证据：用户在采集前明确报告“正在 PLC 通讯”；没有同步调制解调器日志、PCAP 或发射事件时间戳。

## 问题与接线

在用户报告 PLC 通信正在进行时，增加接收机内部增益并另测一个频段，能否看到可确认的目标突发，进而选择合适的信号／空闲区间计算 SNR？

器材为 HackRF One、MICU300A-S（-S）、VLM-33W-2W-S+、VAT-30A+ 与 VAT-10A+。用户报告链路已接好；没有改变外部接线或移除衰减器。按此前讨论配置将外接衰减记为标称 40 dB，未独立核验接线、夹环内导线、端接和整链保护，也未做绝对功率标定。

### 采集后的接法补充（2026-11-30）

用户随后确认：“整根充电电缆／CP 和 PE 一起穿”。据此将当前安装方式记录为整缆穿环，原始采集元数据保持原样，另附 [接法确认 JSON](setup_confirmation.json)。这是采集后补充的用户报告，没有同步照片或逐段安装记录，因此不声称独立验证了每次采样时的几何状态。

整缆感应是可用的监听思路，主要取样多导体净高频电流的耦合输出；理想差模往返电流抵消不等于现场必定收不到 PLC。Vector 官方示例使用 -S/LF，不能套用为本项目 -S 的性能保证，详见 [原理与来源](../../docs/reading/WHOLE_CABLE_COUPLING.md)。现有数据仍不足以确定当前未识别 PLC 的原因，实验状态及 SNR 结论不变。

## 实际采集

均使用 `hackrf_transfer 2024.02.1` 的 `-r` 接收，10 MS/s、8 MHz 模拟滤波带宽、RF 放大关闭、天线口供电关闭。每个文件是 signed int8 交错 IQ（`cs8`），每复样本 2 字节；增益在单个记录内保持不变。

| 本地开始时间，2026-11-30 | 中心频率 | IF／VGA | 样本数对应时长 | 复样本数／文件字节 | 最终报告溢出／最长 |
| --- | --- | --- | --- | --- | --- |
| 12:40:22.825750 | 10 MHz | 0／0 dB | 1 s | 10,000,000／20,000,000 | 1／672 字节 |
| 12:42:19.295609 | 10 MHz | 16／16 dB | 2 s | 20,000,000／40,000,000 | 0／0 字节 |
| 12:45:42.299391 | 10 MHz | 32／32 dB | 2 s | 20,000,000／40,000,000 | 0／0 字节 |
| 12:48:04.944199 | 20 MHz | 32／32 dB | 2 s | 20,000,000／40,000,000 | 5／800,256 字节 |

四次返回码均为 0，文件长度均与请求一致，完整文件都经 `tools.analyze_iq --verify-hash` 分析。第一、四段有明确溢出证据；它们的标称时间轴不能当作连续的墙钟时间。第二、三段未报告溢出，但也没有独立的采样连续性验证。

10 MHz 中心频率对应 5–15 MHz 数字采样区间，先分析约 6–14 MHz；20 MHz 中心对应 15–25 MHz，先分析约 16–24 MHz。模拟响应未校准，不能假定通带平坦。两次分时、分频段记录不能拼成同一个全带宽帧，本次也没有覆盖整个 2–30 MHz。

IF 与 VGA 均同时调整了两次，目的是寻找可观察设置；不是用于分别辨识两个增益级的受控实验。不同记录不能直接作为同一增益下的信号／噪声对。

## 可复现采集与分析

下面是第三段的命令模板，从仓库根目录运行。先核对输入条件并停止占用同一设备的其他进程。工具应位于 PATH，或将程序名换为本机实际路径。

```powershell
$tag = Get-Date -Format 'yyyyMMdd_HHmmss_ffffff'
$iq = Join-Path 'data/raw' ("homeplug_10MHz_10MSps_if32_vga32_${tag}.cs8")
$meta = [System.IO.Path]::ChangeExtension($iq, '.metadata.json')
$log = [System.IO.Path]::ChangeExtension($iq, '.console.txt')
$out = Join-Path 'data/processed' ([System.IO.Path]::GetFileNameWithoutExtension($iq))

hackrf_transfer -r "$iq" -f 10000000 -s 10000000 -b 8000000 -a 0 -p 0 -l 32 -g 32 -n 20000000 -B 2>&1 | Tee-Object -FilePath "$log"
```

检查返回码、文件长度和控制台后，再执行：

```powershell
python -m tools.capture_metadata "$iq" --source hardware --format cs8 --sample-rate 10000000 --center-frequency 10000000 --if-gain 32 --vga-gain 32 --rf-amplifier off --analog-bandwidth 8000000 --external-attenuation-db 40
python -m tools.analyze_iq "$iq" --metadata "$meta" --output-dir "$out" --max-samples 20000000 --verify-hash
python experiments/EXP-0004-active-plc-reception/analyze_continuous.py "$iq" --metadata "$meta" --output-dir "$out"
```

第一段改为 `-l 0 -g 0 -n 10000000`；第二段为 `-l 16 -g 16 -n 20000000`；第四段在第三段基础上改 `-f 20000000`。元数据与分析上限同步修改，不可沿用错误的增益或中心频率。

基本元数据命令不会自动读取用户通信状态或解析溢出。本次附件另记录了 `capture_quality`、`capture_started_at_utc`、`plc_traffic_state: user_reports_communication_active`、证据来源和保护验证状态。

## 公开附件

原始 IQ 只保存在本地 `data/raw/`；公开附件中的文件名和 SHA-256 用于定位原始记录，不表示 GitHub 包含 IQ。

| 记录 | 元数据／接收日志 | 完整 Welch 分析 |
| --- | --- | --- |
| 10 MHz，IF0／VGA0 | [参数](evidence/10MHz-if0-vga0/homeplug_10MHz_10MSps_if0_vga0_20261130_124022_825750.metadata.json) · [采集记录](evidence/10MHz-if0-vga0/homeplug_10MHz_10MSps_if0_vga0_20261130_124022_825750.capture.json) · [控制台](evidence/10MHz-if0-vga0/homeplug_10MHz_10MSps_if0_vga0_20261130_124022_825750.console.txt) | [PSD 图](evidence/10MHz-if0-vga0/analysis.png) · [摘要](evidence/10MHz-if0-vga0/summary.json) |
| 10 MHz，IF16／VGA16 | [参数](evidence/10MHz-if16-vga16/homeplug_10MHz_10MSps_if16_vga16_20261130_124219_295609.metadata.json) · [采集记录](evidence/10MHz-if16-vga16/homeplug_10MHz_10MSps_if16_vga16_20261130_124219_295609.capture.json) · [控制台](evidence/10MHz-if16-vga16/homeplug_10MHz_10MSps_if16_vga16_20261130_124219_295609.console.txt) | [PSD 图](evidence/10MHz-if16-vga16/analysis.png) · [摘要](evidence/10MHz-if16-vga16/summary.json) |
| 10 MHz，IF32／VGA32 | [参数](evidence/10MHz-if32-vga32/homeplug_10MHz_10MSps_if32_vga32_20261130_124542_299391.metadata.json) · [采集记录](evidence/10MHz-if32-vga32/homeplug_10MHz_10MSps_if32_vga32_20261130_124542_299391.capture.json) · [控制台](evidence/10MHz-if32-vga32/homeplug_10MHz_10MSps_if32_vga32_20261130_124542_299391.console.txt) | [PSD 图](evidence/10MHz-if32-vga32/analysis.png) · [摘要](evidence/10MHz-if32-vga32/summary.json) |
| 20 MHz，IF32／VGA32 | [参数](evidence/20MHz-if32-vga32/homeplug_20MHz_10MSps_if32_vga32_20261130_124804_944199.metadata.json) · [采集记录](evidence/20MHz-if32-vga32/homeplug_20MHz_10MSps_if32_vga32_20261130_124804_944199.capture.json) · [控制台](evidence/20MHz-if32-vga32/homeplug_20MHz_10MSps_if32_vga32_20261130_124804_944199.console.txt) | [PSD 图](evidence/20MHz-if32-vga32/analysis.png) · [摘要](evidence/20MHz-if32-vga32/summary.json) |

## 连续短窗复核：避免只看稀疏概要图

现有 `tools.analyze_iq` 的平均 Welch PSD 使用完整分析区间，但包络图只抽取部分点，时频图最多显示 256 个短窗，可能漏掉短突发。本实验额外保存 [analyze_continuous.py](analyze_continuous.py)：

- 按 1024 复样本连续分块，周期 Hann 窗、无重叠，每窗 102.4 μs，全部完整 FFT 窗均参与计算；每条 2 s 文件为 19,531 窗，末尾不足一窗的 256 个样本明确记录为未纳入该诊断。
- 在中心频率 ±4 MHz 内积分线性 PSD，排除中心 ±50 kHz；有效离散频点带宽为 7,890,625 Hz。
- 能量图逐窗显示；时频图将相邻 10 窗的线性 PSD 平均，通常对应 1.024 ms，最后一组实际窗数单独记录。
- 以整条记录的带内功率中位数 +3 dB 筛选能量候选，再报告 5 ms 之后的情况。该阈值仅用于诊断，**不是 PLC 检测器或 SNR 算法**，低电平或比短窗更短的目标可能漏检。
- 颜色范围按各记录独立调整，不可拿两张图相同颜色直接比较功率。纵轴均为未标定的数字功率单位。

![10 MHz 连续短窗诊断，未确认 PLC 身份](evidence/10MHz-if32-vga32/continuous_diagnostic.png)

连续结果：[10 MHz 摘要](evidence/10MHz-if32-vga32/continuous_summary.json)；[20 MHz 图](evidence/20MHz-if32-vga32/continuous_diagnostic.png)与[摘要](evidence/20MHz-if32-vga32/continuous_summary.json)。

## 观测、推断与局限

1. 增加增益后，数字样本与带内谱的变化更容易观察，但“比零增益高”不能等同为目标 PLC 的功率或 SNR。中心 10／20 MHz 的峰与各记录非零 IQ 均值一致，仍需信号身份对照。
2. 10 MHz、IF32／VGA32 的连续诊断仅有一个超过整段中位数 +3 dB 的窗，位于 **0–0.1024 ms**。它可能与采集启动瞬态有关；没有根据把它认作 PLC／SLAC 报文。5 ms 后带内功率中位数约 −31.56 dB re 1 unit²、最大约 −29.65 dB，未出现超过该区间自身中位数 +3 dB 的窗。该筛选不足以排除较弱 PLC。
3. 20 MHz、IF32／VGA32 也有短时能量变化；5 ms 后有 96 个窗超过该区间中位数 +3 dB。来源未确定，且这段采集报告 5 次溢出，不能以它给出精确报文长度、间隔或事件对齐结论。
4. 10 MHz、IF32／VGA32 原始 I／Q 分量范围为 −63 到 56；20 MHz 对应为 −15 到 13，没有到达 signed int8 轨值。这只说明这两份记录的数字分量未触及轨值，不能证明模拟前端或限幅器始终线性。
5. **尚未确认目标 HomePlug／SLAC 突发，`snr_db` 保持 null。** 没有选择任意两个能量不同的窗口输出“PLC SNR”，也没有把能量阈值差当作 SNR。
6. PSD 为 **dB re 1 sample-unit²/Hz**，不是 dBm/Hz；图上没有 CP–PE 参考面的绝对功率，也不表示已解调 SLAC。用户报告的通信状态与独立射频身份验证分别记录。

## 下一步

夹环内导体已获用户补充确认：当前整根充电电缆含 CP／PE 一起穿环。接下来在停止充电后，用外观照片核对完整夹环是否闭合、安装位置、BNC 接头及实际 RF 串联顺序和端口方向；先保留完整电缆结构及现有保护链。现有数据不足以在耦合效果、外接衰减、通信占空比和接收灵敏度之间定位原因。

在接法与输入条件明确后，保留适用的保护链，用固定设置采集带有已知通信事件时间的 IQ；取得可确认的目标突发与邻近空闲区间后，再执行 [分频带 SNR 估计](../../docs/PSD_SNR_GUIDE.md)。

### 新增排查假设：40 dB 衰减是否过大

用户询问衰减器和限幅器是否影响接收。资料上，正常 VLM-33W-2W-S+ 在线性区只有很小插损；标称 40 dB 衰减对弱信号灵敏度的影响更值得优先检查。当前没有已知电平源测试、不同外接衰减下的受控对照或耦合器输出峰值测量，不能据此判定器件故障或确定原因。

[PSD／SNR 指南第 6 节](../../docs/PSD_SNR_GUIDE.md#6-是否被衰减器或限幅器压低了信号) 已记录逐项台架检查及有输入电平依据之后的 40／30／40 dB 对照步骤。该计划尚未执行；没有新增 IQ，原始元数据和实验状态不变。

## 离线复核

- 六份实测原始 IQ 的 SHA-256 均与对应附件元数据一致；逐一核对采集记录、全文件分析样本数和控制台最终溢出值，没有根据文件长度掩盖丢样证据。
- 连续诊断另用明确标注 `source: synthetic` 的已知复正弦加 DC 验证：10 MS/s、1.25 MHz 数字频偏、正弦幅度 0.125、I 路 DC 0.25，先量化为 cs8。排除中心频带后，积分 PSD 得到约 −18.18220592 dB re 1 unit²，与量化后直接去均值的时域功率一致（差异小于 0.0001 dB）；100 个完整窗无尾样本遗漏，合成标签保留，没有输出 SNR。这是数值检查，不是射频校准。
- 文档链接、实验索引与 JSON 检查通过；Git 空白检查通过。此次没有修改现有 SDR 驱动或 PHY／SNR 算法。
