import os, json, re, time, asyncio, numpy as np, httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
import onnxruntime as ort
from tokenizers import Tokenizer

RAG=os.environ.get('RAG_DIR','/home/ubuntu/rag/v3')
MODEL=os.environ.get('MODEL_DIR','/home/ubuntu/rag/model')
TOKEN=os.environ.get('RAG_TOKEN','')
GKEYS=[k.strip() for k in (os.environ.get('GEMINI_API_KEY','') or '').split(',') if k.strip()]
GKEY=GKEYS[0] if GKEYS else ''
KEXHAUST={}   # (key_index, model) -> reset ts ; (ki,'*') blocks the whole key
KEYHITS={}
ACTIVE_KEY=[0]
GMODEL=os.environ.get('GEMINI_MODEL','gemini-3.1-flash-lite')
GURL=f'https://generativelanguage.googleapis.com/v1beta/models/{GMODEL}:generateContent'

tok=Tokenizer.from_file(f'{MODEL}/tokenizer.json')
so=ort.SessionOptions(); so.intra_op_num_threads=2; so.inter_op_num_threads=1; so.enable_cpu_mem_arena=False
sess=ort.InferenceSession(f'{MODEL}/model_int8.onnx', so, providers=['CPUExecutionProvider'])
if os.path.exists(f'{RAG}/vec16.flag') and os.path.exists(f'{RAG}/vectors_f16.npy'):
    V=np.load(f'{RAG}/vectors_f16.npy', mmap_mode='r')
else:
    V=np.load(f'{RAG}/vectors.npy', mmap_mode='r')
# warmup removed 20 Dec: touching all vectors at boot pulled ~450 MB of file pages
# into the process and made every restart a 2-4 minute swap storm. Pages now fault
# in on the first query and are reclaimable afterwards.
_STORE_PATH=f'{RAG}/store.jsonl'
_OFFSETS=[]
with open(_STORE_PATH,'rb') as _sf:
    _pos=0
    for _line in _sf:
        _OFFSETS.append(_pos); _pos+=len(_line)
meta=json.load(open(f'{RAG}/meta.json'))
CATNAMES=json.load(open(f'{RAG}/cats.json'))
CID=np.load(f'{RAG}/cats.npy')
CATS={n:[i for i,c in enumerate(CID) if c==j] for j,n in enumerate(CATNAMES)}
CATIDX={k:np.array(v,dtype='int32') for k,v in CATS.items()}
import threading as _th
_ROW_LOCK=_th.Lock()
_RF=None
_ROWCACHE={}
_ROW_CAP=6000

def row(i):
    """One stored passage. Keeps one handle open and caches recent rows: the old
    version opened the 422 MB store and seeked for every candidate in every shelf."""
    global _RF
    r=_ROWCACHE.get(i)
    if r is not None: return r
    with _ROW_LOCK:
        if _RF is None:
            _RF=open(_STORE_PATH,'rb')
        _RF.seek(_OFFSETS[i])
        r=json.loads(_RF.readline().decode('utf-8'))
    if len(_ROWCACHE)>_ROW_CAP: _ROWCACHE.clear()
    _ROWCACHE[i]=r
    return r

import threading
def _keepwarm():
    txt=('المسح على الخفين جائز بشروط، والطهارة شرط للصلاة، والزكاة حق في المال، والصيام واجب في رمضان. '*6)
    first=True
    while True:
        try: embed(txt)
        except Exception: pass
        if first:
            first=False
            try:
                import asyncio as _a
                _a.run(gemini('Reply with OK.','OK',max_tokens=5,temperature=0))
            except Exception: pass
        time.sleep(45)
# thread started at end of module, after embed() and gemini() are defined
app=FastAPI()

def embed_batch(texts):
    ids=[tok.encode(t).ids[:832] for t in texts]
    m=max(len(x) for x in ids)
    ii=np.zeros((len(ids),m),dtype=np.int64); am=np.zeros((len(ids),m),dtype=np.int64)
    for k,e in enumerate(ids):
        ii[k,:len(e)]=e; am[k,:len(e)]=1
    out=sess.run(None,{'input_ids':ii,'attention_mask':am})[0]
    v=out[:,0,:]; v=v/np.linalg.norm(v,axis=1,keepdims=True)
    return v.astype('float32')

def embed(text):
    e=tok.encode(text).ids[:832]
    out=sess.run(None,{'input_ids':np.array([e],dtype=np.int64),'attention_mask':np.array([[1]*len(e)],dtype=np.int64)})[0]
    v=out[:,0,:]; v=v/np.linalg.norm(v,axis=1,keepdims=True)
    return v.astype('float32')[0]

NAVPAT=re.compile(r'(يشتمل على|مشتمل على|تشتمل على|تحتوي على|يحتوي على|عدة فصول|فصولاً)')
HEADPAT=re.compile(r'^(كتاب|باب|فصل|فرع|المبحث|مقدمة|خاتمة|تنبيه|مسألة)\b')
def is_nav(t):
    """True when a chunk is navigation (contents, chapter list) rather than content."""
    if not t: return True
    t=t.strip()
    if NAVPAT.search(t[:240]): return True
    lines=[l.strip() for l in t.split('\n') if l.strip()]
    if not lines: return True
    prose=[l for l in lines if len(l)>=120]
    heads=[l for l in lines if HEADPAT.match(l) and len(l)<=70]
    if prose: return False
    if len(heads)>=2 and len(heads)>=0.5*len(lines): return True
    short=[l for l in lines if len(l)<=45 and not re.search(r'[.،؛:؟!]$',l)]
    if len(short)>=max(2,0.6*len(lines)) and len(t)<500: return True
    return False

PER_SHELF=2
SCHOOL_REL=float(os.environ.get('SCHOOL_REL','0.75'))
SCHOOL_ABS=float(os.environ.get('SCHOOL_ABS','0.53'))
OTHER_REL=float(os.environ.get('OTHER_REL','0.88'))
OTHER_ABS=float(os.environ.get('OTHER_ABS','0.62'))
NO_COVER=float(os.environ.get('NO_COVER','0.58'))
SCHOOLS4=set(["Shafi'i",'Maliki','Hanafi','Hanbali'])
_DOT_STEP=2048

def _dot(v):
    """Score every vector against v in row blocks.

    The index may be float16 (half the RAM); casting block by block keeps the
    working set small instead of materialising a 500 MB float32 copy. A small
    block keeps the transient float32 copy inside RAM on a 1 GB box; at 32768
    rows it forced swap and cost 2-3x more.
    """
    n=int(V.shape[0]); out=np.empty(n,dtype='float32'); step=_DOT_STEP
    vv=np.asarray(v,dtype='float32')
    for i in range(0,n,step):
        blk=np.asarray(V[i:i+step],dtype='float32')
        out[i:i+step]=blk@vv
    return out

def _dot_multi(vecs):
    """Max score over several query vectors in one pass over the index.

    search() used to scan the whole index once per query variant. Reading the
    matrix is the cost, so all variants go through the same block read and the
    per-row maximum is taken in registers.
    """
    n=int(V.shape[0]); step=_DOT_STEP
    M=np.stack([np.asarray(v,dtype='float32') for v in vecs],axis=1)
    out=np.empty(n,dtype='float32')
    for i in range(0,n,step):
        blk=np.asarray(V[i:i+step],dtype='float32')
        out[i:i+step]=np.max(blk@M,axis=1)
    return out
    return out

def search(v,k=5,cats=None,nocover=None,lowconf=False):
    budget=max(6,int(k or 5))
    if isinstance(v,(list,tuple)) and len(v)>1:
        S=_dot_multi(v)
    elif isinstance(v,(list,tuple)):
        S=_dot(v[0])
    else:
        S=_dot(v)
    best={}
    for name,idx in CATIDX.items():
        if cats and name not in cats: continue
        if idx.size==0: continue
        sc=S[idx]; o=np.argsort(-sc)[:PER_SHELF*8]
        cand=[(float(sc[i]), int(idx[i])) for i in o if not is_nav(row(int(idx[i])).get('text') or '')]
        best[name]=cand[:PER_SHELF]
    if best:
        top=max(c[0][0] for c in best.values() if c)
        if top<(nocover or NO_COVER): return []
        keep={}
        for n,c in best.items():
            if not c: continue
            if school(n) in SCHOOLS4: rel,ab=SCHOOL_REL,SCHOOL_ABS
            else: rel,ab=OTHER_REL,OTHER_ABS
            if lowconf:
                ab=(nocover or 0.42); rel=rel*0.9
            if c[0][0]>=max(rel*top,ab): keep[n]=c
        best=keep
    sel=[]
    firsts=sorted([(c[0][0],name) for name,c in best.items() if c], reverse=True)
    for sc,name in firsts:
        if len(sel)>=budget: break
        sel.append(best[name][0])
    rest=sorted([c[1] for c in best.values() if len(c)>1], reverse=True)
    for sc,i in rest:
        if len(sel)>=budget: break
        sel.append((sc,i))
    sel.sort(key=lambda x:-x[0])
    return [(sc, row(i)) for sc,i in sel]

SCHOOL={'الفقه الشافعي':"Shafi'i",'الفقه الحنفي':'Hanafi','الفقه المالكي':'Maliki','الفقه الحنبلي':'Hanbali',
        'الفقه العام':'general fiqh','مسائل فقهية':'fiqh questions','أصول الفقه':'legal theory'}
EXTRA={'العلل والسؤلات الحديثية':'Hadith defects - no madhhab','الرقائق والآداب والأذكار':'Heart-softeners - no madhhab'}
SCHOOL.update(EXTRA)
def school(cat): return SCHOOL.get(cat, cat or 'unknown shelf')

SYS=("You answer strictly from the passages below, which come from classical Arabic books. Each passage names its shelf, book, author, volume and page.\n"
     "RULES, all mandatory:\n"
     "1. Each passage's shelf field is its label. Use that label verbatim in every citation: (label, Book title, vol X, p. Y). Example: (Shafi'i, Kifayat al-Nabih, vol 1, p. 337). Never infer a school from a book title, author or subject; a book about Imam Ahmad is not automatically Hanbali. If the label says 'not a madhhab', put those passages under the heading 'Not specific to a madhhab' and attribute no school to them. Never write a bare 1/337, and never cite without the label.\n"
     "2. If the passages carry more than one label, your very first line must name exactly the labels present (never one that is absent), e.g. 'This answer draws on X and Y.', then give the rulings in a separate block per school, each headed by that school. Never merge rulings from different schools into a single list or a single numbered sequence.\n"
     "3. If all passages carry a single label, name that label in the first line.\n"
     "4. Answer in the language of the question, ruling first, at most 250 words.\n"
     "5. Use nothing outside the passages. If they do not answer the question, say so plainly and stop.")


GMODELS=[m.strip() for m in os.environ.get('GEMINI_MODELS','gemini-flash-lite-latest,gemini-3.1-flash-lite').split(',') if m.strip()]
EXHAUST={}
ACTIVE=[None]
class DailyLimit(RuntimeError):
    pass
def _reset_epoch():
    from datetime import datetime, timedelta, timezone
    try:
        from zoneinfo import ZoneInfo
        pt=datetime.now(ZoneInfo('America/Los_Angeles'))
        nxt=(pt+timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0)
        return nxt.timestamp()
    except Exception:
        return (datetime.now(timezone.utc)+timedelta(hours=9)).timestamp()
def _friendly_reset(ts):
    from datetime import datetime, timezone
    from datetime import timedelta
    try:
        from zoneinfo import ZoneInfo
        return datetime.fromtimestamp(ts,ZoneInfo('Asia/Calcutta')).strftime('%I:%M %p IST on %d %B').lstrip('0')
    except Exception:
        return (datetime.fromtimestamp(ts,timezone.utc)+timedelta(hours=5,minutes=30)).strftime('%I:%M %p IST on %d %B').lstrip('0')
def _gurl(m): return f'https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent'

async def gemini(system, user, max_tokens=1200, temperature=0.2):
    if not GKEY: raise RuntimeError('no Gemini key configured')
    body={'systemInstruction':{'parts':[{'text':system}]},
          'contents':[{'role':'user','parts':[{'text':user}]}],
          'generationConfig':{'temperature':temperature,'maxOutputTokens':max_tokens}}
    now=time.time()
    order=[m for m in GMODELS if EXHAUST.get(m,0)<=now]
    tried=0
    async with httpx.AsyncClient(timeout=120) as c:
        plan=[(ki,K,m) for ki,K in enumerate(GKEYS) if KEXHAUST.get((ki,'*'),0)<=now
              for m in order if KEXHAUST.get((ki,m),0)<=now]
        for ki,K,m in plan:
            tried+=1
            url=_gurl(m)
            try:
                r=await c.post(url, params={'key':K}, json=body)
            except Exception:
                continue
            if r.status_code==429:
                for wait in (2,5,10):
                    await asyncio.sleep(wait)
                    r=await c.post(url, params={'key':K}, json=body)
                    if r.status_code!=429: break
                if r.status_code==429:
                    low=r.text.lower().replace('_','')
                    daily = ('perday' in low) or ('per day' in low) or ('daily allowance' in low)
                    if daily:
                        KEXHAUST[(ki,m)]=_reset_epoch()
                        if all(KEXHAUST.get((kj,m),0)>time.time() for kj in range(len(GKEYS))):
                            EXHAUST[m]=_reset_epoch()
                        continue
                    raise RuntimeError('Too many questions at once for the free tier. Try again in a minute.')
            if r.status_code in (500,503):
                continue
            if r.status_code>=400:
                continue
            try: d=r.json()
            except Exception: continue
            cands=d.get('candidates') or []
            if not cands: continue
            parts=cands[0].get('content',{}).get('parts') or []
            txt=''.join(p.get('text','') for p in parts).strip()
            if txt:
                ACTIVE[0]=m; ACTIVE_KEY[0]=ki
                KEYHITS[ki]=KEYHITS.get(ki,0)+1
                return txt
    live=[m for m in GMODELS if EXHAUST.get(m,0)>time.time()]
    if live:
        ts=min(EXHAUST[m] for m in live)
        raise DailyLimit('The library has reached its free daily limit on every model. It will answer again after '+_friendly_reset(ts)+'.')
    raise RuntimeError('Gemini is temporarily unavailable. Try again in a moment.')

URDU=re.compile('[\u0679\u0688\u0691\u06ba\u06d2\u06be\u06d3\u06c2]')
ARABIC=re.compile('[\u0600-\u06FF]')
LATIN=re.compile('[A-Za-z]{3,}')
TPROMPT=('Translate the question into Arabic search keywords for classical Arabic books. '
         'Output only the keywords, 2 to 6 words, no sentence, no explanation, no quotes.')
TRCACHE={}
VPROMPT=('Give 3 alternative Arabic search phrasings of this fiqh question, one per line, '
         'no numbering, no explanation, 2 to 8 words each.')
async def query_variants(qa):
    try:
        t=await gemini(VPROMPT, qa, max_tokens=90, temperature=0.4)
    except Exception:
        return []
    out=[]
    for line in (t or '').splitlines():
        line=line.strip(' -\t0123456789.')
        if len(line)>=3 and ARABIC.search(line): out.append(line[:120])
    return out[:3]
async def translate(q):
    key=' '.join(q.lower().split())
    if key in TRCACHE: return TRCACHE[key]
    pure_arabic = bool(ARABIC.search(q)) and not URDU.search(q) and not LATIN.search(q)
    if pure_arabic:
        res=(q, None)
    else:
        t=await gemini(TPROMPT, q, max_tokens=40, temperature=0)
        t=' '.join((t or '').split())[:200]
        res=(t or q, t)
    if len(TRCACHE)>500: TRCACHE.clear()
    TRCACHE[key]=res
    return res

@app.get('/health')
def health(): return {'ok':True,'vectors':int(V.shape[0]),'books':len(meta['books']),'answering':bool(GKEY),'model':(ACTIVE[0] or GMODELS[0]) if GKEY else None,'models':GMODELS,'exhausted':[m for m in GMODELS if EXHAUST.get(m,0)>time.time()],'keys':len(GKEYS),'key_hits':KEYHITS,'key_in_use':ACTIVE_KEY[0]}

_RELOAD_LOCK=threading.Lock()

def _load_index():
    """Re-read the index files in place so a merge needs no process restart.

    The model session and the tokenizer are untouched; only the mmap, the store
    offsets and the category tables are rebuilt. Old objects stay valid for any
    request already holding them, so the swap is safe mid-flight.
    """
    global V, meta, CATNAMES, CID, CATS, CATIDX, _OFFSETS
    _vf=f'{RAG}/vectors_f16.npy'
    if os.path.exists(f'{RAG}/vec16.flag') and os.path.exists(_vf):
        V2=np.load(_vf, mmap_mode='r')
    else:
        V2=np.load(f'{RAG}/vectors.npy', mmap_mode='r')
    offs=[]
    with open(_STORE_PATH,'rb') as f:
        pos=0
        for line in f:
            offs.append(pos); pos+=len(line)
    meta2=json.load(open(f'{RAG}/meta.json'))
    cn=json.load(open(f'{RAG}/cats.json'))
    cid=np.load(f'{RAG}/cats.npy')
    cats={n:[i for i,c in enumerate(cid) if c==j] for j,n in enumerate(cn)}
    catidx={k:np.array(v,dtype='int32') for k,v in cats.items()}
    with _RELOAD_LOCK:
        V=V2; meta=meta2; CATNAMES=cn; CID=cid; CATS=cats; CATIDX=catidx
        _OFFSETS=offs
        try: QCACHE.clear()
        except Exception: pass
    try:
        def _warm():
            # a freshly replaced vectors.npy is cold: the first queries fault 480 MB
            # off disk and take a minute or more. Pull it into page cache in the
            # background so the swap is invisible to the next question.
            try:
                with open(f'{RAG}/vectors.npy','rb') as f:
                    try: os.posix_fadvise(f.fileno(),0,0,os.POSIX_FADV_WILLNEED)
                    except Exception: pass
                    while f.read(8<<20): pass
                with open(_STORE_PATH,'rb') as f:
                    try: os.posix_fadvise(f.fileno(),0,0,os.POSIX_FADV_WILLNEED)
                    except Exception: pass
                    while f.read(8<<20): pass
            except Exception: pass
        threading.Thread(target=_warm,daemon=True).start()
    except Exception: pass
    return {'ok':True,'books':len(meta.get('books') or []),'vectors':int(V.shape[0]),'store_lines':len(_OFFSETS),'warming':True}

@app.post('/reload')
async def reload_index(request: Request):
    if TOKEN and (request.query_params.get('k') or '')!=TOKEN: return JSONResponse({'error':'forbidden'},status_code=403)
    t0=time.time()
    try:
        out=await asyncio.to_thread(_load_index)
    except Exception as ex:
        return JSONResponse({'ok':False,'error':str(ex)[:300]},status_code=500)
    out['seconds']=round(time.time()-t0,1)
    return JSONResponse(out)

@app.post('/search')
async def search_only(request: Request):
    """Retrieval only, no model call: deterministic, for comparing index variants."""
    if TOKEN and (request.query_params.get('k') or '')!=TOKEN: return JSONResponse({'error':'forbidden'},status_code=403)
    d=await request.json(); q=(d.get('q') or '').strip(); n=int(d.get('n') or 8)
    if not q: return JSONResponse({'error':'empty'},status_code=400)
    t0=time.time()
    hits=search(embed(q), n)
    return JSONResponse({'q':q,'dtype':str(V.dtype),'seconds':round(time.time()-t0,2),
        'hits':[{'score':round(float(s),6),'book_id':h.get('book_id'),'title':h.get('title'),
                 'vol':h.get('vol_start'),'page':h.get('page_start')} for s,h in hits]})

JOBS={}
JOB_TTL=1800.0

def _job_prune():
    now=time.time()
    for jid in [k for k,v in list(JOBS.items()) if now-v.get('created',now)>JOB_TTL]:
        JOBS.pop(jid,None)

@app.post('/ask_async')
async def ask_async(request: Request):
    """Start the normal /ask pipeline in the background and return a job id at once.

    Same translate, same variants, same per-shelf answers, same citations: this
    only changes how the caller waits, so a 60s front-end timeout stops mattering.
    """
    if TOKEN and (request.query_params.get('k') or '')!=TOKEN: return JSONResponse({'error':'forbidden'},status_code=403)
    d=await request.json(); q=(d.get('q') or '').strip()
    if not q: return JSONResponse({'error':'empty'},status_code=400)
    cats=d.get('categories') or None; kk=int(d.get('k') or 5); nc=bool(d.get('nocache'))
    _job_prune()
    jid=os.urandom(8).hex()
    JOB={'id':jid,'state':'running','created':time.time(),'events':[],'result':None,'error':None}
    JOBS[jid]=JOB
    async def emit(ev,data):
        JOB['events'].append({'event':ev,'data':data,'ts':round(time.time()-JOB['created'],2)})
        if ev=='result':
            JOB['result']=data; JOB['state']='done'
    async def run():
        try:
            await _stream_ask(q,cats,kk,emit,nc,d.get("variants"))
        except Exception as ex:
            JOB['error']=str(ex)[:300]
        finally:
            if JOB['state']=='running': JOB['state']='done'
            JOB['finished']=round(time.time()-JOB['created'],2)
    asyncio.create_task(run())
    return JSONResponse({'job':jid,'state':'running'})

@app.get('/job/{jid}')
async def job_state(jid: str, request: Request):
    if TOKEN and (request.query_params.get('k') or '')!=TOKEN: return JSONResponse({'error':'forbidden'},status_code=403)
    J=JOBS.get(jid)
    if not J: return JSONResponse({'error':'unknown job'},status_code=404)
    since=0
    try: since=int(request.query_params.get('since') or 0)
    except Exception: since=0
    ev=J['events'][since:]
    return JSONResponse({'id':jid,'state':J['state'],'next':len(J['events']),'events':ev,
                         'result':J['result'],'error':J['error'],'elapsed':round(time.time()-J['created'],2)})

@app.post('/embed')
async def embed_api(request: Request):
    if TOKEN and (request.query_params.get('k') or '')!=TOKEN: return JSONResponse({'error':'forbidden'},status_code=403)
    d=await request.json(); texts=d.get('texts') or []
    if not texts: return JSONResponse({'error':'empty'},status_code=400)
    return {'vectors':[embed(t).tolist() for t in texts],'dim':int(V.shape[1])}

@app.get('/categories')
def categories(request: Request):
    if TOKEN and (request.query_params.get('k') or '')!=TOKEN: return JSONResponse({'error':'forbidden'},status_code=403)
    return {k:len(v) for k,v in sorted(CATS.items(), key=lambda x:-len(x[1])) if k and str(k).lower() not in ("none","null","") and len(v)}

SYS_ONE=("You answer strictly from the passages below. They all come from one shelf, labelled {L}. "
 "RULES, all mandatory:\n"
 "1. Every sentence must end with a citation of the passage it came from, in exactly this form: ({L}, Book title, vol X, p. Y). Use only book titles, volumes and pages that appear in the passages. Never invent a volume or page.\n"
 "2. Use only what these passages say. Do not add views from other schools or other books.\n"
 "3. Write every word of the answer in {LANG}. Only book titles, author names and Arabic quotations stay in Arabic script; all explanation, rulings and connectives must be in {LANG}. Ruling first, at most 110 words.\n"
 "4. If the passages do not answer the question, reply exactly: NOT COVERED")

CITE=re.compile(r'\([^()]{3,140}?vol\s*\d+[^()]*?p\.?\s*\d+[^()]*\)', re.I)

def group_by_label(hits):
    out=[]
    for s,h in hits:
        l=school(h.get('category'))
        for g in out:
            if g[0]==l: g[1].append((s,h)); break
        else: out.append((l,[(s,h)]))
    return out

def ctx_lines(hs):
    L=[]
    for n,(s,h) in enumerate(hs,1):
        L.append(f"[{n}] book: {h.get('title')} — author: {h.get('author')} — vol {h.get('vol_start')}, p. {h.get('page_start')} — {h.get('section')}\n{h.get('text')}")
    return '\n\n'.join(L)

def lang_of(q):
    if URDU.search(q): return 'Urdu'
    if ARABIC.search(q) and not LATIN.search(q): return 'Arabic'
    return 'English'

def arabic_ratio(a):
    stripped=re.sub(r'\([^)]*\)','',a or '')
    if len(stripped.strip())<20: return 0.0
    return len(re.findall('[\u0600-\u06FF]',stripped))/float(len(stripped))

def fail_line(x, lang):
    if lang=='Urdu': return 'اس رف سے جو عبارت ملی، اس سے جواب نہیں بن سکا۔'
    if lang=='Arabic': return 'لم أتمكن من صياغة جواب من النص الذي وُجد في هذا الرف.'
    return 'The passage retrieved for this shelf could not be turned into an answer.'

def no_cover(lang):
    if lang=='Urdu': return 'اس سوال کا جواب لائبریری کی کسی کتاب میں نہیں ملا: نہ چاروں فقہی مذاہب (شافعی، مالکی، حنفی، حنبلی) میں اور نہ عللِ حدیث اور رقائق کی کتابوں میں۔ میں یہی بتانا بہتر سمجھتا ہوں بجائے ایسی بات کے جس کی کتابوں میں سند نہ ہو۔'
    if lang=='Arabic': return 'لم أجد نصًا يجيب هذا السؤال في أي من المذاهب الأربعة (الشافعي، المالكي، الحنفي، الحنبلي) ولا في بقية رفوف المكتبة (علل الحديث، الرقائق).'
    return ('None of the four schools (Shafi\'i, Maliki, Hanafi, Hanbali) or the other shelves in this library (hadith defects, heart-softeners) holds a passage that answers this question. '
             'I would rather say that than give you a ruling the books do not support.')

def miss_line(x, lang):
    if lang=='Urdu': return 'اس سوال پر '+x+' کی کتابوں سے کوئی عبارت نہیں ملی۔'
    if lang=='Arabic': return 'لم يُعثر على نص يجيب هذا السؤال في رف '+x+'.'
    return 'No passage on this question was retrieved from the '+x+' shelf.'

def miss_head(xs, lang):
    if lang=='Urdu': return ' اس سوال پر '+'، '.join(xs)+' کی کتابوں سے کوئی عبارت نہیں ملی۔'
    if lang=='Arabic': return ' لم يُعثر على نص يجيب هذا السؤال في رف '+'، '.join(xs)+'.'
    return ' No passage on this question was retrieved from the '+', '.join(xs)+' shelf.'

def extractive(label, hs):
    L=[]
    for s,h in hs:
        t=' '.join((h.get('text') or '').split())
        L.append(f"({label}, {h.get('title')}, vol {h.get('vol_start')}, p. {h.get('page_start')}) — {t[:260]}")
    return '\n\n'.join(L)

async def one_block(label, hs, q, lang='English'):
    sysmsg=SYS_ONE.replace('{L}', label).replace('{LANG}', lang)
    user='Question: '+q+'\n\nPassages:\n\n'+ctx_lines(hs)
    a=await gemini(sysmsg, user, max_tokens=700)
    if a and a.strip().upper().startswith('NOT COVERED'): return None
    if not a or not CITE.search(a):
        a2=await gemini(sysmsg, user+'\n\nREMINDER: every sentence must end with ('+label+', Book title, vol X, p. Y).', max_tokens=700)
        if a2 and not a2.strip().upper().startswith('NOT COVERED') and CITE.search(a2): a=a2
    if a and lang!='Arabic' and arabic_ratio(a)>0.25:
        a4=await gemini(sysmsg, user+'\n\nREMINDER: write the entire answer in '+lang+'. Arabic is allowed only for book titles and quoted text.', max_tokens=700)
        if a4 and CITE.search(a4) and arabic_ratio(a4)<=0.25: a=a4
    if a and CITE.search(a):
        pat='\\('+re.escape(label)+r'[^)]*vol\s*\d+'
        if re.search(pat, a, re.I): return a.strip()
        a3=await gemini(sysmsg, user+'\n\nREMINDER: every citation must start with the label exactly as ('+label+', Book title, vol X, p. Y). Do not drop the label.', max_tokens=700)
        if a3 and CITE.search(a3) and re.search(pat, a3, re.I): return a3.strip()
        return a.strip()
    return None

NEWFMT=os.environ.get('NEWFMT','1')=='1'
SYS_REC=("You answer from passages that all come from ONE shelf, labelled {L}, which is the school you are recommending. "
"Write exactly three sections, in this order, with these headings and nothing else:\n"
"Short answer\n"
"One to two sentences giving the single recommended ruling, with a citation in the form ({L}, Book title, vol X, p. Y). "
"End the paragraph with the phrase: on the strength of the retrieved passages. Never claim the reader follows this school.\n"
"What to do\n"
"Three to five bullets. Each starts with a short bold label, then one fact, then a citation ({L}, Book title, vol X, p. Y). One fact per bullet, every bullet cited, nothing from any other school.\n"
"Evidence\n"
"One or two short quoted Arabic phrases taken word for word from the passages, each followed by its citation.\n"
"Write every word of explanation in {LANG}; Arabic only inside book titles and quoted evidence. "
"Use only these passages. Never invent a volume, a page or a ruling.")
SYS_OTHER=("You summarise one school's position in a single line, using only the passages given, which all come from the shelf labelled {L}. "
"Write exactly one line in the form: **{L}:** the position in one sentence ({L}, Book title, vol X, p. Y). "
"Write it in {LANG}, keeping the book title in Arabic. If the passages do not state a position on the question, reply exactly NOT COVERED. No other text.")

async def rec_section(label, hs, q, lang):
    sysmsg=SYS_REC.replace('{L}',label).replace('{LANG}',lang)
    user='Question: '+q+'\n\nPassages:\n\n'+ctx_lines(hs)
    a=await gemini(sysmsg, user, max_tokens=900, temperature=0.2)
    pat='\\('+re.escape(label)+r'[^)]*vol\s*\d+'
    if a and CITE.search(a) and re.search(pat,a,re.I): return a.strip()
    a2=await gemini(sysmsg, user+'\n\nREMINDER: every bullet and every sentence must end with ('+label+', Book title, vol X, p. Y).', max_tokens=900, temperature=0.2)
    if a2 and CITE.search(a2) and re.search(pat,a2,re.I): return a2.strip()
    return None

async def other_line(label, hs, q, lang):
    sysmsg=('Summarise this shelf\'s position on the question in one sentence, using only the passages given. '
            'End the sentence with a citation in the form (Book title, vol X, p. Y) using a book title that appears in the passages. '
            'Write in '+lang+', keeping the book title in Arabic. If the passages do not state a position on the question, reply exactly NOT COVERED. No other text.')
    user='Question: '+q+'\n\nPassages:\n\n'+ctx_lines(hs)
    a=await gemini(sysmsg, user, max_tokens=200, temperature=0.2)
    if not a: return None
    if a.strip().upper().startswith('NOT COVERED'): return None
    line=a.strip().splitlines()[0].strip()
    if not CITE.search(line): return None
    titles=[(h.get('title') or '').strip() for s2,h in hs if (h.get('title') or '').strip()]
    if titles and not any(t[:18] in line for t in titles): return None
    if line.startswith('**'): return line[:400]
    return '**'+label+':** '+line[:380]

async def newfmt(groups, q, lang, emit=None):
    schools=[(l,hs) for l,hs in groups if l in SCHOOLS4]
    others=[(l,hs) for l,hs in groups if l not in SCHOOLS4]
    if not schools: return None
    rec=max(schools, key=lambda g: max(s for s,h in g[1]))
    rest=[(l,hs) for l,hs in schools if l!=rec[0]]+others
    _tw=time.time()
    if emit:
        await emit('stage',{'id':'write','label':'Writing the '+rec[0]+' answer','state':'start',
                            'detail':(rec[1][0][1].get('title') or '')+', vol '+str(rec[1][0][1].get('vol_start'))+', p. '+str(rec[1][0][1].get('page_start'))})
    body,lines=await asyncio.gather(rec_section(rec[0],rec[1],q,lang),
                                    asyncio.gather(*[other_line(l,hs,q,lang) for l,hs in rest]))
    if emit:
        await emit('stage',{'id':'write','label':'Wrote the '+rec[0]+' answer','state':'done',
                            'detail':(str(len((body or '').split()))+' words, cited to volume and page') if body else 'the passage did not carry a ruling',
                            'ms':int((time.time()-_tw)*1000)})
        if rest:
            await emit('stage',{'id':'others','label':'Checking the other shelves','state':'start'})
    parts=[]
    parts.append((body or ('Short answer\n'+fail_line(rec[0],lang))))
    got=[(l,x) for (l,hs),x in zip(rest,lines) if x]
    no_line=[l for (l,hs),x in zip(rest,lines) if not x]
    if emit and rest:
        _names=[l for l,hs in rest]
        await emit('stage',{'id':'others','label':'Checked '+str(len(_names))+' other '+('shelf' if len(_names)==1 else 'shelves'),'state':'done',
                            'detail':('with a position: '+', '.join(l for l,x in got)) if got else 'none states a clear position'})
    not_ret=[x for x in SCHOOLS4 if x not in [l for l,hs in groups]]
    sec=['Other schools']
    for l,x in got: sec.append(x)
    if no_line:
        if lang=='Urdu': sec.append('جس عبارت ملی اس میں کوئی واضح موقف نہیں: '+', '.join(no_line)+'۔')
        elif lang=='Arabic': sec.append('لم يتضمن النص الذي وُجد موقفًا صريحًا في: '+', '.join(no_line)+'.')
        else: sec.append('No clear position stated in the retrieved passage from: '+', '.join(no_line)+'.')
    if not_ret:
        if lang=='Urdu': sec.append('کوئی عبارت نہیں ملی: '+', '.join(not_ret)+'۔')
        elif lang=='Arabic': sec.append('لم يُعثر على نص في: '+', '.join(not_ret)+'.')
        else: sec.append('Nothing retrieved from: '+', '.join(not_ret)+'.')
    parts.append('\n'.join(sec))
    return '\n\n'.join(parts)


QCACHE={}
CACHE_TTL=int(os.environ.get('CACHE_TTL','1800'))

@app.post('/ask')
async def ask(request: Request):
    if TOKEN and (request.query_params.get('k') or '')!=TOKEN: return JSONResponse({'error':'forbidden'},status_code=403)
    d=await request.json(); q=(d.get('q') or '').strip()
    if not q: return JSONResponse({'error':'empty'},status_code=400)
    cats=d.get('categories') or None
    nc=bool(d.get('nocache'))
    t0=time.time(); err=None; tr=None; qa=q; lowconf=False
    ckey=(q.strip().lower(), tuple(sorted(cats or [])))
    hit=None if nc else QCACHE.get(ckey)
    if hit and time.time()-hit[0]<CACHE_TTL:
        out=dict(hit[1]); out['cached']=True; return out
    try: qa,tr=await translate(q)
    except Exception as ex:
        lowconf=True
        if isinstance(ex,DailyLimit) or 'daily' in str(ex).lower():
            pass
        else: err=None
    t1=time.time()
    _pv=d.get('variants') if isinstance(d,dict) else None
    if isinstance(_pv,list) and _pv: variants=[str(x) for x in _pv][:6]
    else: variants=[qa]+(await query_variants(qa))
    try: vecs=[v for v in await asyncio.to_thread(embed_batch, variants)]
    except Exception: vecs=[]
    if not vecs:
        for _t in variants:
            try: vecs.append(await asyncio.to_thread(embed, _t))
            except Exception: pass
    if not vecs: vecs=[embed(qa)]
    hits=await asyncio.to_thread(search, vecs, int(d.get('k',5)), cats, (0.42 if lowconf else None), lowconf)
    t2=time.time(); t3=t2
    groups=group_by_label(hits); labels=[g[0] for g in groups]; ans=None
    if not hits and not err:
        ans=no_cover(lang_of(q))
    SCHOOLS4=["Shafi'i",'Maliki','Hanafi','Hanbali']
    missing=[x for x in SCHOOLS4 if x not in labels] if any(x in labels for x in SCHOOLS4) else []
    if not err:
        try:
            LANG=lang_of(q)
            if NEWFMT:
                ans=await newfmt(groups, q, LANG)
                blocks=[]
                if ans is None:
                    blocks=await asyncio.gather(*[one_block(l,hs,q,LANG) for l,hs in groups])
            else:
                blocks=await asyncio.gather(*[one_block(l,hs,q,LANG) for l,hs in groups])
        except Exception as ex:
            err=str(ex)[:200]; blocks=[]
        t3=time.time()
        if not err and (not NEWFMT or ans is None):
            parts=[]
            for (l,hs),b in zip(groups,blocks):
                body=b if b else fail_line(l, LANG)
                parts.append(('### '+l+'\n'+body) if (len(groups)>1 or missing) else body)
            for x in missing:
                parts.append('### '+x+'\n'+miss_line(x, LANG))
            if parts: ans='\n\n'.join(parts)
            if not ans: ans=fail_line('all', LANG)
            if len(groups)>1:
                head='This answer draws on passages from: '+', '.join(labels)+'.'
                if missing: head+=miss_head(missing, LANG)
                ans=head+'\n\n'+ans
    t4=time.time()
    top=round(hits[0][0],4) if hits else None
    if ans and lowconf:
        ans=('Note: the question could not be translated, so the search used the original wording. Confidence is lower than usual.'+chr(10)+chr(10)+ans)
    out={'question':q,'search_query':qa,'variants':variants,'top_score':top,'answered':bool(ans),'question_txt':q,'translated':tr,'answer':ans,'answer_error':err,'categories':cats,'ms':int((t4-t0)*1000),'labels':labels,'low_confidence':lowconf,
            'stages':{'translate_ms':int((t1-t0)*1000),'embed_search_ms':int((t2-t1)*1000),'generate_ms':int((t3-t2)*1000),'assemble_ms':int((t4-t3)*1000)},
            'hits':[{'score':round(s,4),'school':school(h.get('category')), **{k:h.get(k) for k in ('book_id','title','author','category','section','vol_start','page_start','vol_end','page_end','text')}} for s,h in hits]}
    if out.get('answered') and not out.get('answer_error') and not nc:
        QCACHE[ckey]=(time.time(),out)
    return out


# ---------------------------------------------------------------- live thinking
def _sse(event, data):
    return 'event: '+event+'\ndata: '+json.dumps(data, ensure_ascii=False)+'\n\n'

async def _stream_ask(q, cats, k, emit, nocache=False, pv=None):
    """The /ask pipeline, reporting each real step as it happens."""
    t0=time.time(); err=None; tr=None; qa=q; lowconf=False
    ckey=(q.strip().lower(), tuple(sorted(cats or [])))
    hit=None if nocache else QCACHE.get(ckey)
    if hit and time.time()-hit[0]<CACHE_TTL:
        out=dict(hit[1]); out['cached']=True
        await emit('stage',{'id':'cache','label':'Same question, asked a moment ago','state':'start'})
        await emit('stage',{'id':'cache','label':'Answering from the cache','state':'done','detail':'no new search needed','ms':0})
        await emit('result',out); return

    await emit('stage',{'id':'read','label':'Reading your question','state':'start'})
    try: qa,tr=await translate(q)
    except Exception: lowconf=True
    if tr: detail='Searching the Arabic for: '+tr
    elif ARABIC.search(q) and not URDU.search(q) and not LATIN.search(q): detail='Already in Arabic - searching it as written'
    else: detail='Searching the Arabic for: '+qa
    await emit('stage',{'id':'read','label':'Read your question','state':'done','detail':detail,'ms':int((time.time()-t0)*1000)})

    await emit('stage',{'id':'variants','label':'Phrasing the search other ways','state':'start'})
    tv=time.time()
    _pv=pv
    if isinstance(_pv,list) and _pv: variants=[str(x) for x in _pv][:6]
    else: variants=[qa]+(await query_variants(qa))
    await emit('stage',{'id':'variants','label':'Phrased it '+str(len(variants))+' ways','state':'done',
                        'detail':' · '.join(variants[1:]) if len(variants)>1 else 'no extra phrasings',
                        'ms':int((time.time()-tv)*1000)})

    npass=int(V.shape[0]); nbooks=len(meta['books'])
    await emit('stage',{'id':'search','label':'Searching {:,} passages in {} books'.format(npass,nbooks),'state':'start'})
    ts=time.time()
    try: vecs=[v for v in await asyncio.to_thread(embed_batch, variants)]
    except Exception: vecs=[]
    if not vecs:
        for _t in variants:
            try: vecs.append(await asyncio.to_thread(embed, _t))
            except Exception: pass
    if not vecs: vecs=[embed(qa)]
    hits=await asyncio.to_thread(search, vecs, k, cats, (0.42 if lowconf else None), lowconf)
    if hits:
        sd='{} passage{} from {} shelve{}'.format(len(hits),'' if len(hits)==1 else 's',len(set(school(h.get('category')) for s,h in hits)),'f' if len(set(school(h.get('category')) for s,h in hits))==1 else 's')
    else:
        sd='nothing on the shelf came close enough'
    await emit('stage',{'id':'search','label':'Searched {:,} passages'.format(npass),'state':'done','detail':sd,'ms':int((time.time()-ts)*1000)})
    t3=time.time()

    groups=group_by_label(hits); labels=[g[0] for g in groups]; ans=None
    SCHOOLS4=["Shafi'i",'Maliki','Hanafi','Hanbali']
    missing=[x for x in SCHOOLS4 if x not in labels] if any(x in labels for x in SCHOOLS4) else []
    await emit('stage',{'id':'group','label':'Sorting the passages by shelf','state':'done',
                        'detail':(', '.join(labels) if labels else 'nothing to sort')+((' - nothing on '+', '.join(missing)) if missing else ''),'ms':0})

    if not hits and not err:
        ans=no_cover(lang_of(q))
    if not err:
        try:
            LANG=lang_of(q)
            if NEWFMT:
                ans=await newfmt(groups, q, LANG, emit)
                blocks=[]
                if ans is None:
                    blocks=await asyncio.gather(*[one_block(l,hs,q,LANG) for l,hs in groups])
            else:
                blocks=await asyncio.gather(*[one_block(l,hs,q,LANG) for l,hs in groups])
        except Exception as ex:
            err=str(ex)[:200]; blocks=[]
        if not err and (not NEWFMT or ans is None):
            parts=[]
            for (l,hs),b in zip(groups,blocks):
                body=b if b else fail_line(l, LANG)
                parts.append(('### '+l+'\n'+body) if (len(groups)>1 or missing) else body)
            for x in missing:
                parts.append('### '+x+'\n'+miss_line(x, LANG))
            if parts: ans='\n\n'.join(parts)
            if not ans: ans=fail_line('all', LANG)
            if len(groups)>1:
                head='This answer draws on passages from: '+', '.join(labels)+'.'
                if missing: head+=miss_head(missing, LANG)
                ans=head+'\n\n'+ans
    t4=time.time()
    top=round(hits[0][0],4) if hits else None
    if ans and lowconf:
        ans=('Note: the question could not be translated, so the search used the original wording. Confidence is lower than usual.'+chr(10)+chr(10)+ans)
    await emit('stage',{'id':'assemble','label':'Checking the citations','state':'done',
                        'detail':(str(len(CITE.findall(ans or '')))+' citations, each naming a book, a volume and a page') if ans else 'nothing to cite','ms':0})
    out={'question':q,'search_query':qa,'variants':variants,'top_score':top,'answered':bool(ans),'question_txt':q,'translated':tr,'answer':ans,'answer_error':err,'categories':cats,'ms':int((t4-t0)*1000),'labels':labels,'low_confidence':lowconf,
            'stages':{'translate_ms':int((tv-t0)*1000),'embed_search_ms':int((t3-ts)*1000),'generate_ms':int((t4-t3)*1000),'assemble_ms':0},
            'hits':[{'score':round(s,4),'school':school(h.get('category')), **{k2:h.get(k2) for k2 in ('book_id','title','author','category','section','vol_start','page_start','vol_end','page_end','text')}} for s,h in hits]}
    if out.get('answered') and not out.get('answer_error') and not nocache:
        QCACHE[ckey]=(time.time(),out)
    await emit('result',out)

@app.post('/ask_stream')
async def ask_stream(request: Request):
    if TOKEN and (request.query_params.get('k') or '')!=TOKEN: return JSONResponse({'error':'forbidden'},status_code=403)
    d=await request.json(); q=(d.get('q') or '').strip()
    if not q: return JSONResponse({'error':'empty'},status_code=400)
    cats=d.get('categories') or None
    queue=asyncio.Queue()
    async def emit(kind,data):
        await queue.put((kind,data))
    async def run():
        try:
            await _stream_ask(q, cats, int(d.get('k',5)), emit)
        except Exception as ex:
            await queue.put(('error',{'message':str(ex)[:300]}))
        finally:
            await queue.put((None,None))
    asyncio.create_task(run())
    async def gen():
        while True:
            try:
                kind,data=await asyncio.wait_for(queue.get(),timeout=10)
            except asyncio.TimeoutError:
                yield ': keepalive\n\n'
                continue
            if kind is None: break
            yield _sse(kind,data)
    return StreamingResponse(gen(), media_type='text/event-stream',
        headers={'Cache-Control':'no-store','X-Accel-Buffering':'no','Connection':'keep-alive'})

@app.get('/', response_class=HTMLResponse)
def page(request: Request):
    t=request.query_params.get('k') or ''
    if TOKEN and t!=TOKEN: return HTMLResponse('<meta charset="utf-8"><body style="font-family:sans-serif;padding:40px">Wrong link.</body>',status_code=403)
    return HTMLResponse(open(f'{RAG}/page.html',encoding='utf-8').read())

threading.Thread(target=_keepwarm, daemon=True).start()
