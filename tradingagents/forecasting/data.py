"""Canonical adjusted bars, causal features and exchange-calendar labels."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

BAR_COLUMNS = ["open", "high", "low", "close", "volume", "amount"]


def validate_calendar(dates) -> pd.DatetimeIndex:
    calendar = pd.DatetimeIndex(pd.to_datetime(dates))
    if (calendar.empty or calendar.hasnans or calendar.tz is not None
            or not calendar.is_unique or not calendar.is_monotonic_increasing
            or not calendar.equals(calendar.normalize())):
        raise ValueError("Calendar must contain sorted unique, timezone-naive session dates")
    return calendar


def normalize_bars(raw: pd.DataFrame, calendar: pd.DatetimeIndex,
                   adjustment: str, volume_unit: str) -> pd.DataFrame:
    if adjustment not in ("qfq", "hfq"):
        raise ValueError("Declare consistent qfq or hfq prices; raw/mixed bars are unsupported")
    if volume_unit not in ("shares", "lots"):
        raise ValueError("volume_unit must be shares or lots (100 shares)")
    required = ["date", "symbol", *BAR_COLUMNS]
    if not set(required).issubset(raw.columns):
        raise ValueError(f"Required columns: {', '.join(required)}")
    frame = raw.copy()
    frame["date"] = pd.to_datetime(frame["date"], errors="raise")
    if (frame.empty or frame["date"].isna().any() or frame["symbol"].isna().any()
            or not frame["date"].eq(frame["date"].dt.normalize()).all()
            or frame["date"].dt.tz is not None):
        raise ValueError("Bars require nonempty date-only sessions and symbols")
    frame["symbol"] = frame["symbol"].astype(str)
    if not frame["symbol"].str.fullmatch(r"(sh|sz|bj)\d{6}").all():
        raise ValueError("Use exchange-qualified symbols, e.g. sh603019")
    if frame.duplicated(["date", "symbol"]).any():
        raise ValueError("Duplicate symbol/session bars")
    if not frame["date"].isin(calendar).all():
        raise ValueError("Bar date absent from supplied exchange calendar")
    for column in BAR_COLUMNS:
        frame[column] = pd.to_numeric(frame[column], errors="raise")
    if not np.isfinite(frame[BAR_COLUMNS].to_numpy(dtype=float)).all():
        raise ValueError("Observed bars must be finite; omit missing sessions instead of filling")
    if (frame[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError("OHLC must be positive")
    if (frame[["volume", "amount"]] < 0).any().any():
        raise ValueError("Volume and amount must be nonnegative (amount in CNY)")
    if (frame["low"] > frame[["open", "close", "high"]].min(axis=1)).any():
        raise ValueError("low exceeds OHLC")
    if (frame["high"] < frame[["open", "close", "low"]].max(axis=1)).any():
        raise ValueError("high is below OHLC")
    if volume_unit == "lots":
        frame["volume"] = frame["volume"] * 100
    if "turnover" in frame:
        frame["turnover"] = pd.to_numeric(frame["turnover"], errors="raise")
        observed = frame["turnover"].dropna()
        if not np.isfinite(observed).all() or (observed < 0).any():
            raise ValueError("turnover must be nonnegative and finite when supplied")
    return frame.sort_values(["date", "symbol"]).reset_index(drop=True)


def technical_features(bars: pd.DataFrame) -> pd.DataFrame:
    close, volume = bars["close"], bars["volume"]
    daily = np.log(close / close.shift(1))
    features = pd.DataFrame(index=bars.index)
    for window in (1, 5, 10, 20, 60):
        features[f"return_{window}"] = np.log(close / close.shift(window))
    for window in (5, 20, 60):
        features[f"ma_distance_{window}"] = close / close.rolling(window).mean() - 1
        features[f"volatility_{window}"] = daily.rolling(window).std()
    features["volume_ratio_5"] = volume / volume.rolling(5).mean() - 1
    features["volume_ratio_20"] = volume / volume.rolling(20).mean() - 1
    features["amount_ratio_20"] = bars["amount"] / bars["amount"].rolling(20).mean() - 1
    features["intraday_return"] = np.log(close / bars["open"])
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    features["rsi_14"] = gain / (gain + loss).replace(0, np.nan)
    features["rsi_14"] = features["rsi_14"].where((gain + loss) != 0, 0.5)
    macd = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    features["macd"] = macd / close
    features["macd_histogram"] = (macd - macd.ewm(span=9, adjust=False).mean()) / close
    ranges = pd.concat([bars["high"] - bars["low"],
                        (bars["high"] - close.shift(1)).abs(),
                        (bars["low"] - close.shift(1)).abs()], axis=1)
    features["atr_14"] = ranges.max(axis=1).rolling(14).mean() / close
    if "turnover" in bars:
        features["turnover"] = bars["turnover"]
    return features.replace([np.inf, -np.inf], np.nan)


@dataclass
class Dataset:
    histories: dict[str, pd.DataFrame]
    calendar: pd.DatetimeIndex
    features: pd.DataFrame
    labels: pd.DataFrame
    context: int
    horizon: int

    def window(self, symbol: str, origin) -> tuple[pd.DataFrame, pd.DatetimeIndex]:
        origin = pd.Timestamp(origin)
        position = self.calendar.get_loc(origin)
        if position < self.context - 1 or position + self.horizon >= len(self.calendar):
            raise ValueError("Insufficient context or future exchange sessions")
        dates = self.calendar[position - self.context + 1:position + 1]
        history = self.histories[symbol].reindex(dates)
        if history[BAR_COLUMNS].isna().any().any() or (history["volume"] <= 0).any():
            raise ValueError(f"{symbol}: missing or suspended bar in context at {origin.date()}")
        return history, self.calendar[position + 1:position + self.horizon + 1]


def build_dataset(raw: pd.DataFrame, session_dates, *, adjustment: str,
                  volume_unit: str, context: int = 256, horizon: int = 5,
                  factors: pd.DataFrame | None = None) -> Dataset:
    if context < 60 or horizon < 1:
        raise ValueError("context must be >=60 and horizon >=1")
    calendar = validate_calendar(session_dates)
    bars = normalize_bars(raw, calendar, adjustment, volume_unit)
    histories, feature_frames, label_frames = {}, [], []
    factor_features = pd.DataFrame(index=calendar)
    if factors is not None:
        if (not isinstance(factors.index, pd.DatetimeIndex) or not factors.index.is_unique
                or not factors.columns.is_unique or not factors.index.isin(calendar).all()):
            raise ValueError("Factors require unique calendar dates and columns")
        factors = factors.astype(float).reindex(calendar)
        present = factors.to_numpy()[~np.isnan(factors.to_numpy())]
        if not np.isfinite(present).all() or (present <= 0).any():
            raise ValueError("Factor closes must be positive, finite or missing")
        for symbol in factors:
            for window in (1, 5, 20):
                factor_features[f"factor_{symbol}_return_{window}"] = np.log(
                    factors[symbol] / factors[symbol].shift(window)
                )
    for symbol, group in bars.groupby("symbol", sort=True):
        history = group.drop(columns="symbol").set_index("date").reindex(calendar)
        # Zero-volume/suspended sessions are gaps, not synthetic flat-price bars.
        history.loc[history["volume"] <= 0, BAR_COLUMNS] = np.nan
        if not history["close"].notna().any():
            raise ValueError(f"{symbol}: no actively traded bars")
        histories[symbol] = history
        features = technical_features(history).join(factor_features)
        valid = history[BAR_COLUMNS].notna().all(axis=1)
        context_ok = valid.rolling(context).sum().eq(context)
        features = features.loc[context_ok].assign(symbol=symbol)
        feature_frames.append(features.set_index("symbol", append=True))
        close = history["close"]
        future_ok = pd.concat([valid.shift(-i, fill_value=False)
                               for i in range(horizon + 1)], axis=1).all(axis=1)
        target_dates = pd.Series(calendar, index=calendar).shift(-horizon)
        labels = pd.DataFrame({
            "actual_return": np.log(close.shift(-horizon) / close),
            "target_date": target_dates,
        }).loc[future_ok & context_ok].assign(symbol=symbol)
        label_frames.append(labels.set_index("symbol", append=True))
    features = pd.concat(feature_frames).sort_index()
    labels = pd.concat(label_frames).sort_index()
    features.index.names = labels.index.names = ["origin", "symbol"]
    return Dataset(histories, calendar, features, labels, context, horizon)
