# 整根充电电缆穿环：取样对象与证据边界

记录日期：2026-11-30。用户确认当前接法为“整根充电电缆／CP 和 PE 一起穿”，耦合器是 **MICU300A-S（-S，非 -S/LF）**。这项信息在 IQ 采集后补充，尚未用照片或同步记录核验每次采样时的安装状态。

## 这是一种可用的监听思路

Vector《VH5110A Manual》v1.3 的 §2.2.2 明确描述：感应耦合器可以套在整根充电电缆外，避免接触高压导体；§2.3.1 描述其 PLC 监听模式。该手册举例的是 **MICU 300A-S/LF**。它证明整缆感应监听存在商业应用，不能据此保证本项目 MICU300A-S 的灵敏度、频响、绝缘等级或输出电平。

## 为什么 CP 与 PE 一起穿仍可能收到信号

在理想磁性取样模型里，夹环响应的是穿过孔内各导体的高频电流代数和；应计入孔内其他导体和屏蔽层中的电流：

```text
I_enclosed(f) = I_CP(f) + I_PE(f) + I_other_enclosed(f)
```

如果某一差模电流完全沿 CP 前进、沿同在孔内的 PE 等量返回，这部分净电流为零，理想磁通相互抵消。Fluke 的电流钳说明和 Tekbox 的 RF 电流探头手册都解释了多导体取样时的抵消／共模测量原理。

实际充电系统可能存在共模电流、孔外回流路径及耦合不对称，因此仍可能被整缆夹环监听。这是对可能机制的解释，**不是本次已经测得共模电流的结论**。电缆结构、夹环位置和闭合状态等因素还需随实验记录。不能由“整根穿环”单独推断 PLC 必定可见，或认定它就是当前没有确认 PLC 的原因。

| 接法／仪器 | 直接取样对象 | 解释边界 |
| --- | --- | --- |
| 整根电缆穿感应夹环 | 多导体净高频电流产生的耦合输出 | 不等同于完整 CP–PE 差模信号 |
| 单独 CP 导线穿适用的感应夹环 | CP 导线中的电流产生的耦合输出 | 仍不是 CP–PE 差分电压；需适用的台架与接入硬件 |
| 适用的隔离差分测量前端 | 定义参考面上的 CP–PE 电压 | 与感应取样属于不同测量，不能直接套用同一传递函数 |

本项目先保持完整电缆和现有保护链，核对夹环闭合、安装位置及 RF 连接。若以后比较单 CP 取样，应使用适用的断电隔离台架和接入硬件，保持 PE 原有保护连接；本说明不要求拆开正在使用的充电电缆。

## 对已有 PSD 与 SNR 的影响

已归档的是 HackRF 接收记录的数字 PSD。当前没有耦合器传递函数和绝对电平标定，也没有可确认的 PLC 突发／空闲对，因此 [EXP-0004](../../experiments/EXP-0004-active-plc-reception/README.md) 保持 `inconclusive`，PLC `snr_db` 保持 null。

将来取得合适区间时，可估计**该夹环位置、该接收链与所选频带**的表观 SNR。它不能自动代表 QCA 调制解调器输入端的 CP–PE SNR；给数字 PSD 加回标称 40 dB 也不能还原 CP–PE 差模功率。

此前指南将“必须只穿 CP、PE 在环外”写成了通用要求，这一表述过于绝对，现已修正。原始 IQ、散列、采集参数和质量日志保持原始归档，补充信息单独见 [接法确认记录](../../experiments/EXP-0004-active-plc-reception/setup_confirmation.json)。

## 官方来源

以下资料于 2026-11-30 核对；仅引用原理及适用示例，不将其他型号规格移用于现有 -S。

- [Vector VH5110A Manual v1.3](https://cdn.vector.com/cms/content/products/VH5110/Docs/VH5110A_Manual_EN.pdf)：§2.2.2 的整缆感应接法、§2.3.1 的监听模式；示例型号为 MICU 300A-S/LF。
- [Fluke：Using accessory current clamps with Fluke digital multimeters](https://www.fluke.com/en/learn/blog/clamps/using-accessory-current-clamps-with-fluke-dmms)：去、回电流同在钳口内时的磁场抵消原理；不是本型号的宽带响应资料。
- [Tekbox TBCP2-20M700 RF current monitoring probe manual v1.0](https://www.tekbox.com/product/TBCP2_20M700_Manual.pdf)：§2.5 使用指导解释多导体回流抵消和共模取样；该探头的频响、传输阻抗不用于本项目耦合器。
