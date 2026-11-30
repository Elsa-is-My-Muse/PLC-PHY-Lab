# 参考项目与阅读问题

整理日期：2026-11-25；现有器件资料核对更新于 2026-11-30。外部仓库、文件和页面可能变化；本项目不复制外部硬件设计或标准正文。

| 入口 | 重点阅读 | 自己需要回答的问题 |
| --- | --- | --- |
| [uhi22/foccci](https://github.com/uhi22/foccci) | `pcb/qca7000.kicad_sch`、`pdf/foccci_schematic_v5.2p7.pdf`、版本历史 | 高频信号如何耦合到 CP–PE？保护件的寄生参数放在哪里？ |
| [Millisman/QCA7000](https://github.com/Millisman/QCA7000) | 原始 KiCad 设计、README 的验证状态 | 哪些设计已实测？与后续 foccci 有何变化？ |
| [GNU Radio OFDM 示例](https://github.com/gnuradio/gnuradio/blob/v3.10.12.0/gr-digital/examples/ofdm/ofdm_loopback.grc) | 发射、信道模型、接收 | 频偏、多径和噪声分别影响哪一步？ |
| [rbaker/hpgp-emis-rx](https://gitlab.com/rbaker/hpgp-emis-rx) | 真实 HomePlug Green PHY 软件接收器；[阅读与复现](reading/HPGP_SDR_RECEIVER.md) | 如何从波形得到有效 PHY／MAC？为什么头 CRC 通过而载荷仍失败？ |
| [roeebar/gr-plc](https://github.com/roeebar/gr-plc) | `lib/phy_rx_impl.cc`、`lib/lightplc/phy_service.cc` | 前导相关、同步、信道估计如何实现？与标准互通还差什么？ |
| [greatscottgadgets/hackrf](https://github.com/greatscottgadgets/hackrf) | `hardware/`、`firmware/`、`host/libhackrf/` | 软件设置怎样作用于接收链？动态范围受什么限制？ |
| [scikit-rf](https://github.com/scikit-rf/scikit-rf) | Network、S 参数、级联、去嵌入教程 | 测量参考面和端接改变后，解释是否仍成立？ |
| [scikit-rf_workshop](https://github.com/scikit-rf/scikit-rf_workshop) | 教学 Notebook | 能否复现一个 S 参数分析并解释单位？ |
| [NanoVNA-Saver](https://github.com/NanoVNA-Saver/nanovna-saver) | 校准、扫描、Touchstone 导出 | 夹具与校准如何进入误差预算？ |
| [qca/open-plc-utils](https://github.com/qca/open-plc-utils) | `SignalToNoise*.c`、`ToneMaps*.c`、`PhyRates*.c`、`slac/` | 查询返回什么？本机固件是否支持？ |
| [open-plc-com/PLC-modem](https://github.com/open-plc-com/PLC-modem) | 1.84 MHz 耦合、谐振与接收电路 | 窄带方案与宽带 OFDM 的线性要求有何不同？ |
| [ssloxford/brokenwire](https://github.com/ssloxford/brokenwire) | README、论文实验装置与输出功率测量；[阅读笔记](reading/BROKENWIRE.md) | 发射端口功率与线路接收功率有何区别？电磁耦合如何影响通信可用性？ |
| [ssloxford/current-affairs](https://github.com/ssloxford/current-affairs) | `code/interface/slac_hw.py`、`code/pcap_wrapper.py`、作者 PLC 子模块；[阅读笔记](reading/CURRENT_AFFAIRS.md) | 真正的 SLAC 结果从哪里取得？AAG、PCAP 与 IQ 如何建立证据关联？ |

`gr-plc` 作者说明其实现不与标准 HomePlug 互通，且安装示例基于较老环境；将其作为算法教材，不能标记为现成 Green PHY 解码器。`open-plc-utils` 是管理／查询工具和相关协议实现，不是芯片内部 PHY／AFE 源码。

2026-11-30 补充：已实际复现 `hpgp-emis-rx` 作者 SLAC 波形；自己的 HackRF IQ 已有通过校验的帧控制头，详见 [EXP-0009](../experiments/EXP-0009-rf-phy-decoder-replay/README.md)。此前关于 `gr-plc` 不能互通的说明只适用于该项目，不表示不存在开源 Green PHY 接收器。

## 硬件资料

- [整缆感应监听与接法边界](reading/WHOLE_CABLE_COUPLING.md)：Vector VH5110A 官方手册的整缆示例（-S/LF）与 Fluke／Tekbox 的多导体电流取样原理；本项目实物为 -S。

- [MICU300A-S 随件说明书照片阅读](reading/MICU300A_S_MANUAL.md)：用户于 2026-11-30 提供，设备描述标注 2–40 MHz；该页页眉为 MICU 300A，与 -S 实物的对应由用户确认。

- [HackRF One 官方规格与最大输入](https://hackrf.readthedocs.io/en/stable/hackrf_one.html)
- [HackRF 连接器说明](https://hackrf.readthedocs.io/en/stable/hackrf_connectors.html)
- [PREMO MICU 300A-S/LF 商品页（历史选型参考）](https://grupopremo.com/products/micu-300a-s-lf)
- [PREMO CCS 监听宣传（MICU 300A-S/LF 系列，历史选型参考）](https://grupopremo.com/blogs/news/premo-release-cutting-edge-inductive-couplers-for-electric-vehicle-sniffing-ccs-listener-applications-revolutionizing-high-voltage-system-monitoring-new-micu-300a-s-lf-series)
- [VLM-33W-2W-S+ 数据表](https://www.minicircuits.com/pdfs/VLM-33W-2W-S%2B.pdf)
- [VAT-30A+ 数据表](https://www.minicircuits.com/pdfs/VAT-30A%2B.pdf)
- [VAT-10A+ 数据表](https://www.minicircuits.com/pdfs/VAT-10A%2B.pdf)

用户已明确确认现有耦合器为 **MICU300A-S（-S）**，并说明其频率范围比 -S/LF 更宽。上述 /LF 链接保留为历史选型参考，不能用于填写 -S 型号的频段或输出规格。频段依据现已补充用户提供的随件说明书照片，标注 2–40 MHz；实测频响及完整电气参数仍待归档。插入损耗不能直接当作已知线路条件下的固定输出功率。

2026-11-30 核对单型号资料：VLM-33W-2W-S+ 为 REV. A（200522）；VAT-30A+ 与 VAT-10A+ 为 REV. C（260630），25°C 最大 RF 输入分别为 1 W 和 1.7 W。系列宣传和旧版数值不能替代具体型号与版本的规定。关键参数摘要见 [设备清单](INVENTORY.md)。

## 物理层时间结构核对

- [HomePlug AV 1.1 前导与 OFDM 时间参数阅读](reading/HOMEPLUG_REPETITION.md)：给出规范版本、日期、PDF 页码与文件散列；用于解释实测 5.12 µs 候选重复结构，不能替代 Green PHY 类型确认。
- [EXP-0006 实测、合成对照与复现脚本](../experiments/EXP-0006-preamble-and-burst-power/README.md)：将规范时间参数、相关算法、实测 IQ 和条件性功率比对应起来。
