# -*- coding: utf-8 -*-
"""徐老师选股（xu-agent 移植版）API 路由：/v1/xu/*

数据与引擎来自 tradingagents.xu（腾讯/新浪/申万直连 + 徐氏结构引擎），
与主分析链（AKShare 等 provider）相互独立、可并存。
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from tradingagents.xu import service as xu
from tradingagents.xu.portfolio_screen import MAX_HOLDINGS, ScreenPlan, run_screen, screen_prompt

router = APIRouter(prefix="/v1/xu", tags=["xu"])


class XuPortfolioRequest(BaseModel):
    """持仓跟踪请求：tokens 支持股票名称或代码，可混排。"""

    tokens: list[str] = Field(default_factory=list)


class XuPortfolioSaveRequest(BaseModel):
    """持仓清单保存请求（服务端 portfolio.json）。"""

    tokens: list[str] = Field(default_factory=list)
    merge: bool = True


class XuPortfolioScreenRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=300)
    tokens: list[str] | None = Field(default=None, max_length=MAX_HOLDINGS)


class XuPortfolioScreenRunRequest(BaseModel):
    plan: ScreenPlan
    tokens: list[str] | None = Field(default=None, max_length=MAX_HOLDINGS)


@router.post("/portfolio/screen")
def xu_portfolio_screen(req: XuPortfolioScreenRequest) -> dict:
    """Run a recognized prompt or return a model-generated plan for review."""
    try:
        return screen_prompt(req.prompt, req.tokens)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/portfolio/screen/run")
def xu_portfolio_screen_run(req: XuPortfolioScreenRunRequest) -> dict:
    """Execute a reviewed plan using local daily data only."""
    try:
        return run_screen(req.plan, req.tokens)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class XuHolding(BaseModel):
    code: str = Field(pattern=r"^(?:00|30|60|68)[0-9]{4}$")
    weight: float = Field(gt=0, le=100, allow_inf_nan=False)
    cost: float = Field(gt=0, le=1_000_000, allow_inf_nan=False)
    entry: date | None = None


class XuPlanRequest(BaseModel):
    positions: list[XuHolding] = Field(default_factory=list, max_length=100)
    cash_only: bool = False
    days: int = Field(default=20, ge=10, le=120)
    sector_count: int = Field(default=3, ge=1, le=6)
    per_sector: int = Field(default=10, ge=1, le=30)
    ceiling: float = Field(default=100, ge=0, le=100)
    report_pct: float | None = Field(default=None, ge=0, le=100)
    stock_cap: float = Field(default=10, gt=0, le=100)
    sector_cap: float = Field(default=25, gt=0, le=100)


@router.post("/plan")
def xu_strategy_plan(req: XuPlanRequest) -> dict:
    """收盘后日线联动推演；持仓只用于本次请求。"""
    try:
        return xu.strategy_plan(**req.model_dump(mode="json"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


class XuStockFavorite(BaseModel):
    code: str
    name: str


class XuStockFavoritesRequest(BaseModel):
    items: list[XuStockFavorite] = Field(default_factory=list)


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


@router.get("/sector-rotation")
def xu_sector_rotation(days: int = 60, start: Optional[str] = None, end: Optional[str] = None,
                       force: bool = False) -> dict:
    """板块轮动：所选时间段内东财二级行业的累计涨跌、每日涨跌与排名变化。"""
    try:
        return xu.sector_rotation(days=days, start=start, end=end, force=force)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"板块轮动数据失败：{e}") from e


@router.get("/refresh-status")
def xu_refresh_status() -> dict:
    """页面数据定时刷新状态（08:00–20:00 每 10 分钟自动刷新缓存）。"""
    return xu.refresh_status()


@router.post("/refresh-caches")
def xu_refresh_caches() -> dict:
    """手动立即刷新页面数据缓存（默认 08:00–20:00 每 10 分钟自动执行）。"""
    try:
        return xu.refresh_page_caches()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"缓存刷新失败：{e}") from e


@router.get("/volume-pool")
def xu_volume_pool() -> dict:
    """自选股池（前一交易日成交量前20/行业）概览 + 本地模型维护说明。"""
    return xu.volume_pool_catalog()


@router.post("/volume-pool/refresh")
def xu_volume_pool_refresh(use_llm: bool = True) -> dict:
    """手动触发自选股池维护（默认 08:00–20:00 每 10 分钟自动执行）。"""
    try:
        return xu.volume_pool_refresh(use_llm=use_llm)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"自选股池更新失败：{e}") from e


@router.get("/volume-pool/{industry}")
def xu_volume_pool_industry(industry: str) -> dict:
    """某行业的自选股池（前一交易日成交量前20）。"""
    return xu.volume_pool_industry(industry)


@router.get("/em-industries")
def xu_em_industries(top_n: int = 20) -> dict:
    """东财二级行业列表（沪深主板可交易股票口径，含成分数与精选股票数）。"""
    return xu.em_industry_catalog(top_n=top_n)


@router.get("/em-industry/{industry}/stocks")
def xu_em_industry_stocks(industry: str, top_n: int = 20) -> dict:
    """某东财二级行业的精选股票（市值前 top_n ∪ 成交量前 top_n）。"""
    return xu.em_industry_stocks(industry, top_n=top_n)


@router.get("/em-sectors-overview")
def xu_em_sectors_overview(top_n: int = 40, force: bool = False) -> dict:
    """板块概览（东财二级行业）：等权合成指数 + 徐氏结构状态。"""
    try:
        return xu.em_sectors_overview(top_n=top_n, force=force)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"二级行业概览失败：{e}") from e


@router.get("/em-sectors-live")
def xu_em_sectors_live(top_n: int = 40, force: bool = False) -> dict:
    """东财二级行业实时涨幅（成分股实时涨跌幅等权平均）。"""
    try:
        return xu.em_sectors_live(top_n=top_n, force=force)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"实时板块涨幅读取失败：{e}") from e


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


@router.get("/periods/{code}")
def xu_periods(code: str) -> dict:
    """指数用带交易所前缀的代码；股票用六位代码。"""
    try:
        return xu.period_review(code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/stock/{code}")
def xu_stock(code: str, force: bool = False) -> dict:
    """个股徐氏结构全量分析（钝化/70%/100%/纠错/九转/均线/反弹框）。"""
    try:
        return xu.stock_analysis(code, force=force)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=f"个股分析失败：{e}") from e


@router.get("/stock/{code}/quote")
def xu_stock_quote(code: str) -> dict:
    """个股行情与估值快照（总/流通市值、PE动、PB）。"""
    try:
        return xu.stock_quote(code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/stock/{code}/fundamentals")
def xu_stock_fundamentals(code: str, force: bool = False) -> dict:
    """个股基本面摘要（毛利率、净利率、ROE、应收/合同负债、现金流与股东回报）。"""
    try:
        return xu.stock_fundamentals(code, force=force)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"基本面获取失败：{exc}") from exc


@router.get("/stock/{code}/candles")
def xu_stock_candles(code: str, period: str = "day") -> dict:
    """个股不复权日/周/月及分钟K线。"""
    try:
        return xu.stock_candles(code, period)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"K线获取失败：{e}") from e


@router.get("/stock-favorites")
def xu_stock_favorites() -> dict:
    return xu.stock_favorites()


@router.get("/stock-favorites/indicators")
def xu_stock_favorite_indicators(force: bool = False) -> dict:
    return xu.stock_favorite_indicators(force=force)


@router.post("/stock-favorites")
def xu_add_stock_favorites(req: XuStockFavoritesRequest) -> dict:
    try:
        return xu.add_stock_favorites([{"code": item.code, "name": item.name} for item in req.items])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


class XuStockNoteRequest(BaseModel):
    text: str = Field(default="", max_length=5000)


@router.get("/stock-notes")
def xu_stock_notes() -> dict:
    return xu.stock_notes()


@router.put("/stock-notes/{code}")
def xu_save_stock_note(code: str, req: XuStockNoteRequest) -> dict:
    try:
        return xu.save_stock_note(code, req.text)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.delete("/stock-favorites/{code}")
def xu_delete_stock_favorite(code: str) -> dict:
    try:
        return xu.delete_stock_favorite(code)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/scan")
def xu_scan(top_n: int = 40, industries: Optional[str] = None, force: bool = False) -> dict:
    """全市场（或指定行业）买点扫描。industries 逗号分隔，如 "计算机,电子"。"""
    try:
        return xu.market_scan(_parse_industries(industries), top_n=top_n, force=force)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"扫描失败：{e}") from e


@router.post("/digest")
def xu_digest(asof: Optional[str] = None) -> dict:
    """生成持仓日报（双向趋势变化 / 底部钝化出现 / 底部结构形成或确认）。"""
    try:
        from tradingagents.xu import digest as xu_digest_mod

        return xu_digest_mod.generate_digest(asof)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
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


class XuInspectionHoldingsRequest(BaseModel):
    items: list[XuStockFavorite] = Field(default_factory=list)


@router.get("/inspection-holdings")
def xu_inspection_holdings() -> dict:
    """个股检查右侧的独立持仓列表（不同步 portfolio.json）。"""
    return xu.inspection_holdings()


@router.post("/inspection-holdings")
def xu_add_inspection_holdings(req: XuInspectionHoldingsRequest) -> dict:
    try:
        return xu.add_inspection_holdings([{"code": item.code, "name": item.name} for item in req.items])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.delete("/inspection-holdings")
def xu_clear_inspection_holdings() -> dict:
    return xu.clear_inspection_holdings()


@router.delete("/inspection-holdings/{code}")
def xu_delete_inspection_holding(code: str) -> dict:
    try:
        return xu.delete_inspection_holding(code)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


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
