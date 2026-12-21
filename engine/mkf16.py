import numpy as np
src="/home/ubuntu/rag/v3/vectors.npy"; dst="/home/ubuntu/rag/v3/vectors_f16.npy"
V=np.load(src,mmap_mode="r"); n,d=V.shape
out=np.lib.format.open_memmap(dst,mode="w+",dtype="float16",shape=(n,d))
step=20000
for i in range(0,n,step):
    out[i:i+step]=np.asarray(V[i:i+step],dtype="float16")
out.flush(); del out
print("wrote",dst,n,d)
