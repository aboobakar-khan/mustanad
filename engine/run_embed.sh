#!/bin/bash
BID="${1:?usage: run_embed.sh <bookid> [slices]}"
SLICES="${2:-600}"
cd /downloads/build
for i in $(seq 1 $SLICES); do
  out=$(python3 embed_slice.py "$BID" 100 2>&1)
  echo "$(date -Is) $out" >> /downloads/build/embed_${BID}.log
  case "$out" in *COMPLETE*|*DONE-ALREADY*) break;; esac
done
echo "LOOP-DONE $(date -Is)" >> /downloads/build/embed_${BID}.log
