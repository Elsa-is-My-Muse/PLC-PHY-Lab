# 实验索引

机器可读索引见 [index.json](index.json)。状态含义：

- `reported_prior_session`：从既有会话导入，没有原始证据附件。
- `planned`：计划，尚未执行。
- `in_progress`：进行中。
- `completed`：已执行，结论与数据索引应完整。
- `inconclusive`：已执行，但证据不足以回答问题。

| 编号 | 实验 | 状态 |
| --- | --- | --- |
| EXP-0001 | [HackRF 枚举与短时接收](EXP-0001-device-check/README.md) | 会话导入 |
| EXP-0002 | [防尘帽状态下观察频谱](EXP-0002-capped-input-spectrum/README.md) | 会话导入 |
| EXP-0003 | [首次带元数据的定时 IQ 归档](EXP-0003-first-archived-iq/README.md) | 已完成 IQ 归档；PLC／SNR 待确认 |
| EXP-0004 | [PLC 通信期间的增益与分频段接收](EXP-0004-active-plc-reception/README.md) | 已采集分析；目标 PLC／SNR 证据不足 |
| EXP-0005 | [移除 10 dB 衰减后的接收与对照](EXP-0005-attenuation-30db-reception/README.md) | 宽带突发可见；PLC 身份、SNR 与因果关系待确认 |
| EXP-0006 | [突发重复结构与条件性功率估算](EXP-0006-preamble-and-burst-power/README.md) | 已完成离线分析；有 5.12 µs 候选特征，约 8.3 dB 条件性比值；未解码 |
| EXP-0007 | [全频段实时扫频显示](EXP-0007-live-fullband-sweep/README.md) | 已实测并启动；分时全景，未解码 |
| EXP-0008 | [HackRF 新 IQ 的 PSD 与条件性 SNR 复测](EXP-0008-hackrf-psd-snr-recheck/README.md) | 五段新 IQ；约 8.8／10.6 dB 条件性比值；低频过载后重采；未解码 |
| EXP-0009 | [波形接收器复现与现场帧控制解码](EXP-0009-rf-phy-decoder-replay/README.md) | 作者波形解出 SLAC；现场三段 IQ 头 CRC 通过，载荷仍失败 |
| EXP-0010 | [现场 SLAC 射频解码与采集修复](EXP-0010-slac-continuous-capture/README.md) | 三类 SLAC；修复 Windows 字节展开并完成独立复核 |
| EXP-0011 | [扩大 SLAC 搜索与方向核对](EXP-0011-expanded-slac-decoding/README.md) | 13 条车辆侧 SLAC、5 类、11 份内容；9 个其他终端候选载荷失败 |
| EXP-0012 | [无端点日志的双向接收对照](EXP-0012-bidirectional-slac-reception/README.md) | 最新保留录制验证 9 条 SLAC；双向与 V2GTP 证据不足；按用户要求暂缓 |
| EXP-0013 | [PSD、条件性 SNR 与频偏测量](EXP-0013-psd-snr-frequency-offset/README.md) | 7–21 MHz 指定掩码内比值 4.32–5.45 dB；原始 PSD 已出图；频偏仍受谱线与方法影响 |
| EXP-0014 | [PLC 通信期间的调谐与强谱线对照](EXP-0014-psd-tuning-controls/README.md) | 两段 1 秒新 IQ；16 MHz 保留 RF 位置、中心尖峰随调谐移动；后续空闲对照见 EXP-0015 |
| EXP-0015 | [空闲背景与通信状态的 PSD 对照](EXP-0015-idle-background-psd/README.md) | 新增 1 秒空闲 IQ；16 MHz 强线仍在；指定掩码均值功率差 0.99 dB，SNR 仍未确立 |
| EXP-0016 | [统一掩码与逐频带信号背景测量](EXP-0016-common-mask-event-bands/README.md) | 同九事件，12 MHz 掩码内 6.70–7.10 dB；117 个小频带组合中 11 个因背景变化拒绝；没有新增 IQ |
| EXP-0017 | [近似端接与现场背景 PSD 对照](EXP-0017-pad-receiver-background/README.md) | 1 秒新 IQ；16 MHz 强线基本不变、13.56 MHz 区域低约 16 dB；临时端接匹配未测，来源与标定未完成 |
| EXP-0018 | [读卡器拔除后的近似端接 PSD](EXP-0018-reader-unplugged-pad/README.md) | 1 秒新 IQ；16 MHz 强线仍在，13.56 MHz 窄窗低 0.389 dB；原现场链 RFID 因果未确立 |
| EXP-0019 | [恢复现场链后的读卡器断开状态 PSD](EXP-0019-restored-field-reader-unplugged/README.md) | 跨日 1 秒基线；16 MHz 不再突出，未见明显功率突发；有效 PLC 和 RFID 因果未确立 |
| EXP-0020 | [短时功率与未归因谱线](EXP-0020-fine-time-field-diagnostics/README.md) | 无新 IQ；128 µs 下掩码功率最大抬升 0.614 dB；移动窄谱线不能作为 PLC 频偏；RFID 保持不供电 |
| EXP-0021 | [RFID 断电状态下三秒接收检查](EXP-0021-reader-off-three-second-capture/README.md) | 新增 96 MB；零报告溢出／零触轨；未见明确宽带突发，当前 SNR／CFO 留空；9 份 IQ 共 4.368 GB |
| EXP-0022 | [启动后的宽带突发、PSD 与局部背景](EXP-0022-startup-bursts-psd-background/README.md) | 新增 96 MB；宽带突发最大抬升 7.472 dB，示例条件性比值 5.608 dB；PLC 身份与 CFO 待验证，16 MHz 强线仍在 |
| EXP-0023 | [多突发背景、分频带功率与重复结构](EXP-0023-multi-burst-background-repetition/README.md) | 无新 IQ；10 样本条件性比值 4.757–5.651 dB，129/130 小带通过背景筛选；前导匹配明显，三陷波 CFO 仅 3/10 通过诊断 |
| EXP-0024 | [PLC 停止后的同接线背景对照](EXP-0024-stopped-plc-background-control/README.md) | 新增两份共 192 MB；I 有溢出而排除，J 零报告溢出但仍有 71 个前导特征短区间；约 40 ms 间隔，不能当作纯噪声 |
| EXP-0025 | [三秒 PSD、条件信噪比与频偏检查](EXP-0025-current-psd-snr-offset/README.md) | 新增 96 MB；十窗口条件比值 4.936–5.465 dB，中位 5.128 dB；频偏未通过交叉检查；新增快照测量入口 |
| EXP-0026 | [历史三秒波形的条件信号背景比与相对频偏复核](EXP-0026-relative-offset-sinr/README.md) | 离线复算；1,154 个窗口中位 5.17 dB，1,066 个频偏候选中位 +279 Hz（相对 HackRF，14 MHz 参考）；没有设备绝对频偏或芯片 SNR |

建立新实验：`python -m tools.new_experiment --slug your-test --title "实验标题"`。新目录与 JSON 索引会自动建立；上表为建库时的精选入口，后续记录以 JSON 索引和各实验目录为准。
