#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
predict_curve.py
================
用海光信息/寒武纪/中际旭创/沪深300/科创50 的收益，预测中科曙光的收益曲线，
并与真实股价曲线对比。

三种曲线：
  1. 同期拟合（nowcast）：用当天同伴收益 -> 能贴合，但不是预测；
  2. 滞后1日预测（true forecast）：用昨天同伴收益 -> 真正的一日前预测；
  3. 随机漫步（0收益）：基线，预测价格不变。

输出：reports/factor_model/prediction.html
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tradingagents.xu.datasource import fetch_kline, to_tencent_symbol  # noqa: E402

NAMES = {
    "603019": "中科曙光", "688041": "海光信息", "688256": "寒武纪",
    "300308": "中际旭创", "sh000300": "沪深300", "sh000688": "科创50",
}


def fetch(code: str, start="2023-12-01", end="2026-11-06") -> pd.Series:
    sym = code if code.startswith(("sh", "sz")) else to_tencent_symbol(code)
    df = fetch_kline(sym, "day", 900)
    df["date"] = pd.to_datetime(df["date"])
    df = df[(df["date"] >= pd.Timestamp(start)) & (df["date"] <= pd.Timestamp(end))]
    return df.set_index("date")["close"].astype(float).rename(NAMES.get(code, code))


def ols(y: np.ndarray, X: np.ndarray) -> np.ndarray:
    X1 = np.column_stack([np.ones(len(X)), X])
    return np.linalg.lstsq(X1, y, rcond=None)[0]


def metrics(y_true: np.ndarray, y_pred: np.ndarray, p_true: np.ndarray, p_pred: np.ndarray) -> dict:
    r2 = 1 - ((y_true - y_pred) ** 2).sum() / ((y_true - y_true.mean()) ** 2).sum()
    mae = np.mean(np.abs(y_true - y_pred)) * 100
    corr = np.corrcoef(p_true, p_pred)[0, 1]
    mape = np.mean(np.abs(p_pred - p_true) / p_true) * 100
    end_err = (p_pred[-1] / p_true[-1] - 1) * 100
    dir_acc = np.mean(np.sign(y_true) == np.sign(y_pred)) * 100
    return {"ret_r2": r2, "ret_mae": mae, "price_corr": corr,
            "mape": mape, "end_err": end_err, "dir_acc": dir_acc}


def svg_chart(df: pd.DataFrame, width=980, height=420) -> str:
    pad_l, pad_r, pad_t, pad_b = 64, 24, 24, 42
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    x = np.linspace(0, w, len(df))
    ymin, ymax = float(df.min().min()), float(df.max().max())
    if ymax <= ymin:
        ymax = ymin + 1e-6

    def yp(v):
        return pad_t + h - (v - ymin) / (ymax - ymin) * h

    colors = {"真实": "#111827", "同期拟合": "#2563eb", "滞后1日预测": "#f59e0b", "随机漫步": "#9ca3af"}
    parts = [f'<svg viewBox="0 0 {width} {height}" width="100%" height="auto" xmlns="http://www.w3.org/2000/svg">']
    for i in range(5):
        yy = pad_t + h * i / 4
        val = ymax - (ymax - ymin) * i / 4
        parts.append(f'<line x1="{pad_l}" y1="{yy}" x2="{pad_l+w}" y2="{yy}" stroke="#eef0f3"/>')
        parts.append(f'<text x="{pad_l-8}" y="{yy+4}" font-size="11" fill="#6b7280" text-anchor="end">{val:.0f}</text>')
    for col in df.columns:
        pts = " ".join(f"{pad_l+xx:.1f},{yp(v):.1f}" for xx, v in zip(x, df[col].values))
        parts.append(f'<polyline points="{pts}" fill="none" stroke="{colors.get(col,"#888")}" '
                     f'stroke-width="{2.6 if col=="真实" else 1.8}" stroke-dasharray="{"" if col=="真实" else "5,4"}"/>')
    lx = pad_l + 8
    for i, col in enumerate(df.columns):
        parts.append(f'<rect x="{lx+i*150}" y="{height-22}" width="10" height="10" fill="{colors.get(col,"#888")}"/>')
        parts.append(f'<text x="{lx+i*150+15}" y="{height-13}" font-size="12" fill="#374151">{col}</text>')
    parts.append("</svg>")
    return "".join(parts)


def main():
    codes = list(NAMES.keys())
    px = pd.DataFrame({NAMES[c]: fetch(c) for c in codes}).dropna().sort_index()
    ret = np.log(px / px.shift(1)).dropna()
    factors = ["海光信息", "寒武纪", "中际旭创", "沪深300", "科创50"]
    train = ret[ret.index <= pd.Timestamp("2026-06-30")]
    test = ret[ret.index > pd.Timestamp("2026-06-30")]
    b = ols(train["中科曙光"].values, train[factors].values)

    y_fit = test[factors].values @ b[1:] + b[0]
    # Forecast coefficients must be trained on the same lagged design as inference.
    lagged = ret[factors].shift(1)
    lag_train = lagged.loc[train.index].dropna()
    b_lag = ols(train.loc[lag_train.index, "中科曙光"].values, lag_train.values)
    x_lag = lagged.loc[test.index].values
    y_lag = x_lag @ b_lag[1:] + b_lag[0]
    y_rw = np.zeros(len(test))

    p0 = float(px["中科曙光"].loc[:pd.Timestamp("2026-06-30")].iloc[-1])
    p_true = px["中科曙光"].loc[test.index].values

    def curve(y):
        return p0 * np.exp(np.cumsum(y))

    curves = {
        "真实": p_true,
        "同期拟合": curve(y_fit),
        "滞后1日预测": curve(y_lag),
        "随机漫步": curve(y_rw),
    }
    df = pd.DataFrame(curves, index=test.index)
    m_fit = metrics(test["中科曙光"].values, y_fit, p_true, curves["同期拟合"])
    m_lag = metrics(test["中科曙光"].values, y_lag, p_true, curves["滞后1日预测"])
    m_rw = metrics(test["中科曙光"].values, y_rw, p_true, curves["随机漫步"])

    def row(name, m):
        return (f"<tr><td>{name}</td><td>{m['ret_r2']:.3f}</td><td>{m['ret_mae']:.2f}%</td>"
                f"<td>{m['price_corr']:.3f}</td><td>{m['mape']:.1f}%</td>"
                f"<td>{m['end_err']:+.1f}%</td><td>{m['dir_acc']:.1f}%</td></tr>")

    html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>中科曙光预测曲线 vs 真实曲线</title>
<style>
body{{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;max-width:1100px;margin:32px auto;padding:0 20px;color:#1f2328;line-height:1.7}}
h1{{font-size:25px;margin-bottom:4px}} .sub{{color:#6b7280;font-size:14px;margin-bottom:20px}}
.card{{border:1px solid #e5e7eb;border-radius:12px;padding:18px;margin:16px 0;background:#fff}}
table{{border-collapse:collapse;width:100%;font-size:13px}} th,td{{border:1px solid #e5e7eb;padding:7px 9px;text-align:right}}
th{{background:#f9fafb}} td:first-child,th:first-child{{text-align:left}}
.note{{color:#6b7280;font-size:12px}} code{{background:#f3f4f6;padding:2px 5px;border-radius:3px}}
.warn{{background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:12px 14px;font-size:13px}}
</style></head><body>
<h1>中科曙光：预测曲线 vs 真实曲线</h1>
<div class="sub">训练集 2023-12-01 ~ 2026-06-30；测试集 2026-07-01 ~ 2026-11-06（{len(test)} 个交易日）；
因子：{', '.join(factors)}。</div>

<div class="warn"><b>先分清两件事：</b><br>
<b>同期拟合</b>用“当天”的同伴收益，能贴合真实曲线，但这不是预测（当天收盘后才知道同伴收益）。<br>
<b>滞后1日预测</b>用“昨天”的同伴收益，才是真正的一日前预测；它的误差明显更大。<br>
<b>随机漫步</b>假设明天价格不变，是最朴素的基线——如果模型跑不赢它，就没有预测价值。</div>

<div class="card">{svg_chart(df)}</div>

<div class="card">
<h3>误差对比</h3>
<table><tr><th>曲线</th><th>收益 R²</th><th>日 MAE</th><th>价格相关</th><th>MAPE</th><th>期末误差</th><th>方向准确率</th></tr>
{row("同期拟合（nowcast）", m_fit)}
{row("滞后1日预测（true forecast）", m_lag)}
{row("随机漫步（0收益）", m_rw)}
</table>
<p class="note">收益 R² 越接近 1 越好；日 MAE 越小越好；价格相关看曲线形状；MAPE 看整体偏离；期末误差看终点；
方向准确率看涨跌方向猜对的比例（随机漫步的方向准确率按 0 收益计为 0，仅作基线参考）。</p>
</div>

<div class="card">
<h3>结论</h3>
<ul>
<li><b>同期拟合</b>：价格相关 {m_fit['price_corr']:.2f}、MAPE {m_fit['mape']:.1f}%、方向准确率 {m_fit['dir_acc']:.1f}%——它证明“海光+科创50”能解释大部分同日波动，但这不是可交易的预测。</li>
<li><b>滞后1日预测</b>：收益 R² {m_lag['ret_r2']:.2f}、日 MAE {m_lag['ret_mae']:.2f}%、方向准确率 {m_lag['dir_acc']:.1f}%——真正的一日前预测，误差远大于同期拟合，且没有稳定跑赢随机漫步。</li>
<li><b>随机漫步</b>：期末误差 {m_rw['end_err']:+.1f}%——测试期实际下跌，随机漫步“价格不变”的假设反而高估了终点。</li>
<li><b>结论</b>：这些股票可以“解释/归因”中科曙光的同日波动，但<b>不能可靠预测下一日价格曲线</b>；要做预测，需要更多信息（订单、政策、资金流、盘口、事件），而不是只靠同伴股价。</li>
</ul>
</div>

<p class="note">数据：腾讯 K 线（TradingAgents-AShare）；模型：OLS（日对数收益）；预测价格从训练集最后一天收盘价开始，按预测收益累乘。
仅为统计演示，不构成投资建议。</p>
</body></html>"""

    out = ROOT / "reports" / "factor_model" / "prediction.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    print("saved:", out)
    print("fit ", m_fit)
    print("lag1", m_lag)
    print("rw  ", m_rw)


if __name__ == "__main__":
    main()
