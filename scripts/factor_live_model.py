"""Causal daily-model replay and timestamp-checked quote estimation."""

from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from scripts.factor_search import Spec, design, evaluate, fit, metrics
from scripts.factor_search_data import NAMES, TARGET
from scripts.factor_profiles import SUGON, Profile, get_profile

SHANGHAI = ZoneInfo("Asia/Shanghai")


def is_session(now: datetime) -> bool:
    # A time-of-week hint, not an exchange holiday calendar.
    return now.weekday() < 5 and (
        time(9, 30) <= now.time() <= time(11, 30)
        or time(13) <= now.time() <= time(15)
    )


def completed_prices(panel: pd.DataFrame, now: datetime) -> pd.DataFrame:
    day = pd.Timestamp(now.date())
    cutoff = day if now.time() >= time(15, 10) else day - pd.Timedelta(days=1)
    return panel.loc[panel.index <= cutoff]


def spec_from(result: dict) -> Spec:
    value = result["winner"]
    return Spec(tuple(value["factors"]), value["model"], value["alpha"], value["window"])


def trained_prediction(panel: pd.DataFrame, spec: Spec, lag: int,
                       before: pd.Timestamp | None, features: dict,
                       target: str = TARGET) -> dict:
    table, _ = design(panel, lag, target)
    if before is not None:
        table = table.loc[table.index < before]
    if spec.window:
        table = table.tail(spec.window)
    if len(table) < 60:
        raise ValueError("完整训练样本不足60日，暂停估计")
    x = np.array([features[c] for c in spec.factors], dtype=float)
    if not np.isfinite(x).all():
        raise ValueError("模型输入含缺失或无效收益")
    b = fit(table["y"].to_numpy(), table[list(spec.factors)].to_numpy(),
            spec.model, spec.alpha)
    return {
        "log_return": float(b[0] + x @ b[1:]),
        "train_end": str(table.index[-1].date()), "train_n": len(table),
        "intercept": float(b[0]), "beta": dict(zip(spec.factors, b[1:].tolist())),
    }


def replay(panel: pd.DataFrame, summary: dict, now: datetime) -> dict:
    target = get_profile(summary["experiment"].get("target", TARGET)).target
    panel = completed_prices(panel, now)
    predictions, stats = {}, {}
    for mode, lag in (("nowcast", 0), ("forecast", 1)):
        spec = spec_from(summary["results"][mode])
        table, _ = design(panel, lag, target)
        start = pd.Timestamp(summary["results"][mode]["holdout_start"])
        begin = int(table.index.searchsorted(start))
        if begin < 60 or begin >= len(table):
            raise ValueError("历史验证区间不完整")
        predicted, _, _ = evaluate(spec, table, [(begin, len(table))], refit_every=21)
        predictions[mode] = predicted
        stats[mode] = metrics(table["y"].loc[predicted.index].to_numpy(),
                              predicted.to_numpy())
    common = predictions["nowcast"].index.intersection(predictions["forecast"].index)
    previous = panel[target].shift(1).reindex(common)
    actual = panel[target].reindex(common)
    frame = pd.DataFrame({"actual": actual})
    for mode in predictions:
        predicted = predictions[mode].reindex(common)
        frame[mode] = previous * np.exp(predicted)
        frame[f"{mode}_curve"] = float(previous.iloc[0]) * np.exp(predicted.cumsum())
        frame[f"{mode}_return"] = predicted
    return {
        "points": [{"date": str(day.date()), **{c: float(v) for c, v in row.items()}}
                   for day, row in frame.iterrows()],
        "metrics": stats, "end": str(panel.index[-1].date()),
        "start": str(common[0].date()), "quote_overlay": False,
    }


def inspect_quotes(quotes: dict, codes: list[str], now: datetime,
                   profile: Profile = SUGON) -> tuple[list, dict]:
    rows, valid = [], {}
    target = quotes.get(profile.target, {})
    target_stamp = str(target.get("time", ""))[:8]
    for code in codes:
        q = quotes.get(code, {})
        problem, stamp, price, previous = None, None, None, None
        try:
            stamp = datetime.strptime(str(q["time"]), "%Y%m%d%H%M%S").replace(tzinfo=SHANGHAI)
            price, previous = float(q["price"]), float(q["prev_close"])
            if not np.isfinite([price, previous]).all() or min(price, previous) <= 0:
                problem = "价格无效"
            elif stamp > now + pd.Timedelta(minutes=5):
                problem = "行情时间在未来"
            elif str(q["time"])[:8] != target_stamp:
                problem = f"与{profile.name}行情日期不同"
            elif is_session(now) and (now - stamp).total_seconds() > 300:
                problem = "行情超过5分钟未更新（或休市）"
            elif (stamp.date() == now.date() and now.time() >= time(15, 10)
                  and stamp.time() < time(15)):
                problem = "未取得今日收盘行情"
            elif q.get("volume") == 0 and price == previous:
                problem = "无成交，可能停牌或报价冻结"
            elif code != profile.target and target.get("time"):
                target_time = datetime.strptime(str(target["time"]), "%Y%m%d%H%M%S").replace(tzinfo=SHANGHAI)
                if abs((target_time - stamp).total_seconds()) > 300:
                    problem = "行情不同步超过5分钟"
        except (KeyError, TypeError, ValueError):
            problem = "缺失或无法解析行情"
        price = price if price is not None and np.isfinite(price) else None
        previous = previous if previous is not None and np.isfinite(previous) else None
        change = (price / previous - 1) * 100 if price and previous else None
        row = {
            "code": code, "name": NAMES.get(code, code),
            "group": profile.universe.get(code, ("", "目标"))[1],
            "price": price, "prev_close": previous, "change_pct": change,
            "time": stamp.isoformat() if stamp else None, "problem": problem,
        }
        rows.append(row)
        if problem is None:
            valid[code] = {**row, "log_return": float(np.log(price / previous))}
    return rows, valid


def estimate(panel: pd.DataFrame, summary: dict, quotes: dict, now: datetime,
             history_error: str | None = None) -> dict:
    profile = get_profile(summary["experiment"].get("target", TARGET))
    codes = [profile.target, *[c for c in panel if c != profile.target]]
    rows, valid = inspect_quotes(quotes, codes, now, profile)
    result = {"quotes": rows, "nowcast": None, "forecast": None, "warnings": [],
              "quote_time": None, "market_status": "等待刷新"}
    if profile.target not in valid:
        result["warnings"].append(f"{profile.name}行情无效或过期，暂停价格估计")
        return result
    target = valid[profile.target]
    day = pd.Timestamp(datetime.fromisoformat(target["time"]).date())
    result.update(actual_price=target["price"], actual_change_pct=target["change_pct"],
                  quote_time=target["time"], market_status=(
                      "交易时段行情" if is_session(now) else "非连续竞价时段 / 最近行情"
                  ))
    if day.date() != now.date():
        result["warnings"].append(f"行情日期为{day.date()}，不是今日实时价格；休市或行情尚未更新")
    spec = spec_from(summary["results"]["nowcast"])
    missing = [NAMES.get(c, c) for c in spec.factors if c not in valid]
    if missing:
        result["warnings"].append("同期估计暂停：无效因子 " + "、".join(missing))
    else:
        try:
            model = trained_prediction(panel, spec, 0, day,
                                       {c: valid[c]["log_return"] for c in spec.factors},
                                       profile.target)
            result["nowcast"] = {
                **model, "price": target["prev_close"] * np.exp(model["log_return"]),
                "anchor": target["prev_close"], "asof": target["time"],
                "basis": "真实昨收 × exp(日线模型对当前因子涨跌的估计)",
            }
        except ValueError as exc:
            result["warnings"].append(str(exc))
    if history_error:
        result["warnings"].append(history_error + "；暂停下一日预测")
        return result
    complete = completed_prices(panel, now)
    end = complete.index[-1]
    try:
        spec = spec_from(summary["results"]["forecast"])
        returns = np.log(complete / complete.shift(1))
        inputs = returns.loc[end, list(spec.factors)].to_dict()
        model = trained_prediction(complete, spec, 1, None, inputs, profile.target)
        anchor = float(complete[profile.target].iloc[-1])
        result["forecast"] = {
            **model, "price": anchor * np.exp(model["log_return"]),
            "anchor": anchor, "basis_date": str(end.date()),
            "asof": str(end.date()), "target": "基准日之后的下一交易日收盘",
            "basis": "最近完整交易日收盘价 × exp(独立滞后模型预测收益)",
        }
    except (ValueError, KeyError) as exc:
        result["warnings"].append(f"下一日预测暂停：{exc}")
    return result
