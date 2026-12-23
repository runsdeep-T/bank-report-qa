"""Local, read-only web interface. Only explicitly listed reports can be viewed."""
import argparse
from functools import lru_cache
import json
import re
from threading import Lock
from urllib.parse import quote

from flask import Flask, Response, abort, jsonify, request, send_file
import pymupdf as fitz
from engine import Engine, SOURCES
from build_index import DATA, ROOT

app = Flask(__name__,static_folder=None)
app.config['MAX_CONTENT_LENGTH']=4096
app.json.ensure_ascii=False
engine = Engine()
pdf_lock=Lock()
search_lock=Lock()
byid={c['id']:c for c in engine.chunks}


@app.get('/')
def home():
    return send_file(ROOT/'web'/'index.html')


@app.get('/api/library')
def library():
    return jsonify(sources=list(SOURCES.values()),meta=engine.meta)


@lru_cache(maxsize=100)
def cached(q):
    return engine.ask(q)


@app.get('/api/ask')
def ask():
    q=request.args.get('q','').strip()
    if not 1<=len(q)<=180:
        return jsonify(error='请输入 1 至 180 字的问题。'),400
    with search_lock:
        result=cached(q)
    return jsonify({k:v for k,v in result.items() if k!='baseline'})


@app.get('/api/evaluation')
def assessment():
    path=ROOT/'evaluation'/'results.json'
    if not path.exists():
        return jsonify(error='请先执行 python evaluate.py 生成评测。'),404
    obj=json.loads(path.read_text(encoding='utf8'))
    first=path.with_name('first-run.json')
    return jsonify(summary=obj['summary'],first=json.loads(first.read_text(encoding='utf8'))['summary'] if first.exists() else None,
                   questions=[dict(id=r['gold']['id'],q=r['gold']['question'],passed=r['passed'],note=r['analysis']) for r in obj['results']])


@app.get('/report/<code>')
def report(code):
    if code not in SOURCES:
        abort(404)
    return send_file(DATA/'reports'/f'{code}.pdf',mimetype='application/pdf',conditional=True)


@lru_cache(maxsize=128)
def render(chunk_id,number,full):
    c=byid[chunk_id]
    with fitz.open(DATA/'reports'/f"{c['code']}.pdf") as doc:
        pg=doc[c['page']-1]
        rect=pg.rect
        flags=fitz.TEXT_PRESERVE_WHITESPACE|fitz.TEXT_IGNORE_ACTUALTEXT
        words=pg.get_text('words',flags=flags)
        matches=[fitz.Rect(w[:4]) for w in words if w[4].replace(',','').strip('%％()（）')==number.replace(',','').strip('%％')]
        if not matches and number:
            matches=pg.search_for(number,flags=flags)
        if not matches:
            first=next((s.strip()[:10] for s in c['text'].splitlines() if len(s.strip())>3),'')
            matches=pg.search_for(first,flags=flags) if first else []
        y=(matches[0].y0+matches[0].y1)/2 if matches else rect.height*.32
        if matches and number:
            band=fitz.Rect(rect.width*.075,y-7.2,rect.width*.925,y+7.2)
            pg.draw_rect(band,color=None,fill=(1,.80,.25),fill_opacity=.32,overlay=True)
        if not full:
            height=rect.width*.46
            top=max(0,min(rect.height-height,y-height*.49))
            rect=fitz.Rect(rect.width*.065,top,rect.width*.935,top+height)
        pix=pg.get_pixmap(matrix=fitz.Matrix(2.35,2.35),clip=rect,alpha=False)
        return pix.tobytes('png')


@app.get('/preview/<chunk_id>')
def preview(chunk_id):
    if chunk_id not in byid:
        abort(404)
    target=request.args.get('number','')
    if target and not re.fullmatch(r'[0-9,.%]{1,18}',target):
        abort(400)
    with pdf_lock:
        image=render(chunk_id,target,request.args.get('full')=='1')
    return Response(image,mimetype='image/png',headers={'Cache-Control':'private, max-age=3600'})


if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--port',type=int,default=7853)
    app.run(host='127.0.0.1',port=ap.parse_args().port,debug=False,use_reloader=False)
