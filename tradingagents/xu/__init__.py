# -*- coding: utf-8 -*-
"""徐老师选股（xu-agent 移植版）：直连数据源 + 徐氏结构引擎 + 板块/持仓/日报业务层。

模块：
- indicators  基础指标（MACD/九转/均线/摆动点/多空通道）
- xu_rules    结构引擎（钝化 → DIF 转折 70% → 金叉/死叉 100% → 纠错）
- datasource  腾讯/新浪/申万直连数据（K线、实时行情、股票列表），带本地缓存
- sectors     申万 31 个一级行业分类（官方分类表 + 缓存）
- sector_index 板块等权合成指数（成分股合成 → 徐氏引擎）
- scan        扫描/回测（scan_universe、forward_test、simulate_rules）
- service     业务层（大盘/板块/个股/持仓/日报接口）
- digest      持仓日报（趋势形成 / 底部钝化 / 底部结构，写入 reports）
"""
from __future__ import annotations

__all__ = ["indicators", "xu_rules", "datasource", "sectors", "sector_index", "scan", "service", "digest"]
