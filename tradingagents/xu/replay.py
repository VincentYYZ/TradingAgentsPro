"""只读日报核对：python -m tradingagents.xu.replay。锚点只用于验算，不进入选股。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from .datasource import CN_TZ, completed_days
from .market import _position
from .xu_rules import analyze, display_status, dunhua_nine


# 每条均需同时核对日期、原文片段和行情日；转录更新后缺失的片段不计作命中。
ANCHORS = (
    ("2026-10-15", "日线出现了底部钝化", "上证日线", "钝化"),
    ("2026-10-20", "没有形成日线的底部结构", "上证日线", "未形成"),
    ("2026-10-22", "明天如果是阴线大概率日线钝化就消失了", "上证日线", "钝化"),
    ("2026-10-23", "也没有钝化消失", "上证日线", "钝化"),
    ("2026-10-23", "只有90分钟形成结构", "上证90分钟", "形成"),
    ("2026-10-26", "日线形成了底部结构", "上证日线", "形成"),
    ("2026-10-27", "它还在钝化里", "上证日线", "回钝化"),
    ("2026-10-27", "目前的仓位满仓", "仓位与通道基准", "满仓"),
    ("2026-10-28", "日线的底部结构再一次形成", "上证日线", "形成"),
    ("2026-11-25", "6个指数有3个指数具备日线的钝化加9", "日线钝化加9", "上证指数、深证成指、中证500"),
    ("2026-11-25", "这里建议满仓买入", "建议与通道基准", "满仓"),
    ("2026-12-30", "减了4成仓", "当前仓位解析", "未确认"),
    ("2026-12-30", "沪深300有日线结构", "沪深300日线", "形成"),
    ("2026-12-30", "量化标准是3621点", "次日标准与当日上轨", "3621"),
    ("2026-12-30", "买入的仓位为满仓", "假设仅短线翻红", "满仓"),
)


def replay(cache: Path, reports: Path, indices: list[dict], date: str | None = None) -> list[dict]:
    frames, daily, sources = {}, {}, {}

    def read(code: str, day: str) -> dict:
        if (code, day) not in daily:
            if code not in frames:
                path = cache / "kline" / f"{code}_day.csv"
                data = completed_days(pd.read_csv(path, parse_dates=["date"]))
                written = pd.Timestamp(path.stat().st_mtime, unit="s", tz=CN_TZ).tz_localize(None)
                frames[code] = data[data.date + pd.Timedelta(hours=15, minutes=5) <= written]
            frame = frames[code]
            sub = frame[frame.date <= day].tail(320)
            if len(sub) < 120 or str(sub.date.iat[-1].date()) != day:
                raise ValueError("同日完整行情不足")
            daily[code, day] = analyze(sub)
        return daily[code, day]

    out = []
    for day, quote, metric, expected in ANCHORS:
        if date and day != date:
            continue
        row = {"date": day, "metric": metric, "expected": expected, "result": "未核验", "actual": "—"}
        out.append(row)
        try:
            if day not in sources:
                paths = list(reports.glob(day.replace("-", "") + "*.md"))
                if len(paths) != 1:
                    raise ValueError("日报缺失或日期重复")
                sources[day] = paths[0], paths[0].read_text(encoding="utf-8")
            path, text = sources[day]
            line = next((n for n, line in enumerate(text.splitlines(), 1) if quote in "".join(line.split())), None)
            if not line:
                raise ValueError("原文片段未定位")
            row.update(file=path.name, line=line, quote=quote)
            if metric == "上证90分钟":
                raise ValueError("无可靠90分钟分段数据")
            if metric == "当前仓位解析":
                actual = _position(text)[0] or "未确认"
            elif metric == "日线钝化加9":
                matches = []
                for index in indices[:6]:
                    r = read(index["code"], day)
                    if dunhua_nine(r["bottom"], r["td_bottom"]):
                        matches.append(index["name"])
                if len(indices) < 6:
                    raise ValueError("指数样本不足")
                actual = "、".join(matches) or "无"
            else:
                r = read("sh000300" if metric == "沪深300日线" else "sh000001", day)
                b, ch = r["bottom"], r["channel"]
                if metric.endswith("通道基准"):
                    actual = ch["position"]
                elif metric == "次日标准与当日上轨":
                    row.update(actual=str(ch["short"]["upper"]), result="仅供对照，非同一时点")
                    continue
                elif metric == "假设仅短线翻红":
                    actual = {"蓝": "4成", "粉": "满仓"}.get(ch["long"]["state"], "未确认")
                elif expected == "未形成":
                    actual = "形成" if display_status(b) in ("70", "100") else "未形成"
                elif b.get("event") == "形成":
                    actual = "形成"
                elif display_status(b) == "dunhua":
                    actual = "回钝化" if b.get("rev_corrected") else "钝化"
                else:
                    actual = b["label"]
            row.update(actual=actual, result="相符" if actual == expected else "不符")
        except (OSError, ValueError, KeyError) as exc:
            row["actual"] = str(exc)
    return out


if __name__ == "__main__":
    from .service import _cache_dir, _report_dir, get_config

    for item in replay(_cache_dir(), _report_dir(), get_config()["market"]["indices"]):
        print(item["date"], item.get("line", "—"), item["metric"], item["expected"],
              "→", item["actual"], item["result"])
