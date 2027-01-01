"""Natural-language plans for read-only Xu screens over local portfolio data."""
from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal

import pandas as pd
import requests
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .datasource import CN_TZ, close_cutoff, to_tencent_symbol
from .em_industry import load_snapshot
from .sectors import SW_L1_LIST
from .service import _cache_dir, get_config, parse_tokens, resolve_token, saved_portfolio
from .xu_rules import active_structure, analyze, display_status

SIDES = ("bottom", "top")
MAX_HOLDINGS = 5000
MAX_EVENT_SESSIONS = 60
MAX_REPLAY_BARS = 8000
MIN_BARS = 60


class ScreenPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    industry: str | None = Field(default=None, min_length=1, max_length=30)
    industry_source: Literal["sw", "em"] | None = None
    start: date | None = None
    end: date | None = None
    sessions: int | None = Field(default=None, ge=1, le=250, strict=True)
    structure: Literal["formed", "active"] | None = None
    side: Literal["bottom", "top", "any"] = "any"
    decline_pct: float | None = Field(default=None, gt=0, lt=100, allow_inf_nan=False)
    decline_op: Literal["gt", "ge"] = "gt"

    @model_validator(mode="after")
    def check_filters(self) -> ScreenPlan:
        if self.start and (not self.end or self.start > self.end):
            raise ValueError("请给出有效的起止日期")
        if self.sessions and self.start:
            raise ValueError("不要同时指定起始日与最近交易日数量")
        if self.decline_pct is not None and not (self.start or (self.sessions or 0) >= 2):
            raise ValueError("区间跌幅需要起止日期或至少两个交易日")
        if not (self.industry or self.structure or self.decline_pct is not None):
            raise ValueError("请至少指定一个板块、结构或跌幅条件")
        if self.industry_source and not self.industry:
            raise ValueError("请指定行业名称")
        if self.side != "any" and not self.structure:
            raise ValueError("顶部或底部需要指定结构条件")
        return self


def _json_file(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _industries(cache: Path) -> tuple[dict, dict]:
    sw = _json_file(cache / "sw_industry.json").get("industries") or {}
    snap = load_snapshot(cache, build_if_missing=False)
    em = {r["code"]: r["industry"] for r in snap.get("universe", []) if r.get("industry")}
    em.update({c: r["industry"] for c, r in (snap.get("all_industry") or {}).items() if r.get("industry")})
    return sw, em


def _industry_catalog(sw: dict, em: dict) -> dict[str, set[str]]:
    return {"sw": set(SW_L1_LIST) | set(sw.values()), "em": set(em.values())}


_DATE = r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?"
_DECLINE = r"(?:区间|累计)?跌幅\s*(超过|大于|不少于|至少|达到|不低于|>=|>|≥)\s*(\d+(?:\.\d+)?)\s*%"


def _direct_plan(prompt: str, catalog: dict[str, set[str]], cutoff: date) -> ScreenPlan | None:
    """Only execute recognized clauses automatically; residue goes to plan review."""
    text = unicodedata.normalize("NFKC", prompt).strip()
    fields = {}
    for label, source in (("申万", "sw"), ("东财", "em"), ("东方财富", "em")):
        if label in text:
            if fields.get("industry_source") not in (None, source):
                return None
            fields["industry_source"] = source
            text = text.replace(label, "")
    sectors = catalog.get(fields.get("industry_source"), set().union(*catalog.values()))
    for industry in sorted(sectors, key=lambda name: (-len(name), name)):
        if industry in text:
            fields["industry"] = industry
            text = text.replace(industry, "", 1)
            break
    dates = list(re.finditer(_DATE, text))
    if len(dates) == 2 and re.fullmatch(r"\s*(?:到|至|~|—|－|-)\s*", text[dates[0].end():dates[1].start()]):
        fields["start"], fields["end"] = [date(*map(int, m.groups())) for m in dates]
        text = text[:dates[0].start()] + text[dates[1].end():]
    elif len(dates) == 1:
        fields["end"] = date(*map(int, dates[0].groups()))
        text = text[:dates[0].start()] + text[dates[0].end():]
    elif "今天" in text or "今日" in text:
        today = pd.Timestamp.now(tz=CN_TZ).date()
        if today > cutoff:
            raise ValueError("今天尚无可确认的收盘日线，请改查最近收盘或指定历史日期。")
        fields["end"] = today
        text = re.sub(r"今天|今日", "", text, count=1)
    if m := re.search(r"(?:最近|过去|近)\s*(\d+)\s*(?:个)?交易日", text):
        fields["sessions"] = int(m[1])
        text = text[:m.start()] + text[m.end():]
    if m := re.search(_DECLINE, text):
        fields["decline_op"] = "gt" if m[1] in ("超过", "大于", ">") else "ge"
        fields["decline_pct"] = float(m[2])
        text = text[:m.start()] + text[m.end():]
    if m := re.search(r"(?:(?P<before>有效|存续的?|仍有|已有|有|新形成了?|形成了?|出现)"
                      r"(?:日线)?(?P<side1>底部|顶部)?结构|"
                      r"(?:日线)?(?P<side2>底部|顶部)?结构(?P<after>新形成|形成|仍有效|仍存续|存续))", text):
        fields["structure"] = "formed" if re.search("形成|出现", m["before"] or m["after"]) else "active"
        fields["side"] = {"底部": "bottom", "顶部": "top"}.get(m["side1"] or m["side2"], "any")
        text = text[:m.start()] + text[m.end():]
    residue = re.sub(
        r"请|帮我|给我|从|我的持仓|持仓中|持仓|找出来?|选出来?|筛选出?|挑出|查询|"
        r"板块|行业|日线|股票|个股|标的|其中|最近收盘|截至|截止|区间内|区间|期间|"
        r"内|当日|并且|并|且|同时|的|在|中|[、,。?；;:\s]", "", text)
    if residue:
        return None
    return ScreenPlan.model_validate(fields)


def _model_plan(prompt: str, catalog: dict[str, set[str]], cutoff: date) -> ScreenPlan:
    base = (os.getenv("XU_SCREEN_LLM_BASE_URL") or "http://127.0.0.1:8888/v1").rstrip("/")
    key = os.getenv("XU_SCREEN_LLM_API_KEY") or "dummy"
    model = os.getenv("XU_SCREEN_LLM_MODEL") or "nemochonk-nano-95b-a7b"
    instruction = (
        "把用户请求转换为一个只读的持仓日线筛选 JSON，不回答问题，不提供股票，不调用工具。"
        "只支持单一申万或东财行业、起止日期/最近N个交易日、区间跌幅阈值与顶部或底部结构，用 AND 连接。"
        "形成、出现结构对应 formed（区间内新形成）；仍有、存续对应 active（截止日仍有效）；"
        "没有指定方向用 any。区间跌幅超过用 gt，至少用 ge。"
        "不完整、超出能力或包含额外条件时只返回 {\"unsupported\":true}，不得省略条件。"
        f"上海时区最新可确认的日历截止日 {cutoff}（不一定交易），不要猜测未知日期或行业。"
        f"行业候选：{json.dumps({k: sorted(v) for k, v in catalog.items()}, ensure_ascii=False)}。"
        f"字段与枚举：{json.dumps(ScreenPlan.model_json_schema(), ensure_ascii=False)}"
    )
    try:
        response = requests.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": model, "messages": [{"role": "system", "content": instruction},
                                              {"role": "user", "content": prompt}],
                  "chat_template_kwargs": {"enable_thinking": False},
                  "response_format": {"type": "json_object"},
                  "temperature": 0, "max_tokens": 700},
            timeout=(3, 15),
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        if not isinstance(content, str):
            raise ValueError("模型未返回查询")
        content = re.sub(r"\A\s*```(?:json)?\s*|\s*```\s*\Z", "", content).strip()
        return ScreenPlan.model_validate_json(content)
    except (requests.RequestException, KeyError, IndexError, TypeError, ValueError) as exc:
        raise ValueError("未能可靠拆解全部条件。请写明行业、日期/最近 N 个交易日、跌幅百分比或结构条件。") from exc


def _resolve_industry(plan: ScreenPlan, catalog: dict[str, set[str]]) -> ScreenPlan:
    if not plan.industry:
        return plan
    for source in ([plan.industry_source] if plan.industry_source else ["sw", "em"]):
        if plan.industry in catalog[source]:
            return plan.model_copy(update={"industry_source": source})
    raise ValueError("找不到该行业。请使用应用中显示的申万一级或东财二级行业名称。")


def _daily_file(cache: Path, symbol: str, cutoff: date, *, adjusted: bool) -> pd.DataFrame:
    path = cache / "kline" / f"{symbol}_{'qfq' if adjusted else ''}day.csv"
    if not path.exists():
        raise ValueError("没有前复权日线缓存" if adjusted else "没有上证交易日缓存")
    written = datetime.fromtimestamp(path.stat().st_mtime, tz=CN_TZ)
    confirmed = min(cutoff, close_cutoff(written).date())
    df = pd.read_csv(path, parse_dates=["date"])
    if not pd.api.types.is_datetime64_any_dtype(df.date) or df.date.isna().any():
        raise ValueError("日线日期无效")
    df = df.loc[df.date < pd.Timestamp(confirmed) + pd.Timedelta(days=1)].reset_index(drop=True)
    if df.empty or not df.date.is_monotonic_increasing or df.date.duplicated().any():
        raise ValueError("没有有效的已完成日线")
    return df


def _window(plan: ScreenPlan, cache: Path, cutoff: date) -> tuple[list[str], str]:
    calendar = _daily_file(cache, "sh000001", cutoff, adjusted=False)
    days = calendar.date.dt.strftime("%Y-%m-%d").tolist()
    end = plan.end or date.fromisoformat(days[-1])
    if end > cutoff:
        raise ValueError("截止日尚无可确认的收盘行情。")
    latest = date.fromisoformat(days[-1])
    if end > latest and ((end - latest).days > 2 or any(
            (latest + timedelta(days=i)).weekday() < 5 for i in range(1, (end - latest).days + 1))):
        raise ValueError("截止日超出上证交易日缓存，请刷新行情或缩短区间。")
    if plan.start and plan.start.isoformat() < days[0]:
        raise ValueError("起始日超出上证交易日缓存。")
    eligible = [d for d in days if d <= end.isoformat() and (not plan.start or d >= plan.start.isoformat())]
    if plan.sessions and len(eligible) < plan.sessions:
        raise ValueError("交易日缓存不足以覆盖所选窗口。")
    if not plan.start:
        eligible = eligible[-(plan.sessions or 1):]
    if not eligible or (plan.decline_pct is not None and len(eligible) < 2):
        raise ValueError("指定区间内没有足够的交易日。")
    if plan.structure == "formed" and plan.end and not (plan.start or plan.sessions) and eligible[-1] != plan.end.isoformat():
        raise ValueError("指定日期没有收盘行情；请改用明确区间或最近收盘。")
    if plan.structure == "formed" and len(eligible) > MAX_EVENT_SESSIONS:
        raise ValueError(f"区间内结构形成最多检查 {MAX_EVENT_SESSIONS} 个交易日，请缩短区间。")
    return eligible, days[-1]


def _screen_stock(df: pd.DataFrame, days: list[str], plan: ScreenPlan, count: int,
                  remaining: list[int]) -> dict | None:
    dates = df.date.dt.strftime("%Y-%m-%d")
    positions = {d: i for i, d in enumerate(dates)}
    end = positions.get(days[-1])
    if end is None:
        raise ValueError("缺少截止交易日的收盘行情")
    if end + 1 < MIN_BARS:
        raise ValueError("截止日之前的日线不足 60 根")

    interval_pct = None
    if len(days) > 1:
        start = positions.get(days[0])
        if start is None and plan.decline_pct is not None:
            raise ValueError("缺少区间起始交易日的收盘行情")
        if start is not None:
            first, last = float(df.close.iat[start]), float(df.close.iat[end])
            if 0 < first < float("inf") and 0 < last < float("inf"):
                interval_pct = (last / first - 1) * 100
    if plan.decline_pct is not None:
        if interval_pct is None:
            raise ValueError("区间首尾收盘价无效")
        # Remove float noise around an exact threshold without rounding to display precision.
        decline = round(-interval_pct, 10)
        if decline < plan.decline_pct or (decline == plan.decline_pct and plan.decline_op == "gt"):
            return None

    def indicators(i: int) -> dict:
        if remaining[0] <= 0:
            raise ReplayBudgetExceeded
        remaining[0] -= 1
        return analyze(df.iloc[max(0, i + 1 - count):i + 1])

    current = indicators(end)
    sides = SIDES if plan.side == "any" else (plan.side,)
    evidence = []
    incomplete = False
    if plan.structure == "active":
        evidence = [{"side": s, "date": current[s].get("turn_date"), "status": display_status(current[s])}
                    for s in sides if active_structure(current[s])]
        if not evidence:
            return None
    elif plan.structure == "formed":
        for day in days:
            pos = positions.get(day)
            if pos is None or pos + 1 < MIN_BARS:
                incomplete = True
                continue
            result = current if pos == end else indicators(pos)
            evidence.extend({"side": s, "date": day, "status": display_status(result[s])}
                            for s in sides if result[s]["event"] == "形成")
        if not evidence:
            if incomplete:
                raise ValueError("区间内有缺失交易日或预热日线不足，无法排除结构形成")
            return None
    return {"asof": days[-1], "interval_pct": round(interval_pct, 4) if interval_pct is not None else None,
            "close": current["close"], "pct": current["pct"], "dif": current["dif"],
            "bottom_status": display_status(current["bottom"]), "top_status": display_status(current["top"]),
            "td_text": current["td_text"], "trend_state": current["trend_state"], "evidence": evidence,
            "partial_history": incomplete}


class ReplayBudgetExceeded(Exception):
    pass


def run_screen(plan: ScreenPlan, tokens: list[str] | None) -> dict:
    cache = _cache_dir()
    cutoff = close_cutoff().date()
    sw, em = _industries(cache)
    plan = _resolve_industry(plan, _industry_catalog(sw, em))
    holdings = parse_tokens(tokens if tokens is not None else saved_portfolio()["tokens"])
    if not holdings or len(holdings) > MAX_HOLDINGS:
        raise ValueError(f"请先填写我的持仓，每次支持 1 至 {MAX_HOLDINGS} 只股票。")
    days, latest = _window(plan, cache, cutoff)
    try:
        stock_list = pd.read_csv(cache / "stock_list.csv", dtype={"code": str}, usecols=["code", "name"])
        names = dict(zip(stock_list.code.str.zfill(6), stock_list.name))
    except (OSError, ValueError):
        names = {}
    reverse_names = {name: code for code, name in names.items() if isinstance(name, str)}
    rows, skipped, seen = [], [], set()
    remaining = [MAX_REPLAY_BARS]
    count = max(MIN_BARS, get_config()["data"]["kline_count"])
    classifications = em if plan.industry_source == "em" else sw
    for token in holdings:
        code = resolve_token(token, reverse_names)
        if not code:
            skipped.append({"name": token, "reason": "未能从缓存识别股票名称"})
            continue
        if code in seen:
            continue
        seen.add(code)
        name = names.get(code) or code
        industry = classifications.get(code)
        if plan.industry and not industry:
            skipped.append({"code": code, "name": name, "reason": "缺少所选分类的行业资料"})
            continue
        if plan.industry and industry != plan.industry:
            continue
        try:
            if not re.fullmatch(r"(?:00|30|60|68)\d{4}", code):
                raise ValueError("仅支持沪深 A 股日线")
            df = _daily_file(cache, to_tencent_symbol(code), cutoff, adjusted=True)
            metrics = _screen_stock(df, days, plan, count, remaining)
        except ReplayBudgetExceeded as exc:
            raise ValueError("查询回放量过大，请限定板块、缩短日期范围或加上跌幅条件。") from exc
        except (OSError, KeyError, TypeError, ValueError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) and re.match(r"[\u4e00-\u9fff]", str(exc)) else "日线缓存不可用"
            skipped.append({"code": code, "name": name, "reason": reason})
            continue
        if metrics:
            rows.append({"code": code, "name": name, "industry": industry, **metrics})
    rows.sort(key=lambda row: (row["interval_pct"] or 0, row["code"]))
    return {"status": "complete", "plan": plan.model_dump(mode="json"),
            "start": days[0], "end": days[-1], "latest_cached": latest,
            "holdings_count": len(holdings), "rows": rows, "skipped": skipped}


def screen_prompt(prompt: str, tokens: list[str] | None) -> dict:
    if not prompt.strip():
        raise ValueError("请输入筛选条件。")
    if tokens is not None and not parse_tokens(tokens):
        raise ValueError("请先在「我的持仓」填写股票。")
    catalog = _industry_catalog(*_industries(_cache_dir()))
    cutoff = close_cutoff().date()
    plan = _direct_plan(prompt, catalog, cutoff)
    if plan is not None:
        return run_screen(plan, tokens)
    plan = _resolve_industry(_model_plan(prompt, catalog, cutoff), catalog)
    return {"status": "review", "plan": plan.model_dump(mode="json")}
