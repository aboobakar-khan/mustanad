import json,collections
m=json.load(open("/home/ubuntu/rag/v3/meta.json"))
cnt=collections.Counter()
with open("/home/ubuntu/rag/v3/store.jsonl",encoding="utf-8") as f:
    for l in f:
        if l.strip():
            cnt[str(json.loads(l).get("book_id"))]+=1
bad=[(b["book_id"],b["chunks"],cnt.get(str(b["book_id"]),0)) for b in m["books"] if cnt.get(str(b["book_id"]),0)!=b["chunks"]]
print("PERBOOK",bad)
print("books",len(m["books"]),"meta_vectors",m["vectors"],"store_lines",sum(cnt.values()))
print("shelves",{k:v for k,v in sorted(collections.Counter(b["category"] for b in m["books"]).items())})
