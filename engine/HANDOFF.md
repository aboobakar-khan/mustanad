# Handoff: Islamic library RAG (Mustanad)

Written 18 December 2026, ~03:55 IST, by the build agent before it expired.
Read this before touching anything. It is the fastest path to a working mental model.

## What this is
A retrieval service over the user's (Abubakar Khan) Islamic library, answering in
English/Arabic/Urdu with volume+page citations and a four-madhhab comparison.
Public page: https://<tunnel-host>/?k=<access-key>
Telegram bot: @<bot-name>.

## Where everything lives
- VM: `ubuntu@<vm-ip>`, SSH key `~/.ssh/oracle_key` (workspace box).
- Venv on VM: `/home/<user>/ragvenv/bin/python3` (plain `python3` lacks numpy/onnx).
- Live store: `/home/<user>/rag/v3/` (vectors.npy, store.jsonl, cats.npy, cats.json, meta.json, page.html, app3.py, gkey).
- Service: uvicorn `app3:app` on 127.0.0.1:8080. Start script `/tmp/start3.sh` (lock-protected).
- Watchdog: `/tmp/watchdog3.sh` (restarts uvicorn, cloudflared, bot every 30 s).
- Tunnel: cloudflared PID → /tmp/qc.log. NEVER restart cloudflared: the public URL changes.
- Build dir on VM: `/home/<user>/rag/build/` (chunks_<id>.jsonl, vec_<id>.npy, merge_book.py, remerge_book.py).
- Build dir in workspace: `/downloads/build/` (epubs in `/downloads/<id> — <name>.epub`).

## Restart procedure (learned the hard way)
1. One ssh step: `pkill -f "watchdog3[.]sh"` — never put the watchdog filename and a pkill pattern in the same command line, or pkill kills your own shell.
2. `rm -f /tmp/start3.lock; setsid nohup bash /tmp/start3.sh >/tmp/start3.out 2>&1 </dev/null &`
3. Wait ~100-140 s (index load is slow on 1 OCPU / 952 MB), then `curl -s http://127.0.0.1:8080/health`.
4. Separate ssh step: relaunch `bash /tmp/watchdog3.sh`.

## Build pipeline per book
1. Numeric book id: look up in `/downloads/build/bookmeta.json` by `drive_id` (from `selection200_final.json`, field `id`).
2. Download: `tools google-drive download --file-id <drive_id>` → lands in /downloads/.
3. Chunk: `chunkbook2.py` (NOT chunkbook.py — it is the fixed version: inline subhead detection, section_index, page tracking reset on flush). Import it and call `chunk_book(bid, epub_path, bookmeta[bid])`, write `chunks_<id>.jsonl`.
4. Embed: `cd /downloads/build && timeout 110 python3 embed_slice.py <id> 100` repeatedly until it prints COMPLETE. Checkpoints to `vecbge_<id>.part.npy` every 25 chunks. Local bge-m3 int8 ONNX, ~0.6-0.9 chunks/s for long prose, 2-5/s for short.
5. Push: `scp chunks_<id>.jsonl → /home/<user>/rag/build/chunks_<id>.jsonl` and `vecbge_<id>.npy → vec_<id>.npy`.
6. Merge: `/home/<user>/ragvenv/bin/python3 merge_book.py <id>` for a NEW book; `remerge_book.py <id>` for a book already in the index (merge_book only appends and would duplicate it; remerge drops the old rows first and keeps .pre_remerge backups).
7. Restart (above), then integrity check.

## Integrity check (run after every merge)
```
ssh ... '/home/<user>/ragvenv/bin/python3 -c "
import json,numpy as np,collections
d=\"/home/<user>/rag/v3/\"
V=np.load(d+\"vectors.npy\"); rows=[json.loads(l) for l in open(d+\"store.jsonl\")]; c=np.load(d+\"cats.npy\"); meta=json.load(open(d+\"meta.json\"))
b=collections.Counter(str(r.get(\"book_id\")) for r in rows)
print(V.shape[0],len(rows),len(c),len(b),len(meta[\"books\"]),sum((x.get(\"chunks\") or 0) for x in meta[\"books\"]))
"'
```
All six numbers must be equal. Then `curl -s "http://127.0.0.1:8080/categories?k=<access-key>"` must show no `null` shelf and no zero counts.
Both merge scripts now REFUSE a book whose first chunk has no shelf label (that guard exists because 4,273 rows once landed on a null shelf).

## Retrieval configuration (in app3.py, env-overridable)
- SCHOOL_REL 0.75, SCHOOL_ABS **0.53** (lowered from 0.58 on evidence: Maliki and Hanafi on-topic wudu passages scored 0.5462 and 0.5371 and were being cut).
- OTHER_REL 0.88, OTHER_ABS 0.62, NO_COVER 0.58.
- `is_nav()` drops navigation chunks (contents pages, chapter lists); it flags ~0.6% of the index.
- Per-shelf retrieval, best score per shelf across the question's Arabic variants, then floors.
- Models: `GMODELS` = gemini-flash-lite-latest, gemini-3.1-flash-lite. Both are the SAME 500/day bucket (flash-lite-latest resolves to 3.1-flash-lite). 2.5/2.0 lite and flash are 404 for this key. Capacity ~80-100 questions/day. The daily reset is ~1:30 PM IST.
- Exhaustion path: rotation, then a plain message with the reset time; answer cache 30 min, successes only.
- English fallback when translation fails: low_confidence=true, floors lowered to 0.42/0.45, answer carries a plain note.

## State at handoff
- Live index: 17 books, 27,384 vectors before tonight's merge; 20 more books (19,408 chunks) were pushed and are being merged. Final numbers in the last report to main.
- Books pushed and merged tonight: 587 المدونة, 11373 الرسالة, 1359 فتح العلام, 11240 سنة الجمعة, 11238 سجود التلاوة, 9 مختصر خوقير, 11811 الملخص الفقهي, 14552 تحرير الكلام, 10908 العدة, 17874 تقريب الوصول, 30 قواعد ابن رجب, 11192 الأسئلة والأجوبة, 20983 الإشارة, 16983 تحرير المنقول, 12010 روضة الناظر, 18318 الكلام على مسألة السماع, 10910 القاعدة الذهبية, 250 الذخر الحرير, 6336 التحبير, 6344 تقرير الاستناد.
- Started, NOT finished: 569 مواهب الجليل (Maliki), 29 of 7,531 chunks embedded — its `chunks_569.jsonl` is complete, only the vector pass is missing.
- Started, NOT finished: 17798 إعلام الموقعين, ~1,000 of 3,637 chunks.

## Known open work (in priority order)
1. Finish and merge 569 مواهب الجليل and 17798 إعلام الموقعين.
2. **OCR probe (local only)**: 73% of the corpus failed the printed-page-marker check. Classify ten of those books by reading EPUB internals — are the page files text XHTML or images? If images, report and stop. NEVER upload a page of the user's library to arabi.tools or any hosted OCR service; the user has been chasing others for exactly that. If a test is needed, use a public-domain Arabic page.
3. Re-run the sixteen school-question pairs (4 questions × 4 schools: wudu, hands, wali, sale) at the 0.53 floor and confirm all pass, and that heart-softeners, usul and qawa'id stay out.
4. Page sanity check on every batch: a cited page must fall inside the cited book's own page range. A page-tracking bug once made every citation in three books point at p. 1.
5. Remaining selection: 166 books have no bookmeta entry (no shelf label), so they are blocked by the no-guess rule; they need shelf derivation from evidence, not from the filename (the filename category is wrong about madhhab in most cases).
6. Interface work: centred input, examples, progress line, clickable citations, shelf filter, one-tap "this answer is wrong".
7. A khilaf-books shelf: books of disagreements (الإشراف, بداية المجتهد, المحلى) state other schools' views, so their author's shelf mislabels the position. The user wants those on their own shelf.

## Rules the user set (do not break)
- Never fine-tune on the model's own outputs.
- Never spread questions across models or projects to multiply quota (no second Google project; Tier 1 is the user's decision, not a workaround).
- Never relabel a doubtful book on a guess: a doubtful book stays out.
- Never print the Gemini key (`/home/<user>/rag/v3/gkey`) or the bot token (`/home/<user>/rag/bot_token`).
- Never upload library content to a third-party service.

## RESOLVED: duplicated books (18 Dec 04:40 IST)
After the 20-book merge, seven books were in the store twice: 11238, 11240, 11373,
11811, 1359, 9, 587 — exactly 7,066 extra rows, which showed up as
vectors 53,858 vs meta chunks 46,792. Cause: those ids were merged twice; merge_book.py
appends and only de-duplicates meta, not vectors/store.
Fixed with `remerge_book.py <id>` for each of the seven, after `cp vec_<id>.npy vecnew_<id>.npy`.
FINAL STATE: 46,792 vectors = store rows = cats = meta chunk sum, 37 books, per-book mismatches none,
service restarted and healthy on 46,792. If a future merge shows the six numbers agreeing but
per-book counts disagreeing, a book was merged twice; fix with remerge_book.py.
The per-book check:
```
# per-book check
python3 -c "import json,collections;d='/home/<user>/rag/v3/';rows=[json.loads(l) for l in open(d+'store.jsonl')];m={str(x['book_id']):x['chunks'] for x in json.load(open(d+'meta.json'))['books']};b=collections.Counter(str(r.get('book_id')) for r in rows);print([(k,b[k],m.get(k)) for k in b if b[k]!=m.get(k)])"
```
This must print an empty list. Do not trust the six-number check alone; it passed while
seven books were doubled, because meta and store disagreed only per book.

LESSON: merge_book.py is not idempotent. Never run it twice for the same id. Use
remerge_book.py for anything already in the index, and always run the per-book check.
