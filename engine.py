"""Grounded 2025 annual-report QA. The runtime never loads evaluation data."""
from collections import defaultdict
import hashlib
import json
import re
import unicodedata

import numpy as np
from scipy import sparse
from build_index import ROOT, DATA, INDEX, CHUNKS, Encoder, tokenize

SOURCES = {s['code']:s for s in json.loads((ROOT/'sources.json').read_text(encoding='utf8'))}
SHORT = {'工商银行':'工行','建设银行':'建行','农业银行':'农行','中国银行':'中行','交通银行':'交行',
         '招商银行':'招行','兴业银行':'兴业','中信银行':'中信','民生银行':'民生','浦发银行':'浦发'}
# Canonical name, unit, complete row labels, additional query forms
FIELDS = {
 '归母净利润':('百万元',r'归属(?:于)?(?:本行|上市公司|母公司)(?:股东|所有者|权益持有者)的?净利润|净利润\(归属于母公司股东\)',r'归母(?:净利|利润)|归属于?.{0,13}净利|股东应占利润'),
 '核心一级资本充足率':('%',r'核心一级资本充足率',r'核心一级资本充足率'),
 '一级资本充足率':('%',r'一级资本充足率',r'一级资本充足率'),
 '资本充足率':('%',r'资本充足率',r'资本充足率'),
 '基本每股收益':('元/股',r'基本(?:(?:和|及)稀释)?每股收益',r'每股收益|每股盈利|EPS'),
 '不良贷款率':('%',r'不良贷款(?:率|比率)',r'不良(?:贷款)?率|不良贷款比率|NPL'),
 '拨备覆盖率':('%',r'(?:不良贷款)?拨备覆盖率',r'拨备覆盖'),
 '净息差':('%',r'净利息收益率|净息差',r'净利息收益率|净息差|NIM'),
 '净利差':('%',r'净利差|净利息差',r'净利息?差'),
 '营业收入':('百万元',r'营业收入',r'营业收入|营收'),
 '总资产':('百万元',r'总资产|资产总额|资产总计',r'总资产(?!收益|回报)|资产总(?:额|计)|资产规模'),
 '利润总额':('百万元',r'利润总额',r'利润总额|税前利润'),
 '净利润':('百万元',r'净利润',r'净利润'),
 '利息净收入':('百万元',r'利息净收入|净利息收入',r'利息净收入|净利息收入'),
}
LABELS = {k:re.compile('(?:'+v[1]+')'+r'(?:\(元(?:/股)?\)|\(%\)|\d{1,2}|\(\d{1,2}\))*$') for k,v in FIELDS.items()}


def fold(s):
    return re.sub(r'\s+','',unicodedata.normalize('NFKC',s))


def identify(q):
    return next((k for k,(_,_,rx) in FIELDS.items() if re.search(rx,q,re.I)),'')


def numbers(chunks, *, initial=False):
    """Group candidate rows by metric and issuer, retaining their parent chunk IDs."""
    rows = defaultdict(list)
    for i,c in enumerate(chunks):
        if c['page']>100:
            continue
        if c['type']=='table':
            context = ''
            for raw in c['text'].splitlines():
                cells = [unicodedata.normalize('NFKC',x).strip() for x in raw.split('|') if x.strip()]
                if cells:
                    cells[0]=fold(cells[0])
                # A quarterly title can occupy a row of its own without any '|'.
                # Also recognize monthly ranges when a continuation block loses its title.
                if not initial and re.search(r'分季度|[一二三四1234]季度|1[-—至~]3月.*4[-—至~]6月',fold(raw)):
                    context='quarter'
                if len(cells)<2:
                    continue
                if re.search('季度|一季度|四季度',raw):
                    context='quarter'
                if context=='quarter':
                    continue
                key = next((k for k,rx in LABELS.items() if rx.fullmatch(cells[0])),None)
                if key is None:
                    continue
                unit=FIELDS[key][0]
                # Ignore footnote ordinals, thresholds and blank cells before the current year.
                pattern = r'(?<![\d.])\d{1,3}(?:,\d{3})+(?![\d.])' if unit=='百万元' else r'(?<![\d.])\d{1,3}\.\d{1,3}%?'
                values=[v for val in cells[1:] if not re.search('≥|≤|[<>]|百分点|基点|以上',val)
                        for v in re.findall(pattern,val)]
                if len(values)<2:
                    continue
                num=float(values[0].strip('%').replace(',',''))
                if unit=='百万元':
                    num=int(num)
                rows[key,c['code']].append((i,num,raw,0))
        # For ratios disclosed in the business review without an early summary table.
        if c['page']<=50:
            for key in ('拨备覆盖率','资本充足率','不良贷款率'):
                for match in re.finditer(r'(?<!一级)'+key+r'(?:为|达到|达|升至|降至)?(\d{1,3}\.\d{1,3})[%％]',c['text']):
                    a,b=match.span()
                    snippet=c['text'][max(0,a-25):b+23].strip()
                    rows[key,c['code']].append((i,float(match[1]),snippet,1))
    return rows


def fmt(value,unit):
    return f'{value:,.0f} 百万元' if unit=='百万元' else f'{value:.2f}'+ ('%' if unit=='%' else ' '+unit)


def rank(scores):
    order=np.argsort(-scores,kind='stable')
    ranks=np.empty(len(order),dtype=int)
    ranks[order]=np.arange(1,len(order)+1)
    return ranks


class Engine:
    def __init__(self, *, initial=False):
        self.meta=json.loads((INDEX/'meta.json').read_text())
        if hashlib.sha256(CHUNKS.read_bytes()).hexdigest()!=self.meta['sha256']:
            raise RuntimeError('语料已变化，请重建索引。')
        self.chunks=[json.loads(s) for s in CHUNKS.read_text(encoding='utf8').splitlines()]
        self.rows=numbers(self.chunks,initial=initial)
        self.matrix=sparse.load_npz(INDEX/'bm25.npz')
        self.vocab=json.loads((INDEX/'vocab.json').read_text(encoding='utf8'))
        self.vec=np.load(INDEX/'vectors.npy')
        self.encoder=Encoder()

    def search(self,q):
        ids=sorted({self.vocab[t] for t in tokenize(q) if t in self.vocab})
        bm=np.asarray(self.matrix[:,ids].sum(axis=1)).ravel()
        dense=self.vec @ self.encoder.query(q)
        rrf=1/(60+rank(dense)) + np.where(bm>0,1/(60+rank(bm)),0)
        return bm,dense,rrf

    def ask(self,question):
        q=fold(question)
        codes=[code for code,s in SOURCES.items() if any(n in q for n in (code,s['name'],SHORT[s['name']]))]
        metric=identify(q)
        op='min' if re.search('最[低小少]|从低到高|更低|较低|谁低',q) else 'max' if re.search('最[高大多]|从高到低|更高|较高|谁高',q) else 'lookup'
        unit=FIELDS[metric][0] if metric else ''
        result=dict(question=question,answer='',metric=metric,operation=op,unit=unit,items=[],hits=[],baseline=[],kind='notice')
        if any(y!='2025' for y in re.findall(r'20\d{2}(?!\d)',q)) or re.search('半年报|一季报|中报|三季报|季度|半年度',q):
            result['answer']='当前只支持 2025 年全年或年末的指标。请改用年度口径，或直接查阅报告。'
            return result
        rest=q
        for code in codes:
            name=SOURCES[code]['name']
            rest=rest.replace(name,'').replace(SHORT[name],'').replace(code,'')
        if re.search('平安银行|光大银行|华夏银行|北京银行|浙商银行|宁波银行|南京银行|江苏银行|上海银行|邮储银行|邮政储蓄银行|[0-9]{6}',rest) or (not codes and re.search(r'^[\u4e00-\u9fa5]{2,4}银行',rest) and not re.search('哪家|这些|所有|样本|这批|各家|上市|全部|十家|对比|比较|各大|十家|银行中|请问|各银行',rest)):
            result['answer']='提问中的银行不在当前十家样本内。请从「报告目录」确认银行名称。'
            return result
        bm,dense,rrf=self.search(question)
        order=np.argsort(-rrf,kind='stable')
        def hit(i):
            c=self.chunks[i]
            return {**{k:c[k] for k in ('id','name','code','page','chapter','text','type')},
                    'bm25':round(float(bm[i]),3),'dense':round(float(dense[i]),4),'score':round(float(rrf[i]),6)}
        result['baseline']=[hit(i) for i in order[:5]]
        scope=codes or list(SOURCES)
        pool=[i for i in order if self.chunks[i]['code'] in scope]
        expanded=re.search('同比|环比|增长|变动|增幅|下降|原因|为什么|如何|怎么|影响|定义|解释|计算|变化|占比|趋势|预测|扣非|扣除|稀释|普通股股东|母公司口径|增速|增减|平均值|合计|加总|之和|相差|差多少|净资产收益率',q)
        multi=sum(bool(re.search(rx,q,re.I)) for key,(_,_,rx) in FIELDS.items() if key != metric and key not in metric and key not in ('净利润','资本充足率','一级资本充足率'))>0
        if not metric or expanded or multi:
            result.update(kind='extract',metric='',unit='',hits=[hit(i) for i in pool[:6]])
            if max(dense[pool[:6]]) < .40:
                result.update(kind='notice',answer='未检索到足以支持回答的证据。请尝试写明银行和年报中的业务名称。')
                return result
            sentences=[]
            terms=set(t for t in tokenize(q) if len(t)>1)
            for idx,i in enumerate(pool[:6]):
                for line in re.split(r'(?<=[。！？])|\n',self.chunks[i]['text']):
                    if 16 <= len(line) <= 280 and '|' not in line:
                        overlap=len(terms.intersection(tokenize(line)))
                        if overlap:
                            sentences.append((overlap-idx*.18,idx,line))
            if sentences:
                _,idx,snippet=max(sentences)
                result['hits'].insert(0,result['hits'].pop(idx))
                result['answer']=snippet
            else:
                result['answer']='未找到可直接作答的完整句子。可在下方查阅相关原文。'
            return result
        used=[]
        for code in scope:
            candidates=self.rows.get((metric,code),[])
            if not candidates:
                continue
            # Financial highlights precede notes and quarterly series. Rerank *matching*
            # source blocks within each bank, so one issuer cannot occupy all ten slots.
            def priority(row):
                i,_,_,prose=row
                page=self.chunks[i]['page']
                return float(rrf[i]) + (.055 if page<=35 else 0) - .036*prose - .0013*page
            i,value,quote,_=max(candidates,key=priority)
            c=self.chunks[i]
            used.append(i)
            result['items'].append({**{k:c[k] for k in ('id','name','code','page','chapter')},'value':value,
                                    'quote':quote,'metric':metric,'unit':unit,'formatted':fmt(value,unit)})
        rows=result['items']
        rows.sort(key=lambda r:r['value'],reverse=op!='min')
        chosen=sorted(used,key=lambda i:next(j for j,r in enumerate(rows) if r['id']==self.chunks[i]['id']))
        result['hits']=[hit(i) for i in (chosen+[x for x in pool if x not in chosen])[:max(5,len(rows))]]
        if not rows:
            result['answer']='找到了相关段落，但未识别到口径一致的指标行。请核对下方原文。'
            return result
        first=rows[0]
        when='2025 年末' if metric in {'总资产','拨备覆盖率','不良贷款率','资本充足率','一级资本充足率','核心一级资本充足率'} else '2025 年'
        if len(rows)==1:
            answer=f"{first['name']}{when}的{metric}为 {first['formatted']}。"
        else:
            names='、'.join(r['name'] for r in rows if r['value']==first['value'])
            direction='最低' if op=='min' else '最高'
            answer=f"{when}，{len(rows)} 家银行中{names}的{metric}{direction}，为 {first['formatted']}。"
        if len(rows)<len(scope):
            missing='、'.join(SOURCES[k]['name'] for k in scope if k not in {r['code'] for r in rows})
            answer+=f' {missing}未取得同口径数据，未纳入比较。'
        result.update(kind='metric',answer=answer)
        return result
