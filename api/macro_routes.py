# -*- coding: utf-8 -*-
"""宏观数据看板 API 路由：/v1/macro/*

数据来自 tradingagents.macro（yfinance 海外 + akshare/腾讯直连国内），
按「关注哪些.md」的监测体系分为若干 section，前端「宏观数据」页逐区加载。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from tradingagents.macro import service as macro

router = APIRouter(prefix="/v1/macro", tags=["macro"])


def _wrap(fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"宏观数据获取失败：{e}") from e


@router.get("/overseas")
def macro_overseas(force: bool = False) -> dict:
    """海外环境：美元指数/汇率/美债/纳指/SOX/VIX/A50/恒指/中概/铜油/联邦基金期货。"""
    return _wrap(lambda: macro.overseas(force))


@router.get("/cn-market")
def macro_cn_market(force: bool = False) -> dict:
    """国内大盘：指数快照 + 两市成交额 + 涨跌家数 + 涨停池 + 上证走势。"""
    return _wrap(lambda: macro.cn_market(force))


@router.get("/futures")
def macro_futures(force: bool = False) -> dict:
    """机构行为·期指：IF/IH/IC/IM 前20席位多空持仓变化 + 主力连续基差。"""
    return _wrap(lambda: macro.futures(force))


@router.get("/funds")
def macro_funds(force: bool = False) -> dict:
    """资金面：两融余额 / 宽基ETF份额 / 北向资金。"""
    return _wrap(lambda: macro.funds(force))


@router.get("/options")
def macro_options(force: bool = False) -> dict:
    """期权：QVIX 隐含波动率 + 股指期权 PCR。"""
    return _wrap(lambda: macro.options(force))


@router.get("/rates")
def macro_rates(force: bool = False) -> dict:
    """银行间利率：FR/FDR 回购定盘利率（DR007 定盘口径）。"""
    return _wrap(lambda: macro.rates(force))


@router.get("/macro-monthly")
def macro_monthly(force: bool = False) -> dict:
    """宏观月度：社融增量 / M1·M2 同比。"""
    return _wrap(lambda: macro.macro_monthly(force))


@router.get("/flows")
def macro_flows(force: bool = False) -> dict:
    """板块资金流：东财行业主力净流入排名。"""
    return _wrap(lambda: macro.flows(force))


@router.get("/holders")
def macro_holders(full: bool = False, force: bool = False) -> dict:
    """产业资本：回购（默认）+ 高管股东增减持（full=true 拉全量，较慢）。"""
    return _wrap(lambda: macro.holders(full=full, force=force))


@router.get("/valuation")
def macro_valuation(force: bool = False) -> dict:
    """指数估值：中证指数官网 PE/股息率（沪深300/中证500/中证1000/上证50）。"""
    return _wrap(lambda: macro.valuation(force))


@router.get("/dashboard")
def macro_dashboard(force: bool = False) -> dict:
    """全量汇总（调试/集成用；前端正常按 section 分别加载）。"""
    return _wrap(lambda: macro.dashboard(force))


@router.post("/memo/clear")
def macro_memo_clear(prefix: str | None = None) -> dict:
    """清空进程内缓存（调试用）。"""
    return {"cleared": macro.memo_clear(prefix)}
