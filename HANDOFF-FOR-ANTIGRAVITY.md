# Handoff: Mustanad corpus build

For an agent taking over the corpus work cold. Everything here is code-and-procedure only:
placeholders stand in for the private values (`<vm-ip>`, `<access-key>`, `<tunnel-host>`,
`<drive-folder-id>`, `<vercel-token>`), which live in the vault and on the VM, never in this repo.

## 1. What this is, and what works today

A retrieval service over a private shelf of printed Arabic fiqh, hadith, tafsir and adab.
It answers a question in English, Arabic or Urdu, and every answer carries a citation to
school, book, volume and page. It answers only from the indexed books; if the shelf has
nothing, it says so.

Working now:

- **76 books / 177,728 vectors** live, served at <https://library.theabubakar.com/?k=<access-key>.
- Shelves (category labels): أصول الفقه, الأدب, التراجم والطبقات, التفسير, الجوامع,
  الرقائق والآداب والأذكار, العقيدة, العلل والسؤالات الحديثية, الغريب والمعاجم, الفتاوى,
  الفقه الحنبلي, الفقه الحنفي, الفقه الشافعي, الفقه المالكي, علوم الفقه والقواعد الفقهية,
  كتب السنة, مسائل فقهية.
- Async answer path, so no single request is bound by a serverless timeout:
  `POST /api/ask_async` returns `{"job": "<id>"}` and `GET /api/job?id=<id>&k=<access-key>`
  returns stage events and then the result. The page polls it.
- Per-answer latency at 177,728 vectors, measured cold with cache bypassed: **25.3 s total**
  (`embed_search` 15.4 s, `generate` 9.4 s, translate ~0 s). Repeat questions hit a cache and
  return in 0.5–1.0 s.

## 2. Architecture

### VM

One small Ubuntu VM, measured at **2 vCPU, 952 MB RAM, 45 GB disk (≈3.8 GB free)**.
Layout:

```
/home/ubuntu/rag/
  v3/                      the live service
    app3.py                FastAPI: /ask, /ask_async, /job/{jid}, /ask_stream, /search,
                           /embed, /reload, /health, /categories, and / (test page)
    rag.env                RAG_TOKEN=<access-key>   (mode 600, never in the repo)
    gkey, gkey2            two Gemini API keys, one per file
    vectors.npy            float32 master, N x 1024
    vectors_f16.npy        float16 copy that is actually served
    store.jsonl            one JSON object per vector: text + book, volume, page, shelf
    meta.json              {"books":[{book_id,title,author,category,chunks}, ...]}
    cats.json              category index
  model/model_int8.onnx    int8 ONNX embedder used for the query at answer time
  model/tokenizer.json
  proxy.py                 port 8080 -> the port in /tmp/rag_active_port
  build/                   merge inputs: chunks_<id>.jsonl, vec_<id>.npy
/home/ubuntu/tunnel/       cloudflared quick tunnel to 127.0.0.1:8080
```

Request path: public domain -> Vercel function (`web/api/*`) -> `<tunnel-host>` ->
`proxy.py` on 8080 -> uvicorn `app3:app` on the active port (`/tmp/rag_active_port`, normally 8081).

Auth is a single shared key: every route requires `?k=<RAG_TOKEN>`. A wrong key gets 403.

Two Gemini keys are configured, and rotation happens **only on an auth failure** (invalid key,
unauthenticated, permission denied). A daily-quota 429 is *not* a reason to switch keys: the app
marks that model exhausted and returns an honest "reached the free daily limit, answers again
after <time>" message. `/health` reports `keys`, `key_hits`, `key_in_use` and `keys_down`.

### Web

Vercel project `library` serves `web/`:

- `index.html` — the public page: asks, polls the job, renders stages and the answer.
- `api/_lib.js` — upstream resolution, key injection, rate limits.
- `api/ask_async.js`, `api/job.js` — the async path (primary).
- `api/ask.js`, `api/ask-stream.js` — whole-answer and SSE fallbacks.
- `api/meta.js` — corpus counts for the page.

Deploy with the Vercel CLI (`vercel --prod` from `web/`), then confirm the domain alias.
`VERCEL_ORG_ID`, `VERCEL_PROJECT_ID` and the token are in the vault.

## 3. Runbook: one book from Drive to the live index

Every command below runs on the VM unless it says otherwise. `ID` is the numeric book id used
everywhere (it is also the `book_id` in `meta.json` and in `bookmeta.json`).

1. **Pick the book.** `bookmeta.json` maps `ID -> {drive_id, name, author, shelf_label, school}`.
   Take the shelf from `shelf_label`. **Never** infer a school from a filename or from Drive
   metadata; that mistake mislabels a book permanently.

2. **Download.** `tools google-drive download --file-id <drive_id>` on the agent box. It fails
   above 26,214,400 bytes (see traps).

3. **Chunk.** `python3 chunkbook2.py "<epub path>"` -> `chunks_<ID>.jsonl`, and prints
   `chunks=N with_vol_page=M (P%)`. Want 100%: every chunk must carry a printed volume and page.

4. **Embed.** `cd /downloads/build && bash run_embed.sh <ID> 900`, which loops `embed_slice.py`
   in ~100-second slices and checkpoints to `vecbge_<ID>.part.npy` after each slice. It resumes
   from the checkpoint, so it can be stopped and restarted at any point. It finishes by writing
   `vecbge_<ID>.npy` and printing `COMPLETE <ID> <n>`.

5. **Ship.** `scp chunks_<ID>.jsonl ubuntu@<vm-ip>:/home/ubuntu/rag/build/` and
   `scp vecbge_<ID>.npy ubuntu@<vm-ip>:/home/ubuntu/rag/build/vec_<ID>.npy`.

6. **Merge.** `/home/ubuntu/ragvenv/bin/python3 /home/ubuntu/rag/build/merge_stream2.py <ID>`
   (streams; ~1 minute). It prints `merged <ID> chunks <n> vectors (<N>, 1024) cat <shelf> books <b>`.

7. **Rebuild the served copy.** `/home/ubuntu/ragvenv/bin/python3 /tmp/mkf16.py`
   -> `wrote vectors_f16.npy <N> 1024`.

8. **Reload.** `curl -X POST "http://127.0.0.1:8081/reload?k=<access-key>"` ->
   `{"ok":true,"books":<b>,"vectors":<N>,"store_lines":<N>,...}`. `store_lines` must equal
   `vectors`; if it does not, the merge left the two out of step (see traps).

9. **Verify, in this order:**
   - `/home/ubuntu/ragvenv/bin/python3 /tmp/perbook.py` must print **`PERBOOK []`**, plus
     `books <b> meta_vectors <N> store_lines <N>`.
   - One question: `curl -X POST -H 'Content-Type: application/json' -d '{"q":"ما حكم الزكاة في الذهب"}' "http://127.0.0.1:8081/ask?k=<access-key>"` -> 200 with a cited answer.
   - `/tmp/ext3.sh` -> writes three questions against the **public domain** to `/tmp/ext3.txt`
     (it does not print to stdout). All three must be `http 200 ... answered True`.
   - `/health` -> `vectors` and `books` match what the merge reported.

## 4. Traps we paid for

- **One embedder at a time.** Two `embed_slice` processes on a small box OOM-kill each other and
  both books stall. Check with `ps -eo args | grep '[e]mbed_slice' | grep -vc 'bash -c'`; it must
  print `1` (or `0` when idle).
- **Merge with `merge_stream2.py`, never `merge_book.py`.** `merge_book.py` loads the whole index
  into RAM, dies on a 952 MB box, and once left `vectors.npy` truncated mid-file. Recovery: cut
  `store.jsonl` and `cats.json` back to the vector count, reset `meta.json`, re-merge.
- **Never blue-green on this box.** Two backends thrash the 2 vCPUs and both die. Restart the one
  backend on the active port instead.
- **A reload needs warming.** The first question after `/reload` can take ~50 s while the index
  warms; the next is normal. Do not read that as a fault.
- **Kill by pid.** A `pkill -f` pattern can match the shell that is running it and kill your own
  session. Use the pid, or a pattern that cannot match itself (`"[u]vicorn app3:app"`).
- **26,214,400 bytes.** The Drive download path refuses anything larger. Two known books are
  unreachable that way (`7030` تاج العروس and `25794` مسند أحمد) and are simply skipped.
- **Ephemeral agent sandboxes kill detached loops.** Background jobs started in a sandbox die
  when the sandbox pauses, so embedding only advances while a run is actually alive. Run
  embedding in the foreground of a live run, or move it to a host that stays up (section 5).
- **The access key lives in `rag.env`.** It is also the `k=` in the public link. Rotating it
  breaks every saved link, so rotate only with the owner's say-so.
- **A fresh backend needs ~3 minutes** before `/health` answers; poll, do not assume failure.
  The VM's `/usr/bin/python3` has no numpy — always `/home/ubuntu/ragvenv/bin/python3`.

## 5. What is actually slow, and what to fix first

Measured on this build (not estimated):

- **Embedding rate:** 121,477 chunks in 159,959 seconds of actual embedding time across 1,602
  slices — **0.76 chunks/s sustained** on one core. Rate is dominated by chunk length: long-entry
  books run 0.4–0.9 chunks/s, short-entry books 12–17 chunks/s.
- **Chunks per book:** 177,728 vectors over 76 books — **≈2,338 chunks/book**.
- **Throughput is the whole game.** A 5,750-book corpus at 2,338 chunks/book is ≈13.4M chunks:
  - 0.76 chunks/s on one core, 24/7 → **≈204 days** (28 books/day).
  - ~4 cores → ≈51 days; ~8 cores → ≈26 days.
  - Only while an agent run is alive (the current reality) it is far worse: roughly 15–20
    books/day, because embedding stops between runs.
- **The answer path is the second ceiling, and it binds first.** At 177,728 vectors a cold
  question spends 15.4 s in embed+search with a flat scan over the whole index. That cost scales
  with corpus size: at 13.4M vectors the same scan would take minutes per question. And the
  float16 index alone would be ~27 GB resident on a box with 952 MB of RAM.
- **Disk:** `store.jsonl` is ~2.5 KB per chunk. The full corpus is ≈34 GB of text plus ≈27 GB of
  float16 vectors, and a float32 merge needs roughly twice the vector space free while it runs.
  The VM has 3.8 GB free.

Fix in this order:

1. **Give the build a host that stays up** with enough RAM for the index and enough disk for it:
   ~8 vCPU, ≥32 GB RAM, ≥200 GB free disk gets embedding to ≈26 days and lets the index fit.
   The current VM cannot run the batch embedder at all: no torch, ~350 MB of RAM free.
2. **Change the served index from a flat scan to an ANN index** (HNSW or IVF) before the corpus
   passes a few hundred thousand vectors, otherwise answer latency grows without bound. This
   changes retrieval results slightly: measure recall against the flat index before switching.
3. **Pipeline prep, which is free:** while book A embeds, download and chunk book B, so the next
   book is always waiting and the embedder never idles between books.
4. **Keep precision.** Vectors are float32 from the model, stored float16, and the query embedder
   is the ONNX int8 model. Do not drop the stored vectors to int8 without measuring the recall
   loss first.

## 6. What the agent needs from the owner

- SSH access to the VM (`<vm-ip>`, key `<ssh-key-path>`).
- The Google Drive folder id of the library: `<drive-folder-id>`, with read access to it.
- The two Gemini API keys (`gkey`, `gkey2`) and the `RAG_TOKEN` access key.
- The Vercel token, org id and project id for deploying `web/`.

Nothing else. No database, no queue, no third-party service holds library content.

## 7. What is deliberately not in this repo

The index (`vectors.npy`, `vectors_f16.npy`, `store.jsonl`, `cats.json`, `meta.json`), the book
files and their extracted text, the embedding model, and every secret. The repo is public and
holds code only. Library content is the owner's private shelf: it is never uploaded to a
third-party service, and it never enters git.
