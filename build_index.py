"""Build two independent retrieval indexes over page-local report chunks."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import unicodedata

import numpy as np
from scipy import sparse
from sklearn.feature_extraction.text import CountVectorizer

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
MODEL = DATA / 'models' / 'bge'
MODEL_ID = 'BAAI/bge-small-zh-v1.5'
REVISION = '7999e1d3359715c523056ef9478215996d62a620'
INDEX = DATA / 'index'
CHUNKS = DATA / 'chunks.jsonl'
FILES = ['config.json','tokenizer.json','tokenizer_config.json','special_tokens_map.json','vocab.txt','model.safetensors']


def tokenize(s):
    """Unsegmented Chinese unigram + bigram, Latin words and whole numbers."""
    for span in re.findall(r'[\u3400-\u9fff]+|[a-z]+|\d+(?:\.\d+)?',unicodedata.normalize('NFKC', s).lower()):
        if '\u3400' <= span[0] <= '\u9fff':
            yield from span
            yield from (span[i:i+2] for i in range(len(span)-1))
        else:
            yield span


def bm25(documents, k1=1.5, b=0.75):
    cv = CountVectorizer(analyzer=tokenize, dtype=np.float32)
    x = cv.fit_transform(documents).tocsr()
    lengths = np.asarray(x.sum(axis=1)).ravel()
    df = np.bincount(x.indices, minlength=x.shape[1])
    idf = np.log1p((len(documents)-df+0.5)/(df+0.5))
    offset = k1*(1-b+b*lengths/lengths.mean())
    x.data = (x.data*(k1+1)/(x.data+np.repeat(offset,np.diff(x.indptr)))*idf[x.indices]).astype('float32')
    sparse.save_npz(INDEX/'bm25.npz', x.tocsc())
    (INDEX/'vocab.json').write_text(json.dumps(cv.vocabulary_,ensure_ascii=False,default=int),encoding='utf8')


class Encoder:
    def __init__(self, build=False):
        import torch
        from transformers import AutoModel, AutoTokenizer
        if build and not all((MODEL/f).is_file() for f in FILES):
            from huggingface_hub import snapshot_download
            snapshot_download(MODEL_ID, revision=REVISION, local_dir=MODEL, allow_patterns=FILES)
        torch.set_num_threads(min(6, os.cpu_count() or 1))
        self.device = 'cuda' if torch.cuda.is_available() else 'cpu'
        self.tokenizer = AutoTokenizer.from_pretrained(MODEL,local_files_only=True)
        self.model = AutoModel.from_pretrained(MODEL,local_files_only=True).eval().to(self.device)
        if self.device == 'cuda':
            self.model.half()
        self.torch = torch

    def encode(self, texts):
        with self.torch.inference_mode():
            features = self.tokenizer(texts, padding=True, truncation=True, max_length=512, return_tensors='pt').to(self.device)
            cls = self.model(**features).last_hidden_state[:,0].float()
            return self.torch.nn.functional.normalize(cls,dim=1).cpu().numpy()

    def query(self, question):
        return self.encode(['为这个句子生成表示以用于检索相关文章：'+question])[0]


def build(batch):
    INDEX.mkdir(parents=True,exist_ok=True)
    chunks = [json.loads(line) for line in CHUNKS.read_text(encoding='utf8').splitlines()]
    documents = [f"{c['name']} {c['year']}年报 {c['chapter']}\n{c['text']}" for c in chunks]
    bm25(documents)
    encoder = Encoder(build=True)
    print(len(chunks),'chunks. BM25 ready. BGE on',encoder.device,flush=True)
    order = sorted(range(len(chunks)),key=lambda i:len(documents[i]))
    dense = np.empty((len(chunks),encoder.model.config.hidden_size),dtype='float32')
    for start in range(0,len(order),batch):
        ids = order[start:start+batch]
        dense[ids] = encoder.encode([documents[i] for i in ids])
        if start % (batch * 10) == 0:
            print(f'{start+len(ids)}/{len(order)}',flush=True)
    assert np.allclose(np.linalg.norm(dense,axis=1),1,atol=1e-4)
    np.save(INDEX/'vectors.npy',dense)
    meta={'model':MODEL_ID,'size':len(chunks),'dim':dense.shape[1],'tables':sum(c['type']=='table' for c in chunks),
          'sha256':hashlib.sha256(CHUNKS.read_bytes()).hexdigest()}
    (INDEX/'meta.json').write_text(json.dumps(meta,indent=2),encoding='utf8')
    print(meta)


if __name__ == '__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--batch',type=int,default=32,help='CPU 可用 8，显存充足时可用 96')
    build(ap.parse_args().batch)
