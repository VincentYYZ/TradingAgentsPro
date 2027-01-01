# -*- coding: utf-8 -*-
"""每日涨停统计 API 路由：/v1/limit-up/*

数据：东财涨停/炸板/跌停/昨涨停四池；交易日 08:00–20:00 每 10 分钟后端自动统计并落盘缓存。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException

from tradingagents import limit_up, limit_up_indicators

router = APIRouter(prefix="/v1/limit-up", tags=["limit-up"])


@router.get("/overview")
def limit_up_overview(date: Optional[str] = None) -> dict:
    """某交易日（默认最新）涨停统计：情绪指标 + 四池明细 + 历史摘要。"""
    try:
        return limit_up.overview(date)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"涨停统计读取失败：{e}") from e


@router.get("/history")
def limit_up_history(days: int = 60) -> dict:
    """历史每日统计摘要（用于趋势图）。"""
    return {"items": limit_up.history(days=days), "dates": limit_up.list_dates()}


@router.get("/range")
def limit_up_range(start: Optional[str] = None, end: Optional[str] = None) -> dict:
    """区间看板：所选时间段每日涨停/跌停股票、数量和行业分布。"""
    try:
        return limit_up.range_overview(start, end)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"区间涨停统计读取失败：{e}") from e


@router.get("/status")
def limit_up_status() -> dict:
    return limit_up.status()


@router.get("/indicators")
def limit_up_stock_indicators(date: Optional[str] = None) -> dict:
    """所选统计日四池的个股日线结构指标，优先使用缓存。"""
    try:
        return limit_up_indicators.get_indicators(date)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"指标计算失败：{e}") from e


@router.post("/refresh")
def limit_up_refresh(background_tasks: BackgroundTasks, date: Optional[str] = None) -> dict:
    """手动抓取并覆盖某交易日统计（默认最近交易日）。"""
    try:
        snap = limit_up.refresh_day(date)
        background_tasks.add_task(limit_up_indicators.warm_cache, snap["date"])
        return {
            "date": snap["date"], "updated": snap["updated"],
            "stats": snap["stats"], "counts": {
                "zt": len(snap["zt_pool"]), "zb": len(snap["zb_pool"]),
                "dt": len(snap["dt_pool"]), "yzt": len(snap["yzt_pool"]),
            },
        }
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"涨停统计刷新失败：{e}") from e


@router.get("/kline/{code}")
def limit_up_kline(code: str, days: int = 30) -> dict:
    """个股最近 days 个交易日的日线蜡烛图数据。"""
    try:
        return limit_up.get_kline(code, days=days)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"K线获取失败：{e}") from e
