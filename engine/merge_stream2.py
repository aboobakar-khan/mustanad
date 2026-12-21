import json,os,sys,shutil,numpy as np, numpy.lib.format as fmt
BID=sys.argv[1]; V3='/home/ubuntu/rag/v3'; BUILD='/home/ubuntu/rag/build'
chunks=[json.loads(l) for l in open(f'{BUILD}/chunks_{BID}.jsonl',encoding='utf-8')]
vec=np.load(f'{BUILD}/vec_{BID}.npy')
assert vec.shape[0]==len(chunks), f'rows {vec.shape[0]} != chunks {len(chunks)}'
V=np.load(f'{V3}/vectors.npy', mmap_mode='r')
cats=np.load(f'{V3}/cats.npy'); catnames=json.load(open(f'{V3}/cats.json')); meta=json.load(open(f'{V3}/meta.json'))
n=int(V.shape[0]); d=int(V.shape[1]); m=int(vec.shape[0])
with open(f'{V3}/store.jsonl','rb') as f: nstore=sum(1 for _ in f)
assert nstore==n==cats.shape[0], f'store {nstore} vectors {n} cats {cats.shape[0]}'
cat=chunks[0]['category']
if cat not in catnames: catnames.append(cat)
cid=catnames.index(cat)
vec=(vec/np.maximum(np.linalg.norm(vec,axis=1,keepdims=True),1e-9)).astype('float32')
newp=f'{V3}/vectors_new.npy'
if os.path.exists(newp): os.remove(newp)
with open(newp,'wb') as f: fmt.write_array_header_1_0(f, {'descr':'<f4','fortran_order':False,'shape':(n+m,d)})
hdr=os.path.getsize(newp)
with open(newp,'r+b') as f: f.truncate(hdr+(n+m)*d*4)
out=np.memmap(newp, mode='r+', dtype='float32', offset=hdr, shape=(n+m,d))
step=8192
for i in range(0,n,step):
    j=min(i+step,n); out[i:j]=V[i:j]
out[n:]=vec
out.flush(); del out
chk=np.load(newp, mmap_mode='r')
assert chk.shape==(n+m,d), chk.shape
assert np.allclose(chk[n], vec[0], atol=1e-6), 'first new row mismatch'
assert np.allclose(chk[n-1], V[n-1], atol=1e-6), 'last old row mismatch'
del chk
for f in ('vectors.npy','cats.npy','cats.json','meta.json','store.jsonl'):
    src=f'{V3}/{f}'; dst=f'{V3}/{f}.pre10554'
    if not os.path.exists(dst): shutil.copy2(src,dst)
os.replace(newp,f'{V3}/vectors.npy')
newcats=np.concatenate([cats,np.full(m,cid,dtype=cats.dtype)])
np.save(f'{V3}/cats_new.npy',newcats); os.replace(f'{V3}/cats_new.npy',f'{V3}/cats.npy')
with open(f'{V3}/store.jsonl','a',encoding='utf-8') as f:
    for c in chunks: f.write(json.dumps(c,ensure_ascii=False)+'\n')
json.dump(catnames,open(f'{V3}/cats.json','w'),ensure_ascii=False)
meta['books']=[b for b in meta['books'] if str(b.get('book_id'))!=str(BID)]
meta['books'].append({'book_id':str(BID),'title':chunks[0]['title'],'author':chunks[0]['author'],'category':cat,'chunks':len(chunks)})
meta['vectors']=n+m
json.dump(meta,open(f'{V3}/meta.json','w'),ensure_ascii=False)
print('merged',BID,'chunks',len(chunks),'vectors',(n+m,d),'cat',cat,'books',len(meta['books']),flush=True)
