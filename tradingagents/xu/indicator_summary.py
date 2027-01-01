"""Compact Xu indicator fields shared by stock tables."""
from __future__ import annotations

import math


def summarize(payload: dict | None) -> dict | None:
    if not payload or payload.get("error"):
        return None

    def number(key: str) -> float | None:
        value = payload.get(key)
        if value is None:
            return None
        value = float(value)
        return value if math.isfinite(value) else None

    def flag(key: str) -> bool | None:
        value = payload.get(key)
        return None if value is None else bool(value)

    return {
        "asof": payload.get("asof"), "close": number("close"), "pct": number("pct"),
        "pct30": number("pct30"), "pct60": number("pct60"), "pct120": number("pct120"),
        "dif": number("dif"), "dea": number("dea"), "bar": number("bar"),
        "bar_color": payload.get("bar_color"), "vol_ratio_5_20": number("vol_ratio_5_20"),
        "above20": flag("above20"), "above60": flag("above60"), "bull": flag("bull"),
        "bottom_status": payload.get("bottom_status"), "bottom_label": payload.get("bottom_label"),
        "top_status": payload.get("top_status"), "level": payload.get("level"),
        "fail_line": number("fail_line"), "correction_line": number("correction_line"),
        "td_text": payload.get("td_text"), "trend_state": payload.get("trend_state"),
        "trend_text": payload.get("trend_text"), "position": payload.get("position"),
        "short_state": payload.get("short_state"), "long_state": payload.get("long_state"),
        "structure_path": payload.get("structure_path"), "trend_path": payload.get("trend_path"),
        "active_path": payload.get("active_path"), "advice": payload.get("advice"),
        "verdict": payload.get("verdict"),
    }
