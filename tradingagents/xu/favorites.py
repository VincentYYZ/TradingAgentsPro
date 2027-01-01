"""Git-trackable stock favorites, with a one-time legacy SQLite migration."""
from __future__ import annotations

import fcntl
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path


def _atomic_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as stream:
            tmp = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _validated_items(data: object) -> list[dict[str, str]]:
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError("收藏文件格式错误，应包含 items 数组；请检查 Git 合并冲突")
    items = []
    seen = set()
    for entry in data["items"]:
        if not isinstance(entry, dict):
            raise ValueError("收藏文件中的条目格式错误")
        code, name = entry.get("code"), entry.get("name")
        if not isinstance(code, str) or not re.fullmatch(r"\d{6}", code) or not isinstance(name, str) or not name.strip():
            raise ValueError("收藏文件中存在无效的股票代码或名称")
        if code in seen:
            raise ValueError(f"收藏文件中存在重复股票代码: {code}")
        seen.add(code)
        items.append({"code": code, "name": name})
    return items


def _legacy_items(cache_dir: Path) -> list[dict[str, str]] | None:
    database = cache_dir / "stock_favorites.sqlite3"
    if not database.exists():
        return None
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as conn:
        rows = conn.execute("SELECT code, name FROM favorites ORDER BY rowid").fetchall()
    return _validated_items({"items": [{"code": code, "name": name} for code, name in rows]})


def _marker_path(cache_dir: Path) -> Path:
    return cache_dir / "stock_favorites_git_migration.json"


def _mark_migrated(cache_dir: Path, path: Path) -> None:
    _atomic_json(_marker_path(cache_dir), {"target": str(path.resolve())})


def _is_migrated(cache_dir: Path, path: Path) -> bool:
    marker = _marker_path(cache_dir)
    if not marker.exists():
        return False
    data = json.loads(marker.read_text(encoding="utf-8"))
    return isinstance(data, dict) and data.get("target") == str(path.resolve())


@contextmanager
def _locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(f".{path.name}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _load(path: Path, cache_dir: Path) -> list[dict[str, str]]:
    migrated = _is_migrated(cache_dir, path)
    if path.exists():
        items = _validated_items(json.loads(path.read_text(encoding="utf-8")))
    elif migrated:
        raise FileNotFoundError(f"收藏文件不存在，请从 Git 恢复：{path}")
    else:
        items = []

    if not migrated:
        legacy = _legacy_items(cache_dir)
        if legacy is not None:
            seen = {item["code"] for item in items}
            items.extend(item for item in legacy if item["code"] not in seen)
            _atomic_json(path, {"items": items})
        if path.exists():
            _mark_migrated(cache_dir, path)
    return items


def load(path: Path, cache_dir: Path) -> list[dict[str, str]]:
    with _locked(path):
        return _load(path, cache_dir)


def add(path: Path, cache_dir: Path, entries: list[dict[str, str]]) -> list[dict[str, str]]:
    with _locked(path):
        items = _load(path, cache_dir)
        seen = {item["code"] for item in items}
        for entry in entries:
            if entry["code"] not in seen:
                items.append(entry)
                seen.add(entry["code"])
        _atomic_json(path, {"items": items})
        _mark_migrated(cache_dir, path)
        return items


def delete(path: Path, cache_dir: Path, code: str) -> list[dict[str, str]]:
    with _locked(path):
        items = [item for item in _load(path, cache_dir) if item["code"] != code]
        _atomic_json(path, {"items": items})
        _mark_migrated(cache_dir, path)
        return items
