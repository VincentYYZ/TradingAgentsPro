#!/usr/bin/env bash
# Watchdog: if no download progress (*.part.done mtime or *.part blocks) for
# WATCHDOG_SECS, kill the running download_models.py so the wrapper loop
# respawns it with fresh connections.
WATCHDOG_SECS="${WATCHDOG_SECS:-300}"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
last_prog=$(date +%s); last_sig=""
while true; do
    sig=$( (find . -name '*.part.done' -printf '%T@\n' 2>/dev/null; du -m --total $(find . -name '*.part' 2>/dev/null) 2>/dev/null | tail -1 | awk '{print $1}') | tr '\n' ' ')
    now=$(date +%s)
    if [[ "$sig" != "$last_sig" ]]; then last_prog=$now; last_sig="$sig"; fi
    py=$(pgrep -f "^python3 download_models\.py" | head -1)
    if [[ -n "$py" && $((now - last_prog)) -gt $WATCHDOG_SECS ]]; then
        echo "[watchdog $(date +%H:%M:%S)] no progress for ${WATCHDOG_SECS}s, killing pid $py" >> "$DIR/download.log"
        kill "$py" 2>/dev/null; sleep 3; kill -9 "$py" 2>/dev/null
        last_prog=$(date +%s)
    fi
    if [[ -z "$py" && -z "$(find "$DIR" -name '*.part' 2>/dev/null)" ]]; then
        echo "[watchdog $(date +%H:%M:%S)] done, exiting" >> "$DIR/download.log"
        exit 0
    fi
    sleep 30
done
