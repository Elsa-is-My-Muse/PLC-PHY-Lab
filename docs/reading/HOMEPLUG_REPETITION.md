# HomePlug 重复结构：本次核对了哪些参数

核对日期：2026-11-30。用途是解释 [EXP-0006 的实际 IQ 相关结果](../../experiments/EXP-0006-preamble-and-burst-power/README.md)，不能替代 Green PHY 互通或 SLAC 解码验证。

## 第一手规范来源

[ETSI 文档库保存的 HomePlug AV Specification Version 1.1](https://docbox.etsi.org/Reference/homeplug_av11/homeplug_av11_specification_final_public.pdf)，封面日期 **2007-05-21**，677 个 PDF 页面。此次直接下载核对正文，未将整本规范或完整相位表重新发布到仓库。

下载文件的 SHA-256：`8e0e119df9e716dc7e15090a30eaa446eea39e1d2e2eec177156a1eb04e01da2`。来源和本地核对范围另记在 [来源清单](../../experiments/EXP-0006-preamble-and-burst-power/sources.json)。

| 定位 | 本次核对的事实 | 分析用途 |
| --- | --- | --- |
| §3.6.1，正文 p.60，PDF 第 92 页 | 完整 SYNCP／SYNCM 单元 384 点、5.12 µs；半个单元 192 点、2.56 µs | 选择 5.12 µs 延迟作为候选重复周期 |
| 同节正文 p.60、p.62，PDF 第 92、94 页 | SYNCM 是 SYNCP 的反号波形 | 后续可考虑相位／符号结构验证；本次没有完成该验证 |
| Table 3-2，正文 p.32，PDF 第 64 页 | IFFT 有效时间 40.96 µs；完整符号周期还包含保护间隔 | 图中另观察 40.96 µs 延迟相关，不能将其当作完整符号周期 |

引用规范中的采样表示为 75 MHz，384／75 MHz = 5.12 µs；本项目的 HackRF IQ 是 10 MS/s，这些点数不能直接照搬。在 10 MS/s 上 5.12 µs 为 51.2 点，所以实验明确重采样到 12.5 MS/s 后用 64 点延迟，并额外检查原始采样栅格上的相关峰。

本次核对的是 **HomePlug AV 1.1**，没有完成 Green PHY 专用规范逐项核验。它提供与 HomePlug 家族相容的候选时间特征；不能据此确定设备、调制模式、MAC 报文类型或 SLAC 消息。

## 算法阅读入口

[roeebar/gr-plc 的 phy_service.cc](https://github.com/roeebar/gr-plc/blob/168147c2026761227fc6ae2e0ec23d4c7d86a069/lib/lightplc/phy_service.cc) 中 `calc_preamble` 可用于学习重复单元和反号序列的拼接。仓库版本观察为 `168147c2026761227fc6ae2e0ec23d4c7d86a069`；本项目没有移植该实现或宣称它可直接解码实际 Green PHY，相关兼容性限制见 [参考目录](../REFERENCES.md)。

相关计算使用本项目的直接内积／滑动和实现；重采样和 PSD 使用 SciPy。接口依据为 [resample_poly 文档](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.resample_poly.html) 与 [welch 文档](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.welch.html)，实际运行版本由实验摘要记录。外部规范、开源代码和本项目实测结果各自保持独立来源。