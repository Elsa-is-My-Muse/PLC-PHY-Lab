# IQ 存储与定期清理

## 当前保留的波形

2026-12-01 清理后保留 4.08 GB，随后增加 A／B／C／D／E／F 六份各 32 MB 的短录制。2026-12-02 新增 G／H／I／J 四份三秒、各 96 MB。只读清单现为 **12 个 IQ 文件，合计 4.656 GB**，D 盘当时可用约 **67.71 GiB**；空间为当时快照。本轮新增 I／J 共 192 MB，没有删除。根目录仍为 `D:/PLC-PHY-Lab-Captures/`，下表文件名均为 `stream.cs8`：

| 会话目录 | IQ 大小 | 保留用途 |
| --- | ---: | --- |
| `slac-rawio16-bw15-20261201-114600` | 3.84 GB | 完整 120 秒、16 MS/s 录制；九条已验证 SLAC 及剩余 14 个未解载荷候选 |
| `slac-key-window-20261130-54s-66s` | 240 MB | 旧恢复录制第 54–66 秒、10 MS/s 的精确字节片段；覆盖此前 13 条 SLAC 和旧独立报告中的全部候选位置 |
| `psd-tuning-A-14mhz-20261201-162617` | 32 MB | 通信期间 14 MHz 中心 1 秒，调谐与强谱线对照 |
| `psd-tuning-B-15mhz-20261201-162617` | 32 MB | 通信期间 15 MHz 中心 1 秒，调谐与强谱线对照 |
| `psd-idle-C-14mhz-20261201-170231` | 32 MB | 用户报告 PLC 空闲、功率模块停机，14 MHz 中心 1 秒，与 A 的 PSD／功率对照 |
| `psd-pad-D-14mhz-20261201-183123` | 32 MB | 40 dB 衰减器串联、远端开路的近似端接背景；16 MHz 强线仍在 |
| `psd-rfid-unplugged-E-14mhz-20261201-185522` | 32 MB | 用户报告拔掉读卡器后的近似端接背景；16 MHz 仍在，13.56 MHz 窄窗小幅变化 |
| `psd-field-reader-unplugged-F-14mhz-20261202-151525` | 32 MB | 用户报告恢复现场链／通信后基线；16 MHz 不再突出，有效 PLC 及 RFID 因果待验证 |
| `psd-reader-off-G-14mhz-20261202-160750` | 96 MB | 用户准备完成后的三秒接收；零报告溢出／零触轨，尚未确认可测 SNR 的 PLC 突发 |
| `psd-started-H-14mhz-20261202-164219` | 96 MB | 用户报告启动后的三秒接收；反复宽带突发，示例条件性比值 5.608 dB；8 个极限码位于分析区间外 |
| `psd-stopped-I-14mhz-20261202-174338` | 96 MB | 用户报告停止后的首次三秒记录；退出汇总有 1 次溢出，仅保留审计，不参与 RF 对照 |
| `psd-stopped-J-repeat-14mhz-20261202-174458` | 96 MB | 一次重录；零报告溢出，仍有 71 个前导特征短能量区间；不能标为纯噪声 |

九条已解报文在第一目录的 `analysis/equalizer-20261201-1359/verification/deduplicated-management.local.pcap`。相邻 `packet-sample-index.csv` 给出文件内样本位置；PCAP 时间戳为零，不作为实际射频时间。

旧片段自身的样本零点对应原恢复录制的第 540,000,000 个样本：**原始样本位置 = 片段位置 + 540,000,000**。片段目录内的 `session.json`、`excerpt-verification.local.json`、`retained-events.local.json` 记录映射、来源与哈希。清理前已复核相关完整源段哈希、拼接范围哈希，并核对旧成功事件周围样本；这次提取没有重新运行解码器。旧候选清单的文件名和偏移需转换后才能用于片段，不能直接套用原整段路径。

两份通信 IQ 的哈希、PSD 与运行库参数见 [EXP-0014](../experiments/EXP-0014-psd-tuning-controls/README.md)；新空闲 C 及通信／空闲对照见 [EXP-0015](../experiments/EXP-0015-idle-background-psd/README.md)。近似端接 D 的哈希、临时接线及与 A／C 比较见 [EXP-0017](../experiments/EXP-0017-pad-receiver-background/README.md)。读卡器拔除报告后的 E 见 [EXP-0018](../experiments/EXP-0018-reader-unplugged-pad/README.md)。恢复现场链后的 F 见 [EXP-0019](../experiments/EXP-0019-restored-field-reader-unplugged/README.md)，三秒 G 的哈希、接收参数与 PSD 见 [EXP-0021](../experiments/EXP-0021-reader-off-three-second-capture/README.md)。启动后的 H 见 [EXP-0022](../experiments/EXP-0022-startup-bursts-psd-background/README.md)。录制均已结束，不自动持续采集。

此前 [EXP-0023](../experiments/EXP-0023-multi-burst-background-repetition/README.md) 仅复用 H／G 做多突发测量，新增 IQ 0 字节；没有新录制或删除。该轮保持十份／4.464 GB，未包含随后 I／J。

本轮 [EXP-0024](../experiments/EXP-0024-stopped-plc-background-control/README.md) 新增 I／J、共 192 MB；两次限时采集均已停止，不再自动重试。原始 IQ 保留在本地，未上传，现为十二份／4.656 GB。

## 已执行的清理

用户明确确认保留上述两份波形、删除其余旧 IQ。实际删除 **29 个旧会话中的 533 个 `.cs8` 文件，共 68,960,605,615 字节（68.96 GB）**；只删除精确清单中的文件，没有删除目录。原先约 72.80 GB 的 IQ，在额外保存 0.24 GB 片段后减至 4.08 GB，净减少约 68.72 GB。

- 删除前复算全部 533 个目标文件 SHA256，其中 532 个与历史哈希一致；一个早期直接采集文件没有原哈希，本次在删除前记录实际哈希。
- 核对目标绝对路径、文件大小、修改时间、非链接属性及使用情况；未发现录制或解码进程使用目标。
- 两份保留 IQ 在删除前后均通过 SHA256 检查；删除前再次从旧文件指定范围计算片段哈希，确认一致。
- 其余 17,335 个文件（含两份保留 IQ）的大小及修改时间未变。日志、JSON 元数据、PCAP、解调比特和分析结果保留。
- 清理结束时 D 盘可用 **86.65 GiB**；这是当时快照。C 盘项目的 `data/raw`、缓存和构建文件未纳入此次清理。

[公开清理摘要](../experiments/EXP-0012-bidirectional-slac-reception/evidence/20261201-iq-cleanup.json)提供数量、哈希和保留范围。完整本地审计在 `D:/PLC-PHY-Lab-Captures/cleanup-audit-20261201-1446/`：

- `approved-plan.local.json`：用户确认的精确文件清单。
- `preflight.local.json`：删除前逐文件哈希与保留文件检查。
- `deletion-ledger.local.jsonl`：每个目标的删除意图与完成记录。
- `cleanup-result.local.json`：实际结果与磁盘空间。

旧源 `slac-session-20261130_171435`、完整恢复版、部分恢复副本、旧基线与传输测试目录仍存在，但其原 IQ 已删除。**旧录制保留窗口之外的波形不能再分析，也不能仅凭关键片段重算旧整文件哈希或重新执行全段格式恢复。** 历史实验记录中的“原 IQ 已保留”和磁盘空间是当时状态，以本节清理记录为准。保留的 PCAP 不等于原始波形备份。

## 新录制的大小与位置

限时接收默认写入 `D:/PLC-PHY-Lab-Captures/<会话目录>/stream.cs8`；旧分段格式为 `segment-*.cs8`。分析输出放在会话下的 `analysis/`，公开的脱敏证据在项目的 `experiments/`。

`cs8` 每个复数样本占两个字节（I、Q 各一个有符号 8 位整数）。16 MS/s 下：

| 时间 | IQ 大小（十进制 GB） |
| --- | ---: |
| 1 秒 | 0.032 |
| 30 秒 | 0.96 |
| 60 秒 | 1.92 |
| 120 秒 | 3.84 |
| 10 分钟 | 19.2 |

接收器默认保留 20 GiB 可用空间，有时限和无数据看门狗，不自动删除旧文件。另一轮完整 120 秒至少需要约 23.58 GiB 可用空间，另加分析和其他写入的余量。没有必要时不生成完整 `cf32` 副本（每复数样本八字节）。

## 只读清单与后续清理

在项目根目录运行：

```powershell
python -m tools.capture_storage --root D:/PLC-PHY-Lab-Captures
python -m tools.capture_storage --root D:/PLC-PHY-Lab-Captures --output-json data/processed/storage-new.json
```

输出 JSON 必须使用新文件名。该工具只读统计，不删除、移动或压缩数据，跳过链接和重解析点。状态文件可能过时；目录还在或 `closed_reported` 均不表示其原始 IQ 仍在，需看实际 IQ 文件数和字节数。

后续先确定要保留的波形和复现范围，再核对路径、大小、哈希与文件使用情况。保存关键片段时记录原始偏移及来源，核验后才能删除源数据。保留日志和参数，只对明确选择的 IQ 文件执行清理；每次记录实际删了哪些文件、哪些复验能力不再保留。本次用户确认不等于授权自动删除以后新增的录制。

**GitHub 不备份原始 IQ、私有 PCAP 或密钥。哈希用于核验，不能恢复已删除的数据。**
