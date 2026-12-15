# -*- coding: utf-8 -*-
"""徐老师选股模块（xu-agent 移植版）。

核心：结构引擎（钝化 → DIF 转折 70% → 金叉/死叉 100% → 纠错）、
申万 31 一级行业扫描、板块等权曲线、大盘状态与日报仓位解析。
"""
from .service import (  # noqa: F401
    get_config,
    jsonable,
    market_scan,
    market_snapshot,
    memo_clear,
    parse_tokens,
    portfolio_analysis,
    quick_curves_payload,
    resolve_token,
    sector_catalog,
    sector_curve_payload,
    sector_scan,
    stock_analysis,
)
from .xu_rules import analyze, summarize_row  # noqa: F401
from .sectors import SW_L1_LIST  # noqa: F401
