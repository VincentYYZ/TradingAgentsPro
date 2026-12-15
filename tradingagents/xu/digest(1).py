# -*- coding: utf-8 -*-
"""持仓日报：逐日汇总持仓中「形成趋势」与「出现底部钝化」的股票（含行业），写入 reports。

- 趋势形成：短线翻红（过短期趋势）/ 长线翻粉（长线翻多）——按通道状态的 since_date 判定"当日翻转"；
- 底部钝化出现：底部状态当日首次变为"钝化"（前一日不是）；
- 底部结构形成：底部状态当日首次变为 70%/100%（附带，作为更强的确认信号）。

用法：
    python -m tradingagents.xu.digest [YYYY-MM-DD]     # 生成并写入 reports（默认最新交易日）
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from .datasource import batch_klines, fetch_kline, fetch_stock_list, to_tencent_symbol
from .sectors import load_sw_cache
from .xu_rules import analyze

MIN_BARS = 120


def _cache():
    from .service import _cache_dir
    return _cache_dir()


def _resolve_codes() -> list[str]:
    from .service import _name_map, resolve_token, saved_portfolio

    name_map = _name_map(_cache())
    out: list[str] = []
    for t in saved_portfolio()["tokens"]:
        c = resolve_token(t, name_map)
        if c and c not in out:
            out.append(c)
    return out


def _code_name_map() -> dict[str, str]:
    lst = fetch_stock_list(_cache())
    return {str(c).zfill(6): str(n).strip() for c, n in zip(lst["code"], lst["name"])}


def _stats_path():
    return _cache() / "digest_stats.json"


def load_stats() -> dict:
    """读取每日各行业统计：{日期: {行业: {total, dunhua, trend, struct}}}。"""
    fp = _stats_path()
    try:
        return json.loads(fp.read_text(encoding="utf-8")) if fp.exists() else {}
    except Exception:  # noqa: BLE001
        return {}


def _merge_stats(day_stats: dict) -> None:
    all_stats = load_stats()
    all_stats.update(day_stats)
    _stats_path().write_text(json.dumps(all_stats, ensure_ascii=False), encoding="utf-8")


def _bump(stats: dict, day: str, industry: str | None, b_status: str, short_state: str) -> None:
    st = stats.setdefault(day, {}).setdefault(industry or "其他",
                                               {"total": 0, "dunhua": 0, "trend": 0, "struct": 0})
    st["total"] += 1
    if b_status == "dunhua":
        st["dunhua"] += 1
    if b_status in ("70", "100"):
        st["struct"] += 1
    if short_state == "红":
        st["trend"] += 1


def build_digest(asof: str | None = None) -> dict:
    """扫描持仓，返回当日「趋势形成 / 底部钝化出现 / 底部结构形成」清单（含行业）与 markdown。"""
    from .service import _norm_asof, get_config

    cfg = get_config()
    cache = _cache()
    asof = _norm_asof(asof)

    codes = _resolve_codes()
    names = _code_name_map()
    sw = load_sw_cache(cache)
    syms = [to_tencent_symbol(c) for c in codes]
    count = cfg["data"].get("kline_count", 320)
    hours = cfg["data"].get("kline_cache_hours", 6)
    workers = cfg["data"].get("fetch_workers", 10)
    klines = batch_klines(syms, cache / "kline", "day", count, hours, workers)
    if not asof:
        # 数据新鲜度：以指数最新K线为准，缓存缺最新交易日则强制刷新（定时任务场景）
        try:
            expected = str(fetch_kline("sh000001", "day", 5)["date"].iloc[-1])[:10]
            stale = sum(1 for df in klines.values()
                        if df is not None and str(df["date"].iloc[-1])[:10] < expected)
            if stale > 10:
                klines = batch_klines(syms, cache / "kline", "day", count, 0.0, workers)
        except Exception:  # noqa: BLE001
            pass

    trend, dunhua, struct = [], [], []
    stats: dict = {}
    scanned, day = 0, None
    for code in codes:
        df = klines.get(to_tencent_symbol(code))
        if df is None:
            continue
        if asof:
            df = df[df["date"] <= pd.Timestamp(asof)].reset_index(drop=True)
        if len(df) < MIN_BARS:
            continue
        scanned += 1
        day = str(df["date"].iloc[-1])[:10]
        r = analyze(df, names.get(code, code), code)
        ch = r["channel"]
        _bump(stats, day, sw.get(code), r["bottom"]["status"], ch["short"]["state"])
        row = {"code": code, "name": names.get(code, code), "industry": sw.get(code),
               "close": r["close"], "pct": r["pct"]}

        short_new = ch["short"]["state"] == "红" and ch["short"].get("since_date") == day
        long_new = ch["long"]["state"] == "粉" and ch["long"].get("since_date") == day
        if short_new or long_new:
            kind = ("短线翻红+长线翻粉" if (short_new and long_new)
                    else ("短线翻红（过短期趋势）" if short_new else "长线翻粉（长线翻多）"))
            trend.append({**row, "kind": kind, "trend": f"{ch['long']['state']}+{ch['short']['state']}",
                          "position": ch["position"], "advice": r["advice"]})

        b = r["bottom"]
        if b["status"] in ("dunhua", "70", "100"):
            prev_status = analyze(df.iloc[:-1].reset_index(drop=True), "", code)["bottom"]["status"]
            if b["status"] == "dunhua" and prev_status != "dunhua":
                dunhua.append({**row, "level": b.get("level"), "corr": b.get("correction_line"),
                               "fail": b.get("fail_line"), "td": r["td_text"], "advice": r["advice"]})
            elif b["status"] in ("70", "100") and prev_status not in ("70", "100"):
                struct.append({**row, "status": b["status"], "corr": b.get("correction_line"),
                               "td": r["td_text"], "advice": r["advice"]})

    if day:
        _merge_stats({day: stats.get(day, {})})
    return {
        "trade_date": day or asof, "scanned": scanned,
        "trend": trend, "dunhua": dunhua, "struct": struct,
        "counts": {"trend": len(trend), "dunhua": len(dunhua), "struct": len(struct)},
        "text": _render_markdown(day or asof, scanned, trend, dunhua, struct),
    }


def _render_markdown(day, scanned, trend, dunhua, struct) -> str:
    lines = [
        f"# 徐老师持仓日报 · {day}",
        "",
        f"> 持仓扫描 {scanned} 只 ｜ 趋势形成 **{len(trend)}** 只 ｜ 底部钝化新出现 **{len(dunhua)}** 只 ｜ 底部结构新形成 **{len(struct)}** 只",
        "",
    ]
    lines += [f"## ① 趋势形成（{len(trend)} 只）", ""]
    if trend:
        lines += ["| 代码 | 名称 | 行业 | 现价 | 涨跌% | 类型 | 趋势 | 仓位 | 建议 |",
                  "|---|---|---|---|---|---|---|---|---|"]
        lines += [f"| {x['code']} | {x['name']} | {x['industry'] or '—'} | {x['close']} | {x['pct']}% | "
                  f"{x['kind']} | {x['trend']} | {x['position']} | {x['advice']} |" for x in trend]
    else:
        lines.append("（无）")
    lines += ["", f"## ② 底部钝化新出现（{len(dunhua)} 只）", ""]
    if dunhua:
        lines += ["| 代码 | 名称 | 行业 | 现价 | 级别 | 纠错线 | 失效线(DIF) | 九转 | 建议 |",
                  "|---|---|---|---|---|---|---|---|---|"]
        lines += [f"| {x['code']} | {x['name']} | {x['industry'] or '—'} | {x['close']} | {x['level'] or '—'} | "
                  f"{x['corr']} | {None if x['fail'] is None else round(float(x['fail']), 3)} | {x['td']} | {x['advice']} |"
                  for x in dunhua]
    else:
        lines.append("（无）")
    lines += ["", f"## ③ 底部结构新形成（{len(struct)} 只）", ""]
    if struct:
        lines += ["| 代码 | 名称 | 行业 | 现价 | 底部结构 | 纠错线 | 九转 | 建议 |",
                  "|---|---|---|---|---|---|---|---|"]
        lines += [f"| {x['code']} | {x['name']} | {x['industry'] or '—'} | {x['close']} | "
                  f"{'100%' if x['status'] == '100' else '70%'} | {x['corr']} | {x['td']} | {x['advice']} |"
                  for x in struct]
    else:
        lines.append("（无）")
    lines += ["", "> 口径：徐氏结构（钝化→DIF转折70%→金叉100%→纠错）+ 多空通道；本报告为技术面推演，不构成投资建议。"]
    return "\n".join(lines)


def backfill_digests(start: str, end: str | None = None) -> dict:
    """补历史持仓日报：对 [start, end] 内每个交易日生成/更新一篇报告（逐股一次遍历，按日切片分析）。"""
    from .service import get_config

    cfg = get_config()
    cache = _cache()
    start = str(start)[:10]
    end = str(end)[:10] if end else None

    idx = fetch_kline("sh000001", "day", 800)
    all_days = [str(d)[:10] for d in idx["date"]]
    days = [d for d in all_days if d >= start and (end is None or d <= end)]
    if not days:
        return {"days": 0, "reports": 0, "counts": {}}
    warmup = [d for d in all_days if d < start]
    loop_days = ([warmup[-1]] if warmup else []) + days  # 前一日只用于计算 prev_bottom

    codes = _resolve_codes()
    names = _code_name_map()
    sw = load_sw_cache(cache)
    klines = batch_klines(
        [to_tencent_symbol(c) for c in codes], cache / "kline", "day",
        cfg["data"].get("kline_count", 320), cfg["data"].get("kline_cache_hours", 6),
        cfg["data"].get("fetch_workers", 10),
    )

    per_day: dict[str, dict] = {d: {"scanned": 0, "trend": [], "dunhua": [], "struct": []} for d in days}
    per_day_stats: dict = {}
    for n_i, code in enumerate(codes):
        df = klines.get(to_tencent_symbol(code))
        if df is None or len(df) < MIN_BARS:
            continue
        dates = df["date"].to_numpy()
        prev_bottom = None
        for day in loop_days:
            pos = int(np.searchsorted(dates, np.datetime64(day), side="right")) - 1
            if pos + 1 < MIN_BARS:
                prev_bottom = None
                continue
            if str(dates[pos])[:10] != day:  # 当日停牌/无K线：不参与当日统计
                prev_bottom = None
                continue
            r = analyze(df.iloc[: pos + 1].reset_index(drop=True), names.get(code, code), code)
            ch = r["channel"]
            if day not in per_day:
                prev_bottom = r["bottom"]["status"]
                continue
            ev = per_day[day]
            ev["scanned"] += 1
            _bump(per_day_stats, day, sw.get(code), r["bottom"]["status"], ch["short"]["state"])
            row = {"code": code, "name": names.get(code, code), "industry": sw.get(code),
                   "close": r["close"], "pct": r["pct"]}
            short_new = ch["short"]["state"] == "红" and ch["short"].get("since_date") == day
            long_new = ch["long"]["state"] == "粉" and ch["long"].get("since_date") == day
            if short_new or long_new:
                kind = ("短线翻红+长线翻粉" if (short_new and long_new)
                        else ("短线翻红（过短期趋势）" if short_new else "长线翻粉（长线翻多）"))
                ev["trend"].append({**row, "kind": kind, "trend": f"{ch['long']['state']}+{ch['short']['state']}",
                                    "position": ch["position"], "advice": r["advice"]})
            b = r["bottom"]
            if b["status"] == "dunhua" and prev_bottom != "dunhua":
                ev["dunhua"].append({**row, "level": b.get("level"), "corr": b.get("correction_line"),
                                     "fail": b.get("fail_line"), "td": r["td_text"], "advice": r["advice"]})
            elif b["status"] in ("70", "100") and prev_bottom not in ("70", "100"):
                ev["struct"].append({**row, "status": b["status"], "corr": b.get("correction_line"),
                                     "td": r["td_text"], "advice": r["advice"]})
            prev_bottom = b["status"]
        if (n_i + 1) % 100 == 0:
            print(f"[backfill] 已扫描 {n_i + 1}/{len(codes)} 只", flush=True)

    from api.database import ReportDB, UserDB, get_db_ctx, init_db
    from api.services import report_service

    init_db()
    written = 0
    with get_db_ctx() as db:
        user = db.query(UserDB).order_by(UserDB.created_at.asc()).first()
        user_id = user.id if user else None
        for day in days:
            ev = per_day[day]
            text = _render_markdown(day, ev["scanned"], ev["trend"], ev["dunhua"], ev["struct"])
            existing = db.query(ReportDB).filter(
                ReportDB.symbol == "持仓日报", ReportDB.trade_date == day, ReportDB.user_id == user_id,
            ).first()
            report_service.create_report(
                db=db,
                symbol="持仓日报",
                trade_date=day,
                decision=(f"观察：趋势 {len(ev['trend'])} 只 / 钝化 {len(ev['dunhua'])} 只 / "
                          f"结构 {len(ev['struct'])} 只"),
                result_data={"final_trade_decision": text, "market_report": text},
                user_id=user_id,
                report_id=str(existing.id) if existing else None,
            )
            written += 1
    _merge_stats(per_day_stats)
    return {"days": len(days), "reports": written,
            "counts": {d: {k: len(v) if isinstance(v, list) else v for k, v in per_day[d].items()} for d in days}}


def generate_digest(asof: str | None = None) -> dict:
    """生成持仓日报并写入 reports（reports 页可见）。"""
    d = build_digest(asof)

    from api.database import ReportDB, UserDB, get_db_ctx, init_db
    from api.services import report_service

    init_db()
    with get_db_ctx() as db:
        user = db.query(UserDB).order_by(UserDB.created_at.asc()).first()
        user_id = user.id if user else None
        # 幂等：同一天重复生成则更新既有报告
        existing = db.query(ReportDB).filter(
            ReportDB.symbol == "持仓日报",
            ReportDB.trade_date == (d["trade_date"] or ""),
            ReportDB.user_id == user_id,
        ).first()
        report = report_service.create_report(
            db=db,
            symbol="持仓日报",
            trade_date=d["trade_date"] or "",
            decision=(f"观察：趋势 {d['counts']['trend']} 只 / 钝化 {d['counts']['dunhua']} 只 / "
                      f"结构 {d['counts']['struct']} 只"),
            result_data={"final_trade_decision": d["text"], "market_report": d["text"]},
            user_id=user_id,
            report_id=str(existing.id) if existing else None,
        )
        report_id = str(report.id)
    return {"report_id": report_id, "trade_date": d["trade_date"], "counts": d["counts"], "text": d["text"]}


if __name__ == "__main__":
    import json
    import sys

    args = sys.argv[1:]
    if args and args[0] == "backfill":
        start = args[1] if len(args) > 1 else "2026-07-01"
        end = args[2] if len(args) > 2 else None
        out = backfill_digests(start, end)
        print(json.dumps({"days": out["days"], "reports": out["reports"]}, ensure_ascii=False))
    else:
        out = generate_digest(args[0] if args else None)
        print(json.dumps({"report_id": out["report_id"], "trade_date": out["trade_date"],
                          "counts": out["counts"]}, ensure_ascii=False))
