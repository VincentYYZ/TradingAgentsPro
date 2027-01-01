# -*- coding: utf-8 -*-
"""个股基本面摘要（akshare 财务摘要/资产负债表/现金流量表/分红/回购）。

口径提示：
- 毛利率、净利率、ROE 等取最新报告期累计值，不做年化。
- 应收账款/合同负债同比按同报告期（上年同期）对比。
- 分红/付息支付现金取自现金流量表，包含利息支出，不是纯分红金额。
- 回购数据不区分注销或股权激励用途，仅展示实施进度与已回购金额。
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from pathlib import Path

import pandas as pd

from .datasource import to_tencent_symbol

CODE_RE = re.compile(r"^(\d{6})(?:\.(?:SH|SZ|BJ))?$", re.I)
_AK_LOCK = threading.Lock()
_FUNDAMENTALS_TTL = 12 * 3600
_REPURCHASE_TTL = 12 * 3600


def _cache_dir() -> Path:
    env = os.getenv("XU_CACHE_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    return Path(__file__).resolve().parents[2] / "data_cache_xu"


def _num(value) -> float | None:
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _yi(value) -> float | None:
    number = _num(value)
    return round(number / 1e8, 2) if number is not None else None


def _pct(value) -> float | None:
    number = _num(value)
    return round(number, 2) if number is not None else None


def _yoy(latest, previous) -> float | None:
    last, prev = _num(latest), _num(previous)
    if last is None or prev is None or prev <= 0:
        return None
    return round((last / prev - 1) * 100, 2)


def _date_cols(df: pd.DataFrame) -> list[str]:
    return sorted((str(c) for c in df.columns if re.fullmatch(r"\d{8}", str(c))), reverse=True)


def _metric(df: pd.DataFrame, name: str, date_col: str) -> float | None:
    if df is None or df.empty or "指标" not in df.columns:
        return None
    rows = df[df["指标"].astype(str).str.strip() == name]
    if rows.empty:
        return None
    if "选项" in rows.columns:
        preferred = rows[rows["选项"].astype(str).str.strip() == "常用指标"]
        if not preferred.empty:
            rows = preferred
    return _num(rows.iloc[0].get(date_col))


def _statement_row(df: pd.DataFrame, report_date: str | None = None):
    if df is None or df.empty or "报告日" not in df.columns:
        return None, None
    work = df.copy()
    work["_date"] = work["报告日"].astype(str).str.replace("-", "", regex=False).str[:8]
    work = work[work["_date"].str.fullmatch(r"\d{8}")]
    if work.empty:
        return None, None
    if report_date is None or work[work["_date"] == report_date].empty:
        report_date = str(work["_date"].max())
    latest_rows = work[work["_date"] == report_date]
    if latest_rows.empty:
        return None, None
    return latest_rows.iloc[0], report_date


def parse_abstract(df: pd.DataFrame) -> dict:
    dates = _date_cols(df)
    if not dates:
        return {}
    latest = dates[0]
    return {
        "report_date": f"{latest[:4]}-{latest[4:6]}-{latest[6:8]}",
        "gross_margin": _pct(_metric(df, "毛利率", latest)),
        "net_margin": _pct(_metric(df, "销售净利率", latest)),
        "roe": _pct(_metric(df, "净资产收益率(ROE)", latest)),
        "ocf_to_profit": _pct(_metric(df, "经营活动净现金/归属母公司的净利润", latest)),
        "revenue": _yi(_metric(df, "营业总收入", latest)),
        "net_profit": _yi(_metric(df, "归母净利润", latest)),
    }


def parse_balance_sheet(df: pd.DataFrame, report_date: str | None = None) -> dict:
    row, date = _statement_row(df, report_date)
    if row is None or date is None:
        return {}
    prev_date = str(int(date[:4]) - 1) + date[4:]
    work = df.copy()
    work["_date"] = work["报告日"].astype(str).str.replace("-", "", regex=False).str[:8]
    prev_rows = work[work["_date"] == prev_date]
    prev = prev_rows.iloc[0] if not prev_rows.empty else None
    ar = _num(row.get("应收账款"))
    cl = _num(row.get("合同负债"))
    ar_prev = _num(prev.get("应收账款")) if prev is not None else None
    cl_prev = _num(prev.get("合同负债")) if prev is not None else None
    return {
        "report_date": f"{date[:4]}-{date[4:6]}-{date[6:8]}",
        "accounts_receivable": _yi(ar),
        "accounts_receivable_yoy": _yoy(ar, ar_prev),
        "contract_liabilities": _yi(cl),
        "contract_liabilities_yoy": _yoy(cl, cl_prev),
    }


def parse_cash_flow(df: pd.DataFrame, report_date: str | None = None) -> dict:
    row, date = _statement_row(df, report_date)
    if row is None or date is None:
        return {}
    ocf = _num(row.get("经营活动产生的现金流量净额"))
    capex = _num(row.get("购建固定资产、无形资产和其他长期资产所支付的现金"))
    return {
        "report_date": f"{date[:4]}-{date[4:6]}-{date[6:8]}",
        "ocf": _yi(ocf),
        "capex": _yi(capex),
        "free_cash_flow": _yi(ocf - capex) if ocf is not None and capex is not None else None,
        "financing_cf": _yi(row.get("筹资活动产生的现金流量净额")),
        "equity_raised": _yi(row.get("吸收投资收到的现金")),
        "borrowings": _yi(row.get("取得借款收到的现金")),
        "dividend_interest_paid": _yi(row.get("分配股利、利润或偿付利息所支付的现金")),
    }


def parse_dividends(df: pd.DataFrame | None) -> dict:
    if df is None or df.empty or "派息" not in df.columns or "公告日期" not in df.columns:
        return {}
    work = df.copy()
    work["_date"] = pd.to_datetime(work["公告日期"], errors="coerce")
    work = work.sort_values("_date", ascending=False)
    implemented = work[work.get("进度", pd.Series(dtype=str)).astype(str).str.contains("实施")]
    chosen = implemented.iloc[0] if not implemented.empty else work.iloc[0]
    date = chosen.get("_date")
    return {
        "latest_date": date.strftime("%Y-%m-%d") if pd.notna(date) else None,
        "latest_cash_per_10": _num(chosen.get("派息")),
        "latest_progress": str(chosen.get("进度") or ""),
    }


_repurchase_failed_at = 0.0


def _repurchase_map(cache_dir: Path) -> dict:
    global _repurchase_failed_at
    fp = cache_dir / "repurchase_cache.json"
    if fp.exists():
        try:
            if time.time() - fp.stat().st_mtime < _REPURCHASE_TTL:
                data = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except Exception:  # noqa: BLE001
            pass
    if time.time() - _repurchase_failed_at < 600:
        return {}
    try:
        import akshare as ak

        with _AK_LOCK:
            df = ak.stock_repurchase_em()
        mapping: dict[str, list[dict]] = {}
        if df is not None and not df.empty:
            for _, row in df.iterrows():
                code = str(row.get("股票代码") or "").strip().zfill(6)
                if not re.fullmatch(r"\d{6}", code):
                    continue
                mapping.setdefault(code, []).append({
                    "progress": str(row.get("实施进度") or ""),
                    "amount": _num(row.get("已回购金额")),
                    "latest_date": str(row.get("最新公告日期") or "")[:10],
                    "start_date": str(row.get("回购起始时间") or "")[:10],
                })
        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = fp.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
        tmp.replace(fp)
        return mapping
    except Exception:  # noqa: BLE001
        _repurchase_failed_at = time.time()
        return {}


def parse_repurchase(rows: list[dict] | None) -> dict:
    if not rows:
        return {"count": 0, "completed_amount": 0.0, "latest_date": None, "latest_progress": None}
    completed = [r for r in rows if "完成" in str(r.get("progress") or "")]
    selected = completed or rows
    total = sum((_num(r.get("amount")) or 0.0) for r in selected)
    latest = sorted(selected, key=lambda r: str(r.get("latest_date") or ""), reverse=True)[0]
    return {
        "count": len(selected),
        "completed_amount": round(total / 1e8, 2),
        "latest_date": latest.get("latest_date") or None,
        "latest_progress": latest.get("progress") or None,
    }


def _build(code: str, cache_dir: Path) -> dict:
    import akshare as ak

    symbol = to_tencent_symbol(code)
    notes: list[str] = []
    errors: list[str] = []
    abstract: dict = {}
    balance: dict = {}
    cash: dict = {}
    dividends: dict = {}
    try:
        with _AK_LOCK:
            df = ak.stock_financial_abstract(symbol=code)
        abstract = parse_abstract(df)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"财务摘要: {type(exc).__name__}")
    try:
        with _AK_LOCK:
            df = ak.stock_financial_report_sina(stock=symbol, symbol="资产负债表")
        balance = parse_balance_sheet(df, abstract.get("report_date", "").replace("-", "") or None)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"资产负债表: {type(exc).__name__}")
    try:
        with _AK_LOCK:
            df = ak.stock_financial_report_sina(stock=symbol, symbol="现金流量表")
        cash = parse_cash_flow(df, abstract.get("report_date", "").replace("-", "") or None)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"现金流量表: {type(exc).__name__}")
    try:
        with _AK_LOCK:
            df = ak.stock_history_dividend_detail(symbol=code, indicator="分红")
        dividends = parse_dividends(df)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"分红: {type(exc).__name__}")
    repurchase = parse_repurchase(_repurchase_map(cache_dir).get(code))
    if errors:
        notes.append("部分数据未取得：" + "、".join(errors))
    notes.append("财务指标为最新报告期累计值，未年化；同比为同报告期对比。")
    notes.append("分红/付息现金含利息支出；回购未区分注销或股权激励用途。")
    return {
        "code": code,
        "report_date": abstract.get("report_date") or balance.get("report_date") or cash.get("report_date"),
        "gross_margin": abstract.get("gross_margin"),
        "net_margin": abstract.get("net_margin"),
        "roe": abstract.get("roe"),
        "ocf_to_profit": abstract.get("ocf_to_profit"),
        "revenue": abstract.get("revenue"),
        "net_profit": abstract.get("net_profit"),
        "balance": balance,
        "cash_flow": cash,
        "dividends": dividends,
        "repurchase": repurchase,
        "notes": notes,
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def stock_fundamentals(code: str, force: bool = False) -> dict:
    """个股基本面摘要，按代码缓存 12 小时。"""
    code = str(code).strip()
    match = CODE_RE.match(code)
    if not match:
        raise ValueError(f"代码格式不正确：{code}")
    code6 = match.group(1)
    cache_dir = _cache_dir()
    fp = cache_dir / "fundamentals" / f"{code6}.json"
    if not force and fp.exists():
        try:
            if time.time() - fp.stat().st_mtime < _FUNDAMENTALS_TTL:
                return json.loads(fp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    data = _build(code6, cache_dir)
    try:
        fp.parent.mkdir(parents=True, exist_ok=True)
        tmp = fp.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(fp)
    except Exception:  # noqa: BLE001
        pass
    return data
