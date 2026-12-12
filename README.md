# PLC-PHY-Lab

**用真实电路、可复现测量与数字信号处理，学习充电桩 CP–PE 上的 HomePlug Green PHY。**

这是一个持续更新的个人学习与实验项目。现阶段使用 HackRF One、PLC 耦合器、限幅器和衰减器，逐步研究耦合前端、信道、噪声及 OFDM。它记录设备确认程度、实验设置、原始数据格式和结论的证据；当前功能包括分频段 GNU Radio 接收流程、离线 IQ／PSD 分析与手选突发／空闲区间的分频带 SNR 估计。

> **2026-12-12 · 频偏与信号质量**　[EXP-0026](experiments/EXP-0026-relative-offset-sinr/README.md) 离线复核 12 月 2 日五段三秒录制，四段有结果。保留的 12 MHz 内，信号／背景功率比中位数 **5.17 dB**；以 14 MHz 为参考，相对 HackRF 的频偏估计中位数 **+279 Hz**。不能当作芯片 SNR 或车／桩晶振偏差。见[一页报告](experiments/EXP-0026-relative-offset-sinr/evidence/report.html)和[三秒测量入口](docs/PSD_SNR_GUIDE.md)。本次没有新录制，解码仍暂停。

> 2026-12-02：[EXP-0025](experiments/EXP-0025-current-psd-snr-offset/README.md) 新采三秒 IQ（96 MB），输出原始 Welch PSD；固定 12 MHz 掩码内十个突发的条件信号／背景比 **4.936–5.465 dB，中位 5.128 dB**，旧方法频偏未通过跨模式检查。[EXP-0024](experiments/EXP-0024-stopped-plc-background-control/README.md) 的停止后记录仍有前导特征短突发，不能当作纯噪声。

> 2026-11-30 新进展：[EXP-0011](experiments/EXP-0011-expanded-slac-decoding/README.md) 已从自己的 HackRF IQ 验证 13 条 SLAC、5 种消息、11 份不同内容，全部来自车辆侧。另一组终端的 9 个候选仅帧头通过、载荷 CRC 失败，尚未恢复完整双向 SLAC 或 V2GTP。关键 IQ 片段、PCAP、地址和密钥留在本地；旧整段 IQ 已按后续保留方案清理。

> 2026-12-01 更新：[载荷均衡与软判决对照](experiments/EXP-0012-bidirectional-slac-reception/2026-12-01-payload-equalizer.md)将同一份 120 秒 IQ 的已验证结果从 7 条补至 **9 条 SLAC、3 类消息、8 份不同内容**；新增两条 SOUND，仍有 14 个未加密候选载荷失败。此前已分类全部 7,780 个检测候选。尚无可确认的桩侧应答或 V2GTP；新旧录音分别统计。本轮解码未新增录制；后续经用户确认清理旧 IQ，现保留最新完整录制及旧关键片段，共 **4.08 GB**，见 [存储与清理](docs/STORAGE_AND_CLEANUP.md)。

2026-11-30 用户确认现有设备：HackRF One、MICU300A-S（-S 型号）耦合器、VLM-33W-2W-S+ 限幅器、VAT-30A+ 与 VAT-10A+ 衰减器。两只衰减器合计标称 40 dB；用户随后移除 VAT-10A+，现场 PLC 接收链保留限幅器和标称 30 dB 的 VAT-30A+；12 月 1 日 18:31 临时改为两只衰减器近似端接，12 月 2 日用户报告已恢复原现场 30 dB 链。耦合器随件说明书标注 2–40 MHz，实测频响与整链电平仍待核对，详见 [设备清单](docs/INVENTORY.md)。

## 从这里开始

- [最新实验：RFID 断电状态下三秒接收检查](experiments/EXP-0021-reader-off-three-second-capture/README.md)
- [短时功率与未归因谱线](experiments/EXP-0020-fine-time-field-diagnostics/README.md)
- [恢复现场接收链后的 PSD 基线](experiments/EXP-0019-restored-field-reader-unplugged/README.md)
- [拔掉读卡器后的近似端接 PSD](experiments/EXP-0018-reader-unplugged-pad/README.md)
- [近似端接与现场 PSD 对照](experiments/EXP-0017-pad-receiver-background/README.md)
- [统一掩码与分频带条件性比值](experiments/EXP-0016-common-mask-event-bands/README.md)
- [原始 PSD、条件性 SNR 和频偏对照](experiments/EXP-0013-psd-snr-frequency-offset/README.md)
- [近似端接接法、实测结果与恢复步骤](docs/TERMINATED_INPUT_CONTROL.md)
- [从射频解码 SLAC／V2GTP：历史接收结果，当前暂缓](docs/reading/HPGP_SDR_RECEIVER.md)
- [学习路线与完成条件](docs/LEARNING_PLAN.md)
- [现有设备与待确认参数](docs/INVENTORY.md)
- [测量链路与输入保护](docs/MEASUREMENT_CHAIN.md)
- [接电脑测 PSD、分频带 SNR 与频偏](docs/PSD_SNR_GUIDE.md)
- [PSD／SNR 实测范围与 SLAC／V2GTP 报文来源](docs/PROTOCOL_CAPTURE.md)
- [上位机：全频段扫频、PSD、信号／背景比与相对频偏](sdr/live/README.md)
- [整根充电电缆穿环：取样原理与接法确认](docs/reading/WHOLE_CABLE_COUPLING.md)
- [实验目录与状态](experiments/README.md)
- [此前 HackRF 分频带复测：PSD、过载检查与条件性 SNR](experiments/EXP-0008-hackrf-psd-snr-recheck/README.md)
- [前期实测分析：5.12 µs 重复结构与条件性功率比](experiments/EXP-0006-preamble-and-burst-power/README.md)
- [最新日志：现场接收链恢复与读卡器对照](journal/2026-12-02.md)
- [接收、存储清理与测量方向调整](journal/2026-12-01.md)
- [设备确认、IQ 归档与物理层特征](journal/2026-11-30.md)
- [建仓与早期验证日志](journal/2026-11-25.md)
- [日常记录与提交方法](docs/RECORDING_WORKFLOW.md)
- [IQ 保存位置、空间预算与定期清理](docs/STORAGE_AND_CLEANUP.md)
- [参考项目与阅读入口](docs/REFERENCES.md)
- [BROKENWIRE：耦合与功率测量阅读笔记](docs/reading/BROKENWIRE.md)
- [Current Affairs：SLAC 与 PCAP 源码阅读](docs/reading/CURRENT_AFFAIRS.md)

## 当前进度

| 项目 | 状态 | 证据边界 |
| --- | --- | --- |
| 五件现有器材型号 | 2026-11-30 用户确认 | 耦合器明确为 -S，说明书标注 2–40 MHz；实测频响与电平待核验 |
| 夹环取样方式 | 2026-11-30 用户补充确认 | 整根充电电缆含 CP／PE 一起穿环；闭合、位置及每次采集时状态尚未独立核验 |
| Windows 识别 HackRF One，定时 IQ 接收 | 2026-11-30 已实测归档 | 共十六段 cs8；最新 30 dB 配置下，20 MHz／IF32／VGA32 的 2 s 记录未报告溢出，10 MHz 对照记录有溢出，须逐项检查 |
| 外部衰减变化与突发可见性 | 已观察，原因未完全确定 | 30 dB 新记录中宽带突发明显；与旧 40 dB 记录相隔约 1.5 小时，不能当作受控插损或 SNR 测量 |
| 频谱／瀑布界面观察 | 会话记录导入 | 当时 ANTENNA 仍盖防尘帽，不能据此认定接收到 PLC |
| 分频段频谱、定时 IQ 流程 | 已整理 | 源文件随仓库提供；编译检查见学习日志 |
| 全频段实时频谱／瀑布图 | 已实测并启动 | 分时扫频显示 2–30／2–40 MHz；不能同时捕获整频段同一帧，未解码协议 |
| SLAC 射频接收器复现 | 作者波形已解出 CM_SLAC_MATCH.CNF | EXP-0009，从波形生成 PCAP；不是本机现场成功 |
| 现场 HackRF 射频解码 | EXP-0011：13 条 SLAC、5 类、11 份不同内容 | 全部车辆侧；9 个其他终端候选载荷失败；无完整双向会话或 V2GTP |
| 新原生采集基线 | EXP-0012：120 秒，报告零溢出 | 213 个有效帧头，所选 18 个未加密载荷失败；没有新增 SLAC |
| Windows 高采样率传输改进 | RAW_IO＋32 缓冲、16 MS/s | 8／15 MHz 带宽各 60 秒报告零溢出；20 MS/s 长测仍有溢出；未证明完整连续或解码成功 |
| RAW_IO 新录音射频解码 | EXP-0012：9 条 SLAC、3 类、8 份不同内容 | 仍为同一以太网来源；14 个未加密载荷失败，未确认桩侧应答或 V2GTP |
| 连续采集与 Windows 格式修复 | 20 分钟实测，恢复受 stdout 文本转换影响的 IQ | 原始数据保留；55 次 USB 溢出不能靠格式修复补回；后续已改原生二进制文件输出 |
| 旧 PCAP 解析工具 | 已有离线解析验证 | 与本次 IQ 无同步关系，不作为 RF 解调证据 |
| HomePlug 候选时间结构 | 已完成离线分析 | 15 个所选强突发均有 5.12 µs 相关峰；与 AV 前导时间相符，未确认 Green PHY 或 SLAC |
| 绝对功率标定与完整 PHY 解码 | 待实验 | 现场部分 SLAC 完整负载已验证；PLC SNR、绝对功率和 V2GTP 仍待验证 |
| PSD／条件性 SNR／频偏 | EXP-0013：已完成本轮离线分析 | 指定频带掩码内 4.32–5.45 dB；频偏仍受干扰和方法影响，绝对值未确立 |
| 调谐与强谱线对照 | EXP-0014：14／15 MHz 中心各 1 秒 | 16 MHz 附近占全数字带功率 97.67%／94.15%；来源未明；空闲背景待采 |
| 通信／空闲 PSD 对照 | EXP-0015：补采 14 MHz 中心 1 秒空闲 | 16 MHz 强线仍在；指定掩码平均功率差 0.99 dB；空闲非已验证纯噪声，SNR 留空 |
| 统一掩码与分频带比值 | EXP-0016：相同九事件与相邻背景 | 12 MHz 掩码内 6.70–7.10 dB；小频带背景变化拒绝 11/117；不代表硬件改善 |
| 近似端接接收本底 | EXP-0017：40 dB 衰减器串联、远端开路，1 秒 IQ | 16 MHz 强线与历史空闲接近；13.56 MHz 区域低约 16 dB；来源与实际匹配未确定 |
| 读卡器拔除报告后对照 | EXP-0018：1 秒近似端接 IQ | 16 MHz 强线仍在；13.56 MHz 窄窗小幅变化，原现场链 RFID 影响未排除 |
| 恢复现场链基线 | EXP-0019：12 月 2 日 1 秒 IQ | 16 MHz 强线不再突出；未见明显掩码功率突发，PLC 入链与 RFID 因果待验证 |
| 离线分析示例 | 合成数据 | 用于验证工具，不代表实际 PLC 波形 |
| 分频带信号／背景比 | 新 IQ 已完成有条件估算 | EXP-0008 的 16–24 MHz 约 8.8 dB，22–30 MHz 约 10.6 dB；背景变化的频带拒绝报告，PLC 身份与芯片 SNR 仍未知 |

最新进展见[载荷均衡与软判决对照](experiments/EXP-0012-bidirectional-slac-reception/2026-12-01-payload-equalizer.md)：RAW_IO 新录音独立验证 9 条 SLAC；剩余 14 个未加密载荷的诊断现已暂缓，转入 [PSD／SNR／频偏实验](experiments/EXP-0013-psd-snr-frequency-offset/README.md)。[此前原生基线](experiments/EXP-0012-bidirectional-slac-reception/2026-12-01-baseline.md) 的载荷失败尚未解决。已验证的历史 SLAC 见 [EXP-0011：扩大 SLAC 搜索与方向核对](experiments/EXP-0011-expanded-slac-decoding/README.md)；采集和字节恢复见 [EXP-0010](experiments/EXP-0010-slac-continuous-capture/README.md)。

## 五分钟离线运行

需要 Python 3.11 或以上。离线工具不要求连接 SDR。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m tools.generate_demo
.\.venv\Scripts\python.exe -m tools.analyze_iq data/raw/synthetic_demo.cf32 --metadata data/raw/synthetic_demo.metadata.json --output-dir data/processed/synthetic-demo
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m tools.check_project
```

已有 radioconda 时可直接使用其 Python，无需重复安装 GNU Radio。所有命令从项目根目录执行。

![合成信号离线分析示例](examples/synthetic/analysis.png)

图中只展示已知频率的合成突发和噪声；纵轴未经射频功率标定。

## 接入 GNU Radio

打开 [频谱流程](sdr/gnuradio/homeplug_spectrum.grc) 或 [定时采集流程](sdr/gnuradio/homeplug_capture.grc)。使用 Soapy HackRF Source，默认 20 MS/s、模拟带宽显式设为 20 MHz、RF 放大关闭、IF/VGA 增益为 0。

- 10 MHz 中心频率：理论采样区间 0–20 MHz，初期重点观察 2–18 MHz。
- 22 MHz 中心频率：理论采样区间 12–32 MHz，初期重点观察 14–30 MHz。
- 一台 HackRF 的最高 20 MS/s 不能同时覆盖完整的 2–30 MHz；分时采样不能还原同一帧的全带宽波形。
- 同一时刻只让一个流程占用 HackRF。

详细操作见 [GNU Radio 使用说明](sdr/README.md)。接线前先核对 [测量链路](docs/MEASUREMENT_CHAIN.md)。

## 每次实验如何记录

```powershell
python -m tools.new_experiment --slug protected-subband-capture --title "保护链验证后的首次分频段采集"
```

命令建立带唯一编号的实验目录，并更新索引。实验笔记按“问题 → 参数 → 操作 → 数据 → 分析 → 结论 → 局限”填写。

测量数据只保留在本地 `data/raw/`；默认不提交 IQ。采集后用 `tools.capture_metadata` 创建元数据，再进行离线分析。操作示例与字段定义见 [数据格式](docs/DATA_FORMAT.md)。

## 贡献与许可

欢迎以 Issue 记录学习问题、实验复现和参数勘误。提交结论时注明实测、仿真或引用来源。项目代码和原创文档采用 [MIT License](LICENSE)；外部项目、数据表和标准仅链接引用，版权与许可归原作者。
