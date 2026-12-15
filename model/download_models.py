#!/usr/bin/env python3
"""Resume-capable parallel downloader for HuggingFace files (multi-repo).

Fetches files from {BASE}/{repo}/resolve/main/{path} into model/<dest>/<path>.
Uses *.part (preallocated to full size) + *.part.done (JSON list of finished
64 MiB chunk indices) for chunk-level resume.

Usage:
  python3 download_models.py            # download missing/partial files
  python3 download_models.py --verify   # size-check completed files

Env: HF_ENDPOINT (default https://huggingface.co), WORKERS (default 12).
"""
import json
import os
import sys
import threading
import time
import urllib.request

BASE = os.environ.get("HF_ENDPOINT", "https://huggingface.co")
CHUNK = 64 * 1024 * 1024          # 64 MiB
WORKERS = int(os.environ.get("WORKERS", "12"))
HERE = os.path.dirname(os.path.abspath(__file__))
_lock = threading.Lock()

# (repo, dest_subdir, [files relative to repo root])
TARGETS = [
    ("NeoQuasar/Kronos-base", "Kronos-base", [
        "config.json",
        "model.safetensors",
        "README.md",
        ".gitattributes",
    ]),
    ("NeoQuasar/Kronos-Tokenizer-base", "Kronos-Tokenizer-base", [
        "config.json",
        "model.safetensors",
        "README.md",
        ".gitattributes",
    ]),
    ("amazon/chronos-2", "chronos-2", [
        "config.json",
        "model.safetensors",
        "README.md",
        ".gitattributes",
    ]),
    ("LGAI-EXAONE/EXAONE-4.0-1.2B", "EXAONE-4.0-1.2B", [
        ".gitattributes",
        "LICENSE",
        "README.md",
        "assets/EXAONE_Symbol+BI_3d.png",
        "chat_template.jinja",
        "config.json",
        "generation_config.json",
        "merges.txt",
        "model.safetensors",
        "special_tokens_map.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "vocab.json",
    ]),
]


def log(msg):
    with _lock:
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def head_size(url, retries=12):
    last_error = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=45) as r:
                return int(r.headers["Content-Length"])
        except Exception as e:
            last_error = e
            if attempt + 1 < retries:
                time.sleep(min(2 * (attempt + 1), 30))
    raise last_error


def fetch_chunk(url, start, end, retries=12):
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"Range": f"bytes={start}-{end}"})
            with urllib.request.urlopen(req, timeout=45) as r:
                data = r.read()
            if len(data) != end - start + 1:
                raise IOError(f"short read {len(data)} != {end-start+1}")
            return data
        except Exception as e:
            if attempt == retries - 1:
                raise
            time.sleep(min(2 * (attempt + 1), 30))
    raise AssertionError


def download_file(repo, dest_dir, name):
    url = f"{BASE}/{repo}/resolve/main/{name}"
    dest = os.path.join(HERE, dest_dir, name)
    part = dest + ".part"
    done_f = part + ".done"
    os.makedirs(os.path.dirname(dest), exist_ok=True)

    size = head_size(url)
    if os.path.exists(dest) and os.path.getsize(dest) == size:
        log(f"skip {repo}/{name} (complete, {size} bytes)")
        return True
    if os.path.exists(dest) and os.path.getsize(dest) != size:
        log(f"re-download {repo}/{name} (size mismatch {os.path.getsize(dest)} != {size})")
        os.remove(dest)

    n_chunks = (size + CHUNK - 1) // CHUNK
    done = set()
    if os.path.exists(done_f):
        try:
            done = set(json.load(open(done_f))) & set(range(n_chunks))
        except Exception:
            done = set()
    if not os.path.exists(part):
        with open(part, "wb") as f:
            f.truncate(size)
    elif os.path.getsize(part) != size:
        log(f"{name}: .part size differs, restarting chunks")
        done = set()
        with open(part, "wb") as f:
            f.truncate(size)

    todo = [i for i in range(n_chunks) if i not in done]
    log(f"{repo}/{name}: {size/1e9:.2f} GB, {n_chunks} chunks, {len(todo)} remaining")
    if not todo:
        os.replace(part, dest)
        if os.path.exists(done_f):
            os.remove(done_f)
        return True

    fd = os.open(part, os.O_WRONLY)
    idx_iter = iter(todo)
    counter = [0]
    errors = []

    def worker():
        while True:
            with _lock:
                try:
                    i = next(idx_iter)
                except StopIteration:
                    return
            if errors:
                return
            start = i * CHUNK
            end = min(start + CHUNK, size) - 1
            try:
                data = fetch_chunk(url, start, end)
                os.pwrite(fd, data, start)
            except Exception as e:
                with _lock:
                    errors.append((i, e))
                return
            progress = None
            with _lock:
                done.add(i)
                counter[0] += 1
                if counter[0] % 8 == 0 or counter[0] == len(todo):
                    with open(done_f, "w") as f:
                        json.dump(sorted(done), f)
                    progress = len(done)
            if progress is not None:
                log(f"  {name}: {progress}/{n_chunks} chunks")

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(min(WORKERS, len(todo)))]
    t0 = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    os.close(fd)

    if errors:
        json.dump(sorted(done), open(done_f, "w"))
        log(f"ERROR {repo}/{name}: {errors[0][1]} (progress saved, rerun to resume)")
        return False

    os.replace(part, dest)
    if os.path.exists(done_f):
        os.remove(done_f)
    dt = time.time() - t0
    log(f"done {repo}/{name} in {dt:.0f}s ({size/dt/1e6:.1f} MB/s)")
    return True


def verify():
    ok = True
    for repo, dest_dir, files in TARGETS:
        for name in files:
            url = f"{BASE}/{repo}/resolve/main/{name}"
            dest = os.path.join(HERE, dest_dir, name)
            try:
                want = head_size(url)
            except Exception as e:
                log(f"verify {repo}/{name}: HEAD failed {e}")
                ok = False
                continue
            if not os.path.exists(dest):
                log(f"verify {repo}/{name}: MISSING")
                ok = False
            elif os.path.getsize(dest) != want:
                log(f"verify {repo}/{name}: SIZE MISMATCH {os.path.getsize(dest)} != {want}")
                ok = False
            else:
                log(f"verify {repo}/{name}: OK ({want} bytes)")
    return ok


def main():
    if "--verify" in sys.argv:
        sys.exit(0 if verify() else 1)
    ok = True
    for repo, dest_dir, files in TARGETS:
        for name in files:
            try:
                ok &= download_file(repo, dest_dir, name)
            except Exception as e:
                log(f"ERROR {repo}/{name}: {e}")
                ok = False
    if ok:
        log("all files present; verifying sizes ...")
        ok = verify()
    log("ALL DONE" if ok else "FINISHED WITH ERRORS (rerun to resume)")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
