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

## 20 Dec 13:39 — book 56 merged
23625 الفتوحات الربانية (raqaiq, 2715) and 20879 الجامع لعلوم الإمام أحمد - العقيدة (aqida, 1832)
both merged clean (PERBOOK []). Live index: 56 books / 113,048 vectors, /health answering true.
Shelves: aqida 5,043, raqaiq 4,917, ilal 3,675, qawa qid 2,654, gharib 3,729, hadith 4,785.
Next in flight: 2215 الفروق للقرافي (qawa id shelf).

## 20 Dec 16:51 — book 57 merged
2215 الفروق للقرافي (qawa id, 3032) merged clean (PERBOOK [], mean_norm 1.0). Live: 57 books / 116,080, /health ok.
Shelf qawa id now 5,686. Thinnest shelves: masa il 358, tarajim 739, ilal 3,675, gharib 3,729, hadith 4,785.
Next in flight: 1526 الجامع في العلل والفوائد (ilal, 1851 chunks).
Note: every merge needs a uvicorn restart and the site 502s for 2-4 min while the index loads.

## 20 Dec 17:16 — new serving topology (blue-green), and no-restart merges
Cause of the 502s: not OOM and not a dead tunnel. dmesg has no OOM kills, the tunnel has been up
throughout, and each outage lined up exactly with a uvicorn restart I made: at this size the process
needs 4-5 minutes to load the 568 MB model through swap, and everything 502s until /health answers.

Topology now:
- 127.0.0.1:8080 is /home/<user>/rag/proxy.py, a tiny asyncio TCP forwarder. It reads the live backend
  port from /tmp/rag_active_port on every new connection, so a swap is one file write and needs no
  restart of the proxy or of cloudflared.
- The backend runs on the port in /tmp/rag_active_port (currently 8081), started by /tmp/start_port.sh <port>.
- Blue-green: start the new backend on the idle port, poll its /health, then write the new port to
  /tmp/rag_active_port, then kill the old one. The public site never sees a gap.
- /tmp/watchdog3.sh now keeps the proxy, the backend on the active port, cloudflared and the bot alive.
- app3.py has POST /reload?k=TOKEN, which re-reads vectors.npy (mmap), store.jsonl offsets, cats and
  meta in about 6 seconds without touching the model. Merges no longer need a restart at all: merge,
  then call /reload.
- Startup warmup loop removed (it pulled ~450 MB of vector pages in at boot); vm.swappiness=10 persisted
  in /etc/sysctl.d/99-rag.conf.
Backups: app3.py.bak24 (before warmup removal), app3.py.bak25 (before /reload), watchdog3.sh.bak-20261220-1715.

## 20 Dec 19:02 — book 58 merged via /reload, and what blue-green really costs
1526 الجامع في العلل والفوائد (ilal, 1851) merged clean (PERBOOK []). /reload took 10.9s, /health 58 books / 117,931, no restart. ilal shelf now 5,526.

Blue-green does NOT work on this box and must not be attempted again: with two backends resident the box
thrashes, both go into D state and the public site is down while they fight. Tried at 18:53, both 8081 and
8082 stopped answering; killed 8082 and service returned.

What to do after a merge instead:
1. POST /reload?k=TOKEN on the active port (10-11s, no restart, no outage).
2. dd if=/home/<user>/rag/v3/vectors.npy of=/dev/null bs=1M  (8s, pulls the new mmap into page cache).
   Do NOT dd store.jsonl: 354 MB more evicts the vectors again and the next question goes cold.
3. One fresh question on the active port to warm the query path, then check from outside.
Files here total 483 MB vectors + 354 MB store + 568 MB model against 952 MB of RAM, so only two of the
three fit in cache at once; a fresh question is 1-3s warm, 25-60s cold, and the Vercel front of
library.theabubakar.com cuts anything past ~60s with FUNCTION_INVOCATION_TIMEOUT.

## 20 Dec 19:30 — book 59 merged
11818 النهاية في الفتن والملاحم (raqaiq, 952) merged clean (PERBOOK []). /reload 10.8s, /health 59 books / 118,883.
Three external questions all answered 200 but cold-cache slow (34-42s), no 504s.
Next in flight: 16618 لوائح الأنوار السنية (aqida, 561 chunks, 99% vol+page).

## 20 Dec 19:58 — book 60 merged
16618 لوائح الأنوار السنية (aqida, 561, 99% vol+page) merged clean (PERBOOK []). /reload 5.4s, /health 60 books / 119,444.
Aqida shelf now 5,604. Next in flight: 22721 إظهار الحق (aqida).

## 20 Dec 20:23 — book 61 merged
22721 إظهار الحق (aqida, 953) merged clean (PERBOOK []). /reload 1.9s, /health 61 books / 120,397. Aqida shelf 6,557.

## 20 Dec 21:28 — book 62 merged
17903 الأحكام الوسطى (hadith, 1224) merged clean (PERBOOK []). /reload 6.7s, /health 62 books / 121,621. Hadith shelf 6,009.

## 21 Dec 03:50 — book 63 merged
18144 مستخرج أبي عوانة (hadith, 6650) merged clean (PERBOOK []). /reload 7.0s, /health 63 books / 128,271. Hadith shelf 12,659.

## 21 Dec 05:12 — book 64 merged
20944 مختصر سنن أبي داود للمنذري (hadith, 5188) merged clean (PERBOOK []). /reload 8.7s, /health 64 books / 133,459. Hadith shelf 18,159. vectors.npy is now 547 MB.

## 21 Dec 05:40 — float16 vectors live (reversible)
vectors.npy (float32, 547 MB) untouched as the rollback. New vectors_f16.npy (273 MB). The flag file
/home/<user>/rag/v3/vec16.flag selects it: present = float16, absent = float32, and _load_index honours it,
so reverting is `rm /home/<user>/rag/v3/vec16.flag` then POST /reload. No rebuild.
app3.py changes (backup app3.py.bak27): blocked float32 scoring in _dot() so a float16 mmap is never upcast
whole; /search endpoint for retrieval-only A/B (no model call).
A/B on 8 questions (fiqh, hadith, tafsir, aqida, Arabic and English): hit lists identical 8/8, same
book/vol/page in the same order; scores differ in the fourth decimal (0.5142 vs 0.5141 on the one checked).
Extra check "what is islam": identical hits both ways, so an earlier answer that read "not covered" was model
variance, not retrieval.
Sizes: vectors_f16 273 MB vs 547 MB, store.jsonl 398 MB. RSS 320 MB (was ~350).
Latency: retrieval-only 18-31s float16 vs 18-36s float32; end-to-end after a reload 53s then 34s; external
25-39s. One 504 at 55.5s in three. The remaining ceiling is the Gemini path (translate + variants + per-shelf
summaries), not the index, so float16 alone does not remove the 60s risk.

## 21 Dec 06:37 — book 65 merged (float16 path)
21108 شرح معاني الآثار (hadith, 1851) merged clean (PERBOOK []). vectors_f16 rebuilt (277 MB), /reload 16.5s, /health 65 books / 135,310. Hadith shelf 20,010.

## 21 Dec 09:36 — book 66 merged
22547 شرح مشكل الآثار (hadith, 2601) merged clean (PERBOOK []). vectors_f16 rebuilt (282 MB), /reload 12.9s, /health 66 books / 137,911. Hadith shelf 22,611.

## 21 Dec 09:48 — book 67 merged
13085 بيان خطأ من أخطأ على الشافعي للبيهقي (hadith, 248) merged clean (PERBOOK []). vectors_f16 283 MB, /reload 13.8s, /health 67 books / 138,159.
Note: مسند أحمد - ط الرسالة (25794) cannot be fetched: tools google-drive download rejects files over 26,214,400 bytes and it is larger. Skipped for now.

## 21 Dec 10:04 — book 68 merged
11319 الزاهر في غريب ألفاظ الشافعي (gharib, 408, 99% vol+page) merged clean (PERBOOK []). vectors_f16 284 MB, /reload 14.7s, /health 68 books / 138,567. Gharib shelf 4,137.
