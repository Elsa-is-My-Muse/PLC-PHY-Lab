# 从射频波形解码 SLAC／V2GTP：已找到接收实现

核查日期：2026-11-30。直接相关的接收器是 [rbaker/hpgp-emis-rx](https://gitlab.com/rbaker/hpgp-emis-rx)，而非此前用于算法学习的非互通 `gr-plc`。

| 第一手入口 | 已核对内容 |
| --- | --- |
| [接收器 README，固定提交](https://gitlab.com/rbaker/hpgp-emis-rx/-/blob/bb808003ed110eb63ddc5a9695dd117604ff811f/README.md) | 输入真实／复数采样，接收 PHY 头与载荷，使用网络密钥处理加密，输出 MAC／PCAP；作者标明远未实时、MAC 重组不完善 |
| [GNU Radio 预处理说明](https://gitlab.com/rbaker/hpgp-emis-rx/-/blob/bb808003ed110eb63ddc5a9695dd117604ff811f/gnuradio/README.md) | 推荐 30 MS/s 复 IQ、15 MHz 中心，再切包、转换为解码器的 75 MS/s 表示；流程基于 GNU Radio 3.7 |
| [HPAVrxphy.py](https://gitlab.com/rbaker/hpgp-emis-rx/-/blob/bb808003ed110eb63ddc5a9695dd117604ff811f/hpgprx/HPAVrxphy.py) | 前导模板、频偏、信道估计、QPSK、ROBO、Turbo 与校验 |
| [HPAVrxmac.py](https://gitlab.com/rbaker/hpgp-emis-rx/-/blob/bb808003ed110eb63ddc5a9695dd117604ff811f/hpgprx/HPAVrxmac.py) | PHY 之后的 MAC、加密条件和 PCAP 导出 |
| [USENIX Security 2019 论文页面](https://www.usenix.org/conference/usenixsecurity19/presentation/baker) | Baker 与 Martinovic 的 Losing the Car Keys 研究及公开材料 |
| [HackRF 官方规格源码](https://github.com/greatscottgadgets/hackrf/blob/main/docs/source/hackrf_one.rst) | HackRF One 的采样率／8 位采样边界；具体资料以官方版本为准 |
| [Wireshark TLS 文档](https://wiki.wireshark.org/TLS) | TLS 明文需要相应会话材料；PLC 密钥不等同于 TLS 密钥 |

初始复现见 [EXP-0009](../../experiments/EXP-0009-rf-phy-decoder-replay/README.md)：作者波形 SLAC 成功，三段现场仅头 CRC 通过。后续 [EXP-0010](../../experiments/EXP-0010-slac-continuous-capture/README.md) 修复 Windows stdout 字节展开并调整频偏估计，已从现场 10 MS/s IQ 恢复 3 类 SLAC，独立负载 CRC 与 TShark 通过。

```mermaid
flowchart TD
    A[射频 IQ] --> B[前导同步与频偏校正]
    B --> C[OFDM 信道估计及解调]
    C --> D[去交织与纠错，验证 PHY 校验]
    D --> E[有效 MAC 帧]
    E --> F[HomePlug 管理帧：SLAC]
    E --> G[必要时处理 PLC 链路加密]
    G --> H[IPv6 与 UDP/TCP 重组]
    H --> I[必要时解密 TLS]
    I --> J[V2GTP]
    J --> K[EXI 与充电应用消息]
```

这是处理层次图；部分初始化管理帧与数据帧的加密／封装条件不同。V2GTP 也有基于 UDP 的发现消息，不能将所有 V2GTP 都当作 TCP 或 EXI。

HackRF 20 MS/s 无法同时保留约 2–30 MHz 的全部频谱。**这不等于任何 HomePlug 帧都不可能解码。** ROBO 冗余可在满足信号与解码条件时帮助部分频带恢复；本机有一条人工缩窄到 20 MS/s 的作者 SLAC 样本成功证据。这不是现场 HackRF 成功，也不是所有 ROBO 模式都有效的证明。

上游要求的 75 MS/s 是进入算法时的采样表示；从 20 MS/s 升采样不能创造丢失的频带。不同时间的扫频数据不能拼成一条真实宽带帧。现场部分 SLAC 已达到完整 PHY CRC 与协议字段验证；下一步恢复匹配确认、密钥分发并完成数据重组。


[EXP-0011](../../experiments/EXP-0011-expanded-slac-decoding/README.md) 将本地结果扩展到 13 条 SLAC、5 类、11 份不同内容；全部来自车辆侧。另 9 个候选的帧头标记为未加密、STEI=1，但载荷失败；软件现按候选记录这一差别，保留未恢复反向应答的限制。
