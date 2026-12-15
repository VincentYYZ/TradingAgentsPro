"""Time-ordered factor selection; holdout results never drive model selection."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.factor_search_data import NAMES, TARGET, load_panel, validate_panel
from scripts.factor_profiles import SUGON, Profile, get_profile


@dataclass(frozen=True)
class Spec:
    factors: tuple[str, ...]
    model: str = "ridge"
    alpha: float = 0.1
    window: int = 252

    @property
    def key(self) -> str:
        return f"{'+'.join(self.factors)}|{self.model}|{self.alpha:g}|{self.window}"


def fit(y: np.ndarray, x: np.ndarray, model: str, alpha: float) -> np.ndarray:
    """Train-only scaling; ridge loss = MSE/2 + alpha * ||beta||^2/2."""
    if not len(y) or not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError("Training arrays must be nonempty and finite")
    if model not in ("ols", "ridge", "lasso") or alpha < 0:
        raise ValueError("Invalid estimator or alpha")
    mu, sd = x.mean(axis=0), x.std(axis=0)
    sd = np.where(sd > 1e-12, sd, 1.0)
    xs, yc = (x - mu) / sd, y - y.mean()
    if model == "ols":
        b = np.linalg.lstsq(xs, yc, rcond=None)[0]
    elif model == "ridge":
        b = np.linalg.solve(xs.T @ xs / len(y) + alpha * np.eye(x.shape[1]),
                            xs.T @ yc / len(y))
    else:
        # Standardize y as well so the Lasso grid has a stable interpretation.
        ys = max(float(y.std()), 1e-12)
        gram, cross = xs.T @ xs / len(y), xs.T @ (yc / ys) / len(y)
        b = np.zeros(x.shape[1])
        for _ in range(500):
            old = b.copy()
            for j in range(len(b)):
                rho = cross[j] - gram[j] @ b + gram[j, j] * b[j]
                b[j] = (np.sign(rho) * max(abs(rho) - alpha, 0)
                        / max(gram[j, j], 1e-12))
            if np.max(np.abs(b - old), initial=0) < 1e-7:
                break
        b *= ys
    raw = b / sd
    return np.r_[y.mean() - raw @ mu, raw]


def metrics(y: np.ndarray, predicted: np.ndarray) -> dict:
    mse = float(np.mean((y - predicted) ** 2))
    var, zero_mse = float(np.var(y)), float(np.mean(y ** 2))
    direction = np.sign(predicted)
    active = direction != 0
    return {
        "mse": mse, "rmse_pct": 100 * mse ** 0.5,
        "mae_pct": 100 * float(np.mean(np.abs(y - predicted))),
        "r2": 1 - mse / var if var > 0 else None,
        "skill_vs_zero": 1 - mse / zero_mse if zero_mse > 0 else None,
        "direction_pct": (100 * float(np.mean(direction[active] == np.sign(y[active])))
                          if active.any() else None),
        "direction_coverage_pct": 100 * float(active.mean()), "n": len(y),
    }


def design(panel: pd.DataFrame, lag: int, target: str = TARGET) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Shift on the exchange calendar BEFORE dropping gaps."""
    if lag not in (0, 1):
        raise ValueError("Only same-day attribution or lag-1 prediction is supported")
    returns = np.log(panel / panel.shift(1))
    factors = [c for c in panel if c != target]
    x = returns[factors].shift(lag)
    table = pd.concat([returns[target].rename("y"), x], axis=1)
    # All candidates use exactly the same dates; no forward filling suspensions.
    table = table.replace([np.inf, -np.inf], np.nan).dropna()
    return table, returns


def splits(n: int, holdout: int, folds: int = 4, block: int = 42) -> tuple[list, int]:
    boundary = n - holdout
    first = boundary - folds * block
    if holdout < 21 or first < 126:
        raise ValueError("Need >=126 training rows, 4x42 validation rows and >=21 holdout rows")
    return [(first + i * block, first + (i + 1) * block)
            for i in range(folds)], boundary


def candidates(factors: list[str], profile: Profile = SUGON) -> list[Spec]:
    """Exhaustive singles/pairs plus economically motivated and full groups."""
    sets = set(combinations(factors, 1)) | set(combinations(factors, 2))
    groups = [*profile.groups, tuple(factors)]
    for group in groups:
        subset = tuple(f for f in group if f in factors)
        if subset:
            sets.add(subset)
    specs = []
    for group in sorted(sets):
        for window in (126, 252, 0):
            specs.append(Spec(group, "ols", 0, window))
            specs.extend(Spec(group, "ridge", alpha, window)
                         for alpha in (0.01, 0.1, 1.0))
            if len(group) > 2:
                specs.extend(Spec(group, "lasso", alpha, window)
                             for alpha in (0.01, 0.05))
    return specs


def evaluate(spec: Spec, table: pd.DataFrame, blocks: list[tuple[int, int]],
             refit_every: int | None = None) -> tuple[pd.Series, list, list]:
    output, records, coefficients = [], [], []
    for begin, stop in blocks:
        step = refit_every or (stop - begin)
        block_y, block_pred = [], []
        for current in range(begin, stop, step):
            end = min(current + step, stop)
            start = max(0, current - spec.window) if spec.window else 0
            train, test = table.iloc[start:current], table.iloc[current:end]
            if len(train) < 60:
                raise ValueError("Insufficient causal training data")
            columns = list(spec.factors)
            b = fit(train["y"].to_numpy(), train[columns].to_numpy(),
                    spec.model, spec.alpha)
            pred = b[0] + test[columns].to_numpy() @ b[1:]
            output.append(pd.Series(pred, index=test.index))
            block_y.extend(test["y"])
            block_pred.extend(pred)
            coefficients.append({
                "train_start": str(train.index[0].date()),
                "train_end": str(train.index[-1].date()),
                "predict_start": str(test.index[0].date()),
                "predict_end": str(test.index[-1].date()),
                "intercept": float(b[0]),
                "beta": dict(zip(columns, b[1:].tolist())),
            })
        records.append(metrics(np.array(block_y), np.array(block_pred)))
    return pd.concat(output), records, coefficients


def select(table: pd.DataFrame, holdout: int, specs: list[Spec] | None = None,
           profile: Profile = SUGON) -> dict:
    blocks, boundary = splits(len(table), holdout)
    options = specs if specs is not None else candidates([c for c in table if c != "y"], profile)
    validation_rows, lookup = [], {}
    validation_y = table["y"].iloc[blocks[0][0]:boundary].to_numpy()
    # Selection code never reads labels or features beyond this boundary.
    development = table.iloc[:boundary]
    for spec in options:
        predicted, scores, _ = evaluate(spec, development, blocks, refit_every=21)
        score = metrics(validation_y, predicted.to_numpy())
        row = {
            "id": spec.key, "factors": ",".join(spec.factors),
            "n_factors": len(spec.factors), "model": spec.model,
            "alpha": spec.alpha, "window": spec.window,
            **{f"cv_{key}": value for key, value in score.items()},
            "cv_fold_skill": [s["skill_vs_zero"] for s in scores],
            "cv_positive_folds": sum(s["skill_vs_zero"] > 0 for s in scores),
        }
        validation_rows.append(row)
        lookup[spec.key] = spec
    ranking = pd.DataFrame(validation_rows).sort_values(
        ["cv_mse", "n_factors", "id"], kind="stable"
    ).reset_index(drop=True)
    return {"winner": lookup[ranking.iloc[0]["id"]], "ranking": ranking,
            "boundary": boundary, "blocks": blocks, "trials": len(options)}


def run_mode(panel: pd.DataFrame, lag: int, holdout: int, profile: Profile = SUGON) -> dict:
    table, returns = design(panel, lag, profile.target)
    selected = select(table, holdout, profile=profile)
    boundary = selected["boundary"]
    # Lock the configuration before evaluating the isolated tail.
    winner = selected["winner"]
    evaluations, prediction_frame = {}, pd.DataFrame(index=table.index[boundary:])
    truth = table["y"].iloc[boundary:].to_numpy()
    prediction_frame["actual_return"] = truth
    core = tuple(c for c in profile.core if c in table)
    references = {"selected": winner, "original5": Spec(core, "ols", 0, 0)}
    if profile.peer in table:
        peer_key = "haiguang_only" if profile == SUGON else "peer_only"
        references[peer_key] = Spec((profile.peer,), "ols", 0, 0)
    for name, spec in references.items():
        pred, _, coefficients = evaluate(
            spec, table, [(boundary, len(table))], refit_every=21
        )
        prediction_frame[name] = pred
        evaluations[name] = {
            "spec": asdict(spec), "metrics": metrics(truth, pred.to_numpy()),
            "coefficients": coefficients,
        }
    prediction_frame["zero_return"] = 0.0
    prediction_frame["historical_mean"] = [
        float(table["y"].iloc[:i].mean()) for i in range(boundary, len(table))
    ]
    # Target-only lag-1 baseline, with lag constructed before removing gaps.
    ar = returns[profile.target].shift(1).reindex(table.index)
    ar_predictions = []
    for i in range(boundary, len(table)):
        history = pd.DataFrame({"y": table["y"].iloc[:i], "ar": ar.iloc[:i]}).dropna()
        if pd.isna(ar.iloc[i]):
            ar_predictions.append(float(history["y"].mean()))
        else:
            b = fit(history["y"].to_numpy(), history[["ar"]].to_numpy(), "ridge", 0.1)
            ar_predictions.append(float(b[0] + b[1] * ar.iloc[i]))
    prediction_frame["target_ar1"] = ar_predictions
    for name in ("zero_return", "historical_mean", "target_ar1"):
        evaluations[name] = {
            "metrics": metrics(truth, prediction_frame[name].to_numpy())
        }
    prior_prices = panel[profile.target].shift(1).reindex(prediction_frame.index)
    actual_prices = panel[profile.target].reindex(prediction_frame.index)
    prediction_frame["actual_price"] = actual_prices
    prediction_frame["one_step_price"] = prior_prices * np.exp(prediction_frame["selected"])
    # Compounded *valid-sample* return paths, not an unconditional future forecast.
    for column in ("actual_return", "selected", "original5", "zero_return"):
        prediction_frame[f"wealth_{column}"] = 100 * np.exp(
            prediction_frame[column].cumsum()
        )
    return {
        "lag": lag, "winner": asdict(winner),
        "trials": selected["trials"], "ranking": selected["ranking"],
        "evaluations": evaluations, "predictions": prediction_frame,
        "sample_n": len(table), "dropped_calendar_rows": len(panel) - len(table),
        "validation_start": str(table.index[selected["blocks"][0][0]].date()),
        "validation_end": str(table.index[boundary - 1].date()),
        "holdout_start": str(table.index[boundary].date()),
        "holdout_end": str(table.index[-1].date()),
    }


def run_experiment(
    output_dir: Path, start: str = "2023-12-01", end: str | None = None,
    holdout: int = 63, offline: bool = False, refresh: bool = False,
    progress=print, *, target: str = TARGET,
) -> dict:
    from scripts.factor_search_report import render

    profile = get_profile(target)
    end = end or str(date.today() - timedelta(days=1))
    if (output_dir / "summary.json").exists():
        raise ValueError("Use a new output directory; completed experiments are immutable")
    panel, audit = load_panel(
        start, end, ROOT / "data_cache_factor_search", offline, refresh, progress,
        profile=profile,
    )
    panel = validate_panel(panel, profile.target)
    results = {}
    for mode, lag in (("nowcast", 0), ("forecast", 1)):
        progress(f"Searching {mode}: singles/pairs/groups, OLS/Ridge/Lasso, 3 windows")
        results[mode] = run_mode(panel, lag, holdout, profile)
        progress(f"{mode}: {results[mode]['trials']} validation configurations evaluated")
    experiment = {
        "id": output_dir.name, "start": start, "end": end,
        "target": profile.target, "target_name": profile.name,
        "profile": profile.key,
        "holdout": holdout, "numpy_version": np.__version__,
        "pandas_version": pd.__version__,
        "selection_metric": "pooled validation MSE; no holdout-driven selection",
        "prior_holdout_exposure": profile == SUGON,
        "files_sha256": {
            name: hashlib.sha256((Path(__file__).parent / name).read_bytes()).hexdigest()
            for name in ("factor_search.py", "factor_search_data.py",
                         "factor_search_report.py", "factor_profiles.py")
        },
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    panel.to_csv(output_dir / "prices.csv", index_label="date")
    experiment["prices_sha256"] = hashlib.sha256(
        (output_dir / "prices.csv").read_bytes()
    ).hexdigest()
    html, markdown = render(results, audit, experiment)
    summary = {"experiment": experiment, "data": audit, "results": {}}
    for mode, result in results.items():
        result["ranking"].to_csv(output_dir / f"{mode}_ranking.csv", index=False)
        result["predictions"].to_csv(output_dir / f"{mode}_predictions.csv", index_label="date")
        summary["results"][mode] = {
            key: value for key, value in result.items()
            if key not in ("ranking", "predictions")
        }
        summary["results"][mode]["validation_top15"] = (
            result["ranking"].head(15).to_dict(orient="records")
        )
    (output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
    )
    (output_dir / "report.html").write_text(html, encoding="utf-8")
    (output_dir / "summary.md").write_text(markdown, encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default=TARGET, help="603019 / 002594 / 002475")
    parser.add_argument("--start", default="2023-12-01")
    parser.add_argument("--end", default=str(date.today() - timedelta(days=1)))
    parser.add_argument("--holdout", type=int, default=63)
    parser.add_argument("--offline", action="store_true", help="Use cache only; no network")
    parser.add_argument("--refresh", action="store_true", help="Refresh public daily data")
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    if args.offline and args.refresh:
        parser.error("--offline and --refresh are mutually exclusive")
    profile = get_profile(args.target)
    report_root = ROOT / "reports" / "factor_search"
    if profile != SUGON:
        report_root /= profile.target
    output = args.output_dir or (report_root / datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    summary = run_experiment(output, args.start, args.end, args.holdout,
                             args.offline, args.refresh, target=profile.target)
    for mode, result in summary["results"].items():
        m = result["evaluations"]["selected"]["metrics"]
        print(mode, result["winner"], "holdout:", m)
    print("Report:", output / "report.html")


if __name__ == "__main__":
    main()
