"""Local-only pretrained inference; no implicit downloads or remote-code loading."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from .data import BAR_COLUMNS
from .models import Forecast, price_forecast


@lru_cache(maxsize=8)
def checkpoint_version(directory: str) -> str:
    root = Path(directory)
    files = sorted(root.glob("*.safetensors"))
    if not (root / "config.json").is_file() or not files:
        raise RuntimeError(f"Missing local checkpoint: {root}")
    digest = hashlib.sha256()
    for path in [root / "config.json", *files]:
        digest.update(path.name.encode())
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return f"{root.name}:sha256:{digest.hexdigest()}"


def load_kronos_source(source: Path):
    package = "_tradingagents_kronos_runtime"
    spec = importlib.util.spec_from_file_location(
        package, source / "model" / "__init__.py",
        submodule_search_locations=[str(source / "model")],
    )
    module = importlib.util.module_from_spec(spec)
    saved = {k: v for k, v in sys.modules.items() if k == "model" or k.startswith("model.")}
    original_path = sys.path[:]
    sys.modules[package] = module
    # Upstream uses an absolute "from model.module import *", which otherwise
    # resolves to this project's weights directory. Scope that alias to loading.
    for key in saved:
        sys.modules.pop(key)
    sys.modules["model"] = module
    try:
        spec.loader.exec_module(module)
    finally:
        for key in list(sys.modules):
            if key == "model" or key.startswith("model."):
                sys.modules.pop(key)
        sys.modules.update(saved)
        sys.path[:] = original_path
    return module


def ohlcv_records(output: pd.DataFrame, future: pd.DatetimeIndex) -> tuple[list, list]:
    if len(output) != len(future) or not set(BAR_COLUMNS).issubset(output):
        raise ValueError("Kronos returned an unexpected OHLCV path")
    if not np.isfinite(output[BAR_COLUMNS].to_numpy(dtype=float)).all():
        raise ValueError("Kronos returned nonfinite OHLCV")
    path, invalid = [], 0
    for day, raw in zip(future, output[BAR_COLUMNS].to_dict("records")):
        row = {key: float(value) for key, value in raw.items()}
        issues = []
        if row["low"] > min(row["open"], row["close"], row["high"]):
            issues.append("low_above_ohlc")
        if row["high"] < max(row["open"], row["close"], row["low"]):
            issues.append("high_below_ohlc")
        if min(row[k] for k in ("open", "high", "low", "close")) <= 0:
            issues.append("nonpositive_price")
        if min(row["volume"], row["amount"]) < 0:
            issues.append("negative_volume_or_amount")
        invalid += bool(issues)
        path.append({"date": str(day.date()), **row, "is_valid_ohlcv": not issues,
                     "issues": issues})
    warnings = [f"raw_ohlcv_constraint_violations:{invalid}"] if invalid else []
    return path, warnings


class KronosAdapter:
    name = "kronos"

    def __init__(self, model_root: Path, source: Path | None, device: str = "cpu",
                 sample_count: int = 8):
        if sample_count < 1:
            raise ValueError("sample_count must be positive")
        if source is None or not (source / "model" / "__init__.py").is_file():
            raise RuntimeError("Kronos needs the official source checkout; pass --kronos-source")
        try:
            module = load_kronos_source(source)
        except ImportError as exc:
            raise RuntimeError("Kronos source dependencies unavailable; see forecast guide") from exc
        model_path, token_path = model_root / "Kronos-base", model_root / "Kronos-Tokenizer-base"
        self.version = checkpoint_version(str(model_path)) + "|" + checkpoint_version(str(token_path))
        source_hash = hashlib.sha256()
        for path in sorted((source / "model").glob("*.py")):
            source_hash.update(path.name.encode())
            source_hash.update(path.read_bytes())
        self.version += "|runtime-sha256:" + source_hash.hexdigest()
        tokenizer = module.KronosTokenizer.from_pretrained(str(token_path), local_files_only=True)
        model = module.Kronos.from_pretrained(str(model_path), local_files_only=True)
        tokenizer.eval()
        model.eval()
        self.predictor = module.KronosPredictor(model, tokenizer, device=device, max_context=512)
        self.sample_count = sample_count
        self.device = device

    def predict(self, symbol: str, history: pd.DataFrame, future: pd.DatetimeIndex,
                features=None) -> Forecast:
        if len(history) > 512:
            raise ValueError("Kronos-base context cannot exceed 512")
        import torch

        device = torch.device(self.device)
        devices = [] if device.type == "cpu" else [device.index or 0]
        with torch.random.fork_rng(devices=devices), torch.inference_mode():
            torch.random.default_generator.manual_seed(42)
            if devices:
                torch.cuda.default_generators[devices[0]].manual_seed(42)
            output = self.predictor.predict(
                df=history[BAR_COLUMNS].reset_index(drop=True),
                x_timestamp=pd.Series(history.index),
                y_timestamp=pd.Series(future),
                pred_len=len(future), T=1.0, top_p=0.9,
                sample_count=self.sample_count, verbose=False,
            )
        path, warnings = ohlcv_records(output, future)
        return price_forecast(symbol, history, future, output["close"].to_numpy(),
                              self.name, self.version, ohlcv_path=path, warnings=warnings)


class ChronosAdapter:
    name = "chronos"

    def __init__(self, model_root: Path, device: str = "cpu"):
        path = model_root / "chronos-2"
        self.version = checkpoint_version(str(path))
        try:
            from chronos import Chronos2Pipeline
        except ImportError as exc:
            raise RuntimeError("Chronos-2 unavailable; install chronos-forecasting>=2.0") from exc
        self.pipeline = Chronos2Pipeline.from_pretrained(
            str(path), device_map=device, local_files_only=True,
        )

    def predict(self, symbol: str, history: pd.DataFrame, future: pd.DatetimeIndex,
                features=None) -> Forecast:
        # One artificial daily step represents one observed exchange session.
        # Actual dates are restored on output; holidays are never interpolated.
        dates = pd.date_range("2000-01-01", periods=len(history) + len(future), freq="D")
        context = pd.DataFrame({
            "id": symbol, "timestamp": dates[:len(history)],
            "target": history["close"].to_numpy(dtype=float),
        })
        output = self.pipeline.predict_df(
            context, prediction_length=len(future), quantile_levels=[0.1, 0.5, 0.9],
            id_column="id", timestamp_column="timestamp", target="target",
        ).sort_values("timestamp")
        if (len(output) != len(future) or not output["id"].eq(symbol).all()
                or not pd.DatetimeIndex(output["timestamp"]).equals(dates[len(history):])):
            raise ValueError("Chronos returned unexpected series/timestamps")
        quantiles = {str(q): output[str(q)].to_numpy(dtype=float) for q in (0.1, 0.5, 0.9)}
        matrix = np.column_stack(list(quantiles.values()))
        if (np.diff(matrix, axis=1) < 0).any():
            raise ValueError("Chronos returned crossing quantiles")
        return price_forecast(symbol, history, future, quantiles["0.5"], self.name,
                              self.version, quantile_prices=quantiles)


def environment_status(model_root: Path, kronos_source: Path | None) -> dict:
    dependencies = {}
    for name in ("torch", "lightgbm", "sklearn", "chronos", "transformers", "safetensors"):
        dependencies[name] = importlib.util.find_spec(name) is not None
    checkpoints = {}
    for name in ("Kronos-base", "Kronos-Tokenizer-base", "chronos-2"):
        path = model_root / name
        checkpoints[name] = {
            "path": str(path), "config_present": (path / "config.json").is_file(),
            "weight_bytes": sum(p.stat().st_size for p in path.glob("*.safetensors")),
        }
    finance = model_root / "EXAONE-Forecast-for-Finance-1.0"
    return {
        "dependencies": dependencies, "checkpoints": checkpoints,
        "kronos_source_present": bool(kronos_source and
                                     (kronos_source / "model" / "__init__.py").is_file()),
        "exaone_finance": {
            "expected_repo": "LG-AI-Research/EXAONE-Forecast-for-Finance-1.0",
            "local_path": str(finance), "present": finance.is_dir(),
            "adapter_status": "pending_official_implementation_and_license_verification",
            "generic_exaone_is_not_a_substitute": True,
        },
        "network_access": False,
    }
