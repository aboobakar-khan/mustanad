# BUILD_STATE — corpus build handoff

Updated: 2026-12-20 08:56 IST by task agent (main parent agent-01M881VE1NTT4Q3AB7HM34X45B).

## Live index
- 52 books, 104,478 vectors, answering. URL: https://<tunnel-host>/?k=<access-key>
  (never restart cloudflared)
- Shelves: Maliki 15084, usul 13473, Shafi'i 9794, fatawa 9504, Hanbali 9006, adab 6177, tafsir 6019,
  Hanafi 5476, gharib 3729, aqida 1946, hadith 1834, qawa'id 1582, ilal 1125, raqaiq 895, tarajim 739,
  masa'il fiqhiyya 358, jawami 4994; Hanafi +2980 (16546); aqida +1265 (20854); raqaiq +1307 (11302).
- Merged 19-20 Dec, each with per-book check []:
  8183 بدائع الصنائع (Hanafi) 5349; 6741 طبقات الفقهاء الشافعية (tarajim) 739; 12929 مجمع الأمثال (adab) 6177;
  10776 فقه النوازل (masa'il fiqhiyya) 358; 3055 الدرر السنية (jawami) 4994;
  16546 شرح مختصر الطحاوي للجصاص (Hanafi) 2980.
- Nothing in flight at 08:56. 1350 العلل لابن أبي حاتم (ilal) merged 08:51, 2550 chunks, per-book check [].

## Next shelves to open
- No topic is at zero. Deepen the thinnest shelves: qawa'id 1582 (1666 الأشباه والنظائر, 2215 الفروق), hadith 1834,
  aqida 3211, then tafsir 6019 (13 unused tafsir candidates in bookmeta.json).

## Page-label convention (settled 2026-12-18)
The "الجزء: X - الصفحة: Y" line marks the START of a printed page and is duplicated at the end of the
page file, so a chunk's page = the last marker seen before its text. chunkbook2.py already does this.
Do not "fix" it to use a trailing marker.

## Embedding runs on the VM, detached (changed 20 Dec 06:20)
The workspace sandbox suspends between runs, so a job there only advances while a run is awake.
Embedding now runs on the VM via build/embed_via_api.py, which posts batches to the API's own
POST /embed, so the model is loaded once (in the API) and the job needs almost no memory.
  cd /home/<user>/rag && setsid nohup /home/<user>/ragvenv/bin/python3 build/embed_via_api.py <id> 16 >> build/embed_<id>.log 2>&1 < /dev/null &
  pid -> build/embed_<id>.pid, progress -> build/embed_<id>.log, checkpoints -> build/vec_<id>.part.npy
It resumes from the part file and retries when the API is still loading ("Connection refused" lines are normal).

## Capacity fix (20 Dec 06:35)
At 51 books the API stopped finishing its load: it held the whole 280 MB store.jsonl in RAM next to the
568 MB ONNX model and a 417 MB vector array, on a 952 MB box, and thrashed in swap for 18+ minutes.
app3.py now builds a byte-offset index at startup and reads a line on demand in row(i); the old file is
app3.py.bak11. Startup went from 18+ minutes (never finishing) to about 3 minutes, RSS 370 MB, swap 765 MB.
If load time creeps up again, this is the place to look - the store is 280 MB and grows with every book.

## Pipeline (workspace sandbox /downloads/build/)
- Download: `tools google-drive download --file-id <drive_id>` -> /downloads/<id> — <name>.epub
- Chunk: `python3 chunkbook2.py "/downloads/<id> — <name>.epub"` (never chunkbook.py). Book id = first token
  of the filename. Expect ~100% with_vol_page and monotonic page order.
- Embed: `bash run_embed.sh <id>` in a setsid nohup loop; logs embed_<id>.log; checkpoints
  vecbge_<id>.part.npy every 25 chunks; writes vecbge_<id>.npy and prints COMPLETE when done.
  Kill-then-launch every turn: `pkill -9 -f "[e]mbed_slice.py"; pkill -9 -f run_embed` first.
  Rate: 0.4-0.6 chunks/s for long prose, 1.5-1.6/s for biographies, 3-6/s for short proverb entries.
- Merge: scp chunks_<id>.jsonl and vecbge_<id>.npy (as vec_<id>.npy) to /home/<user>/rag/build/, then
  `/home/<user>/ragvenv/bin/python3 build/merge_book.py <id>` ONCE. The VM's /usr/bin/python3 has no numpy.
  The merge takes 3-4 minutes: launch it detached with setsid nohup, poll /home/<user>/rag/v3/meta.json,
  never block on it, never run it twice.
- Check: /home/<user>/ragvenv/bin/python3 /tmp/perbook.py must print PERBOOK [].
- Restart: rm -f /tmp/start3.lock; pkill -f "uvicorn app3[:]app"; bash /tmp/start3.sh; ensure
  /tmp/watchdog3.sh runs. Index load takes 2-6 min; empty /health meanwhile is normal.

## Wakes
One recurring grind wake, every 20 minutes (wakeschedule-01MA7F7QBC6MF263T9JS760T0E). Its prompt carries
the current book, the next candidates and the exact merge commands; each run re-reads live state first.

## 20 Dec 16:10 — FROZEN for VM migration
Parent ordered a stop: the corpus VM is being copied to a bigger instance, so nothing under
/home/<user>/rag may be written until the new box is live.

Book in flight: 2215 الفروق للقرافي (qawa'id shelf), 3,032 chunks, 100% vol+page.
Part file /downloads/build/vecbge_2215.part.npy = 2,376 rows (flushed, embedder stopped cleanly).
Chunks /downloads/build/chunks_2215.jsonl = 3,032 rows.
Rows left: 656, at ~0.43 chunks/s ≈ 25 minutes of grinding (about two short runs).
Merge target when complete: 57 books / 116,080 vectors. Nothing scp'd to the VM for this book yet.
Live index untouched at 56 books / 113,048.

endpoint.txt (asked by parent): not a file on the VM. It lives in the GitHub repo
aboobakar-khan/abuchat at path endpoint.txt, written by /home/<user>/chat/push_endpoint.py
(GitHub contents API, token /home/<user>/chat/.github_token). It is driven by
/home/<user>/chat/publish_url.sh (chat-url.service, active): that script writes the raw tunnel list
to /home/<user>/chat/current_url and the stable-first list to /home/<user>/chat/.published, then calls
push_endpoint.py. Public URLs: https://<chat-host>/endpoint.txt and
https://raw.githubusercontent.com/aboobakar-khan/abuchat/main/endpoint.txt. Current value:
https://<chat-host>,https://<tunnel-host>,https://a6e4a6f250cf23.<tunnel-host>

## 21 Dec, 12:05 — book 10554 in progress (async work is the live task)
- 10554 مشارق الأنوار على صحاح الآثار (ت الشامي), drive_id 1DHo46GLGznrbaviG7IvU5mWuBLBwAZy8, shelf الغريب والمعاجم.
- Chunked: chunks_10554.jsonl, 4,405 chunks, 100% with vol+page.
- Embedding in the sandbox via `bash run_embed.sh 10554 900` (detached, log embed_10554.log, part file vecbge_10554.part.npy). Rate ~1.3 chunks/s, so ~57 min, done about 13:00.
- Only ONE embed_slice at a time: the box has 1.9 GB and a second process gets OOM-killed (rc 137).
- Next: scp chunks + vec to /home/<user>/rag/build/, merge_book.py 10554, /tmp/mkf16.py, /reload, dd f16, warm question, ext3.
- Live index unchanged at 68 books / 138,567 vectors while this runs.

## 21 Dec, 13:25 — 10554 merged; 17124 embedding
- 10554 merged into the live index: 69 books / 142,972 vectors, PERBOOK [], reload 200, external checks 3/3.
- Merged with merge_stream2.py, NOT merge_book.py: the old one loads the whole index and store into RAM and died partway on this 952 MB box, leaving store.jsonl longer than vectors.npy and, on a second attempt, vectors.npy truncated to a 128-byte header. Recovered from vectors.npy.bak9, cut store/cats back to 138,567, reset meta, re-merged streaming. Never use merge_book.py again.
- 17124 المجموع المغيث: drive_id 1R_KIvzN_BfDCo_3hu-hgaNotMA_6_B0M, 4,707 chunks, 4,699 with vol+page (99.8%), shelf الغريب والمعاجم. Embedding from 13:24 via run_embed.sh 17124 900.
