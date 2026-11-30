"""Build a standalone local HTML view of the recorded HackRF recheck."""
import argparse
import base64
import html
import json
from pathlib import Path


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--analysis-dir',type=Path,default=Path(__file__).with_name('evidence')/'analysis')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    s=json.loads((args.analysis_dir/'summary.json').read_text(encoding='utf-8'))
    if s.get('schema')!='plc-phy-lab.rf-recheck-results.v1':
        raise ValueError('Unsupported result schema')
    rows=[]
    for record in s['records']:
        c=record['center_frequency_hz']/1e6
        gain=record['receiver']
        p=record['conditional_power']
        value=p['conditional_signal_to_background_db'] if p else None
        ratio=f'{value:.1f} dB' if value is not None else '不报告'
        if record['psd_status'].startswith('rejected'):
            status='数字触顶约 60.3%，拒绝用于定量测量'
        elif p and p['status']=='inconclusive_background_changed':
            status='所选前后背景相差约 5.21 dB，估算条件不成立'
        elif p:
            status='候选突发相对相邻背景的条件性估算，PLC 身份待确认'
        else:
            status='降增益后未触顶；启动后未分离出可用于估算的突发'
        rows.append(f'<tr><td>{c-4:g}–{c+4:g} MHz</td><td>{gain["if_gain_db"]}/{gain["vga_gain_db"]}</td><td><strong>{ratio}</strong></td><td>{status}</td></tr>')
    def image(name,caption):
        data=base64.b64encode((args.analysis_dir/name).read_bytes()).decode('ascii')
        return '<figure><img alt="'+html.escape(caption)+'" src="data:image/png;base64,'+data+'"><figcaption>'+html.escape(caption)+'</figcaption></figure>'
    text='''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>HackRF 实测 · PSD 与条件性 SNR</title><style>
body{font-family:Segoe UI,Microsoft YaHei,sans-serif;background:#edf2f7;color:#22344a;margin:0}main{max-width:1180px;margin:auto;padding:26px}h1{font-size:29px}h2{font-size:21px}p{line-height:1.8}section{background:white;border:1px solid #d5e0eb;padding:22px;border-radius:12px;margin:20px 0}.notice{border-left:4px solid #c68e22;background:#fff3d6;padding:12px 18px}.cards{display:flex;gap:20px;flex-wrap:wrap}.card{background:#f0f6ff;padding:20px 30px;border-radius:10px}.card strong{display:block;font-size:32px;color:#175da1}.card span{display:block;margin-top:8px}table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:12px;border-bottom:1px solid #dde5ee}th{background:#f0f5fa}figure{margin:12px 0}img{max-width:100%;height:auto}figcaption{font-size:13px;color:#596a80;line-height:1.7}.scroll{overflow:auto}summary{cursor:pointer;font-weight:600}code{font-family:Consolas,monospace}@media(max-width:700px){main{padding:12px}section{padding:14px}}
</style></head><body><main><h1>HackRF 实测：PSD 与条件性 SNR</h1><p>2026-11-30 16:09–16:12（UTC+08:00） · 五段新 IQ · 每段 2 秒 · 10 MS/s · 接收模式</p>
<p class="notice">这份报告来自刚采集的 HackRF IQ。PSD 已计算，部分频带可给出条件性信号／背景比；目前没有从射频波形解码出 SLAC 或 V2GTP。</p>
<section><h2>本次结果</h2><div class="cards"><div class="card"><strong>8.8 dB</strong><span>16–24 MHz · 选定突发</span></div><div class="card"><strong>10.6 dB</strong><span>22–30 MHz · 选定突发</span></div><div class="card"><strong>未解码</strong><span>SLAC／V2GTP 射频数据</span></div></div>
<p>上述数值只对选定测点、时间段与频带成立。尚未确认候选突发的 PLC 身份、背景中没有目标信号，以及模拟接收链的线性；不能作为芯片接收端或整个 2–30 MHz 的 SNR。</p><div class="scroll"><table><thead><tr><th>分析频带</th><th>IF/VGA 增益 / dB</th><th>条件性比值</th><th>判定</th></tr></thead><tbody>'''+''.join(rows)+'''</tbody></table></div></section>
<section><h2>突发与背景 PSD</h2><p>采用同一记录的突发和前后背景，以线性功率计算 <code>10 log10((P_on − P_background) / P_background)</code>。它不是峰值减去频谱中位数。两段背景不一致时不报告 SNR。</p>'''+image('conditional_power.png','黄色为选定突发，蓝色为候选背景。中间一行背景含另一次突发，SNR 保持未知。')+'''</section>
<section><h2>分频带 PSD 与连续功率</h2><p>PSD 单位为 <code>dB re 1 sample-unit²/Hz</code>，尚未标定为 dBm/Hz。各段依次采集，不能拼成同一报文的全频段波形。中心 ±50 kHz 排除；第一段与降增益段也不能直接比较射频绝对电平。</p>'''+image('psd_and_power.png','保留过载记录用于说明问题；2–10 MHz 降增益后的记录位于最下面。所有记录前 5 ms 从定量分析排除。')+'''</section>
<section><details><summary>采集与证据范围</summary><p>设备沿用 HackRF One、MICU300A-S（明确为 -S）、VLM-33W-2W-S+、VAT-30A+。整根电缆含 CP／PE 穿环、移除 VAT-10A+ 来自此前用户报告，未重新物理核验。</p><p>五段记录均为 40,000,000 字节，未报告 USB 溢出；样本连续性与模拟线性仍未独立验证。原始 IQ 保留本地，文件散列、元数据、参数、图表和分析脚本记录在 EXP-0008。没有发射或主动协议交互。</p><p>此前从旧 PCAP 解析到的 SLAC／V2GTP，不构成本次 HackRF 的解码证据。此报告没有将旧 PCAP 叠加到射频时间线上。</p></details></section></main></body></html>'''
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x',encoding='utf-8',newline='\n') as f:
        f.write(text)
    print(args.output)


if __name__=='__main__':
    main()
