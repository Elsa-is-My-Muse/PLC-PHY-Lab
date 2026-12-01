# PSD、SNR 与 SLAC／V2GTP：当前能力和下一步

核查日期：2026-12-01。此页区分已完成的射频分析、本机解析软件能力与尚未取得的实际报文。当前设备为 HackRF One、MICU300A-S（明确为 -S）、VLM-33W-2W-S+ 和 VAT-30A+；VAT-10A+ 已移除。整根充电电缆含 CP、PE 一起穿环。

最新 RF 进展见 [EXP-0010](../experiments/EXP-0010-slac-continuous-capture/README.md)：从本机 HackRF IQ 解出 CM_SLAC_PARM.REQ、CM_MNBC_SOUND.IND、CM_SLAC_MATCH.REQ，独立 PHY CRC 与 TShark 验证通过；尚未获得有效 NMK／NEK 或现场 V2GTP 明文。以下旧实验与既有 PCAP 的来源分别保留。

2026-12-01 [独立新录制](../experiments/EXP-0012-bidirectional-slac-reception/2026-12-01-rawio-slac-notch.md)在固定离线陷波后验证 4 条 SLAC（3 类），与旧 13 条分开统计；未确认桩侧身份，仍无完整双向 SLAC、现场 V2GTP 或新的可靠 SNR。

## 当前能得到什么

| 目标 | 已完成 | 尚缺条件 |
| --- | --- | --- |
| PSD | 对已有 IQ 做 Welch 分频带功率谱密度分析 | 绝对 dBm/Hz 需要完整接收链标定；当前全频段扫频 GUI 显示相对 FFT-bin dB，并非 PSD 密度 |
| SNR | 一个 16–24 MHz 突发的条件性信号／背景比约 8.3 dB | 需要确认信号身份、背景代表性和接收线性；尚无 PLC 芯片 SNR 或全频段 SNR |
| SLAC | EXP-0011 从现场 IQ 验证 13 条、5 类、11 份不同内容 | 全部车辆侧；另 9 个候选仅帧头通过，完整双向流程仍缺失 |
| V2GTP | 已确认本机 Wireshark 存在 V2GTP 与 V2G 消息解析器 | 需要协议侧会话数据；TLS 会话还需对应解密材料或端点明文，EXI 内容需匹配解析支持 |

## 已有 PSD 和条件性 SNR 的范围

[EXP-0006](../experiments/EXP-0006-preamble-and-burst-power/README.md) 使用 2026-11-30 14:24:26 的 2 s IQ，采样率 10 MS/s，中心频率 20 MHz。分析 16–24 MHz，排除中心 ±50 kHz；有效积分带宽为 7.890625 MHz。PSD 单位为 `dB re 1 sample-unit²/Hz`，尚未转换到 RF 输入端的 dBm/Hz。

在录制起点后 254.00–254.30 ms 选取一个突发，并取前后各 0.2 ms 背景；同一频带内以线性功率计算：

```text
P_signal_estimate = P_on - P_background
ratio_dB = 10 log10(P_signal_estimate / P_background)
```

结果为 8.3511 dB，报告约 8.3 dB。这个定义扣除了估计背景，不能用“峰值减频谱中位数”代替。背景含环境和接收机贡献；只有信号来源、背景和线性条件成立时，才可解释为该测点、该频带、该时间段的接收 SNR 估计。它不是整次充电、整个 2–30 MHz 或调制解调器接收端的 SNR。

![已有突发的 PSD 与功率比较](../experiments/EXP-0006-preamble-and-burst-power/evidence/burst_psd_and_power.png)

[全频段窗口](../sdr/live/README.md) 是分时扫频和峰值瀑布图，不保留同一报文的完整全带宽 IQ。HackRF One 官方采样率范围为 2–20 MS/s；一台设备不能同时连续采集整个 2–30 MHz 的 28 MHz 跨度。现已接入离线研究接收器并复现作者 SLAC 波形；自己的 IQ 现已解出部分通过 CRC 的 SLAC 载荷。20 MS/s 的带宽限制不排除部分频带下借助冗余恢复帧，但分时扫频无法补回同一帧的缺失频带。

## 本机解析软件核查

只读执行了 `tshark --version`、`tshark -G protocols`、`tshark -G fields`、`tshark -D` 以及网络适配器查询，未启动网络抓包。精简结果见 [核查记录](verification/protocol_capabilities_2026-11-30.json)。

- 安装版本：Wireshark／TShark 4.6.6；这是本机版本，不代表对最新发布版本的判断。
- 已注册 `homeplug-av`，包括 SLAC 参数、匹配、M-Sound 和衰减特征字段。
- 已注册 `v2gtp`，包括协议版本、反码、负载类型和负载长度。
- 已注册 `v2gmsg`，存在消息名、EXI 和 XML 字段；注册字段本身不证明已成功解析本次充电会话。
- `Get-NetAdapter` 本次返回 WLAN 与 WSL 虚拟网卡，未确认 PLC 模块主机接口。TShark 另外列出的虚拟、回环和 USBPcap 入口不等于已取得 PLC 报文。HackRF 的 USB IQ 流也不是可直接交给 HomePlug 解析器的以太网帧。

拿到真实会话 PCAP 后，可在 Wireshark 用这些显示过滤器检查：

| 显示过滤器 | 用途 |
| --- | --- |
| `homeplug-av` | 查看已识别的 HomePlug AV 管理消息，其中包含 SLAC，也可能有其他消息 |
| `v2gtp` | 查看已识别的 V2GTP 消息 |
| `v2gsdp-req || v2gsdp-res` | 查看已识别的 SECC 发现请求／响应 |
| `v2gmsg` | 查看解析器已识别的 V2G 消息内容 |

过滤结果为空不能单独证明线上没有协议流量：还需检查抓包位置、会话阶段、加密、丢包和解析器识别。SLAC 中的分组衰减 AAG 也不是 SNR。

## 协议侧数据从哪里取得

优先使用正在参与这次通信的车辆／充电桩控制器，以及它连接的 Green PHY 模块：

```text
射频观察：完整充电电缆 → MICU300A-S → 现有保护链 → HackRF → IQ／PSD
协议观察：参与通信的 Green PHY 模块 → 控制器主机接口 → PCAP／日志 → Wireshark
```

主机接口如果是以太网，可在对应控制器网络接口导出抓包，或使用该链路的适当镜像／监听接口。如果是 SPI，先确认驱动是否向操作系统提供网络接口；有接口时从该接口抓取，MCU 系统则需固件已有的报文导出／日志能力，或另行设计采集。电脑当前的 WLAN 不会自动获得 CP–PE 上的 SLAC 数据，旁接另一块模块也不保证能看到既有会话。

[Current Affairs 源码笔记](reading/CURRENT_AFFAIRS.md) 记录的正是“参与通信的 PLC 模块 + 主机接口 tcpdump”路线。将两路数据关联时，应记录采样和抓包时钟的偏差；扫频峰值、文件创建时间都不能直接充当每条 SLAC 消息的准确时间戳。

V2GTP 的包头与上层充电消息应分开验证：得到协议版本、负载类型、长度之后，充电请求／响应内容还涉及 EXI 解码。若 TCP 会话使用 TLS，外部 PCAP 中的应用数据需要相应会话密钥才能解密，或在自己的端点导出解密后的内容；单有 PCAP 不保证能读出消息字段。

本页早期核查没有取得协议侧 PCAP，没有运行 SLAC 主动会话或 RF 发射。后续 EXP-0010 已从 RF 波形新生成 SLAC PCAP；若需要与端点对照，再确认参与通信的 PLC 模块到控制器之间是以太网、SPI 还是已有报文导出接口。原始 IQ 和 PCAP 按项目约定仅保存在本地。

## 一手资料

- [HackRF One 官方采样规格](https://hackrf.readthedocs.io/en/latest/hackrf_one.html)
- [EcoG ISO 15118 实现：V2GTP 报头和负载](https://github.com/EcoG-io/iso15118/blob/master/iso15118/shared/messages/v2gtp.py)
- [Wireshark 官方 TLS 解密说明](https://wiki.wireshark.org/TLS)
- [Current Affairs 固定提交的源码阅读](reading/CURRENT_AFFAIRS.md)

外部资料访问日期为 2026-11-30；本机版本与字段支持以核查记录为准。现有 IQ 的 PSD 与帧解码结论分别以 EXP-0008、EXP-0009 为准，不将作者项目的结果当作本机解码结果。

## 后续核查：旧 PCAP 可解析，HackRF 射频解码仍未完成

本页前半记录的是首次只读软件检查。随后在本机找到已有抓包，完成离线验证：

| 本地文件 | 文件内包时间（UTC+08:00） | SLAC 包数 | V2GTP 包数 | 解出的充电消息名称次数 |
| --- | --- | --- | --- | --- |
| `charging_session.pcap` | 2026-09-17 22:40:44–22:46:05 | 3 | 0 | 0 |
| `v2g.pcap` | 2026-09-18 10:25:48–10:26:11 | 19 | 340 | 340 |

这些时间来自抓包文件，未验证其时钟准确度、物理来源或是否为实车原始记录。两份文件均有一份完整的 58 组 AAG。第二份包含 SLAC 参数交换、10 个 Sound 消息、衰减特征和匹配请求／确认；应用层选用 DIN 70121 schema，消息直到 CableCheckReq／Res。这里没有推断完整充电成功或中止原因。精简证据见 [旧 PCAP 解析核查](verification/old_pcap_decode_2026-11-30.json)，完整选定字段与 HTML 仅保存在本地。

本机实际使用的是 Wireshark 4.6.6 加现有 dsV2Gshark Lua 解析器，不应把这些字段都当作任意 Wireshark 安装自带的功能。新命令先读取字段注册表；缺少 V2G 插件时，将相关计数设为 `null` 并提示，避免将“不支持解析”误报为“没有消息”。

```powershell
python -m tools.analyze_pcap C:/path/to/session.pcap --tshark D:/000_soft/Wireshark/tshark.exe --output-dir data/processed/my-pcap-review
```

输出 `summary.json`、`protocols.png` 和自包含 `report.html`。使用 `--source-kind published_example` 或 `--source-kind synthetic` 可明确第三方示例／合成来源；默认已有本地抓包来源待核实。命令只读取指定文件，不开始网络抓包，不访问 HackRF，不导出完整 XML、原始报文、NMK 或 TLS 密钥。按帧保留重复字段，分开计算数据包数量与字段出现次数，不自行假定 TCP 包和消息一一对应。输出目录已存在时拒绝覆盖；超出包数上限则拒绝生成残缺报告。

用户随后明确要求继续 **HackRF 实测**，已经完成 [EXP-0008](../experiments/EXP-0008-hackrf-psd-snr-recheck/README.md) 的五段新 IQ、PSD、量程检查与约 8.8／10.6 dB 条件性信号／背景比。新 IQ 没有解码出 SLAC 或 V2GTP，旧 PCAP 也没有用于确认新突发的身份。两条路线的证据保持分别记录。

## 后续进展：车辆侧 SLAC 已解码，充电桩方向仍未完整恢复

[EXP-0011](../experiments/EXP-0011-expanded-slac-decoding/README.md) 的最终回放、独立 CRC 和 TShark 复核得到 13 条车辆侧 SLAC。角色来自 Ethernet 地址与 MATCH.REQ 内嵌 PEV／EVSE 地址比较，未使用消息名称猜方向。9 个其他源终端标识的候选帧头 CRC 通过，但载荷 CRC 全部失败，不能命名为具体应答。

缺少 CM_SLAC_PARM.CNF、CM_ATTEN_CHAR.IND、CM_SLAC_MATCH.CNF，尚无有效 NMK／NEK 或本机射频恢复的 V2GTP。失败候选是未加密 SOF，密钥缺失不能解释这一阶段的 CRC 失败。另一组信号的前导相关和相位一致性较差，但这些指标不是 SNR；目前未隔离采集带宽、耦合条件和解码器误差各自的影响。
