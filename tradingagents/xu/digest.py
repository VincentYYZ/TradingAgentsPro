# -*- coding: utf-8 -*-
"""持仓日报（徐老师选股移植版）：逐日汇总持仓中的三类事件并写入 reports。

三类事件（含申万一级行业）：
1. 趋势形成：短线翻红（过短期趋势）/ 长线翻粉（长线翻多）——按通道状态 since_date 判定"当日翻转"；
2. 底部钝化新出现：底部状态当日首次变为「钝化」（前一日不是）；
3. 底部结构新形成：底部状态当日首次变为 70%/100%（含 70%→100% 升级）。

同日重复生成 = 更新（幂等）；每次生成同步记录每日各行业状态存量统计
（`<cache>/digest_stats.json`，供报表页坐标系使用）。

用法：
    python -m tradingagents.xu.digest                 # 最新交易日
    python -m tradingagents.xu.digest 2026-09-30      # 指定日期
    python -m tradingagents.xu.digest backfill 2026-07-01   # 补历史（逐日）
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

import pandas as pd

from .datasource import (batch_klines, cut_asof, estimate_kline_count, fetch_kline,
                         to_tencent_symbol)
from .sectors import SW_L1_LIST, load_sw_cache
from .service import _cache_dir, _norm_asof, get_config, saved_portfolio
from .xu_rules import active_structure, analyze

STATUS_TEXT = {"100": "100%", "70": "70%", "dunhua": "钝化", "invalid": "失效", "idle": "未触发", "none": "—"}
TREND_TYPE = {
    "short": "短线翻红（过短期趋势）",
    "long": "长线翻粉（长线翻多）",
    "both": "短线翻红+长线翻粉",
}


# ---------------------------------------------------------------- 事件扫描
def _scan_holdings(codes: list[str], code_name: dict, sw: dict, cfg: dict, cache: Path,
                   asof: str) -> tuple[list[dict], dict]:
    """逐股分析（当日 + 前一日），返回 (事件行, 行业存量统计)。"""
    count = estimate_kline_count(asof, cfg["data"]["kline_count"])
    hours = cfg["data"]["kline_cache_hours"]
    workers = cfg["data"]["fetch_workers"]
    rows: list[dict] = []
    stats: dict[str, dict] = {ind: {"total": 0, "dunhua": 0, "trend": 0, "struct": 0} for ind in SW_L1_LIST}
    scanned = 0

    # 并行预取K线（带缓存），随后逐股分析
    symbols = [to_tencent_symbol(c) for c in codes]
    klines = batch_klines(symbols, cache / "kline", "day", count, hours, workers, min_rows=count, qfq=True)

    for code in codes:
        sym = to_tencent_symbol(code)
        df = klines.get(sym)
        if df is None or len(df) < 120:
            continue
        sub = cut_asof(df, asof)
        if sub is None or len(sub) < 120 or str(sub["date"].iloc[-1])[:10] != asof:
            continue
        try:
            today = analyze(sub.reset_index(drop=True), code_name.get(code, code), code)
            prev_df = sub.iloc[:-1].reset_index(drop=True)
            prev = analyze(prev_df, code_name.get(code, code), code) if len(prev_df) >= 120 else None
        except Exception:  # noqa: BLE001
            continue
        scanned += 1
        industry = sw.get(code) or "—"
        b, t, ch = today["bottom"], today["top"], today["channel"]
        st = stats.setdefault(industry, {"total": 0, "dunhua": 0, "trend": 0, "struct": 0})
        st["total"] += 1
        if b["status"] == "dunhua":
            st["dunhua"] += 1
        if ch["short"]["state"] == "红":
            st["trend"] += 1
        if active_structure(b):
            st["struct"] += 1

        base = {
            "code": code, "name": code_name.get(code, code), "industry": industry,
            "close": today["close"], "pct": today["pct"], "advice": today["advice"],
            "trend_state": today["trend_state"], "position": ch["position"],
            "td_text": today["td_text"], "level": b.get("level"),
            "fail_line": b.get("fail_line"), "correction_line": b.get("correction_line"),
            "bottom_status": b["status"], "top_status": t["status"],
        }

        # ① 趋势形成（当日翻转）
        short_flip = ch["short"]["since_date"] == asof
        long_flip = ch["long"]["since_date"] == asof
        if short_flip or long_flip:
            if short_flip and long_flip:
                base["type"] = TREND_TYPE["both"]
            elif short_flip:
                base["type"] = TREND_TYPE["short"]
            else:
                base["type"] = TREND_TYPE["long"]
            rows.append({**base, "kind": "trend"})

        if prev is None:
            continue
        pb = prev["bottom"]
        # ② 底部钝化新出现
        if b["status"] == "dunhua" and pb["status"] != "dunhua":
            rows.append({**base, "kind": "dunhua"})
        # ③ 底部结构新形成（首次变为 70%/100%，含 70%→100% 升级）
        new_struct = active_structure(b) and (
            not active_structure(pb) or (pb["status"] == "70" and b["status"] == "100")
        )
        if new_struct:
            rows.append({**base, "kind": "struct"})
    return rows, stats


# ---------------------------------------------------------------- 报告渲染
def _fmt_price(v) -> str:
    return "—" if v is None else f"{round(float(v), 2)}"


def _render_report(asof: str, scanned: int, trend: list[dict], dunhua: list[dict],
                   struct: list[dict]) -> str:
    lines = [
        f"# 徐老师持仓日报 · {asof}",
        "",
        f"> 持仓扫描 {scanned} 只 ｜ 趋势形成 **{len(trend)}** 只 ｜ 底部钝化新出现 **{len(dunhua)}** 只 "
        f"｜ 底部结构新形成 **{len(struct)}** 只",
        "",
        f"## ① 趋势形成（{len(trend)} 只）",
        "",
        "| 代码 | 名称 | 行业 | 现价 | 涨跌% | 类型 | 趋势 | 仓位 | 建议 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in trend:
        pct = "—" if r["pct"] is None else f"{r['pct']:.2f}%"
        lines.append(f"| {r['code']} | {r['name']} | {r['industry']} | {_fmt_price(r['close'])} | {pct} | "
                     f"{r['type']} | {r['trend_state']} | {r['position']} | {r['advice']} |")
    lines += [
        "",
        f"## ② 底部钝化新出现（{len(dunhua)} 只）",
        "",
        "| 代码 | 名称 | 行业 | 现价 | 级别 | 纠错线 | 失效线(DIF) | 九转 | 建议 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in dunhua:
        fail = "—" if r["fail_line"] is None else f"{round(float(r['fail_line']), 3)}"
        lines.append(f"| {r['code']} | {r['name']} | {r['industry']} | {_fmt_price(r['close'])} | "
                     f"{r['level'] or '—'} | {_fmt_price(r['correction_line'])} | {fail} | "
                     f"{r['td_text']} | {r['advice']} |")
    lines += [
        "",
        f"## ③ 底部结构新形成（{len(struct)} 只）",
        "",
        "| 代码 | 名称 | 行业 | 现价 | 底部结构 | 纠错线 | 九转 | 建议 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in struct:
        lines.append(f"| {r['code']} | {r['name']} | {r['industry']} | {_fmt_price(r['close'])} | "
                     f"{STATUS_TEXT.get(r['bottom_status'], r['bottom_status'])} | "
                     f"{_fmt_price(r['correction_line'])} | {r['td_text']} | {r['advice']} |")
    lines += [
        "",
        "> 口径：徐氏结构（钝化→DIF转折70%→金叉100%→纠错）+ 多空通道；本报告为技术面推演，不构成投资建议。",
    ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 统计文件
def _stats_path(cache: Path) -> Path:
    return Path(cache) / "digest_stats.json"


def load_stats() -> dict:
    """读取每日各行业状态存量统计（reports 页坐标系数据源）。"""
    fp = _stats_path(_cache_dir())
    if not fp.exists():
        return {"dates": [], "industries": SW_L1_LIST, "stats": {}}
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"dates": [], "industries": SW_L1_LIST, "stats": {}}
    if isinstance(data, dict) and "stats" in data:
        return data
    stats = data if isinstance(data, dict) else {}
    return {"dates": sorted(stats.keys()), "industries": SW_L1_LIST, "stats": stats}


def _write_stats(cache: Path, asof: str, day_stats: dict) -> None:
    fp = _stats_path(cache)
    data = load_stats()
    stats = data.get("stats") or {}
    stats[asof] = day_stats
    payload = {"dates": sorted(stats.keys()), "industries": SW_L1_LIST, "stats": stats}
    fp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- DB 写入
def _digest_user_id(db) -> str | None:
    env = os.getenv("XU_DIGEST_USER_ID", "").strip()
    if env:
        return env
    try:
        from api.database import UserDB
        user = db.query(UserDB).order_by(UserDB.created_at).first()
        return user.id if user else None
    except Exception:  # noqa: BLE001
        return None


def _upsert_report(asof: str, decision: str, markdown: str) -> str | None:
    """写入/更新 reports（symbol=持仓日报 + trade_date 幂等）。返回 report id。"""
    try:
        from api.database import ReportDB, get_db_ctx, init_db
    except Exception:  # noqa: BLE001
        return None
    try:
        init_db()
    except Exception:  # noqa: BLE001
        pass
    try:
        with get_db_ctx() as db:
            row = (db.query(ReportDB)
                   .filter(ReportDB.symbol == "持仓日报", ReportDB.trade_date == asof)
                   .first())
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            result_data = {"final_trade_decision": markdown, "market_report": markdown}
            if row is None:
                row = ReportDB(
                    id=str(uuid.uuid4()),
                    user_id=_digest_user_id(db),
                    symbol="持仓日报",
                    trade_date=asof,
                    status="completed",
                    decision=decision,
                    result_data=result_data,
                    market_report=markdown,
                    final_trade_decision=markdown,
                )
                db.add(row)
            else:
                row.status = "completed"
                row.decision = decision
                row.result_data = result_data
                row.market_report = markdown
                row.final_trade_decision = markdown
                row.updated_at = now
            db.commit()
            return str(row.id)
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- 主流程
def generate_digest(asof: str | None = None) -> dict:
    """生成持仓日报（幂等：同日重复生成=更新），返回统计摘要。"""
    cfg = get_config()
    cache = _cache_dir()
    asof = _norm_asof(asof)

    if not asof:
        idx = fetch_kline("sh000001", "day", 20)
        asof = str(idx["date"].iloc[-1])[:10]

    from .service import _name_maps
    _, code_name = _name_maps(cache)
    sw = load_sw_cache(cache)
    tokens = saved_portfolio()["tokens"]
    codes: list[str] = []
    for t in tokens:
        code = str(t).strip().zfill(6)
        if len(code) == 6 and code.isdigit() and code not in codes:
            codes.append(code)

    rows, day_stats = _scan_holdings(codes, code_name, sw, cfg, cache, asof)
    trend = [r for r in rows if r["kind"] == "trend"]
    dunhua = [r for r in rows if r["kind"] == "dunhua"]
    struct = [r for r in rows if r["kind"] == "struct"]
    scanned = sum(v["total"] for v in day_stats.values())

    markdown = _render_report(asof, scanned, trend, dunhua, struct)
    decision = (f"观察：趋势 {len(trend)} 只 / 钝化 {len(dunhua)} 只 / 结构 {len(struct)} 只")
    report_id = _upsert_report(asof, decision, markdown)
    _write_stats(cache, asof, day_stats)

    return {
        "date": asof, "scanned": scanned, "trend": len(trend), "dunhua": len(dunhua),
        "struct": len(struct), "report_id": report_id, "decision": decision,
        "stats_date": asof,
    }


def backfill(start: str) -> dict:
    """补历史：从 start 起逐日生成日报与统计（逐日调用，幂等）。"""
    start = _norm_asof(start) or start
    idx = fetch_kline("sh000001", "day", 800)
    days = [str(d)[:10] for d in idx["date"] if str(d)[:10] >= start]
    out = []
    for day in days:
        try:
            out.append(generate_digest(day))
        except Exception as e:  # noqa: BLE001
            out.append({"date": day, "error": str(e)})
    return {"start": start, "days": len(days), "results": out}


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "backfill":
        start = args[1] if len(args) > 1 else "2026-01-01"
        res = backfill(start)
        print(f"补历史 {res['start']} 起 {res['days']} 个交易日：")
        for r in res["results"]:
            if r.get("error"):
                print(f"  {r['date']} 失败：{r['error']}")
            else:
                print(f"  {r['date']} 扫描 {r['scanned']} 只 | 趋势 {r['trend']} / 钝化 {r['dunhua']} / 结构 {r['struct']}")
        return
    asof = args[0] if args else None
    res = generate_digest(asof)
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
