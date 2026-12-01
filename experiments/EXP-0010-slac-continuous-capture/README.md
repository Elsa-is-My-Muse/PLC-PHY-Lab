# EXP-0010：连续射频采集、Windows IQ 格式修复与现场 SLAC 解码

> 2026-12-01 数据保留更新：用户确认清理旧整段 IQ；现保留第 54–66 秒的 240 MB 波形，覆盖此前 13 条 SLAC 和旧独立报告中的全部候选位置。日志、PCAP 和分析结果仍在，原整文件哈希复核及窗口外分析不再可执行。片段偏移映射见[存储与清理](../../docs/STORAGE_AND_CLEANUP.md)。

- 状态：`completed`（本轮采集、格式修复和现场 SLAC 复现完成；V2GTP 尚未解出）
- 实际执行日期：2026-11-30，时间为北京时间 UTC+8。
- 数据来源：用户自己的充电设备，HackRF 实际接收 IQ；不使用旧 PCAP 作为输入。

## 已验证的结果

从本次现场射频恢复出 **CM_SLAC_PARM.REQ、CM_MNBC_SOUND.IND、CM_SLAC_MATCH.REQ**。固定的 18 个候选窗中，5 个窗通过帧控制 CRC-24 与 PHY 负载 CRC-32，其中两个窗重复解到同一条消息，得到 **4 份不同的 Ethernet 内容**。不能把候选窗数当作空口报文数量。

| 消息 | MMTYPE | 本次意义 |
| --- | --- | --- |
| CM_SLAC_PARM.REQ | 0x6064 | SLAC 参数请求 |
| CM_MNBC_SOUND.IND | 0x6076 | SLAC sounding 管理消息 |
| CM_SLAC_MATCH.REQ | 0x607c | SLAC 匹配请求 |

每个接受的 PHY 负载由独立整数 CRC 实现复核；逐个翻转全部 4,160 位都被拒绝。按 MAC 长度截取 Ethernet，去掉 PHY 填充与 MAC ICV 后，Wireshark/TShark 独立识别上述消息，没有 malformed 标志。原始 IQ、完整解码日志、位流和 PCAP 留在本地；公开散列、报文类型和验证结果。

另一次模板候选搜索还解出 `CM_ENCRYPTED_PAYLOAD`（0x6006），但未取得有效 NMK／NEK。**当前没有现场 V2GTP 明文解码结果。** 未解出的响应不等于线路上没有发送。

## 硬件与接收设置

| 参数 | 实际值 |
| --- | --- |
| 耦合器 | MICU300A-S；明确不是 -S-LF |
| 保护与衰减 | VLM-33W-2W-S+；VAT-30A+；VAT-10A+ 已取下 |
| 穿环方式 | 用户报告整根充电电缆含 CP、PE 一起穿环；本轮未修改 |
| 接收 | HackRF，14 MHz 中心，10 MS/s，8 MHz 模拟带宽 |
| 增益 | IF32／VGA32；RF amp 与端口供电关闭 |
| 初始连续采集 | 2026-11-30 17:14:36 左右启动；17:34:41 结束 |
| 存储 | 本机 D 盘，OneDrive 之外；原始 24,000,000,000 字节保留 |
| 用户事件 | 收到“可以了”时记录主机时间；没有同步 CP 或协议时间戳 |

整个电缆穿环观测的是净电流所产生的耦合信号，不能直接等同 PLC 芯片差模输入。全程接收，没有 SDR 发射、主动发包或接线操作。

## 首先排除采集软件错误

初始持续录制经 `hackrf_transfer -r -` 将 stdout 交给 Python。实际 Windows 版本对 stdout 做了文本换行转换：原始字节 0x0A 被展开成 0x0D 0x0A。IQ 因插入字节发生 I/Q 错位。之前新记录 288 个能量候选与 61 个重复结构候选均没有有效帧头，不能据此判断没有 PLC。

诊断证据：前 5 MB 新管道数据中 2,536 个 LF 全部属于 CRLF，零个裸 LF；旧的有效二进制 IQ 同样长度有 3,166 个裸 LF。官方 `hackrf_transfer.c` 的普通文件路径使用 `fopen(..., "wb")`，stdout 路径直接使用 stdout；本机二进制文件实测也证实修正有效。

使用 [恢复工具](../../tools/recover_text_iq.py) 在新目录执行有状态 CRLF 逆变换，跨块保留末尾 CR，并逐块执行正向往返校验；核对全部源文件 SHA-256。正常二进制数据不允许套用此转换。保留原始文件，恢复文件不覆盖源文件。

| 恢复指标 | 结果 |
| --- | --- |
| 原记录字节 | 24,000,000,000 |
| 移除插入的 CR | 12,250,585 |
| 恢复字节 | 23,987,749,415 |
| 完整复样本时长 | 1,199.3874707 秒，末尾另有 1 个不完整复样本字节 |
| 原始接收日志溢出 | 55 次，最长 4,059,168 字节 |
| 连续性 | 未证明，恢复字节格式不能补回 USB 丢失样本 |

初期在未还原 IQ 上观察到的窄带峰不能继续作为真实干扰证据，该判断已撤回。

原始 status.json 中按字节数换算的 1,200 秒及 cs8 标签，在查明格式问题前生成，不能作为正确的 RF 样本时标。前 120 秒粗筛在恢复后得到 364 个有效帧头候选（384 个窗），说明格式错误是首轮失败的重要原因。

[录制工具](../../tools/record_stream.py) 已改为有时间、容量、STOP 控制的原生二进制文件输出。修复后 10 MS/s、6 秒实测 120 MB，返回码 0、报告溢出 0；16 个所选窗均有有效帧头。20 MS/s、10 秒测试虽然写满 400 MB，却报告 1,104 次溢出，不能称为无丢样采集。因此仍以已验证的 10 MS/s 配置继续分析。

## 负载解码修正

仅修复字节排列还不够：上游默认频偏状态和逐符号残差处理，在本次未加密 SOF 上仍然负载 CRC 失败。直接套用前导频偏或把带外软信息归零，也没有在这组候选上恢复有效负载。

新增可选 `--cpo-mode fc-cp`：用帧控制 OFDM 符号的循环前缀及对应尾部估计公共频偏，对整段候选统一校正，然后在这一模式下关闭上游重复施加的前导平滑与负载残差频偏校正。CRC 条件没有放宽。相同现场候选由此解出真实 SLAC。

这是对当前样本有效的接收算法变体，不是全频带、所有设备或任意噪声条件下的通用解码保证。候选窗仍可能覆盖多个相邻帧。固定窗回放、不同裁剪和候选搜索结果必须分别保存，避免把重复成功算作新报文。

## 本机复现

解码器仍固定 `rbaker/hpgp-emis-rx` 的提交 `bb808003ed110eb63ddc5a9695dd117604ff811f`。依赖获取见 [接收器阅读笔记](../../docs/reading/HPGP_SDR_RECEIVER.md)。以下从仓库根目录执行，路径换为本机对应位置。已有输出目录不会覆盖。

```powershell
python -m tools.record_stream --hackrf-transfer <hackrf_transfer.exe> --output-dir <new-capture-directory> --seconds 1200 --sample-rate 10000000 --center-hz 14000000 --bandwidth 8000000 --if-gain 32 --vga-gain 32

# 仅适用于已经确认受 Windows stdout 文本展开影响的旧记录。
python -m tools.recover_text_iq --source <affected-segment-directory> --output-dir <new-restored-directory> --confirmed-text-stdout

python -m tools.decode_slac_stream --session <restored-directory> --output-dir <new-decode-directory> --candidates-json experiments/EXP-0010-slac-continuous-capture/evidence/replay-candidates.json --cpo-mode fc-cp --max-segments 13 --per-segment 30 --seconds-limit 120

python experiments/EXP-0010-slac-continuous-capture/verify.py --decode-dir <decode-directory> --session <restored-directory> --tshark <tshark.exe> --output <verification.json>
```

录制工具的默认硬件参数来自此台实验设备；其他输入电平需独立配置。录制期间创建输出目录下的 `STOP` 文件可停止所属接收进程。单个原生文件在结束后哈希；不是实时轮换。完整数据默认不进 Git。

`validated-management.local.pcap` 是从通过校验的本次 RF 位流新生成的、按 MAC 长度截取的报文。时间戳置零，因为没有可靠的精确 RF 到达时刻。上游的 `decoded-from-waveforms.pcap` 可能带 PHY 填充及解码处理时间，不能替代这个经过长度复核的文件。

## 密钥层次与当前边界

- NID 是网络标识，不是解密密钥。
- NMK 是网络成员密钥；若从 `CM_SLAC_MATCH.CNF` 正确取得，可用于相关密钥分发消息。
- NEK 用于普通 PLC 加密负载。拥有 NID／NMK 不会修复 PHY 误码。
- 这里 PHY 负载 CRC 的核验在 MAC 解密之前。本次未加密 SLAC 也无需 NMK／NEK 即可验证。
- 有效的 PLC 帧之后仍需 MAC／IPv6／TCP 或 UDP 重组；若会话使用 TLS，PLC 密钥不能替代 TLS 会话材料。
- 早先 EXP-0009 两个有效 SOF 头的 EKS 为 6，支持“加密 SOF”判断，不能仅凭这个字段断言负载是 V2GTP。

下一步优先改善响应方向的同步与负载恢复，找到有效匹配确认和后续 NEK 分发，再推进 V2GTP；与此同时排查本机高采样率 USB 溢出。无需把本次尚未解出的帧解释成没有通信。

## 可公开证据

- [采集、恢复及各轮候选结果](evidence/summary.json)
- [独立 CRC、位翻转与 TShark 验证](evidence/verification.json)
- [固定回放候选](evidence/replay-candidates.json)
- [第一手来源](sources.json)

![恢复后的候选帧头时序](evidence/header-timeline.png)

图只显示最初两个候选选择过程的帧头结果，横轴是恢复后的样本偏移，非精确主机时刻；后续频偏修正的完整负载结果见上文及 verification.json。
