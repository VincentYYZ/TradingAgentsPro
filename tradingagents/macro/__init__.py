# -*- coding: utf-8 -*-
"""宏观数据看板模块：海外（yfinance）+ 国内（akshare/腾讯直连）数据采集与聚合。

对外主要接口：tradingagents.macro.service 的各 section 函数（供 api/macro_routes.py 使用）。
"""
from . import fetchers, service  # noqa: F401

__all__ = ["fetchers", "service"]
