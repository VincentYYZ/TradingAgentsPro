# -*- coding: utf-8 -*-
"""徐老师选股（xu-agent 移植版）API 路由：/v1/xu/*

数据与引擎来自 tradingagents.xu（腾讯/新浪/申万直连 + 徐氏结构引擎），
与主分析链（AKShare 等 provider）相互独立、可并存。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from tradingagents.xu import service as xu

router = APIRouter(prefix="/v1/xu", tags=["xu"])


class XuPortfolioRequest(BaseModel):
    """持仓跟踪请求：tokens 支持股票名称或代码，可混排。"""

    tokens: list[str] = Field(default_factory=list)


class XuPortfolioSaveRequest(BaseModel):
    """持仓清单保存请求（服务端 portfolio.json）。"""

    tokens: list[str] = Field(default_factory=list)
    merge: bool = True


def _parse_industries(industries: Optional[str]) -> Optional[list[str]]:
    if not industries:
        return None
    inds = [s.strip() for s in industries.split(",") if s.strip()]
    return inds or None


@router.get("/market")
def xu_market(force: bool = False) -> dict:
    """大盘：三指数结构状态 + 徐老师日报仓位 + 多空通道（仿交易师口径）。"""
    try:
        return xu.market_snapshot(force=force)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"大盘数据获取失败：{e}") from e


@router.get("/sectors")
def xu_sectors(force: bool = False) -> dict:
    """申万 31 个一级行业列表 + 缓存状态。"""
    return xu.sector_catalog(force=force)


@router.get("/sector/{industry}")
def xu_sector_scan(industry: str, top_n: int = 40, asof: Optional[str] = None,
                   fwd_days: int = 0, simulate: bool = False, force: bool = False) -> dict:
    """单行业结构扫描（成分股明细 + 统计 + 第一梯队）。

    asof：回测截止日；fwd_days：截止日后 N 日表现（回测列）；simulate：按规则链模拟（规则模拟列）。
    """
    try:
        return xu.sector_scan(industry, top_n=top_n, asof=asof, fwd_days=fwd_days,
                              simulate=simulate, force=force)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"板块扫描失败：{e}") from e


@router.get("/sector-candles/{industry}")
def xu_sector_candles(industry: str, top_n: Optional[int] = None, bars: int = 160) -> dict:
    """板块等权合成指数的 K 线（OHLCV）。"""
    try:
        return xu.sector_candles(industry, top_n=top_n, bars=bars)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"板块K线失败：{e}") from e


@router.get("/sector-curve/{industry}")
def xu_sector_curve(industry: str, top_n: Optional[int] = None, asof: Optional[str] = None,
                    force: bool = False) -> dict:
    """板块等权合成曲线（收盘/MA20/MA60）+ 板块自身结构状态。asof 可选：回测截止日。"""
    try:
        return xu.sector_curve_payload(industry, top_n=top_n, asof=asof, force=force)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"板块曲线失败：{e}") from e


@router.get("/stock/{code}")
def xu_stock(code: str, force: bool = False) -> dict:
    """个股徐氏结构全量分析（钝化/70%/100%/纠错/九转/均线/反弹框）。"""
    try:
        return xu.stock_analysis(code, force=force)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=f"个股分析失败：{e}") from e


@router.get("/scan")
def xu_scan(top_n: int = 40, industries: Optional[str] = None, force: bool = False) -> dict:
    """全市场（或指定行业）买点扫描。industries 逗号分隔，如 "计算机,电子"。"""
    try:
        return xu.market_scan(_parse_industries(industries), top_n=top_n, force=force)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"扫描失败：{e}") from e


@router.post("/digest")
def xu_digest(asof: Optional[str] = None) -> dict:
    """生成持仓日报（趋势形成 / 底部钝化出现 / 底部结构形成，含行业）并写入 reports。"""
    try:
        from tradingagents.xu import digest as xu_digest_mod

        return xu_digest_mod.generate_digest(asof)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"生成持仓日报失败：{e}") from e


@router.get("/digest-stats")
def xu_digest_stats() -> dict:
    """持仓日报统计：每日各行业「钝化 / 过趋势 / 结构」股票数量（报表页坐标系）。"""
    from tradingagents.xu import digest as xu_digest_mod

    return xu_digest_mod.load_stats()


@router.get("/sectors-overview")
def xu_sectors_overview(top_n: Optional[int] = None, force: bool = False) -> dict:
    """板块概览：31 个申万一级行业的「板块自身」数据（等权合成指数 + 徐氏引擎）。"""
    try:
        return xu.sectors_overview(top_n=top_n, force=force)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"板块概览失败：{e}") from e


@router.get("/curves")
def xu_curves(top_n: int = 40, industries: Optional[str] = None, force: bool = False) -> dict:
    """各行业板块曲线对比（近 120 日归一）。"""
    try:
        return xu.quick_curves_payload(_parse_industries(industries), top_n=top_n, force=force)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"板块曲线对比失败：{e}") from e


@router.post("/memo/clear")
def xu_memo_clear(prefix: Optional[str] = None) -> dict:
    """清空进程内缓存（调试用）。"""
    return {"cleared": xu.memo_clear(prefix)}


@router.get("/portfolio/saved")
def xu_portfolio_saved() -> dict:
    """读取服务端保存的持仓清单。"""
    return xu.saved_portfolio()


@router.post("/portfolio/saved")
def xu_portfolio_save(req: XuPortfolioSaveRequest) -> dict:
    """保存持仓清单（merge=True 合并去重；merge=False 替换）。"""
    return xu.save_portfolio(req.tokens, merge=req.merge)


@router.post("/portfolio")
def xu_portfolio(req: XuPortfolioRequest, asof: Optional[str] = None, fwd_days: int = 0,
                 simulate: bool = False, force: bool = False) -> dict:
    """我的持仓：多只股票（名称/代码混排）→ 逐只徐氏指标汇总。

    body: {"tokens": ["比亚迪", "603019", "600519.SH"]}
    asof：回测截止日 YYYY-MM-DD；fwd_days：截止日后 N 日表现（回测列）；simulate：按规则模拟（规则模拟列）。
    """
    try:
        return xu.portfolio_analysis(req.tokens, asof=asof, fwd_days=fwd_days, simulate=simulate,
                                     force=force)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"持仓分析失败：{e}") from e
