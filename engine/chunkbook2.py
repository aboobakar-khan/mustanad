import json,os,re,html,zipfile,sys,glob
TARGET,OVERLAP=800,110
OUT='/downloads/build'
books={}
try:
    books=json.load(open(f'{OUT}/bookmeta.json',encoding='utf-8'))
except Exception as e: print('meta load err',e)
def pages_of(z):
    names=[n for n in z.namelist() if re.search(r'text/page_?\d+_\d+\.xhtml$',n)]
    def key(n):
        m=re.search(r'page_?(\d+)_(\d+)\.xhtml$',n); return (int(m.group(1)),int(m.group(2)))
    return sorted(names,key=key)

HEAD_PREF=r'^(كتاب|باب|فصل|فرع|مسألة|المسألة|تنبيه|فائدة|فوائد|القسم|المبحث|مقدمة|المقدمة|خاتمة|الخاتمة|تمهيد|الرد|الباب|الفصل|شرط|شروط|أركان|سنن|مبطلات|نواقض|الطهارة|الصلاة|الزكاة|الصيام|الحج|البيوع|النكاح|الطلاق|الفرائض|الوصايا|اللقطة|اللقيط|الوقف|العتق|الأيمان|الحدود|القضاء|الشهادات|الجهاد|الذبائح|الأطعمة|الأشربة|اللباس|الزينة|الآداب|الأدب|الطب|الرقائق|التفسير|الإيمان|العلم|الوضوء|الغسل|التيمم|الأذان|الجمعة|الجنائز|الصداق|الرضاع|العدد|الظهار|الإيلاء|اللعان|الشفعة|الإجارة|الشركة|المزارعة|المساقاة|الرهن|الضمان|الكفالة|الحوالة|الصلح|الوكالة|الإقرار|العارية|الغصب|الشفعة|اللقطة|الفرائض|العتق|الأطعمة)\b'
def is_heading(t):
    t=t.strip()
    if not t or len(t)>70: return False
    if re.search(r'[.،؛:؟!]$',t): return False
    if re.match(r'^\[\d+\]\s*(مسألة|مسأله|فصل|باب|تنبيه|فائدة)',t): return False
    if re.search(r'[0-9٠-٩]{2,}',t) and len(t)>40: return False
    return bool(re.match(HEAD_PREF,t)) or (len(t)<=40 and ' ' in t and not re.search(r'\bقال\b|\bعن\b|\bروى\b',t))

def blocks_of(path):
    z=zipfile.ZipFile(path); out=[]
    for n in pages_of(z):
        try: raw=z.read(n).decode('utf-8','ignore')
        except Exception: continue
        body=raw.split('<body',1)[-1]; vol=page=None
        for m in re.finditer(r'<(h1|h2|h3|h4|h5|h6|p|div|li|blockquote)\b[^>]*>(.*?)</\1>',body,re.S):
            tag,inner=m.group(1),m.group(2)
            txt=re.sub(r'\s+',' ',html.unescape(re.sub(r'<[^>]+>',' ',inner))).strip()
            if not txt: continue
            fm=re.match(r'^الجزء:\s*(\d+)\s*-\s*الصفحة:\s*(\d+)$',txt)
            if fm: vol,page=int(fm.group(1)),int(fm.group(2)); continue
            out.append(('h' if (tag.startswith('h') or is_heading(txt)) else 'p',txt))
        if page is None:
            m=re.search(r'page_?(\d+)_(\d+)\.xhtml$',n)
            if m: vol,page=int(m.group(1)),int(m.group(2))
        out.append(('_pg',(vol,page)))
    res=[];cur=(None,None)
    for kind,txt in out:
        if kind=='_pg': cur=txt; continue
        res.append((kind,txt,cur[0],cur[1]))
    return res
def chunk_book(bid,path,m):
    blocks=blocks_of(path); chunks=[]; buf=[]; buftok=0; sec=''; secidx=[0]; vs=ps=None; ve=pe=None
    def toks(t): return max(1,int(len(t)/2.6))
    def flush(overlap=True):
        nonlocal buf,buftok,vs,ps,ve,pe
        if not buf: return
        chunks.append({'book_id':bid,'title':m.get('name'),'author':m.get('author'),'category':m.get('shelf_label') or m.get('cat'),'section':sec,'section_index':secidx[0],
                       'vol_start':vs,'page_start':ps,'vol_end':ve,'page_end':pe,'n_tokens':buftok,'text':'\n'.join(b[1] for b in buf)})
        if overlap:
            keep=[];kt=0
            for b in reversed(buf):
                t=toks(b[1])
                if kt+t>OVERLAP: break
                keep.insert(0,b); kt+=t
            if len(keep)==len(buf): keep=keep[1:]; kt=sum(toks(x[1]) for x in keep)
            buf=keep; buftok=kt; vs,ps=(keep[0][2],keep[0][3]) if keep else (None,None)
        else: buf=[];buftok=0; vs,ps,ve,pe=None,None,None,None
    for kind,txt,vol,page in blocks:
        if kind=='h': flush(False); sec=txt[:120]; secidx[0]+=1
        n=toks(txt)
        if vs is None and vol: vs,ps=vol,page
        if page: ve,pe=vol,page
        buf.append((kind,txt,vol,page)); buftok+=n
        if buftok>=TARGET: flush(True)
    flush(False)
    return chunks
for path in sys.argv[1:]:
    bid=os.path.basename(path).split(' ')[0]
    m=books.get(bid,{})
    ch=chunk_book(bid,path,m)
    with open(f'{OUT}/chunks_{bid}.jsonl','w',encoding='utf-8') as f:
        for c in ch: f.write(json.dumps(c,ensure_ascii=False)+'\n')
    withmark=sum(1 for c in ch if c['vol_start'] and c['page_start'])
    print('%s %-40s chunks=%d with_vol_page=%d (%.0f%%) cat=%s' % (bid,(m.get('name') or '')[:40],len(ch),withmark,100.0*withmark/max(1,len(ch)),m.get('cat')))
