# EXP-0003：首次带元数据的定时 IQ 归档

- 状态：`completed`，完成的是 IQ 采集与归档；PLC 识别和 SNR 仍待实验。
- 建立日期：2026-11-25
- 执行日期：2026-11-30，时区 Asia/Shanghai（UTC+08:00）
- 数据来源：真实 HackRF One 接收，`source: hardware`

## 问题

能否将短时接收保存为格式明确、设置完整、可离线复核的 IQ 文件？同时检查高采样率下接收日志是否报告溢出。

## 连接与证据范围

用户报告已接好设备。现有器材为 HackRF One、MICU300A-S（明确为 -S）、VLM-33W-2W-S+、VAT-30A+ 与 VAT-10A+。RF 链按此前讨论的耦合器 → 限幅器 → 30 dB → 10 dB → HackRF 记录，外接衰减为用户报告配置下的标称 40 dB；没有独立核验实物端口、夹环内导线、台架隔离或整链保护。

采集后用户补充当前接法为整根充电电缆含 CP／PE 一起穿环，见 [后续接法确认](../EXP-0004-active-plc-reception/setup_confirmation.json) 与 [取样笔记](../../docs/reading/WHOLE_CABLE_COUPLING.md)。该信息作为复盘线索，不能替代本次采样时安装状态的同步验证；原始采集元数据未改写。

Windows 枚举与 `hackrf_info` 成功，设备为 HackRF One；工具、库与固件报告 2024.02.1。开始前未发现占用该设备的接收进程。采集时是否存在车辆／充电桩 PLC 通信未知，不能把文件名中的 `homeplug` 当作信号身份。

本次使用 `hackrf_transfer` 的有界接收，输出 signed int8 交错 IQ（`cs8`），每复样本 2 字节。原计划的 GNU Radio `cf32_le` 流程没有用于这两次实测；不能套用浮点格式的 40,000,000 字节预期。

## 实际设置与采集结果

两次均为中心频率 10 MHz、RF 放大关闭、天线口供电关闭、IF 0 dB、VGA 0 dB。未改变硬件接线或外接衰减。

| 项目 | 第一次 | 第二次，当前 PSD 参考记录 |
| --- | --- | --- |
| 本地开始时间 | 2026-11-30 12:29:34.161678 +08:00 | 2026-11-30 12:30:33.196659 +08:00 |
| 采样率 | 20,000,000 复样本／秒 | 10,000,000 复样本／秒 |
| 模拟滤波带宽设置 | 20 MHz | 8 MHz |
| 请求／实际文件复样本数 | 5,000,000／5,000,000 | 2,500,000／2,500,000 |
| 文件字节数 | 10,000,000 | 5,000,000 |
| 样本数对应的标称时长 | 0.25 s | 0.25 s |
| 进程返回码 | 0 | 0 |
| 日志最终报告 overruns | 40 | 0 |
| 最长 overrun | 10,304 字节 | 0 字节 |
| SHA-256 | 已写入元数据，分析时核验通过 | 已写入元数据，分析时核验通过 |
| FFT 长度／频率栅格间距 | 4096／4882.8125 Hz | 4096／2441.40625 Hz |

第一次出现溢出后，第二次降低采样率与模拟带宽，其余接收设置保持一致。第一次的 0.25 s 及图中时间轴仅由样本数换算，不能用来证明连续的真实时间记录。第二次没有报告溢出，也未独立验证样本时间连续性。程序正常退出、字节数正确和 SHA-256 一致都不能替代该验证。

## 可复现步骤

停止占用同一 HackRF 的其他程序。在已核对适用的输入条件下，从仓库根目录执行以下 PowerShell 模板。这里使用 PATH 中的工具；本次实测程序位于已安装的 radioconda 环境。

```powershell
$tag = Get-Date -Format 'yyyyMMdd_HHmmss_ffffff'
$iq = Join-Path 'data/raw' ("homeplug_10MHz_10MSps_${tag}.cs8")
$log = [System.IO.Path]::ChangeExtension($iq, '.console.txt')
$meta = [System.IO.Path]::ChangeExtension($iq, '.metadata.json')
$out = Join-Path 'data/processed' ([System.IO.Path]::GetFileNameWithoutExtension($iq))

hackrf_transfer -r "$iq" -f 10000000 -s 10000000 -b 8000000 -a 0 -p 0 -l 0 -g 0 -n 2500000 -B 2>&1 | Tee-Object -FilePath "$log"
python -m tools.capture_metadata "$iq" --source hardware --format cs8 --sample-rate 10000000 --center-frequency 10000000 --if-gain 0 --vga-gain 0 --rf-amplifier off --analog-bandwidth 8000000 --external-attenuation-db 40
python -m tools.analyze_iq "$iq" --metadata "$meta" --output-dir "$out" --max-samples 2500000 --nfft 4096 --verify-hash
```

执行采集后先检查实际返回码、日志及文件，再运行元数据和分析命令。第一段实际命令的区别为 `-s 20000000 -b 20000000 -n 5000000`，分析上限为 `--max-samples 5000000`。`-n` 限定复样本数；两次均使用 `-r` 接收。

上述模板生成基本元数据。本次归档另外记录了 `capture_started_at_utc`、`plc_traffic_state: unknown`、`capture_quality`、天线口供电和保护核验状态；这些字段来自操作记录和控制台，没有根据频谱猜测 PLC 状态。

## 可公开附件与本地原始数据

原始 IQ 留在本地 `data/raw/`，不提交 GitHub。以下为对应参数、日志及分析的原样副本；元数据中的 `iq_file` 和日志引用保留本地原始文件名，不代表附件内包含原始 IQ。

| 记录 | 参数与日志 | 分析结果 |
| --- | --- | --- |
| 20 MS/s | [元数据](evidence/20MSps/homeplug_10MHz_20MSps_20261130_122934_161431.metadata.json) · [采集记录](evidence/20MSps/homeplug_10MHz_20MSps_20261130_122934_161431.capture.json) · [控制台](evidence/20MSps/homeplug_10MHz_20MSps_20261130_122934_161431.console.txt) | [图](evidence/20MSps/analysis.png) · [摘要](evidence/20MSps/summary.json) |
| 10 MS/s | [元数据](evidence/10MSps/homeplug_10MHz_10MSps_20261130_123033_196137.metadata.json) · [采集记录](evidence/10MSps/homeplug_10MHz_10MSps_20261130_123033_196137.capture.json) · [控制台](evidence/10MSps/homeplug_10MHz_10MSps_20261130_123033_196137.console.txt) | [图](evidence/10MSps/analysis.png) · [摘要](evidence/10MSps/summary.json) |

第二次完整 2,500,000 复样本的分析：

![真实 HackRF 接收，10 MS/s、10 MHz 中心频率，未经射频功率标定](evidence/10MSps/analysis.png)

## 观察与结论

1. 已获得两段真实硬件 IQ，实际文件长度与 `cs8` 格式及请求样本数一致；完整文件均已分析并核验散列。首次可复核 IQ 归档这一问题得到回答。
2. 当前更适合检查 PSD 的是第二段：未报告溢出，数字采样区间为 5–15 MHz。8 MHz 模拟滤波设置下，先关注约 6–14 MHz，边缘频响未标定，不能假定整个数字区间都平坦。
3. 第二段平均 PSD 主要表现为噪声底与 10 MHz 中心峰；IQ 的 I／Q 均值分别约为 −0.01704／−0.001066 sample-unit，中心峰与非零 IQ 均值一致。是否存在真实的同频窄带信号仍需改变中心频率等对照，不能把该峰认定为 PLC 子载波。
4. 当前图中没有可确认的宽带 PLC 突发。0.25 s、零增益、外接标称 40 dB、有限观察频带及未知通信状态，均限制了判断；没有据此断言线路没有 PLC。
5. PSD 为 **dB re 1 sample-unit²/Hz**，不是 dBm/Hz。没有已知电平校准，也未测耦合器传递函数，不能通过加 40 dB 还原 CP–PE 绝对功率。
6. **未给出 SNR 数值**：尚未确认目标 PLC 发射段及有代表性的邻近空闲段，也没有同步 SLAC／PCAP 事件证据。不能用任意两段噪声或中心峰计算出“PLC SNR”。

## 下一步

先确认采样时车辆与充电桩是否正在进行 PLC／SLAC 通信。随后在接线和增益固定的条件下，安排一次覆盖已知通信事件的较长接收，记录事件时间和日志；核对突发后再按 [PSD／SNR 指南](../../docs/PSD_SNR_GUIDE.md) 选择信号与噪声区间。
