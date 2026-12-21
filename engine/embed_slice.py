import json,os,sys,time,numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer
BID=sys.argv[1]; BUDGET=float(sys.argv[2]) if len(sys.argv)>2 else 100.0
OUT='/downloads/build'
rows=[json.loads(l) for l in open(f'{OUT}/chunks_{BID}.jsonl',encoding='utf-8')]
outv=f'{OUT}/vecbge_{BID}.npy'; part=f'{OUT}/vecbge_{BID}.part.npy'
if os.path.exists(outv): print('DONE-ALREADY',BID,len(rows)); sys.exit(0)
import glob
snap=glob.glob(os.path.expanduser('~/.cache/huggingface/hub/models--Xenova--bge-m3/snapshots/*'))[0]
tok=Tokenizer.from_file(os.path.join(snap,'tokenizer.json'))
so=ort.SessionOptions(); so.intra_op_num_threads=1; so.inter_op_num_threads=1; so.enable_cpu_mem_arena=False
sess=ort.InferenceSession(os.path.join(snap,'onnx/model_int8.onnx'), so, providers=['CPUExecutionProvider'])
M=[]
if os.path.exists(part):
    M.append(np.load(part))
done=sum(x.shape[0] for x in M)
t0=time.time(); i=done; last_save=done
def flush():
    if M: np.save(part, np.vstack(M))
while i<len(rows) and time.time()-t0<BUDGET:
    t=rows[i]['text']
    e=tok.encode(t).ids[:832]
    out=sess.run(None,{'input_ids':np.array([e],dtype=np.int64),'attention_mask':np.array([[1]*len(e)],dtype=np.int64)})[0]
    v=out[:,0,:]; v=v/np.linalg.norm(v,axis=1,keepdims=True)
    M.append(v.astype('float32')); i+=1
    if i-last_save>=10: flush(); last_save=i
flush()
el=time.time()-t0
print(f'{BID} {i}/{len(rows)} done_in_slice={i-done} rate={(i-done)/max(el,0.1):.2f}/s elapsed={el:.0f}s')
if i>=len(rows):
    os.replace(part,outv); print('COMPLETE',BID,len(rows))
