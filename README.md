# mustanad

The library engine and front end behind <https://library.theabubakar.com>.
A retrieval service over a private shelf of printed Arabic fiqh, hadith and tafsir:
it answers in English, Arabic or Urdu, cites every answer to book, volume and page,
and never answers from anything outside those books.

This repo holds **code only**. The index, the books and every secret live outside it.

## Layout

```
engine/    the service that runs on the VM
  app3.py            FastAPI app: /ask, /ask_async, /job/{id}, /ask_stream, /search, /embed,
                     /reload, /health, /categories, and the page at /
  proxy.py           port 8080 -> the active backend port in /tmp/rag_active_port
  start_port.sh      starts one backend on a port
  watchdog3.sh       keeps proxy, backend and tunnel alive
  bot.py             Telegram bot (currently disabled: token revoked)
  page.html          the VM's own test page (the public page is in web/)
  chunkbook2.py      epub -> chunks_<id>.jsonl, with volume and page tracking
  embed_slice.py     embeds chunks in slices, checkpointing to vecbge_<id>.part.npy
  run_embed.sh       loops embed_slice until the book is complete
  merge_stream2.py   merges a book into the live index without loading it into RAM
  mkf16.py           rebuilds vectors_f16.npy from vectors.npy
  perbook.py         integrity check: must print PERBOOK []
  BUILD_STATE.md     current corpus state
  STATE.md, HANDOFF.md   build notes and the fastest way to a mental model
web/       the Vercel deployment
  index.html         the public page (asks a question, polls a job, renders the answer)
  vercel.json        function timeouts and headers
  api/_lib.js        shared upstream resolution, key injection, rate limits
  api/ask.js         plain whole-answer path (fallback)
  api/ask-stream.js  SSE path (fallback)
  api/ask_async.js   starts a job, returns its id
  api/job.js         polls a job: stage events, then the result
  api/meta.js        corpus counts for the page
```

## What is deliberately not here

- **Secrets.** `rag.env`, `gkey`, `gkey2`, `bot_token`, the Vercel token. The README names them; the values are only on the VM and in the vault.
- **The index.** `vectors.npy`, `vectors_f16.npy`, `store.jsonl`, `cats.npy`, `meta.json`. Hundreds of megabytes, rewritten by every merge. Back it up as a periodic snapshot in object storage, not in git.
- **The books.** `chunks_*.jsonl`, `vecbge_*.npy`, `*.epub`. These are the texts themselves; they never enter a repo.
- **The model.** The bge-m3 int8 ONNX export.

## Restoring it on a fresh VM

1. `git clone` this repo to `/home/<user>/rag`, so that `engine/` and `web/` sit under it.
2. Python: `python3 -m venv /home/<user>/ragvenv` and install `numpy onnxruntime tokenizers fastapi uvicorn httpx`. `embed_slice.py` and `mkf16.py` need numpy; the app needs all of them.
3. Model: put the Xenova `bge-m3` snapshot (tokenizer.json + onnx/model_int8.onnx) in the Hugging Face cache under `~/.cache/huggingface/hub/models--Xenova--bge-m3/`, or point `MODEL_DIR` at it.
4. Index: restore `vectors.npy`, `vectors_f16.npy`, `store.jsonl`, `cats.npy`, `cats.json`, `meta.json` into `/home/<user>/rag/v3/`. Create `vec16.flag` there to use the float16 file.
5. Secrets: write `/home/<user>/rag/v3/rag.env` (mode 600) with `RAG_TOKEN=...`, and `/home/<user>/rag/v3/gkey` and `gkey2` with the Gemini keys, one per file.
6. Start: `bash engine/start_port.sh 8081` and put `8081` in `/tmp/rag_active_port`. A fresh start needs about three minutes before `/health` answers; poll it rather than assuming failure.
7. Run `bash engine/watchdog3.sh` (it restarts the proxy, the backend and the tunnel).
8. Front end: `cd web && vercel deploy --prod` with `LIBRARY_UPSTREAM` (comma-separated origins) and `LIBRARY_KEY` set as project env vars.

## Traps worth knowing

- **Never blue-green.** Two backends thrash on this box and both die. Merges go through `POST /reload`; code changes through a single restart.
- **Merge with `merge_stream2.py`, never `merge_book.py`.** The old script loads the whole index and store into RAM; on a 952 MB box it dies partway and can leave `vectors.npy` truncated.
- **One embedder at a time.** Two `embed_slice` processes OOM-kill each other on a 1.9 GB sandbox.
- **After every merge:** `mkf16.py`, `POST /reload`, `dd vectors_f16.npy` to warm the page cache, one warm question, then the external check. A cold index otherwise takes far longer than the 60s edge limit.
- **The answer path is CPU-bound, not model-bound.** One pass over the index for all query variants and 2,048-row blocks took embed+search from 40s to about 10s. Do not scan the index once per variant.
- **Kill by pattern that cannot match your own command line** (`"[u]vicorn app3:app"`), or you kill your own shell.

## Adding a book

```
python3 engine/chunkbook2.py "/downloads/<id> — <title>.epub"     # -> chunks_<id>.jsonl
bash engine/run_embed.sh <id> 900                                 # -> vecbge_<id>.npy
scp chunks_<id>.jsonl vecbge_<id>.npy  vm:/home/<user>/rag/build/ # vec_<id>.npy
python3 merge_stream2.py <id>
python3 mkf16.py && curl -X POST .../reload && dd if=vectors_f16.npy of=/dev/null bs=1M
python3 perbook.py                                                # must print PERBOOK []
```

## Taking over the corpus build

[`HANDOFF-FOR-ANTIGRAVITY.md`](HANDOFF-FOR-ANTIGRAVITY.md) is the cold-start guide: current
corpus state, the VM and web architecture, the exact book-to-index runbook with its verification
steps, the traps that cost us time, what is actually slow with the numbers we measured, and what
the person taking over needs from the owner.
