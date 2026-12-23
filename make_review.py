"""Regenerate the self-contained 10-question review after both evaluation runs."""
from html import escape as h
from pathlib import Path
import json
base = Path(__file__).resolve().parent
out = base / 'docs' / 'review.html'
def read(name):
    return json.loads((base / (name + '.json')).read_text(encoding='utf-8'))
src = {s['code']: s for s in read('sources')}
gold = read('evaluation/gold')
final, first = read('evaluation/results'), read('evaluation/first-run')
R, F = [{r['id']: r for r in run['results']} for run in [final, first]]
def page(o):
    return f'<a href="{h(src[o["code"]]["url"])}#page={o["page"]}" target="_blank" rel="noopener noreferrer">PDF 第 {o["page"]} 页 ↗</a>'
def index(items):
    return {i['code']:i for i in items}
def fmt(v,u):
    if v is None: return '未返回'
    return (f'{v:,.0f} ' if u=='百万元' else f'{v:,.2f}'+(' ' if u!='%' else ''))+u
def badge(ok):
    return '<span class="tag">通过</span>' if ok else '<span class="tag err">未通过</span>'
def evidence(t,quote='',show=False,label=''):
    raw='\n'.join('<mark>'+h(x)+'</mark>' if quote and x.strip()==quote.strip() else h(x) for x in t['text'].splitlines())
    return f'''<details class="ev" {"open" if show else ""}><summary>{h(label)}{t['name']} · 第 {t['page']} 页 <span class="chapter">{h(t['chapter'])}</span></summary>
    <div class="body"><div class="meta"><code>{t['id']}</code>{page(t)}<span>BM25　{t['bm25']:.3f}</span><span>语义相似度　{t['dense']:.4f}</span><span>RRF 融合分　{t['score']:.6f}</span></div><pre>{raw}</pre></div></details>'''
def panel(g):
    q=g['id'];r=R[q];f=F[q];p=r['prediction'];ref=index(g['references']);checks=index(r['checks']);earlier=index(f['prediction']['items'])
    single=len(ref)==1
    assert r['gold']==g
    tables=[]; ev=[]
    for i,t in enumerate(p['items'],1):
        c=t['code']; old=earlier[c];truth=ref[c];check=checks[c]; diff=old['value']!=truth['value']
        hits=[x for x in p['hits'] if x['id'] in check['selected_ids']]
        tables.append(f'''<tr><td><b>{t['name']}</b> <small>{c}</small></td><td>{h(fmt(truth['value'],g['unit']))}</td><td class="{'wrong' if diff else ''}">{h(old['formatted'])}</td><td class="good">{h(t['formatted'])}</td><td>{page(t)}</td><td>{'命中' if hits else '未命中'} / {'命中' if check['baseline_ids'] else '未命中'}</td></tr>''')
        for x in hits:
            ev.append(evidence(x,t['quote'],single))
    fix=''
    if not f['passed']:
        item=earlier['601328']
        wrong=next(x for x in f['prediction']['hits'] if x['id']==item['id'])
        fix=f'''<section class="callout"><h3>首轮错因 · 交通银行</h3><p>首轮虽然选对了工商银行，却把交行第 13 页的第一季度归母净利润 <b>25,372 百万元</b> 当成全年值。跨行题要求十家银行全部正确，因此本题未通过。</p><p>程序原先跳过了单独成行的“分季度”标题。修正后先识别标题和月份范围，排除季度数据，改取第 11 页全年值 <b>95,622 百万元</b>。</p>{evidence(wrong,item['quote'],False,'首轮误选 · ')}</section>'''
    typ={'lookup':'单行查询','min':'跨行比较 · 升序','max':'跨行比较 · 降序'}[g['operation']]
    return f'''<article id="{q}" hidden><div class="kicker">{q}　/　{typ}</div><h1>{h(g['question'])}</h1>
    <div class="answer"><small>复测答案</small><strong>{h(p['answer'])}</strong></div>
    <div class="pairs"><p><b>标准答案</b>{h(g['answer'])}</p><p><b>首轮答案</b>{h(f['prediction']['answer'])} {badge(f['passed'])}</p><p><b>复测核对</b>{badge(r['passed'])}　银行覆盖 {r['covered']}/{r['expected']}　·　原页命中 {f['selected_hits']}/{f['expected']} → {r['selected_hits']}/{r['expected']}　·　基线命中 {r['baseline_hits']}/{r['expected']}</p></div>
    {fix}<div class="note"><p><b>指标口径</b>{h(g['basis'])}</p><p><b>易错点</b>{h(r['analysis'])}</p></div>
    <h2>逐行核对 <small>共 {len(ref)} 家银行</small></h2><div class="tablewrap"><table><thead><tr><th>银行及代码</th><th>标准值</th><th>首轮</th><th>复测</th><th>复测原页</th><th>入选 / 基线</th></tr></thead><tbody>{''.join(tables)}</tbody></table></div>
    <h2>命中证据 <small>点开查看原文和检索分数</small></h2>{''.join(ev)}
    <details class="baseline"><summary>对照组 · 未过滤的融合结果前 5 条</summary>{''.join(evidence(t,label=f'{i}　') for i,t in enumerate(p['baseline'],1))}</details></article>'''
nav=[]; articles=[]
for g in gold:
    q=g['id'];ref=g['references']
    label=(ref[0]['name'] if len(ref)==1 else '十行')+' · '+g['metric']
    nav.append(f'<a href="#{q}" data-q="{q}"><span>{q}</span>{h(label)}'+(' <i>已修正</i>' if not F[q]['passed'] else '')+'</a>')
    articles.append(panel(g))
a,b=first['summary'],final['summary']
html='''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'"><link rel="icon" href="data:,"><title>作业三 · 银行年报问答十题评测记录</title><style>
:root{--ink:#142f31;--muted:#536c69;--accent:#06695e;--line:#dce5e2;--bg:#f4f7f6;--tint:#e9f5f0}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.7 "Inter","Noto Sans CJK SC","Microsoft Yahei",sans-serif;font-variant-numeric:tabular-nums}h1,h2,h3,p{margin:0}h1{font-size:clamp(20px,2vw,25px);line-height:1.45;margin:4px 0 16px}h2{font-size:17px;margin:22px 0 10px}h3{font-size:15px}a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}a:focus-visible,summary:focus-visible{outline:3px solid #47ac93;outline-offset:2px}small,.chapter,footer,.meta{color:var(--muted);font-size:12px;font-weight:400}.wrap{width:min(1216px,94%);margin:auto}header{background:#fff;border-bottom:1px solid var(--line)}header .wrap,.brand,.stats,.meta{display:flex;align-items:center}header .wrap{justify-content:space-between;min-height:65px;gap:10px;flex-wrap:wrap;padding:10px 0}.brand{gap:10px;font-size:19px;font-weight:700}.tag,.year,i{font-size:12px;font-weight:600;background:var(--tint);padding:2px 7px;border-radius:5px;color:var(--accent);white-space:nowrap}.stats{gap:0;margin:20px 0;border:1px solid var(--line);background:white;border-radius:13px;padding:16px 0}.stats>div{padding:0 24px;flex:1;border-left:1px solid var(--line)}.stats>div:first-child{border:none}.stats strong{display:block;font:650 26px/1.35 Arial,sans-serif;margin-top:3px;color:var(--accent)}.stats strong span{font-size:16px;color:var(--muted)}.grid{display:grid;grid-template-columns:266px minmax(0,1fr);gap:18px;align-items:start}nav,article,.method{background:white;border:1px solid var(--line);border-radius:13px}nav{padding:12px;position:sticky;top:12px}nav h2{margin:0 10px 10px;font-size:15px}nav a{display:flex;gap:9px;align-items:center;padding:10px 9px;border-radius:7px;color:var(--ink);font-size:13px;font-weight:500}nav a span{font-size:12px;color:var(--muted)}nav a:hover{background:var(--bg);text-decoration:none}nav a[aria-current]{color:var(--accent);background:var(--tint);font-weight:700}i{font-style:normal;font-size:10px;padding:0 4px;margin-left:auto}i,.err,.wrong{background:#fff1de;color:#924506}article{padding:23px 26px}.kicker,.good{color:var(--accent);font-weight:650}.kicker{font-size:12px;letter-spacing:.045em}.answer{background:var(--tint);border-radius:9px;padding:12px 16px;margin-bottom:14px}.answer small,.answer strong{display:block;color:var(--accent)}.answer strong{font-size:18px;margin-top:3px}.pairs p,.note p{display:grid;grid-template-columns:76px 1fr;align-items:baseline;display:block;padding-left:76px;position:relative}.pairs p>b,.note p>b{position:absolute;left:0;color:var(--muted);font-weight:500}p+p{margin-top:6px}.note{margin-top:16px;border-top:1px solid var(--line);padding-top:15px}.callout{border:1px solid #ebd2ac;background:#fffbf3;border-radius:9px;padding:14px;margin:16px 0}.callout h3{color:#924506;margin-bottom:5px}.callout details{margin-top:10px}h2 small{margin-left:9px}.tablewrap{overflow-x:auto;border:1px solid var(--line);border-radius:9px}table{border-collapse:collapse;width:100%;text-align:left;white-space:nowrap;font-size:13px}th,td{padding:9px 11px;border-bottom:1px solid var(--line)}th{font-weight:500;color:var(--muted);background:var(--bg)}tr:last-child td{border-bottom:0}td:nth-child(n+2):nth-child(-n+4),th:nth-child(n+2):nth-child(-n+4){text-align:right}td small{display:block;line-height:1.3}summary{cursor:pointer;font-weight:600;padding:10px 13px;overflow-wrap:anywhere}summary::marker{color:var(--accent)}.ev{background:#fff;border:1px solid var(--line);border-radius:8px;margin:7px 0;overflow:hidden}.chapter{margin-left:12px}.body{padding:0 13px 13px}.meta{gap:4px 16px;flex-wrap:wrap}code{color:var(--accent);font-size:12px}pre{padding:12px;margin:10px 0 0;white-space:pre-wrap;overflow-wrap:anywhere;max-height:340px;overflow:auto;border-radius:6px;background:var(--bg);font:13px/1.85 "SFMono-Regular",Consolas,"Noto Sans CJK SC",monospace}mark{background:#c8ebdc;color:#074f43;font-weight:bold}.method,.baseline{margin-top:14px}.method{padding:3px 10px}.method p{padding:0 13px 10px;color:var(--muted)}.baseline>summary{padding-left:0;color:var(--muted)}footer{padding:18px 0 32px;text-align:center}
@media(max-width:900px){.grid{display:block}nav{position:static;display:flex;overflow:auto;gap:4px;margin-bottom:12px;padding:7px}nav h2{display:none}nav a{white-space:nowrap}.stats>div{padding:0 15px}article{padding:18px}.stats strong{font-size:22px}}@media(max-width:580px){.stats{display:grid;grid-template-columns:1fr 1fr;row-gap:13px;margin:12px 0}.stats>div:nth-child(3){border-left:0}.brand{font-size:17px}.pairs p,.note p{padding-left:0}.pairs p>b,.note p>b{position:static;display:block}.chapter{display:block;margin-left:15px}.answer strong{font-size:16px}h2 small{font-size:11px}article{padding:15px}body{font-size:13px}}@media print{nav,footer{display:none}.grid{display:block}article[hidden]{display:block!important}article{break-before:page;border:0}.ev,.tablewrap{break-inside:avoid}.tablewrap,pre{overflow:visible;max-height:none}body{background:white}.wrap{width:100%}}
</style></head><body><header><div class="wrap"><div class="brand"><svg width="35" height="35" viewBox="0 0 36 36" aria-hidden="true"><rect width="36" height="36" rx="9" fill="#06695e"/><path d="M8 14 18 8l10 6M8 16h20M10 19v6m5-6v6m6-6v6m5-6v6M8 28h20" fill="none" stroke="white" stroke-width="1.8" stroke-linecap="round"/></svg>银行年报问答 <span class="year">2025</span></div><div><b>作业三 · 十题评测记录</b>　<small>离线回放</small></div></div></header>'''
html+=f'''<main class="wrap"><div class="stats"><div><small>首轮答对</small><strong>{a['passed']} <span>/ {a['questions']} 题</span></strong></div><div><small>复测答对</small><strong>{b['passed']} <span>/ {b['questions']} 题</span></strong></div><div><small>复测原页命中</small><strong>{b['selected_hits']} <span>/ {b['references']} 条</span></strong></div><div><small>未过滤基线命中 · 前 5 条</small><strong>{b['baseline_hits']} <span>/ {b['references']} 条</span></strong></div></div>
<div class="grid"><nav aria-label="选择题目"><h2>评测题目</h2>{''.join(nav)}</nav><div>{''.join(articles)}<details class="method"><summary>评分方法与数据说明</summary>{''.join('<p>'+h(line)+'</p>' for line in final['method'])}<p>检索分数来自已保存的运行记录，RRF 按各路排名的倒数相加，常数为 60。分数用于排序，不代表答案正确的概率。</p><p>本页回放同一组题目的两轮实测结果，未运行实时问答。页码从 PDF 封面起算。点击来源链接才会联网打开巨潮资讯原件，部分浏览器需要手动跳到指定页。</p></details></div></div>
<footer>10 份 2025 年度报告　·　8 道单行查询与 2 道跨行比较　·　离线回放，原始 PDF 链接需联网</footer></main>'''
html+='''<script>
function show(){
 const menu=Array.from(document.querySelectorAll('[data-q]'));
 const chosen=menu.find(x=>x.hash===location.hash)||menu[0];
 menu.forEach(a=>{const active=a===chosen;if(active)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');document.getElementById(a.dataset.q).hidden=!active});
 if(innerWidth<901){const nav=chosen.parentElement;nav.scrollLeft=chosen.offsetLeft-nav.offsetLeft-14}
 window.scrollTo(0,0);
}
window.addEventListener('hashchange',show);show();
</script></body></html>'''
out.write_text(html, encoding='utf-8')
print(out,out.stat().st_size,len(articles),html.count('<mark>'))
