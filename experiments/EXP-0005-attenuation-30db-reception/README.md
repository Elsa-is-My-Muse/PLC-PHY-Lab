# EXP-0005：移除 10 dB 衰减后的接收与对照

- 状态：`inconclusive`：已完成接收、归档和能量对照；宽带突发可见，但 PLC 身份、SNR 及变化的单一原因尚未确认。
- 实际执行日期：2026-11-30，Asia/Shanghai（UTC+08:00），14:23:25–14:24:28。
- 来源：真实 HackRF One，`source: hardware`。
- 用户本轮确认：“我取下来10db的衰减器 你再试试”。

## 问题与接线变化

检查在用户移除 VAT-10A+ 后，接收记录是否出现更清楚的突发，并与 [EXP-0004](../EXP-0004-active-plc-reception/README.md) 相同接收参数的 40 dB 记录比较。

```text
整根充电电缆（包含 CP 和 PE）穿过 MICU300A-S 夹环
  → BNC／SMA 同轴线 → VLM-33W-2W-S+ → VAT-30A+
  → 柔性 SMA 同轴线 → HackRF ANTENNA → USB → PC
```

本轮外部衰减记为**用户报告配置下的标称 30 dB**；10 dB 衰减器仍为现有器材，只是不在当前链路。耦合器仍为 -S，未使用 -S/LF 的规格。实物端口、夹环闭合及峰值／瞬态保护没有独立核验，不能由本次未碰到数字轨值推断整链保护已验证。

通信此前由用户报告正在进行，但本轮仅明确确认了移除衰减器；没有同步调制解调器日志或当前发射时间戳。元数据因此记录 `previously_reported_active_not_reconfirmed_at_this_capture`。

## 实际接收

开始时未发现占用接收机的进程，`hackrf_info` 成功识别 HackRF One，固件与工具版本为 2024.02.1。使用 `hackrf_transfer -r`，采样率 10 MS/s、模拟带宽 8 MHz、RF 放大关闭、天线口供电关闭。先低增益检查，再采用旧记录的 IF32／VGA32 设置。

| 本地开始时间 | 中心频率 | IF／VGA | 标称时长／文件长度 | 最终溢出数／最长 | I／Q 原始分量范围 |
| --- | --- | --- | --- | --- | --- |
| 14:23:25.573697 | 10 MHz | 0／0 dB | 0.5 s／10,000,000 字节 | 0／0 字节 | -3…0 |
| 14:23:42.663597 | 10 MHz | 16／16 dB | 2 s／40,000,000 字节 | 2／2,432 字节 | -4…0 |
| 14:23:59.050117 | 10 MHz | 32／32 dB | 2 s／40,000,000 字节 | 3／1,440 字节 | -52…64 |
| 14:24:23.471635 | 10 MHz | 32／32 dB | 2 s／40,000,000 字节 | 3／1,248 字节 | -82…60 |
| 14:24:26.161545 | 20 MHz | 32／32 dB | 2 s／40,000,000 字节 | 0／0 字节 | -33…29 |

五段退出码均为 0，文件长度与请求一致。全部是 signed int8 交错 IQ（cs8）；没有分量等于 −128 或 +127。后者仅为数字轨值检查，不证明模拟线性或输入安全。

10 MHz 的首次 IF32／VGA32 记录报告 3 次溢出，因而同参数重复一次；重复记录仍有 3 次，原始记录全部保留。20 MHz 的 2 s 记录未报告溢出，是本轮观察突发细节的优先记录。0 次“报告溢出”仍不等于独立验证时间连续性。

本轮共 85,000,000 个复样本，原始文件共 170,000,000 字节，按样本数合计 8.5 s。这是分次、分频段接收，不能拼成同一个全带宽 HomePlug 帧。

## 观察与解释

用连续 1024 点 Hann 窗（102.4 µs、无重叠）分析每个完整窗口，积分中心频率 ±4 MHz，并排除中心 ±50 kHz。比较统计排除开头 5 ms；最后不足一个窗口的样本明确列入遗漏数。这里的功率中位数只是背景参照，没有被独立认定为“无 PLC 噪声”。

| 频带／配置，均 IF32／VGA32 | 5 ms 后功率中位数 | 最大窗高于该中位数 | 超过自身中位数 +3 dB 的窗口数 |
| --- | --- | --- | --- |
| 6–14 MHz，旧 40 dB | −31.56 dB re 1 unit² | 1.91 dB | 0 |
| 6–14 MHz，新 30 dB，首次 | −31.31 dB re 1 unit² | 6.65 dB | 1851 |
| 6–14 MHz，新 30 dB，重复 | −31.28 dB re 1 unit² | 6.66 dB | 1848 |
| 16–24 MHz，旧 40 dB | −33.58 dB re 1 unit² | 3.53 dB | 96 |
| 16–24 MHz，新 30 dB | −33.35 dB re 1 unit² | 9.79 dB | 1923 |

**这些差值不是 SNR，窗口数不是报文数。** 同一次突发可能覆盖多个窗口；能量筛选不能识别 PLC，也会包含干扰。10 MHz 的两次 30 dB 记录均出现反复宽带突发；20 MHz 也清楚可见，观察不依赖中心 DC 尖峰。

![相同增益下的新旧 PSD 与能量对照](evidence/comparison/comparison_psd_and_power.png)

上图使用相同纵轴，灰色为约 12:45／12:48 的旧 40 dB 记录，蓝色为约 14:24 的新 30 dB 记录。上排 PSD 是对全部完整时间窗的线性平均，会混合突发和背景；下排 100–150 ms 是两段记录各自的样本时间，并非同一事件的时间对齐。

背景参照中位数只上升约 0.23–0.27 dB，最大窗口功率则增加约 5.0 dB（10 MHz）和 6.49 dB（20 MHz）。这支持继续验证“前置衰减影响信号可见性”的假设，**不能当作实测插损、SNR 增益或器件故障证明**。两轮相隔约 1.5 小时，未做同一通信状态下的 40／30／40 dB 对照，也未确认同一个发送端和帧。

![20 MHz 记录内一个突发的局部细节](evidence/comparison/20MHz_burst_detail.png)

局部图选取新 20 MHz 记录在 5 ms 之后带内功率最大的窗口附近，中心样本时间为 254.0032 ms；用 512 点 Hann 窗、128 点步长显示细节。可见较背景增强的宽带时频结构，但没有解调、前导验证或协议事件关联，因此不赋予 SLAC／HomePlug 身份。最大事件由能量选择，不代表“典型帧”。

当前结论：**接收到的宽带突发比早先记录清楚；PLC `snr_db` 仍为 null。** 暂不以“信号变强”为理由进一步减少保护元件。下一步保持当前记录明确的设置，结合通信事件／PCAP／调制解调器日志确认来源，再选择同一记录中的目标突发与代表性空闲段。

## 公开证据

IQ 仅留在本地 `data/raw/`。公开文件保留 SHA-256、格式、增益、外部衰减、用户报告来源和完整溢出日志，不公开设备序列号。

| 记录 | 参数与采集质量 | 分析 |
| --- | --- | --- |
| 10MHz-if0-vga0 | [参数](evidence/10MHz-if0-vga0/homeplug_10MHz_10MSps_att30_if0_vga0_20261130_142325_573697.metadata.json) · [采集记录](evidence/10MHz-if0-vga0/homeplug_10MHz_10MSps_att30_if0_vga0_20261130_142325_573697.capture.json) · [控制台](evidence/10MHz-if0-vga0/homeplug_10MHz_10MSps_att30_if0_vga0_20261130_142325_573697.console.txt) | [PSD](evidence/10MHz-if0-vga0/analysis.png) · [摘要](evidence/10MHz-if0-vga0/summary.json) · [连续时频图](evidence/10MHz-if0-vga0/continuous_diagnostic.png) · [连续摘要](evidence/10MHz-if0-vga0/continuous_summary.json) |
| 10MHz-if16-vga16 | [参数](evidence/10MHz-if16-vga16/homeplug_10MHz_10MSps_att30_if16_vga16_20261130_142342_663597.metadata.json) · [采集记录](evidence/10MHz-if16-vga16/homeplug_10MHz_10MSps_att30_if16_vga16_20261130_142342_663597.capture.json) · [控制台](evidence/10MHz-if16-vga16/homeplug_10MHz_10MSps_att30_if16_vga16_20261130_142342_663597.console.txt) | [PSD](evidence/10MHz-if16-vga16/analysis.png) · [摘要](evidence/10MHz-if16-vga16/summary.json) · [连续时频图](evidence/10MHz-if16-vga16/continuous_diagnostic.png) · [连续摘要](evidence/10MHz-if16-vga16/continuous_summary.json) |
| 10MHz-if32-vga32 | [参数](evidence/10MHz-if32-vga32/homeplug_10MHz_10MSps_att30_if32_vga32_20261130_142359_050117.metadata.json) · [采集记录](evidence/10MHz-if32-vga32/homeplug_10MHz_10MSps_att30_if32_vga32_20261130_142359_050117.capture.json) · [控制台](evidence/10MHz-if32-vga32/homeplug_10MHz_10MSps_att30_if32_vga32_20261130_142359_050117.console.txt) | [PSD](evidence/10MHz-if32-vga32/analysis.png) · [摘要](evidence/10MHz-if32-vga32/summary.json) · [连续时频图](evidence/10MHz-if32-vga32/continuous_diagnostic.png) · [连续摘要](evidence/10MHz-if32-vga32/continuous_summary.json) |
| 10MHz-if32-vga32-repeat | [参数](evidence/10MHz-if32-vga32-repeat/homeplug_10MHz_10MSps_att30_if32_vga32_20261130_142423_471635.metadata.json) · [采集记录](evidence/10MHz-if32-vga32-repeat/homeplug_10MHz_10MSps_att30_if32_vga32_20261130_142423_471635.capture.json) · [控制台](evidence/10MHz-if32-vga32-repeat/homeplug_10MHz_10MSps_att30_if32_vga32_20261130_142423_471635.console.txt) | [PSD](evidence/10MHz-if32-vga32-repeat/analysis.png) · [摘要](evidence/10MHz-if32-vga32-repeat/summary.json) · [连续时频图](evidence/10MHz-if32-vga32-repeat/continuous_diagnostic.png) · [连续摘要](evidence/10MHz-if32-vga32-repeat/continuous_summary.json) |
| 20MHz-if32-vga32 | [参数](evidence/20MHz-if32-vga32/homeplug_20MHz_10MSps_att30_if32_vga32_20261130_142426_161545.metadata.json) · [采集记录](evidence/20MHz-if32-vga32/homeplug_20MHz_10MSps_att30_if32_vga32_20261130_142426_161545.capture.json) · [控制台](evidence/20MHz-if32-vga32/homeplug_20MHz_10MSps_att30_if32_vga32_20261130_142426_161545.console.txt) | [PSD](evidence/20MHz-if32-vga32/analysis.png) · [摘要](evidence/20MHz-if32-vga32/summary.json) · [连续时频图](evidence/20MHz-if32-vga32/continuous_diagnostic.png) · [连续摘要](evidence/20MHz-if32-vga32/continuous_summary.json) |

另外提供 [对照输入清单](comparison_inputs.json)、[对照摘要与原始分量检查](evidence/comparison/comparison_summary.json) 和 [重算脚本](compare_captures.py)。本次命令来自各 `capture.json` 中的 `command`，只使用接收模式。

## 复现方法与检查

以下为 10 MHz、IF32／VGA32 的接收命令模板；执行前使用新的文件名，避免覆盖本次归档。外接衰减是实际硬件配置，不由接收增益参数代替。

```powershell
$tag = Get-Date -Format 'yyyyMMdd_HHmmss_ffffff'
$iq = Join-Path 'data/raw' ("homeplug_10MHz_10MSps_att30_if32_vga32_${tag}.cs8")
$meta = [System.IO.Path]::ChangeExtension($iq, '.metadata.json')
$log = [System.IO.Path]::ChangeExtension($iq, '.console.txt')
$out = Join-Path 'data/processed' ([System.IO.Path]::GetFileNameWithoutExtension($iq))
hackrf_transfer -r "$iq" -f 10000000 -s 10000000 -b 8000000 -a 0 -p 0 -l 32 -g 32 -n 20000000 -B 2>&1 | Tee-Object -FilePath "$log"
```

检查采集返回码、文件长度与最终缓冲日志后，再按实际状态创建元数据。命令模板只填写基础设置；本次附件中的取样几何、通信状态及质量字段由执行时记录补充，不能自动推断。

```powershell
python -m tools.capture_metadata "$iq" --source hardware --format cs8 --sample-rate 10000000 --center-frequency 10000000 --if-gain 32 --vga-gain 32 --rf-amplifier off --analog-bandwidth 8000000 --external-attenuation-db 30
python -m tools.analyze_iq "$iq" --metadata "$meta" --output-dir "$out" --max-samples 20000000 --verify-hash
python experiments/EXP-0004-active-plc-reception/analyze_continuous.py "$iq" --metadata "$meta" --output-dir "$out"
```

对照脚本需要清单中的七份本地 IQ（五份新记录、两份旧记录）；GitHub 不包含这些原始数据。每次选择不存在的输出目录：

```powershell
python experiments/EXP-0005-attenuation-30db-reception/compare_captures.py --output-dir data/processed/exp0005-comparison-replay
```

全部七份 IQ 散列经复核。重算脚本逐一验证与既有连续摘要中的中位数、最大值和阈值窗口数一致，检查比较双方的采样率、中心频率、IF／VGA、带宽、RF 放大与天线供电设置相同。五份新记录均完成全文件 Welch PSD 分析。公开 JSON、文档链接及 Git 空白检查另在提交前执行。
