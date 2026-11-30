# EXP-0008：HackRF 新 IQ 的 PSD 与条件性 SNR 复测

- 状态：`completed`，完成的是新 IQ 采集、PSD、过载检查和有条件的突发／背景功率分析；**没有完成 SLAC／V2GTP 射频解码**。
- 时间：2026-11-30 16:09:41–16:09:50、16:12:18–16:12:20（UTC+08:00）。每段时间以随附元数据为准。
- 来源：本次五段真实 HackRF IQ，均为 10 MS/s、2 s、40,000,000 字节的 cs8；RF 放大与天线供电关闭。
- 接线：沿用 MICU300A-S（明确为 **-S**）、VLM-33W-2W-S+、VAT-30A+。整根电缆含 CP／PE 穿环、移除 VAT-10A+ 来自用户之前报告，未重新物理核验。

## 结果

| 分析频带 | IF／VGA 增益 | PSD 与量程 | 条件性信号／背景比 |
| --- | --- | --- | --- |
| 16–24 MHz | 32／32 dB | 启动后没有数字触轨，已有相对 PSD | **约 8.8 dB** |
| 2–10 MHz，首次 | 32／32 dB | 启动后约 60.3% 分量触轨，拒绝定量使用 | 不报告 |
| 10–18 MHz | 32／32 dB | 启动后没有数字触轨，已有相对 PSD | 前后背景相差约 5.21 dB，不报告 |
| 22–30 MHz | 32／32 dB | 启动后没有数字触轨，已有相对 PSD | **约 10.6 dB** |
| 2–10 MHz，重采 | 0／16 dB | 无数字触轨，已有相对 PSD | 未分离出可用突发，不报告 |

所有比值仍以“候选突发相对背景”表述，PLC 身份、背景中目标信号的缺席和模拟线性没有独立验证。`plc_snr_db`、`modem_snr_db` 保持 `null`；`slac_decoded_from_rf`、`v2gtp_decoded_from_rf` 保持 `false`。它们不能用作充电模块内部 SNR 或完整 2–30 MHz 的 SNR。

五次采集日志均报告 0 次溢出，原始文件长度正确，SHA-256 已核对；这些检查不单独证明样本连续性。三个较高频带的整份数据各有 33–39 个触轨分量，全部位于前 5 ms；定量分析统一排除前 5 ms。低频第一次的饱和遍及记录，重新将 IF/VGA 降到 0／16 dB 后采集，原始分量范围为 −36 到 +36。未改变外部衰减器或接线。

## PSD、区间与算法

![分频带 PSD 与功率](evidence/analysis/psd_and_power.png)

整段 PSD 使用排除启动区后的 1024 点非重叠 Hann 周期图的线性平均，保留全部完整窗口，并记录尾部未分析样本数。纵轴为 `dB re 1 sample-unit²/Hz`，**不是 dBm/Hz**。只积分中心 ±4 MHz 范围，排除中心 ±50 kHz。未做耦合器去嵌入、接收机频响补偿或增益跨记录校准；不同增益的低频重采不能直接与其余记录比较输入端功率。

候选选择沿用 [连续诊断脚本](../EXP-0004-active-plc-reception/analyze_continuous.py)：在记录内按能量排序，跳过前 5 ms，选最强候选。选定候选中点附近 0.2 ms 为 on，前后各留 0.2 ms 间隔，再各取 0.2 ms 背景。区间是看过记录后选择的，不是随机抽样，也不代表所有报文。

| 中心频率 | on 样本区间 | before 样本区间 | after 样本区间 |
| --- | --- | --- | --- |
| 20 MHz | [5610008, 5612008) | [5604448, 5606448) | [5615568, 5617568) |
| 14 MHz | [7749656, 7751656) | [7743584, 7745584) | [7755728, 7757728) |
| 26 MHz | [17757720, 17759720) | [17751136, 17753136) | [17764304, 17766304) |

对这些短区间使用 512 点 Welch、Hann、50% 重叠、不去均值，按相同频率 bin 积分，再对前后背景的线性功率取等权平均。有效积分带宽 7.890625 MHz。最后计算 `10 log10((P_on − P_background) / P_background)`，不是峰值减频谱中位数。

- 20 MHz 中心：8.75455 dB；仅用 before 为 8.70149 dB，仅用 after 为 8.80812 dB；两背景相差 0.09410 dB。
- 26 MHz 中心：10.59114 dB；仅用 before 为 10.65078 dB，仅用 after 为 10.53219 dB；两背景相差 0.10907 dB。
- 14 MHz 中心：两背景相差 5.21335 dB；图中 after 包含另一次突发。若强行平均得到约 3.33 dB，但该数值仅保留为诊断中间量，最终比值设为 `null`。

这里采用前后背景功率差不大于 1 dB 的诊断筛选规则；通过规则并不证明噪声平稳，也不构成校准精度。JSON 同时记录 256／512／1024 点计算变化，不能将变化范围当成统计置信区间。

![突发、背景与短区间 PSD](evidence/analysis/conditional_power.png)

低频降增益后，排除启动阶段的 102.4 µs 功率窗口没有超过本段中位数加 3 dB 的候选。这只是本算法未分离出可用突发，**不证明低频段没有 PLC 信号**。

## 复现与本地查看

[inputs.json](inputs.json) 固定五份元数据与手选区间；[结果 JSON](evidence/analysis/summary.json) 包含输入散列、采集参数、触轨计数、功率和判定。各频带的 PSD CSV、采集元数据和接收日志均在 `evidence/`；原始 IQ 仅保留本地 `data/raw/`。

从项目根目录运行：

```powershell
python experiments/EXP-0008-hackrf-psd-snr-recheck/analyze.py --output-dir data/processed/recheck-replay
python experiments/EXP-0008-hackrf-psd-snr-recheck/report.py --analysis-dir data/processed/recheck-replay --output data/processed/recheck-replay/report.html
```

采集脚本 [capture.py](capture.py) 只有有界接收路径，默认中心为 20、14、26 MHz；每次只允许一个程序占用 HackRF。低频重采需显式指定 `--centers-mhz 6 --if-gain 0 --vga-gain 16`。运行会新建 IQ，不覆盖既有记录。历史上的首次低频高增益记录作为过载证据保留，后续不应照抄该设置作定量测量。

复核包括：全量 IQ 散列、文件长度、接收日志、离线重放数值一致性，PSD 积分与独立时域加窗功率的 Parseval 核对，以及背景变化时拒绝报告 SNR 的测试。完成后已恢复全频段扫频窗口；该窗口继续显示相对 FFT-bin 电平，仍不是协议解码器。

## 与旧 PCAP 的区别

本轮开始曾在电脑已有文件中离线解析出 SLAC 与 V2GTP。用户随后明确要求只确认 HackRF 的能力，因此以上结论全部来自新 IQ；旧 PCAP 没有用于确认这些突发的身份，也没有与它们对时。不能将旧文件的报文数量当成 HackRF 解码成果。
