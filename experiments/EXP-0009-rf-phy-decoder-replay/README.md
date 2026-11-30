# EXP-0009：射频波形接收器复现与现场帧控制解码

- 记录／执行日期：2026-11-30（UTC+08:00）
- 状态：`completed`，指以下有界离线实验完成；**不代表现场 SLAC／V2GTP 解码完成**。
- 设备：沿用 EXP-0008 的 HackRF One、MICU300A-S、VLM-33W-2W-S+、VAT-30A+。没有改接线或启动新采集，实时扫频保留运行。

## 问题与结论

**可以从射频采样波形解码 HomePlug Green PHY，并进一步恢复 SLAC；已有可复现的开源实现。** 本次找到并复现了 [rbaker/hpgp-emis-rx](https://gitlab.com/rbaker/hpgp-emis-rx)，属于 Baker 与 Martinovic 的 USENIX Security 2019 论文 [Losing the Car Keys: Wireless PHY-Layer Insecurity in EV Charging](https://www.usenix.org/conference/usenixsecurity19/presentation/baker) 配套代码。之前“尚未找到经过验证的 RF 接收实现”的检索结论在此更新；`gr-plc` 不能互通的限制不能推广到所有公开项目。

| 输入及来源 | 帧控制 CRC-24 | 载荷 CRC-32／接受结果 | 输出 |
| --- | --- | --- | --- |
| 作者两段原始波形，按其 `receive.py` 顺序处理 | 两段均通过 | 两段均通过 | 一条 122 字节 Ethernet／HomePlug 管理帧，`0x607d`，即 `CM_SLAC_MATCH.CNF` |
| 作者 SLAC 波形，数字滤波后模拟 15 MHz 中心、20 MS/s、18 MHz 名义滤波带宽，再恢复采样表示 | 通过，独立复算通过 | 通过 | 生成的 Ethernet 帧字节与原始顺序回放结果完全相同 |
| 现场 IQ：中心 20 MHz、10 MS/s、8 MHz 模拟带宽 | 通过，独立复算通过 | 未通过 | Beacon 类帧控制，未导出 MAC 帧 |
| 现场 IQ：中心 14 MHz、10 MS/s、8 MHz 模拟带宽 | 通过，独立复算通过 | 未通过 | SOF 类帧控制，未导出 MAC 帧 |
| 现场 IQ：中心 26 MHz、10 MS/s、8 MHz 模拟带宽 | 通过，独立复算通过 | 未通过 | SOF 类帧控制，未导出 MAC 帧 |
| 三段固定种子的复高斯噪声对照 | 均未通过 | 均不接受 | 不导出 MAC 帧 |

上述 PCAP **由波形解调生成**，未将电脑已有 `charging_session.pcap` 或 `v2g.pcap` 作为输入。作者样本、人工缩窄样本和现场 IQ 分别标注来源。

现场结果比单纯的 5.12 µs 重复相关更进一步：三段记录包含通过校验的 HomePlug 家族物理层头。但头部不能识别 SLAC 管理消息类型，也不证明完整会话、发送设备身份或全部录制事件均为 PLC。现场仍是 `local_slac_decoded_from_rf: false`、`local_v2gtp_decoded_from_rf: false`。

## 接收器版本与复现

固定版本：`bb808003ed110eb63ddc5a9695dd117604ff811f`，提交时间 2022-01-27；访问和本机执行日期 2026-11-30。上游 MIT 许可，代码仅放入忽略的 `.cache/`，本仓库提供自己的运行与证据汇总脚本，不重新发布上游波形或完整接收代码。

```powershell
git clone https://gitlab.com/rbaker/hpgp-emis-rx.git .cache/hpgp-emis-rx
git -C .cache/hpgp-emis-rx checkout bb808003ed110eb63ddc5a9695dd117604ff811f
python experiments/EXP-0009-rf-phy-decoder-replay/replay.py --upstream .cache/hpgp-emis-rx --output-dir data/processed/my-phy-replay --tshark C:/path/to/tshark.exe
```

有本机 EXP-0008 原始文件时加 `--include-local`；原始 IQ 不公开，所以新克隆仓库默认只复现公开作者样本和合成对照。每次选择新的输出目录，已有目录拒绝覆盖。

运行器检查固定提交和已跟踪文件是否被修改；180 s 超时；不访问 SDR、网络接口或串口。唯一兼容处理是给子进程的 NumPy 补回旧版 `np.complex = complex` 别名，不修改安装环境或上游文件。TShark 只读取本次由波形生成的 PCAP，提取帧号、长度、EtherType 和消息类型。

## 实际输入与处理

三段现场 IQ 取自 [EXP-0008](../EXP-0008-hackrf-psd-snr-recheck/README.md)。选择规则沿用该实验的最强能量候选，截取候选起点前 0.4 ms 到之后 1 ms；它不是独立验证的通用包检测器。

| 中心频率 | 原始复采样索引区间，左闭右开 | 头类型 | 解出的有效头参数 |
| --- | --- | --- | --- |
| 20 MHz | `[5606008, 5620008)` | Beacon（0） | 6 符号，接收器标记 MINI-ROBO（2） |
| 14 MHz | `[7745656, 7759656)` | SOF（1） | 10 符号，接收器标记 HS-ROBO（1） |
| 26 MHz | `[17753720, 17767720)` | SOF（1） | 10 符号，接收器标记 HS-ROBO（1） |

处理为 cs8 除以 128，`resample_poly` 按 15/2 升采样到 75 MS/s，再乘复指数恢复相应射频频率位置；没有拼接不同时间的频带，也没有恢复未采到的子载波。75 MS/s 是该软件使用的采样表示，不表示 HackRF 实际以此速率采集。每段现场探测使用独立初始化的接收状态。

[summary.json](evidence/summary.json) 保存原始 IQ SHA-256、区间、版本和分阶段结果。帧控制用额外的整数寄存器 CRC-24 实现交叉检查，未复用上游的移位列表计算；数据和校验共 128 位，104 位数据、24 位 CRC。只有帧控制与载荷校验都通过才允许导出 MAC。CRC 是错误检测，不能证明发送端身份或提供密码学认证。

原始日志、SQLite、恢复出的报文字节和密钥字段只留本地。公开摘要仅含选定字段。上游 PCAP 写入的是**解码时电脑时间**，不是原始射频到达时间，不能用于与实时充电日志对时。

## 暴露出的局限

1. 作者的 `receive.py` 顺序处理两个示例会成功；单独以新 `RXEnv` 处理 SLAC 原始样本，头 CRC 未通过。不能隐藏该结果。代码对初始频偏状态及历史处理顺序敏感，需要改进后再作为可靠接收器。
2. 20 MS/s 人工缩窄样本解码成功，只证明这个样本和指定处理可以在部分频带下恢复。没有模拟 HackRF 的 8 位量化、模拟滤波、振荡器误差、失真或采样丢失，也不是全模式／全信道的性能保证。
3. 另一组 20 MHz 中心、10 MS/s、8 MHz 名义滤波带宽的作者样本对照，头 CRC 失败；上游仍继续处理载荷并可能报告载荷 CRC 通过。本项目因头校验失败拒绝接受或导出，不能拿局部校验替代整帧有效性。
4. 三段现场 IQ 的头 CRC 都通过，载荷都失败；本次未定位失败原因，不能归因于某一只衰减器、限幅器或单一带宽因素。
5. 三段噪声只是基本负对照，不是充分的虚警率测量；当前没有实时吞吐、误码率、误包率或 SLAC 检出率结论。
6. 该实现是离线研究代码，作者明确说明远未达到实时接收。完整 V2GTP 还需有效 MAC 帧、重组与适用的 PLC 解密条件；若应用会话使用 TLS，还需自己的 TLS 会话解密材料。EXI 是继续解析消息内容的一步。

## 下一步完成条件

- 在已有 IQ 上改进独立包检测、频偏初始化、缺失子载波软信息与 ROBO／Turbo 处理；以完整帧校验作为接受条件。
- 对现场取得至少一条完整的 `CM_SLAC_*`，记录输入文件散列、采样区间、头／载荷校验及 Wireshark 消息类型，才宣称“现场射频解出 SLAC”。
- 再恢复自己的测试会话网络数据，检查 PLC 密钥、IPv6／TCP 重组、V2GTP 长度与 TLS／EXI 条件。不能把作者仓库的功能说明当成本次 V2GTP 成功结果。
- 单台 HackRF 不能同时保留约 2–30 MHz 的全部频谱，但不能据此否定依靠 ROBO 冗余的部分频带解码。后续是否需要更宽带接收机，应由实际帧恢复率决定。
## 验证记录

[verification.json](evidence/verification.json) 记录四个有效头（缩窄参考样本一个、现场三个）的独立 CRC 复算；逐个翻转全部 128 位，共 512 个单比特错误都被拒绝。三份本地 IQ 散列再次核对，缩窄参考样本与原回放的 Ethernet 字节一致，三份噪声对照均不接受。本次现有 49 项测试通过，文档检查通过（36 篇 Markdown、9 个实验）。

在带有 `--include-local` 的完整回放输出上运行：

```powershell
python experiments/EXP-0009-rf-phy-decoder-replay/verify.py data/processed/my-phy-replay
```

这是有限样本的可复现检查，不代表全协议一致性测试。外部资料下载位置与散列见 [sources.json](sources.json)。