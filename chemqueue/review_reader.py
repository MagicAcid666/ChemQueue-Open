"""Script-free reader and vector plots for a projected ChemQueue evidence record.

Records have already passed the privacy projection. Render only the public fields,
never the original desktop plan, SVG, source objects, or names of local files.
"""
from html import escape
import math
import re


_BLUE = '#2160a8'
_GREEN = '#007669'
_FG = '#132f39'
_SUB = '#4e6570'
_COLORS = (_GREEN, _BLUE, '#b45309', '#813d89')
_WIDTH = 1056
_CONTROLS = re.compile('[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff\ufffe\uffff]')


def _safe(value):
    return escape(_CONTROLS.sub(' ', str(value)))


def _text(x, y, value, size=14, color=_FG, weight=400, align='middle'):
    return (f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{align}" fill="{color}" '
            f'font-size="{size}" font-weight="{weight}">{_safe(value)}</text>')


def _line(x1, y1, x2, y2, color, width=1, dash=''):
    dotted = f' stroke-dasharray="{dash}"' if dash else ''
    return (f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" '
            f'stroke="{color}" stroke-width="{width}" stroke-linecap="round"{dotted}/>')


def _number(v, places):
    if v is None:
        return '—'
    if (abs(v) >= 1e5 or 0 < abs(v) < 10**-places):
        return f'{v:.3e}'.replace('-', '−')
    return f'{v:.{places}f}'.replace('-', '−') if v else f'{0:.{places}f}'


def _scale(values):
    vals = [0.]
    for v in values:
        if v is None:
            continue
        if type(v) not in (float,int) or not math.isfinite(v):
            raise ValueError('图中存在无效数值，请检查分析结果。')
        vals.append(v)
    low, high = min(vals), max(vals)
    if low == high:
        return -1., 1., [0.]
    span = high-low
    rough = span/4
    if not math.isfinite(rough) or rough < 1e-300:
        raise ValueError('数值范围超过可绘图范围。')
    base = 10.0**math.floor(math.log10(rough))
    step = min([base*n for n in (1,2,2.5,5,10)], key=lambda n: abs(span/n-4))
    ticks = [n*step for n in range(math.ceil(low/step-1e-10), math.floor(high/step+1e-10)+1)]
    return low, high, ticks


def _grid(out, x1, y1, x2, y2, scale):
    low, high, ticks = scale
    def y(value):
        return y1+(high-value)/(high-low)*(y2-y1)
    for tick in ticks:
        row = y(tick)
        out.append(_line(x1,row,x2,row,'#dce5e8' if tick else '#8da8ae',1,'' if tick else '4 4'))
        out.append(_text(x1-12,row+5,f'{tick:.6g}'.replace('-','−'),13,_SUB,align='end'))
    return y


def _energy(record):
    plot = record['chart']
    metric = 'ΔG' if plot['metric']=='G' else 'ΔE'
    digits = 6 if plot['unit']=='Eh' else 2
    channels = plot['channels']
    scale = _scale(s['value'] for c in channels for s in c['steps'])
    # Long paths share their boundary station. Never draw through a missing value.
    segments = []
    for i,channel in enumerate(channels):
        steps = channel['steps']
        start = 0
        while start < len(steps):
            stop = min(start+7,len(steps))
            title = channel['name']
            if len(steps)>7:
                title += f'   ·   {start+1}–{stop} / {len(steps)}'
            segments.append((title,steps[start:stop],_COLORS[i%len(_COLORS)]))
            if stop == len(steps):
                break
            start = stop-1
    def panel(out,x,y,w,part):
        title,steps,color = part
        out.append(_line(x+24,y+17,x+46,y+17,color,4))
        out.append(_text(x+58,y+23,title,17,color,700,'start'))
        left,right=x+88,x+w-20
        ordinate = _grid(out,left,y+64,right,y+217,scale)
        dx = (right-left)/len(steps)
        half = min(35,dx*.255)
        previous = None
        for i,s in enumerate(steps):
            name = s['name']
            ts = s['kind']=='ts'
            x0 = left+dx*(i+.5)
            v = s['value']
            out.append(_text(x0,y+251,name+(' ‡' if ts else ''),14,_FG,700))
            if v is None:
                previous = None
                out.append(_text(x0,y+133,'缺值',14,_SUB))
                continue
            y0 = ordinate(v)
            if previous:
                out.append(_line(*previous,x0-half,y0,color,1.6,'5 5'))
            previous = (x0+half,y0)
            out.append(_line(x0-half,y0,*previous,color,4))
            out.append(_text(x0,y0-10,_number(v,digits),16,color,700))
            if ts and s.get('barrier') is not None:
                out.append(_text(x0,y+274,metric+'‡ '+_number(s['barrier'],digits),13,_SUB,600))
    cols = 2 if len(channels)>1 and all(len(c['steps'])<=3 for c in channels) else 1
    caption = f'相对能级  {metric}   ·   {plot["unit"]}'
    note = '各通道共用纵轴。‡ 表示过渡态，正向能垒以相邻前态为基准。虚线仅连接相邻已知驻点。'
    return caption,note,segments,panel,cols,290


def _wave(record):
    def spread(row):
        values = [v for v in row['values'] if v is not None]
        return max(values)-min(values) if values else -1
    groups = []
    for kind,title in [('bond','Mayer 总键级  ·  无量纲'),('charge','Hirshfeld 电荷  ·  e')]:
        rows = [s for s in record['chart']['series'] if s['kind']==kind]
        if rows:
            groups.append((title,sorted(rows,key=spread,reverse=True)[:4],len(rows)))
    def panel(out,x,y,w,part):
        title,rows,total = part
        out.append(_text(x+24,y+23,title,17,_FG,700,'start'))
        phrase = f'前 4 / {total} 项' if total>4 else f'{total} 项'
        out.append(_text(x+w-24,y+23,phrase,13,_SUB,align='end'))
        scale = _scale(v for r in rows for v in r['values'])
        left,right=x+92,x+w-24
        ordinate = _grid(out,left,y+54,right,y+206,scale)
        pos = [x+185+(w-259)*i/2 for i in range(3)]
        for idx,stage in enumerate(('R','TS','P')):
            out.append(_text(pos[idx],y+237,stage,14,_FG,700))
        out.append(_line(x+22,y+250,right,y+250,'#d9e4e7'))
        for j,row in enumerate(rows):
            color,base = _COLORS[j],y+274+j*26
            values = row['values']
            if len(values)!=3:
                raise ValueError('波函数比较图需要 R、TS、P 三个数值。')
            out.append(_line(x+24,base-5,x+38,base-5,color,3))
            out.append(_text(x+46,base,row['label'],13,color,700,'start'))
            prev = None
            for i,v in enumerate(values):
                x0 = pos[i]
                out.append(_text(x0,base,_number(v,5),14,_FG,500))
                if v is None:
                    prev=None
                    continue
                point=x0,ordinate(v)
                if prev:
                    out.append(_line(*prev,*point,color,2.25))
                prev=point
            for i,v in enumerate(values):
                if v is not None:
                    out.append(f'<circle cx="{pos[i]:.2f}" cy="{ordinate(v):.2f}" r="5" fill="{color}" '
                               'stroke="#fff" stroke-width="1.5"/>')
    return ('沿反应路径的变化','编号沿用 TS。每类按三点极差从大到小展示前四项，完整数值见明细表。两类指标独立标度。',
            groups,panel,len(groups),370)


def _plots(record,split=False):
    title,note,parts,draw,cols,step = (_wave(record) if record['kind']=='wave' else _energy(record))
    if not parts:
        raise ValueError('复核记录缺少可供绘图的数值。')
    rows = [parts[i:i+cols] for i in range(0,len(parts),cols)]
    for sub in ([[row] for row in rows] if split else [rows]):
        h = 86 + step*len(sub)
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{_WIDTH}" height="{h}" '
               f'viewBox="0 0 {_WIDTH} {h}" role="img" aria-label="{_safe(title)}" '
               'font-family="Arial, Microsoft YaHei, sans-serif">',
               f'<title>{_safe(title)}</title><desc>{_safe(note)}</desc>',
               '<rect width="100%" height="100%" fill="#fff"/>',
               _text(24,33,title,20,_FG,700,'start'),_text(24,58,note,14,_SUB,align='start'),
               _line(24,74,_WIDTH-24,74,'#d9e4e7')]
        if record.get('example'):
            out.append(_text(_WIDTH-24,33,'示例数据',15,_SUB,700,'end'))
        for i,row in enumerate(sub):
            y = 84+step*i
            if i:
                out.append(_line(24,y-4,_WIDTH-24,y-4,'#d9e4e7'))
            if len(row)>1:
                out.append(_line(_WIDTH/2,y+4,_WIDTH/2,y+step-17,'#d9e4e7'))
            for j,part in enumerate(row):
                draw(out,j*_WIDTH/len(row),y,_WIDTH/len(row),part)
        yield ''.join(out)+'</svg>'


def chart(record):
    """Standalone SVG, without a declaration or dependencies."""
    return next(_plots(record)).encode('utf8')


_CSS = """
*{box-sizing:border-box}
:root{color-scheme:light dark;--bg:#f3f7f7;--card:#fff;--soft:#f0f7f5;--ink:#112e38;
 --sub:#506871;--line:#d6e2e4;--accent:#006e60;--num:#1a517e;--warn:#8a4811;--warm:#fff6e9}
@media(prefers-color-scheme:dark){:root{--bg:#111e23;--card:#192b31;--soft:#20383d;--ink:#eff8f8;
 --sub:#b5cacc;--line:#355059;--accent:#70dfc8;--num:#98ccfc;--warn:#ffd495;--warm:#463729}}
body{margin:0;color:var(--ink);background:var(--bg);font:15px/1.65 "Segoe UI","Microsoft YaHei",sans-serif;
 font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
main{max-width:1160px;margin:auto;padding:0 28px 42px}
header,nav,.row,.section-title,footer{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header{min-height:64px;border-bottom:1px solid var(--line);font-size:14px}
.brand{font:700 19px "Segoe UI",sans-serif;letter-spacing:-.3px}
.mark{display:inline-block;background:#007c6b;border-radius:7px;color:white;font-size:14px;line-height:28px;
 text-align:center;width:28px;margin-right:8px;vertical-align:2px}
nav{margin-left:auto;gap:18px}
a{color:var(--accent);text-decoration:none;font-weight:600}
a:hover,a:focus{text-decoration:underline}
h1,h2,p,dl,dd{margin:0}
h1{font-size:30px;line-height:1.3;letter-spacing:-.4px}
h2{font-size:18px;line-height:1.5}
p,.sub,dt,footer{color:var(--sub)}
.head{padding:24px 0 18px}
.head p{margin-top:8px}
.tag{border:1px solid var(--line);color:var(--accent);border-radius:25px;padding:3px 11px;
 font-weight:600;font-size:13px;background:var(--soft)}
dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:14px;padding:17px 20px;
 background:var(--card);border:1px solid var(--line);border-radius:13px}
dt{font-size:13px}
dd{font-weight:600}
figure{margin:16px 0 0;overflow:auto;background:white;border:1px solid var(--line);border-radius:12px}
svg{display:block;width:100%;min-width:790px;height:auto}
.row{justify-content:space-between;margin:15px 0}
section{margin-top:24px;scroll-margin-top:16px}
section:target h2{color:var(--accent)}
.section-title{margin-bottom:11px}
.num{font-weight:700;color:var(--accent);font-size:15px}
.note,.warning{padding:14px 19px;background:var(--card);border-left:4px solid var(--accent);
 border-radius:3px 9px 9px 3px;margin-top:15px}
.note ul{padding-left:20px;margin:6px 0 0;color:var(--sub);font-size:14px}
.note li+li{margin-top:5px}
.warning{color:var(--warn);background:var(--warm);border-color:var(--warn)}
.index{display:flex;gap:7px 20px;flex-wrap:wrap;padding:14px 0 17px;border-bottom:1px solid var(--line);font-size:14px}
.index a{max-width:100%}
.scroll{overflow-x:auto;border-radius:11px;border:1px solid var(--line);background:var(--card)}
table{border-spacing:0;width:100%;font-size:14px;line-height:1.55}
th,td{vertical-align:top;text-align:left;padding:10px 13px;min-width:80px;max-width:470px}
th{background:var(--soft);font-size:13px;color:var(--sub);min-width:84px;word-break:normal}
td{border-top:1px solid var(--line);white-space:pre-wrap}
td:first-child{font-weight:600;color:var(--num)}
td.numeric,th.numeric{text-align:right}
td.numeric{white-space:nowrap}
td.hash{font:12px/1.7 Consolas,monospace;min-width:230px}
td.long{font-size:13px;min-width:230px}
tr:hover td{background:var(--soft)}
code{background:var(--soft);color:var(--ink);border-radius:5px;padding:2px 5px;font:14px/1.6 Consolas,monospace}
footer{justify-content:space-between;font-size:13px;border-top:1px solid var(--line);padding-top:18px;margin-top:28px}
small{font-size:13px;color:var(--sub)}
@media(max-width:670px){main{padding:0 14px 24px}header{padding:12px 0;gap:6px 12px}nav{width:100%;gap:16px}h1{font-size:24px}
 h2{font-size:16px}.head{padding:18px 0 13px}dl{grid-template-columns:repeat(2,minmax(0,1fr));padding:12px}
 th,td{padding:9px}figure,table{scrollbar-width:thin}.note{padding:12px}.section-title{gap:8px}}
@page{size:A4 landscape;margin:12mm}
@media print{
 :root{color-scheme:light;--bg:white;--card:white;--soft:#f0f7f5;--ink:#112e38;--sub:#425860;
 --line:#c8d6d9;--accent:#006e60;--num:#1a517e;--warn:#823a00;--warm:#fff6e9}
 body{font-size:11pt}main{max-width:none;padding:0}header{min-height:34px}nav,.index,footer a,main>.row{display:none}
 h1{font-size:21pt}.head{padding:10px 0}dl{padding:10px;grid-template-columns:repeat(auto-fit,minmax(140px,1fr))}h2{font-size:14pt}
 figure,.scroll{overflow:visible}svg{min-width:0}figure,tr{break-inside:avoid}
 .section-title{break-after:avoid}table{table-layout:fixed}thead{display:table-header-group}
 th,td,td.hash,td.long,td.numeric{min-width:0;font-size:8pt;white-space:normal;padding:4px}
 .scroll{border-radius:0}section{margin-top:14px}a{color:inherit}}
"""


def _size(n):
    if n < 1024:
        return f'{n} B'
    for power,unit in ((3,'GiB'),(2,'MiB'),(1,'KiB')):
        if n >= 1024**power:
            return f'{n/1024**power:.2f} {unit}'


def _cell(v, numeric):
    if v is None:
        return '<td class="numeric">—</td>' if numeric else '<td>—</td>'
    if type(v) in (int,float):
        if not math.isfinite(v):
            raise ValueError('复核表包含无效数值。')
        return '<td class="numeric">'+_safe(format(v,'.12g') if isinstance(v,float) else v)+'</td>'
    value = str(v)
    kind = 'hash' if re.fullmatch('[a-fA-F0-9]{64}',value) else 'long' if len(value)>32 else ''
    return ('<td class="'+kind+'">' if kind else '<td>')+_safe(value)+'</td>'


def _table(title, cols, rows):
    if not rows:
        return '<p>暂无记录。</p>'
    if any(len(row)!=len(cols) for row in rows):
        raise ValueError('请核对复核表的列数。')
    numeric = [all(r[k] is None or type(r[k]) in (int,float) for r in rows) for k in range(len(cols))]
    out = [f'<div class="scroll" role="region" tabindex="0" aria-label="{_safe(title)}">',
           '<table><thead><tr>']
    for label,is_number in zip(cols,numeric):
        css = ' class="numeric"' if is_number else ''
        out.append(f'<th scope="col"{css}>{_safe(label)}</th>')
    out.append('</tr></thead><tbody>')
    for row in rows:
        out.extend(('<tr>',*(_cell(v,n) for v,n in zip(row,numeric)),'</tr>'))
    return ''.join(out)+'</tbody></table></div>'


def render(record):
    """Self-contained, inert HTML with split plots for landscape printing."""
    title = _safe(record['title'])
    anchors = [('profile','图表'),('details','计算依据'),('files','附件与核验')]
    out = ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
           '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
           'style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           f'<title>{title} · ChemQueue</title><style>{_CSS}</style></head><body>',
           '<main id="top"><header><span class="brand"><span class="mark">CQ</span>ChemQueue</span>'
           '<span class="sub">科研结果复核</span><nav>',
           *(f'<a href="#{key}">{label}</a>' for key,label in anchors),
           '</nav></header><div class="head" id="profile"><div class="row" style="margin:0;justify-content:flex-start">',
           f'<h1>{title}</h1><span class="tag">',
           '示例数据' if record.get('example') else '离线复核',
           '</span></div>',f'<p>{_safe(record["subtitle"])}</p></div>']
    if record['summary']:
        out.append('<dl>')
        for field in record['summary']:
            out.append(f'<div><dt>{_safe(field["label"])}</dt><dd>{_safe(field["value"])}</dd></div>')
        out.append('</dl>')
    for svg in _plots(record,True):
        out.append('<figure tabindex="0" aria-label="可横向滚动的比较图">'+svg+'</figure>')
    out.append('<div class="row"><small>窄屏可左右滑动图表。精确数值见 evidence.json。</small>'
               '<a href="#files">如何核对文件完整性 ↓</a></div>')
    tables = record['tables']
    out.append('<section id="details"><h2>计算依据与明细</h2><div class="index">')
    for i,tab in enumerate(tables,1):
        out.append(f'<a href="#table-{i}">{i:02d}　{_safe(tab["title"])}</a>')
    out.append('</div></section>')
    if record['notes']:
        out.append('<aside class="note"><b>核对要点</b><ul>')
        out.extend('<li>'+_safe(note)+'</li>' for note in record['notes'])
        out.append('</ul></aside>')
    for i,tab in enumerate(tables,1):
        rows = tab['rows']
        out.append(f'<section id="table-{i}"><div class="section-title"><span class="num">{i:02d}</span>'
                   f'<h2>{_safe(tab["title"])}</h2><small>{len(rows)} 条</small></div>')
        out.extend((_table(tab['title'],tab['columns'],rows),'</section>'))
    out.append('<section id="files"><div class="section-title"><h2>附件与完整性核验</h2></div>')
    files = record.get('attachments',[])
    if files:
        out.append(_table('所选附件',['包内文件','用途','大小','SHA-256'],[
            [a['name'],a['label'],_size(a['size']),a['sha256']] for a in files]))
        out.append('<p class="warning">原始附件正文可能包含路径、账号、项目名或未公开的结构。请在转交前逐份核对。</p>')
    else:
        out.append('<p>本包未附带额外文件。来源摘要用于对照原件。</p>')
    out.append('<aside class="note"><b>复核步骤</b><ul>'
               '<li>请先用 ChemQueue 独立核验原始 ZIP。如已从可信渠道取得整包 SHA-256，请另行比对。</li>'
               '<li>仅在信任来源时，可进入解压目录，用标准 Python 运行 <code>python -I -B verify.py</code> 核验该目录。</li>'
               '<li>查看 manifest.json 中的文件清单，对照 evidence.json 原始数值、tables.csv 明细及 chart.svg 图表。</li>'
               '<li>校验可以发现文件与摘要不一致，无法证明发送者身份或科研结论。此页面不会自动运行核验程序。</li>'
               '</ul></aside></section><footer><span>ChemQueue　·　本地只读报告</span>'
               '<a href="#top">返回顶部 ↑</a></footer></main></body></html>')
    return ''.join(out).encode('utf8')

