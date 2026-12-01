# 2026-12-01：WinUSB RAW_IO 与接收队列对照

本轮在现有接线下找到改善高采样率传输的方案。用同一独立接收库、libusb 1.0.30 和 20 MS/s 参数，依次关闭／开启／关闭 RAW_IO，12 秒测试分别报告 **1779／0／1779 次溢出**。随后长测表明仅启用 RAW_IO 仍有偶发溢出；增加接收缓冲后，**16 MS/s、8 MHz 与 15 MHz 模拟带宽各完成一次 60 秒测试，均报告零溢出**。

下一轮选择 16 MS/s、中心 14 MHz、模拟带宽 15 MHz、RAW_IO 开启、32 个接收缓冲。该配置仅通过本轮有限长测，不代表永不丢样，也没有新增 SLAC／V2GTP 解码。本轮未要求重新触发 SLAC，设备通信状态未知。

[汇总证据](evidence/20261201-winusb-rawio-comparison.json) 保存完整计数、源与二进制哈希、时间、编译和验证信息。IQ 与完整设备日志仍只在本地。

## 为什么检查这个设置

本机原安装为 HackRF 2024.02.1、libusb 1.0.27。读取 [HackRF v2026.01.3 源码](https://github.com/greatscottgadgets/hackrf/blob/v2026.01.3/host/libhackrf/src/hackrf.c) 发现接收端可在支持时启用 WinUSB RAW_IO，并由 libusb API 版本条件编译；[libusb v1.0.30 头文件](https://github.com/libusb/libusb/blob/v1.0.30/libusb/libusb.h)提供对应公开接口。仅更新 DLL 不等于调用方会启用这个模式，因此本轮直接测试模式开关。

为了与设备现有固件保持同代接口，基于上游 v2024.02.1 的 libhackrf 构建实验库，只加入可选 RAW_IO、明确的设置日志和失败返回；随后另建一个队列数从 4 改为 32 的版本。使用 conda-forge 的 libusb 1.0.30 Windows 包，源文件和包 SHA256 均固定。`hackrf_transfer.exe` 使用本机原二进制副本。

原有 radioconda 文件、WinUSB 驱动、HackRF 固件和电源管理均未替换。所有实验库放在 `.cache/` 独立目录中；它们是本项目实验构建，不是官方二进制发行版。32 个缓冲是本轮本地试探，不是宣称上游推荐值。

## 参数与完整结果

中心 14 MHz、IF/VGA 32/32 dB、RF 放大与天线供电关闭。保持 MICU300A-S（非 -S-LF）、VLM-33W-2W-S+、VAT-30A+，VAT-10A+ 仍移除，沿用整根充电电缆穿环。用户未在本轮报告改变接线，末次枚举仍为端口 1、原 Intel USB 3.10 路径和 WinUSB 版本。物理线缆身份未重新目视核实。

| 顺序 | 速率 MS/s | RAW_IO | 缓冲数 | 带宽 MHz | 保存样本秒数 | 报告溢出次数 | 最长溢出字节数 | 审计 |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- |
| A1 | 20 | 关 | 4 | 8 | 12 | 1779 | 12,000 | [记录](evidence/20261201-rawio-20-off1-audit.json) |
| B1 | 20 | 开 | 4 | 8 | 12 | 0 | 0 | [记录](evidence/20261201-rawio-20-on-short-audit.json) |
| A2 | 20 | 关 | 4 | 8 | 12 | 1779 | 31,168 | [记录](evidence/20261201-rawio-20-off2-audit.json) |
| B2 | 20 | 开 | 4 | 8 | 60 | 4 | 2,680,096 | [记录](evidence/20261201-rawio-20-on-long-audit.json) |
| C1 | 16 | 开 | 4 | 8 | 60 | 6 | 1,447,040 | [记录](evidence/20261201-rawio-16-on-long-audit.json) |
| D1 | 20 | 开 | 32 | 8 | 60 | 3 | 416 | [记录](evidence/20261201-rawio-20-on-q32-audit.json) |
| D2 | 16 | 开 | 32 | 8 | 60 | 0 | 0 | [记录](evidence/20261201-rawio-16-on-q32-audit.json) |
| D3 | 16 | 开 | 32 | 15 | 60 | 0 | 0 | [记录](evidence/20261201-rawio-16-on-q32-bw15-audit.json) |

每个缓冲 262,144 字节；4／32 个缓冲的导出查询结果与构建参数一致。A1/B1/A2 仅切换模式，支持 RAW_IO 对本机密集溢出的因果影响。后续长测按顺序改变速率、队列、带宽，没有随机化、没有大量重复，不据此给出精确丢样概率或认定所有 USB 问题已解决。

A1 首次会话目录的 `1116` 后缀手工填入，实际开始约 11:10:27（UTC+8）；时间以审计里的主机时间为准。所有主机时间均不是射频硬件时间戳。文件保存 12／60 秒样本量也不意味着对应时间轴已由硬件验证连续。

全部八份原生 IQ 满足请求字节数、接收退出码 0，SHA256 和全文件数字量程核对通过。零报告溢出不证明模拟前端线性；D2/D3 仍有极少满幅分量，量程位置保存在审计中。未输出校准 PSD、SNR 或解码成功结论。采集时未运行本项目解码或扫频，全文件审计及自动测试在全部录音关闭后进行。

## 工具与复现

[构建工具](../../tools/prepare_rawio_receiver.py)下载固定哈希的源文件与 libusb 包，产生独立运行目录和文件清单。[接收入口](../../tools/record_rawio.py)在启动前检查运行文件哈希，显式设置 RAW_IO，继续调用原生有界录制器，最后确认接收日志中模式设置成功。缺少、冲突或失败的模式记录不会被当作设置成功。

构建要求 Windows、Python 3.12+、`zstandard` 和 64 位 MinGW-w64 GCC。本轮用 GCC 13.2.0。此构建脚本接受的 `hackrf_transfer.exe` 固定为本轮 conda-forge 2024.02.1 二进制哈希，其他构建需另行审阅；它不会自动更新整套软件。

```powershell
python -m tools.prepare_rawio_receiver --gcc <x64-gcc.exe> --hackrf-transfer <existing-hackrf_transfer.exe> --output-dir .cache/rawio-q32 --transfers 32
python -m tools.record_rawio --runtime-dir .cache/rawio-q32/runtime --mode on --output-dir <new-session> --seconds 120 --sample-rate 16000000 --center-hz 14000000 --bandwidth 15000000 --if-gain 32 --vga-gain 32
python -m tools.audit_native_capture --session <closed-session> --output <new-audit.json>
```

本机经过射频接收测试的运行目录是 `.cache/hackrf-winusb-lab/runtime-2024-rawio-q32`；后续复现构建位于另一个目录，补丁源一致、编译成功且导出缓冲查询一致，但没有把重编译 DLL 宣称为相同比特或已经通过同一轮射频测试。

[RAW_IO 补丁](hackrf-2024-rawio.patch)和 [32 缓冲补丁](hackrf-2024-rawio-q32.patch)用于审阅。下载的上游源保留原版权声明，构建目录保留 HackRF 与 libusb 许可证；GitHub 不分发 DLL、原始 IQ、地址或密钥。实验库中的版本标签按最初构建保留，固件版本由设备独立读取为 2024.02.1。

新增五项测试覆盖下载哈希、运行库被改动／路径越界、模式日志不匹配、异常后的环境恢复，以及录制完成但模式没有确认的失败情况。完整 **81 项测试通过**，构建脚本实际运行成功；捕获和审计原有代码未修改。

## 下一步

优先固定已验证的 16 MS/s、15 MHz 配置，配合一次新的 SLAC 触发。先确认原生文件正在持续写入，再通知用户触发；记录可见设备结果。随后仅用新文件对应的候选位置做帧头、载荷 CRC 和角色核对。

15 MHz 是模拟滤波器设置，不是理想矩形通带；该配置也不覆盖完整 HomePlug Green PHY 频段。因此它提高接收带宽并改善传输条件，但不保证解出所有双向 SLAC，更不等于已经恢复 V2GTP。仍以第一条能够确认来自 EVSE 的有效载荷为验收起点。

如果新会话仍报告溢出，再考虑其他 USB 控制器／主机。当前不需要继续拆减射频保护器件，也不把更换硬件或刷固件作为重采前提。本轮结束时接收停止，新的 120 秒 SLAC 会话尚未启动。
