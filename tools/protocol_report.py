"""Local plots and a self-contained HTML view for selected PLC protocol fields."""
from __future__ import annotations

import base64
import html
from pathlib import Path


def plot_protocols(report: dict, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    captures = report["captures"]
    figure, axes = plt.subplots(len(captures), 2, figsize=(13, 3.7 * len(captures)), squeeze=False, constrained_layout=True)
    for index, capture in enumerate(captures):
        events = capture["events"]
        timing, attenuation = axes[index]
        for level, key, label, color in ((0, "slac_messages", "SLAC fields", "#3974cb"), (1, "v2g_message_names", "V2G message names", "#05866d")):
            times = [row["time_relative_seconds"] for row in events if row[key]]
            timing.scatter(times, [level] * len(times), s=12, alpha=.6, color=color, label=label)
        timing.set(yticks=[0, 1], yticklabels=["SLAC", "V2G"], ylim=(-.5, 1.5), xlabel="Time from first captured packet (s)", title=f"Capture {index + 1}: observed packet timeline")
        timing.grid(axis="x", alpha=.2)
        profiles = [row for row in events if row["attenuation_profile"] and row["attenuation_profile"]["single_profile_length_valid"]]
        for row in profiles[:8]:
            values = row["attenuation_profile"]["aag_db"]
            attenuation.plot(range(len(values)), values, marker=".", markersize=3, label=f"Frame {row['frame_number']}")
        attenuation.set(xlabel="SLAC attenuation group index (0 based)", ylabel="Protocol attenuation AAG (dB)", title="AAG is attenuation, not SNR or S21")
        attenuation.grid(alpha=.2)
        if profiles:
            attenuation.legend(fontsize=8)
        else:
            attenuation.text(.5, .5, "No complete AAG profile decoded", transform=attenuation.transAxes, ha="center")
        if len(profiles) > 8:
            attenuation.text(.02, .02, "First 8 profiles shown", transform=attenuation.transAxes)
    figure.suptitle("Existing PCAP analysis - not RF demodulation; not synchronized with IQ", fontsize=13)
    figure.savefig(path, dpi=140)
    plt.close(figure)


def escape(value) -> str:
    return html.escape(str(value), quote=True)


def embedded_png(path: Path | None, alt: str) -> str:
    if path is None or not path.is_file():
        return ""
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) > 20_000_000:
        raise ValueError("Report images must be PNG files under 20 MB")
    return '<img class="plot" alt="' + escape(alt) + '" src="data:image/png;base64,' + base64.b64encode(data).decode("ascii") + '">'


def count_rows(mapping: dict) -> str:
    return "".join(f"<tr><td><code>{escape(name)}</code></td><td>{count}</td></tr>" for name, count in mapping.items()) or '<tr><td colspan="2">没有解出的消息名称</td></tr>'


def render_report(report: dict, protocol_image: Path | None = None, rf_image: Path | None = None) -> str:
    sections, options, rows = [], [], []
    shown = 0
    for index, capture in enumerate(report["captures"]):
        summary = capture["summary"]
        label = f"{index + 1}. {capture['input_name']}"
        options.append(f'<option value="{index}">{escape(label)}</option>')
        source_label = {"synthetic": "合成测试数据", "published_example": "第三方示例文件", "existing_local_capture_unverified": "本机已有文件，采集来源待确认"}.get(capture["source_kind"], "来源待确认")
        counts = [summary["slac_frames"], summary["v2gtp_frames"], summary["v2g_message_name_occurrences"]]
        cards = "".join(f'<div class="metric"><strong>{escape(value) if value is not None else "未知"}</strong><span>{name}</span></div>' for value, name in zip(counts, ("含 SLAC 字段的数据包", "含 V2GTP 的数据包", "充电消息名称出现次数")))
        sections.append(f'''<section><h2>{escape(label)}</h2><p>{escape(source_label)} · 共 {summary['total_captured_frames']} 个数据包 · 文件时间跨度 {summary['timestamp_span_seconds']:.3f} s</p>
<p class="muted">包内时间（UTC）：{escape(summary['earliest_packet_time_utc'])} 至 {escape(summary['latest_packet_time_utc'])}。时间来自文件，未验证其时钟准确度。</p><div class="metrics">{cards}</div>
<div class="columns"><div><h3>SLAC 消息</h3><table><thead><tr><th>消息</th><th>数量</th></tr></thead><tbody>{count_rows(summary['slac_message_counts'])}</tbody></table></div>
<div><h3>充电消息</h3><table><thead><tr><th>消息</th><th>数量</th></tr></thead><tbody>{count_rows(summary['v2g_message_counts'])}</tbody></table></div></div>
<p>完整 AAG 数组：{summary['valid_attenuation_profiles']}；TLS 数据包：{summary['tls_frames']}；Wireshark 标记畸形包：{summary['malformed_frames']}；分析提示所在包：{summary['frames_with_analysis_issues']}。</p>
<p>最后解出的充电消息：<code>{escape(summary['last_decoded_v2g_message'] or '无')}</code>。这不代表充电成功，也不单独说明会话终止原因。</p>
<details><summary>输入与解析证据</summary><p class="hash">SHA-256：{escape(capture['input_sha256'])}</p><p>插件验证字段：{escape(summary['v2g_validation_counts'])}。验证结果不等同于物理层 CRC 或完整协议一致性测试。</p></details></section>''')
        for event in capture["events"]:
            names = event["slac_messages"] + event["v2g_message_names"]
            if not names and not event["v2gtp_payload_types"]:
                continue
            if shown >= 5000:
                continue
            shown += 1
            names_text = " / ".join(names) or "V2GTP"
            info = " | ".join(event["v2gtp_payload_types"])
            if event["v2gtp_payload_lengths"]:
                info += " ; bytes=" + ",".join(map(str, event["v2gtp_payload_lengths"]))
            if event["attenuation_profile"]:
                info += " AAG groups=" + str(event["attenuation_profile"]["reported_group_counts"])
            if event["measurements"]:
                info += " " + str(event["measurements"])
            notes = "; ".join(event["v2g_validation"] + event["issues"])
            rows.append(f'<tr data-capture="{index}"><td>{index + 1}</td><td>{event["frame_number"]}</td><td>{event["time_relative_seconds"]:.6f}</td><td>{escape(names_text)}</td><td>{escape(info)}</td><td>{escape(notes)}</td></tr>')
    rf_section = '<section><h2>射频结果</h2><p>没有导入 IQ 分析。这份 PCAP 报告不计算射频 PSD 或 SNR。</p></section>'
    rf = report.get("rf_analysis")
    if rf:
        band = rf["rf_band_hz"]
        rf_section = f'''<section><h2>已有 IQ 的 PSD 与条件性信号／背景比</h2>
<div class="metrics"><div class="metric"><strong>{rf['conditional_signal_to_background_db']:.1f} dB</strong><span>既有分析中的条件性估算</span></div><div class="metric"><strong>{band[0]/1e6:g}–{band[1]/1e6:g} MHz</strong><span>分析频带</span></div></div>
<p>这是从既有 IQ 分析导入的历史结果，本次未重新采集。PLC 身份、芯片 SNR 和绝对 RF 功率仍未确认，PCAP 与该 IQ 没有时间对齐。</p>
<p>PSD 单位：<code>{escape(rf['psd_unit'])}</code>；有效积分带宽 {rf['integrated_bandwidth_hz']/1e6:.6f} MHz；中心排除 ±{rf['excluded_center_half_width_hz']/1000:g} kHz。</p>
<details><summary>IQ 来源</summary><p>{escape(rf['iq_file'])}</p><p class="hash">SHA-256：{escape(rf['iq_sha256'])}</p></details>
{embedded_png(rf_image, '已有实测 IQ 的未标定 PSD 与条件性功率比')}</section>'''
    missing = report["tshark"]["missing_optional_fields"]
    warning = '<p class="notice">本机缺少部分字段，相关零值不能用于判定线上没有消息：' + escape(", ".join(missing)) + '</p>' if missing else ''
    return '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>PLC-PHY-Lab · 协议与射频分析</title>
<style>
:root{color-scheme:light;font-family:Segoe UI,Microsoft YaHei,sans-serif;color:#203044;background:#edf2f7}body{margin:0}main{max-width:1200px;margin:auto;padding:28px}h1{font-size:30px;margin-bottom:8px}h2{font-size:21px}h3{font-size:16px}p{line-height:1.7}section{background:white;border:1px solid #d8e1eb;border-radius:12px;padding:24px;margin:22px 0}.notice{background:#fff4d9;border-left:4px solid #cd8d18;padding:12px 16px}.muted{color:#53657a;font-size:13px}.metrics{display:flex;gap:18px;flex-wrap:wrap}.metric{background:#f1f6fc;padding:18px 22px;min-width:150px;border-radius:9px}.metric strong{font-size:28px;display:block;color:#185ba3}.metric span{display:block;font-size:13px;margin-top:8px}.columns{display:grid;grid-template-columns:1fr 1fr;gap:28px}.plot{width:100%;height:auto;margin-top:16px}.hash{overflow-wrap:anywhere;font-size:12px}table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;padding:9px;border-bottom:1px solid #e0e7ee;vertical-align:top}th{background:#f2f5f9}code{font-family:Consolas,monospace}.scroll{overflow:auto;max-height:550px}input,select{padding:10px;border:1px solid #c4cfdb;border-radius:5px;margin:5px 8px 12px 0;max-width:95%}input{width:300px}details{margin-top:15px}footer{color:#53657a;font-size:12px;padding:15px}tr[hidden]{display:none}@media(max-width:700px){main{padding:14px}.columns{grid-template-columns:1fr}section{padding:16px}}
</style></head><body><main><h1>PLC-PHY-Lab · 协议与射频分析</h1><p>离线会话解析 · SLAC 衰减 · V2GTP／充电消息 · 已有 IQ 功率谱</p>
<p class="notice">这里解码的是本机已有 PCAP。它不是当前 HackRF 的实时解码，PCAP 与射频记录尚未同步。全频段扫频窗口独立运行。</p>
''' + warning + "".join(sections) + '<section><h2>协议时间线与衰减曲线</h2><p>AAG 是协议报告的分组衰减，横轴采用组编号，不能直接当作 SNR 或 S21。</p>' + embedded_png(protocol_image, "协议时间线与 SLAC 分组衰减") + '</section>' + rf_section + '''<section><h2>逐包查看</h2><p>搜索消息名，例如 <code>CM_MNBC_SOUND</code>、<code>CableCheck</code>。表内保留字段出现次数，不假设一个数据包只包含一条消息。页面最多显示前 5000 个相关数据包，完整选定字段见本地 <code>summary.json</code>。</p><select id="capture"><option value="all">全部文件</option>''' + "".join(options) + '''</select><input id="search" placeholder="搜索消息名称或验证结果"><span id="visible"></span><div class="scroll"><table><thead><tr><th>文件</th><th>帧号</th><th>相对时间 / s</th><th>消息</th><th>选定字段</th><th>验证／提示</th></tr></thead><tbody id="events">''' + "".join(rows) + '''</tbody></table></div></section><footer>本报告为本地自包含文件，不加载外部脚本或服务。原始 PCAP／IQ 保留在本地；不导出密钥、地址、完整 XML 或原始报文。解析工具：''' + escape(report["tshark"]["version"]) + '''</footer></main><script>
const input=document.getElementById('search'),select=document.getElementById('capture'),rows=[...document.querySelectorAll('#events tr')];
function filter(){let count=0;const query=input.value.toLowerCase();for(const row of rows){const show=(select.value==='all'||row.dataset.capture===select.value)&&row.textContent.toLowerCase().includes(query);row.hidden=!show;if(show)count++;}document.getElementById('visible').textContent=count+' 个相关数据包';}
input.addEventListener('input',filter);select.addEventListener('change',filter);filter();
</script></body></html>'''
