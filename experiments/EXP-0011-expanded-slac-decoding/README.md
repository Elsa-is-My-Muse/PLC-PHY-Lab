# EXP-0011：扩大 SLAC 搜索并核对接收方向

> 2026-12-01 数据保留更新：用户确认清理旧整段 IQ；现保留第 54–66 秒的 240 MB 波形，覆盖此前 13 条 SLAC 和旧独立报告中的全部候选位置。日志、PCAP 和分析结果仍在，原整文件哈希复核及窗口外分析不再可执行。片段偏移映射见[存储与清理](../../docs/STORAGE_AND_CLEANUP.md)。

- 实验日期：2026-11-30（本地时区 UTC+8）。
- 状态：`completed` 表示本次有限范围实验完成，完整双向 SLAC 和 V2GTP 解码仍未完成。
- 输入：EXP-0010 修复并验证字节恢复的本地 HackRF IQ；本轮没有重新采集。

## 已验证的结果

最终固定 24 个候选回放得到 **13 条 SLAC 记录、5 种消息、11 份不同 SLAC Ethernet 内容**。另有一条 CC_ASSOC.REQ 和一条 CM_ENCRYPTED_PAYLOAD.IND，导出 PCAP 共 15 条、13 份不同 Ethernet 内容。帧头 CRC-24、载荷 CRC-32 和 TShark 独立复核通过；15 个载荷各做 4,160 次单比特翻转，合计 62,400 次均被 CRC 拒绝，见 [复核证据](evidence/verification.json)。全部 70 项自动测试、38 份 Markdown 文档与 11 条实验索引检查通过。

| 消息 | 不同波形位置的记录数 | 不同内容数 |
| --- | ---: | ---: |
| CM_SLAC_PARM.REQ | 1 | 1 |
| CM_START_ATTEN_CHAR.IND | 3 | 1 |
| CM_MNBC_SOUND.IND | 7 | 7 |
| CM_ATTEN_CHAR.RSP | 1 | 1 |
| CM_SLAC_MATCH.REQ | 1 | 1 |
| **SLAC 合计** | **13** | **11** |

三个 START_ATTEN_CHAR 内容相同但位于不同波形位置，应保留为三条记录。去重同时要求内容相同且前导位置相差不超过 10 µs；不能只按内容去重。早期三轮结果合并曾得到 27 次有效管理帧解码，去掉 12 次重叠解码后同样为 15 条，见 [历史合并审计](evidence/merge-audit.json)。历史文件保留当时的代码哈希；本次最终证据见 [report.json](evidence/report.json)。

## 为什么目前只有车辆侧 SLAC

本地比较 Ethernet 地址与已解码 MATCH.REQ 内嵌 PEV／EVSE 地址：请求的源地址等于 PEV 地址、目的地址等于 EVSE 地址；其余 12 条 SLAC 与该请求同源。因此，**13 条已验证 SLAC 都来自车辆侧**，其中 PARM.REQ 发往广播，其余 12 条发往该 EVSE 地址。角色依据来自报文自身，尚无同步端点日志独立确认物理设备身份。公开报告只保留比较结果，不发布地址值。

| 帧头源终端标识 STEI | 所选候选数 | 有效载荷 | 载荷 CRC 失败 | 导出的 SLAC |
| --- | ---: | ---: | ---: | ---: |
| 0 | 14 | 14 | 0 | 13 |
| 1 | 9 | 0 | 9 | 0 |
| 2 | 1 | 1 | 0 | 0 |

9 个失败候选都有通过 CRC 的帧头，均为 STEI=1、未加密 SOF、标准 ROBO，含 19 个载荷符号。它们证明另一组终端标识的信号进入了接收器，但不足以确定各自的消息类型，也不能单靠 STEI 将其物理身份判为充电桩。两条非 SLAC 管理消息的源地址也不能据此认定为 EVSE。

13 条车辆侧 SLAC 的前导归一化相关峰中位数约 0.722；9 个失败候选约 0.428。逐帧 QPSK 相位一致性中位数分别约 0.504 和 0.424。这些是本算法的质量指标，**不是 SNR 或经过标定的射频功率**。指标差异与另一组信号难解一致，但不能单独确定原因。

这份 IQ 的采集配置是 10 MS/s、中心 14 MHz、模拟带宽 8 MHz（名义通带约 10–18 MHz），只覆盖部分 PLC 频段。夹环处两端信号的接收质量差异，以及剩余同步、信道估计和软判决误差，都是待区分的因素。没有对照实验能把原因归结为 VAT-30A+、限幅器或耦合器。用户硬件为 **MICU300A-S，不是 -S-LF**；整根电缆穿环，VAT-10A+ 已移除，VAT-30A+ 和 VLM-33W-2W-S+ 保留。

仍缺 CM_SLAC_PARM.CNF、CM_ATTEN_CHAR.IND、CM_SLAC_MATCH.CNF；无有效 NMK／NEK，尚未从本机 IQ 恢复 V2GTP。9 个失败候选的帧头明确标为未加密，载荷失败不能归因于缺少密钥。

## 本次解码改动

1. 使用原采样率下的复数前导模板相关检测，补充能量门限可能忽略的候选。
2. 将前导同步限制在候选附近 ±8 µs，使用相关幅度，避免窗口反复锁到后方更强的同一帧；继续严格验证 CRC。
3. 保留 FC 循环前缀频偏校正，加入逐载荷符号的盲 QPSK 公共相位跟踪。没有向解码器提供期望的消息比特。
4. 跨分段读取窗口并核验源文件哈希；按波形位置和内容去重，分别统计记录数和不同内容数。
5. 在解码输出保存 STEI／DTEI，在报告中重新核验所有有效帧头（包括载荷失败者），并在内存中比较地址后导出方向标签。
6. 周期性摘要标为 `run_complete=false`，关闭输出文件后才原子写入完成摘要。报告拒绝未完成或缺少完成标记的旧摘要，且在创建输出目录前检查；达到明确时限的已结束运行单独标注，不能当作搜索穷尽。

相位算法假设对角 QPSK，初始残余相位在 ±π/4 内，相邻符号相位漂移小于 π/4。越过假设范围可能选错象限。CRC 是最终接受条件，不能因看起来像某类消息而放宽。

## 搜索范围和负结果

只扩搜已保存样本的 **55–65 秒**。相关阈值 0.20 得到 894 个候选，全部进行帧头检查：

| 分类 | 候选数 |
| --- | ---: |
| 帧头 CRC 失败 | 153 |
| 有效但非 SOF | 431 |
| 有效加密 SOF，跳过 SLAC 载荷搜索 | 286 |
| 有效未加密 SOF | 24 |
| 其中最终有效管理载荷 | 15 |
| 其中最终载荷 CRC 失败 | 9 |

这是候选窗口统计，**不是实际发射总数或丢包率**。额外降低门限得到 142 个新位置，其帧头全部未通过。本轮没有穷尽整份约 20 分钟的录制，也没有证明其他参数、频带或接收算法不能再恢复报文。

多符号 CP 频偏细化、保留符号尾部、缩窄擦除频带和频偏偏移试探均未增加最终独立报文。对剩余 9 个候选额外组合相位跟踪与擦除频带、保留符号尾部，仍未恢复载荷。所有尝试及负结果见 [search-runs.json](evidence/search-runs.json)。

图由 `python experiments/EXP-0011-expanded-slac-decoding/plot.py` 从公开报告重建。

![保存样本位置上的已验证管理帧与载荷失败候选](evidence/slac-timeline.png)

横轴是保存样本索引换算的时间，不是精确射频时刻。原始采集报告过 55 次 USB 溢出，样本时间连续性未验证；PCAP 时间戳置零，以 CSV 单独保存样本位置。

## 复现方法

使用项目 Python 依赖、固定版本接收器 `.cache/hpgp-emis-rx` 和本机 TShark。原始 IQ 不公开，需要使用自己的已归档输入；所有输出目录必须尚不存在。

```powershell
python -m tools.find_slac_candidates --session <recovered-session> --output <new-candidates.json> --start-seconds 55 --stop-seconds 65
python -m tools.decode_slac_stream --session <recovered-session> --output-dir <new-header-output> --candidates-json <new-candidates.json> --cpo-mode fc-cp --preamble-radius-us 8 --header-only --max-segments 14 --per-segment 2000 --seconds-limit 300 --pre-ms 0.08 --post-ms 1.5
python -m tools.decode_slac_stream --session <recovered-session> --output-dir <new-payload-output> --candidates-json experiments/EXP-0011-expanded-slac-decoding/evidence/replay-candidates.json --cpo-mode fc-cp --preamble-radius-us 8 --qpsk-phase-track --max-segments 14 --per-segment 1000 --seconds-limit 180 --pre-ms 0.08 --post-ms 1.5
python -m tools.report_slac_search --decode-dirs <new-payload-output> --session <recovered-session> --output-dir <new-report-output> --tshark <tshark.exe>
python experiments/EXP-0010-slac-continuous-capture/verify.py --decode-dir <new-payload-output> --session <recovered-session> --tshark <tshark.exe> --output <new-verification.json>
```

必须等待解码进程退出成功，再生成报告。固定候选清单用于重放本实验的 24 个位置；新采集应先重新检测和筛选，不能直接套用这些样本索引。

本地最终文件为 `data/processed/slac-direction-release-report-20261130/deduplicated-management.local.pcap`、`packet-sample-index.csv` 和 `report.json`。公开代码、脱敏统计、样本索引、输入与代码哈希；IQ、解码比特、完整报文、地址和密钥留在本地。

## 下一步学习和实验

- 针对 STEI=1 的 9 个已定位候选比较频偏、采样时钟偏移、逐子载波信道估计及软判决；每次只改变一个因素，以独立 CRC 验收。
- 下次台架实验同步保存车辆／桩侧通信日志，建立已知消息与射频位置的对应关系，再比较接收频带和夹环位置；当前不将失败候选直接命名为缺失应答。
- 检查高采样率 USB 连续记录能力；扩大带宽后重新测量，不能通过升采样创造未采到的频带。
- 完整 MAC 重组与适用密钥满足后，再核验 IPv6、TCP、V2GTP；TLS 和 EXI 条件另行记录。
