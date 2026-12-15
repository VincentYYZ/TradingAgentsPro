"""Read completed local research artifacts without importing model runtimes."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports" / "forecasting"
DATA = ROOT / "data_cache_forecasting"
NAMES = {"sh603019": "中科曙光", "sh688041": "海光信息", "sh688256": "寒武纪"}
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")


class ArtifactError(ValueError):
    pass


def _reject_constant(value):
    raise ArtifactError(f"Nonfinite JSON number: {value}")


def _json(path: Path) -> dict:
    try:
        result = json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant)
        if not isinstance(result, dict):
            raise ArtifactError("Expected an object")
        return result
    except (OSError, ValueError) as exc:
        raise ArtifactError(f"Unreadable artifact: {path.name}") from exc


def _directory(experiment: str) -> Path:
    if not SAFE_ID.fullmatch(experiment):
        raise ArtifactError("Invalid experiment identifier")
    directory = (REPORTS / experiment).resolve()
    if directory.parent != REPORTS.resolve() or not directory.is_dir():
        raise FileNotFoundError("Experiment not found")
    return directory


def _summary(experiment: str) -> tuple[Path, dict]:
    directory = _directory(experiment)
    summary = _json(directory / "summary.json")
    if (not (directory / "predictions.jsonl").is_file()
            or not isinstance(summary.get("config", {}).get("models"), list)
            or not summary.get("dataset", {}).get("symbols")):
        raise ArtifactError("Incomplete experiment")
    return directory, summary


def _descriptor(experiment: str, summary: dict) -> dict:
    return {
        "id": experiment, "created_at": summary.get("created_at", ""),
        "kind": "backtest" if summary.get("metrics") else "prediction",
        "models": summary["config"]["models"],
        "symbols": summary["config"]["symbols"],
        "context": summary["dataset"]["context"], "horizon": summary["dataset"]["horizon"],
    }


def experiments() -> dict:
    items, warnings = [], []
    for directory in REPORTS.iterdir() if REPORTS.is_dir() else []:
        if not directory.is_dir() or not SAFE_ID.fullmatch(directory.name):
            continue
        try:
            _, summary = _summary(directory.name)
            items.append(_descriptor(directory.name, summary))
        except (ArtifactError, FileNotFoundError, KeyError, TypeError):
            warnings.append(f"Skipped incomplete experiment: {directory.name}")
    items.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
    return {"experiments": items, "warnings": warnings}


def _snapshot_file(summary: dict, kind: str) -> Path:
    try:
        metadata = summary["audit"][kind]
        path = Path(metadata["path"]).resolve()
        path.relative_to(DATA.resolve())
        if not path.is_file():
            raise ArtifactError("Missing snapshot")
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != metadata["sha256"]:
            raise ArtifactError("Snapshot checksum mismatch")
        return path
    except (KeyError, OSError, ValueError) as exc:
        raise ArtifactError(f"Snapshot verification failed: {kind}") from exc


def _records(directory: Path, *, symbol: str, split: str | None = None) -> list[dict]:
    records = []
    try:
        with (directory / "predictions.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line, parse_constant=_reject_constant)
                if row.get("symbol") == symbol and (split is None or row.get("split") == split):
                    for field in ("predicted_return", "anchor_close", "predicted_price"):
                        if not math.isfinite(float(row[field])):
                            raise ArtifactError("Nonfinite prediction")
                    records.append(row)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ArtifactError("Invalid prediction records") from exc
    return sorted(records, key=lambda row: (row["origin"], row["model"]))


def _fingerprint(summary: dict) -> tuple:
    weights = summary["weights"]
    total = sum(weights.values())
    return (
        tuple(sorted(summary["config"]["models"])),
        tuple(sorted(summary["config"]["symbols"])),
        summary["audit"]["bars"]["sha256"], summary["audit"]["calendar"]["sha256"],
        summary["audit"].get("factors", {}).get("sha256"),
        summary["dataset"]["context"], summary["dataset"]["horizon"],
        tuple(sorted((name, round(value / total, 12)) for name, value in weights.items())),
    )


def _latest_compatible(summary: dict, items: list[dict]) -> tuple[Path, dict] | None:
    for item in items:
        if item["kind"] != "prediction":
            continue
        try:
            directory, candidate = _summary(item["id"])
            if _fingerprint(summary) == _fingerprint(candidate):
                return directory, candidate
        except (ArtifactError, FileNotFoundError, KeyError, TypeError, ZeroDivisionError):
            continue
    return None


def _history(summary: dict, symbol: str, origin: str, sessions: list[str]) -> list:
    dates = [date for date in sessions if date <= origin][-60:]
    return snapshot_bars(summary, symbol, dates)


def snapshot_bars(summary: dict, symbol: str, dates: list[str]) -> list[dict]:
    """Preserve exchange-session gaps instead of filling missing observations."""
    observations = {}
    with _snapshot_file(summary, "bars").open(encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if row["symbol"] != symbol or row["date"] not in dates:
                continue
            bar = {key: float(row[key]) for key in ("open", "high", "low", "close", "volume", "amount")}
            if not all(math.isfinite(value) for value in bar.values()):
                raise ArtifactError("Nonfinite historical bar")
            if min(bar[key] for key in ("open", "high", "low", "close")) <= 0:
                raise ArtifactError("Nonpositive historical price")
            observations[row["date"]] = bar if bar["volume"] > 0 else {}
    return [{"date": date, **{key: observations.get(date, {}).get(key)
                              for key in ("open", "high", "low", "close", "volume", "amount")}}
            for date in dates]


def dashboard(experiment: str | None = None, symbol: str | None = None,
              split: str = "test") -> dict:
    if split not in ("validation", "test"):
        raise ArtifactError("Unknown evaluation partition")
    catalog = experiments()
    if experiment is None:
        available = [item for item in catalog["experiments"] if item["kind"] == "backtest"]
        if not available:
            raise FileNotFoundError("No completed backtest experiments")
        experiment = available[0]["id"]
    directory, summary = _summary(experiment)
    if not summary.get("metrics"):
        raise ArtifactError("Select a backtest experiment")
    symbols = [{"symbol": code, "name": NAMES.get(code, code), **value}
               for code, value in summary["dataset"]["symbols"].items()
               if code in summary["config"]["symbols"]]
    symbol = symbol or symbols[0]["symbol"]
    if symbol not in {row["symbol"] for row in symbols}:
        raise ArtifactError("Symbol is not part of this experiment")
    with _snapshot_file(summary, "calendar").open(encoding="utf-8") as stream:
        sessions = [row["date"] for row in csv.DictReader(stream)]
    if not sessions or sessions != sorted(set(sessions)):
        raise ArtifactError("Invalid exchange-session calendar")
    backtest_records = _records(directory, symbol=symbol, split=split)
    # Point paths are unnecessary in historical return comparisons.
    backtest_records = [{key: value for key, value in row.items()
                         if key not in ("ohlcv_path", "price_path")} for row in backtest_records]
    origins = sorted({row["origin"] for row in backtest_records})
    matching = _latest_compatible(summary, catalog["experiments"])
    latest = None
    if matching:
        latest_directory, latest_summary = matching
        records = _records(latest_directory, symbol=symbol)
        if (not records or len({r["model"] for r in records}) != len(records)
                or len({(r["origin"], r["target_date"], r["anchor_close"]) for r in records}) != 1):
            raise ArtifactError("Inconsistent latest prediction origins/anchors")
        origin, target = records[0]["origin"], records[0]["target_date"]
        horizon = latest_summary["dataset"]["horizon"]
        future = [date for date in sessions if date > origin][:horizon]
        if len(future) != horizon or future[-1] != target:
            raise ArtifactError("Prediction horizon differs from the recorded exchange calendar")
        latest = {
            "experiment_id": latest_directory.name, "origin": origin, "target_date": target,
            "future_sessions": future, "records": records,
        }
    history_origin = latest["origin"] if latest else next(r["last"] for r in symbols if r["symbol"] == symbol)
    features = []
    feature_file = directory / "features.csv"
    if feature_file.is_file():
        with feature_file.open(encoding="utf-8") as stream:
            features = [name for name in next(csv.reader(stream), []) if name not in ("origin", "symbol")]
    safe_summary = {key: value for key, value in summary.items() if key != "audit"}
    safe_summary["audit"] = {
        key: ({**value, "path": Path(value["path"]).name} if isinstance(value, dict) and "path" in value else value)
        for key, value in summary.get("audit", {}).items()
    }
    return {
        "experiment": _descriptor(experiment, summary), "summary": safe_summary,
        "symbols": symbols, "selected_symbol": symbol, "split": split,
        "latest": latest, "history": _history(summary, symbol, history_origin, sessions),
        "backtest": {
            "records": backtest_records, "origin_count": len(origins),
            "first_origin": origins[0] if origins else None, "last_origin": origins[-1] if origins else None,
        },
        "feature_names": features, "warnings": catalog["warnings"],
        "mode": "read_only_artifacts",
    }
