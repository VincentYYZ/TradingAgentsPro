#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
factor_model_app.py
===================
中科曙光（或任意 A 股）多因子归因/拟合应用。

功能：
  1. 从 TradingAgents-AShare 的腾讯 K 线接口拉取日线数据；
  2. 计算目标股票与 peers / 指数的相关性、滚动相关性、领先滞后；
  3. 用 OLS / Ridge / Lasso 拟合“目标收益 ~ 因子收益”；
  4. 输出系数、t 值、R²、VIF、样本外 R²/MAE；
  5. 生成 CSV + HTML 报告（HTML 内含简易 SVG 累计收益图）。

用法（在项目根目录运行）：
  .venv/bin/python scripts/factor_model_app.py
  .venv/bin/python scripts/factor_model_app.py --target 603019 --peers 688041,688256,300308
  .venv/bin/python scripts/factor_model_app.py --model ridge --alpha 5 --html

依赖：numpy、pandas（项目 venv 已有）；不依赖 statsmodels/sklearn/matplotlib。
"""

from __future__ import annotations

import argparse
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import numpy as np
import pandas as pd

# 让脚本在项目根目录或 scripts/ 下运行都能 import tradingagents
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tradingagents.xu.datasource import fetch_kline, to_tencent_symbol  # noqa: E402


# ---------------------------------------------------------------------------
# 常用代码 -> 名称（可自行扩展）
# ---------------------------------------------------------------------------
NAMES: Dict[str, str] = {
    "603019": "中科曙光",
    "688041": "海光信息",
    "688256": "寒武纪",
    "300308": "中际旭创",
    "300502": "新易盛",
    "300394": "天孚通信",
    "002281": "光迅科技",
    "000988": "华工科技",
    "002130": "沃尔核材",
    "002463": "沪电股份",
    "000977": "浪潮信息",
    "000938": "紫光股份",
    "601138": "工业富联",
    "000066": "中国长城",
    "002261": "拓维信息",
    "000628": "高新发展",
    "002368": "太极股份",
    "600536": "中国软件",
    "301236": "软通动力",
    "000034": "神州数码",
    "688047": "龙芯中科",
    "300474": "景嘉微",
    "002837": "英维克",
    "301018": "申菱环境",
    "300499": "高澜股份",
    "sh000300": "沪深300",
    "sh000688": "科创50",
    "sz399006": "创业板指",
}


def display_name(code: str) -> str:
    return NAMES.get(code, code)


# ---------------------------------------------------------------------------
# 数据层
# ---------------------------------------------------------------------------
def fetch_close(code: str, start: str, end: str, count: int = 900) -> pd.Series:
    """拉取单只股票/指数的日收盘价（腾讯不复权）。"""
    symbol = code if code.startswith(("sh", "sz", "bj")) else to_tencent_symbol(code)
    df = fetch_kline(symbol, "day", count)
    if df is None or df.empty or "date" not in df.columns:
        raise RuntimeError(f"无法获取 {code} 的 K 线数据")
    df["date"] = pd.to_datetime(df["date"])
    df = df[(df["date"] >= pd.Timestamp(start)) & (df["date"] <= pd.Timestamp(end))]
    if df.empty:
        raise RuntimeError(f"{code} 在 {start}~{end} 没有数据")
    s = df.set_index("date")["close"].astype(float).sort_index()
    s.name = display_name(code)
    return s


def build_panel(codes: Sequence[str], start: str, end: str) -> pd.DataFrame:
    series = {display_name(c): fetch_close(c, start, end) for c in codes}
    panel = pd.DataFrame(series).sort_index()
    panel = panel.dropna(how="any")
    if len(panel) < 60:
        raise RuntimeError(f"对齐后样本太少（{len(panel)} 行），请检查代码/日期")
    return panel


def log_returns(panel: pd.DataFrame) -> pd.DataFrame:
    return np.log(panel / panel.shift(1)).dropna()


# ---------------------------------------------------------------------------
# 统计工具（纯 numpy）
# ---------------------------------------------------------------------------
def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def ols(y: np.ndarray, X: np.ndarray) -> Dict[str, object]:
    """带截距 OLS，返回系数、标准误、t、p、R²、调整 R²、残差。"""
    n = len(y)
    X1 = np.column_stack([np.ones(n), X])
    beta = np.linalg.lstsq(X1, y, rcond=None)[0]
    resid = y - X1 @ beta
    k = X1.shape[1]
    dof = n - k
    s2 = float(resid @ resid) / dof
    xtx_inv = np.linalg.pinv(X1.T @ X1)
    se = np.sqrt(np.maximum(np.diag(s2 * xtx_inv), 0))
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(se > 0, beta / se, np.nan)
    p = np.array([2 * (1 - norm_cdf(abs(float(v)))) if np.isfinite(v) else np.nan for v in t])
    ss_res = float(resid @ resid)
    ss_tot = float((y - y.mean()) @ (y - y.mean()))
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else np.nan
    adj = 1 - (1 - r2) * (n - 1) / dof if dof > 0 else np.nan
    return {
        "beta": beta, "se": se, "t": t, "p": p, "r2": r2,
        "adj_r2": adj, "resid": resid, "n": n, "k": k,
    }


def vif_table(X: np.ndarray, names: Sequence[str]) -> pd.DataFrame:
    rows = []
    for i, name in enumerate(names):
        y = X[:, i]
        Xo = np.delete(X, i, axis=1)
        res = ols(y, Xo)
        r2 = float(res["r2"])
        vif = 1.0 / (1.0 - r2) if r2 < 1 else np.inf
        rows.append({"factor": name, "r2_on_others": r2, "VIF": vif})
    return pd.DataFrame(rows)


def ridge_fit(y: np.ndarray, X: np.ndarray, alpha: float) -> np.ndarray:
    """标准化 X 后做 Ridge；返回原始尺度系数 [intercept, beta...]。"""
    mu = X.mean(axis=0)
    sd = X.std(axis=0, ddof=0)
    sd[sd == 0] = 1.0
    Xs = (X - mu) / sd
    n = len(y)
    X1 = np.column_stack([np.ones(n), Xs])
    k = X1.shape[1]
    pen = np.eye(k)
    pen[0, 0] = 0.0  # 不惩罚截距
    beta_s = np.linalg.solve(X1.T @ X1 + alpha * pen, X1.T @ y)
    raw = beta_s[1:] / sd
    intercept = beta_s[0] - float(raw @ mu)
    return np.r_[intercept, raw]


def lasso_fit(y: np.ndarray, X: np.ndarray, alpha: float,
              max_iter: int = 5000, tol: float = 1e-8) -> np.ndarray:
    """标准化 X 后做 Lasso（坐标下降）；返回原始尺度系数 [intercept, beta...]。"""
    mu = X.mean(axis=0)
    sd = X.std(axis=0, ddof=0)
    sd[sd == 0] = 1.0
    Xs = (X - mu) / sd
    yc = y - y.mean()
    n, p = Xs.shape
    beta = np.zeros(p)
    col_sq = (Xs ** 2).sum(axis=0)
    for _ in range(max_iter):
        max_change = 0.0
        for j in range(p):
            r = yc - Xs @ beta + Xs[:, j] * beta[j]
            rho = float(Xs[:, j] @ r)
            new = np.sign(rho) * max(abs(rho) - alpha * n, 0.0) / col_sq[j]
            max_change = max(max_change, abs(new - beta[j]))
            beta[j] = new
        if max_change < tol:
            break
    raw = beta / sd
    intercept = float(y.mean() - raw @ mu)
    return np.r_[intercept, raw]


def predict(beta: np.ndarray, X: np.ndarray) -> np.ndarray:
    return beta[0] + X @ beta[1:]


def oos_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> Dict[str, float]:
    ss_res = float(((y_true - y_pred) ** 2).sum())
    ss_tot = float(((y_true - y_true.mean()) ** 2).sum())
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else np.nan
    mae = float(np.mean(np.abs(y_true - y_pred)))
    corr = float(np.corrcoef(y_true, y_pred)[0, 1]) if len(y_true) > 2 else np.nan
    return {"oos_r2": r2, "mae": mae, "corr": corr, "n": len(y_true)}


# ---------------------------------------------------------------------------
# 分析层
# ---------------------------------------------------------------------------
@dataclass
class Config:
    target: str
    peers: List[str]
    indices: List[str]
    start: str
    end: str
    train_end: str
    window: int
    model: str
    alpha: float
    output_dir: Path
    html: bool = False
    no_csv: bool = False


def correlation_tables(ret: pd.DataFrame, target: str, peers: List[str],
                       indices: List[str]) -> Dict[str, pd.DataFrame]:
    cols = [target] + [display_name(c) for c in peers] + [display_name(c) for c in indices]
    cols = [c for c in cols if c in ret.columns]
    out = {"full": ret[cols].corr()}
    for label, start in [("ytd", "2026-01-01"), ("last3m", None), ("last1m", None)]:
        if label == "last3m":
            sub = ret.tail(63)
        elif label == "last1m":
            sub = ret.tail(21)
        else:
            sub = ret[ret.index >= pd.Timestamp(start)]
        out[label] = sub[cols].corr()
    return out


def lead_lag(ret: pd.DataFrame, target: str, peer: str, max_lag: int = 5) -> pd.DataFrame:
    rows = []
    for k in range(-max_lag, max_lag + 1):
        # corr(target_t, peer_{t-k})
        c = ret[target].corr(ret[peer].shift(k))
        rows.append({"lag": k, "corr": float(c) if pd.notna(c) else np.nan})
    return pd.DataFrame(rows)


def rolling_corr(ret: pd.DataFrame, target: str, peer: str, window: int) -> pd.Series:
    return ret[target].rolling(window).corr(ret[peer]).dropna()


def factor_names(peers: List[str], indices: List[str]) -> List[str]:
    return [display_name(c) for c in peers] + [display_name(c) for c in indices]


def fit_model(cfg: Config, ret: pd.DataFrame) -> Dict[str, object]:
    target = display_name(cfg.target)
    fnames = factor_names(cfg.peers, cfg.indices)
    fnames = [f for f in fnames if f in ret.columns]
    X = ret[fnames].values
    y = ret[target].values

    if cfg.model == "ols":
        res = ols(y, X)
        beta = res["beta"]
        se, t, p = res["se"], res["t"], res["p"]
    elif cfg.model == "ridge":
        beta = ridge_fit(y, X, cfg.alpha)
        se = np.full(len(beta), np.nan)
        t = np.full(len(beta), np.nan)
        p = np.full(len(beta), np.nan)
        res = {"r2": np.nan, "adj_r2": np.nan, "n": len(y), "k": len(beta)}
    elif cfg.model == "lasso":
        beta = lasso_fit(y, X, cfg.alpha)
        se = np.full(len(beta), np.nan)
        t = np.full(len(beta), np.nan)
        p = np.full(len(beta), np.nan)
        res = {"r2": np.nan, "adj_r2": np.nan, "n": len(y), "k": len(beta)}
    else:
        raise ValueError(f"未知模型: {cfg.model}")

    coef = pd.DataFrame({
        "factor": ["const"] + fnames,
        "beta": beta,
        "se": se,
        "t": t,
        "p": p,
    })

    # 样本外：训练集/测试集
    train = ret[ret.index <= pd.Timestamp(cfg.train_end)]
    test = ret[ret.index > pd.Timestamp(cfg.train_end)]
    oos = {}
    if len(train) > 60 and len(test) > 10:
        Xtr, ytr = train[fnames].values, train[target].values
        Xte, yte = test[fnames].values, test[target].values
        if cfg.model == "ols":
            btr = ols(ytr, Xtr)["beta"]
        elif cfg.model == "ridge":
            btr = ridge_fit(ytr, Xtr, cfg.alpha)
        else:
            btr = lasso_fit(ytr, Xtr, cfg.alpha)
        pred = predict(btr, Xte)
        oos = oos_metrics(yte, pred)
        oos["train_n"] = len(ytr)
        oos["test_n"] = len(yte)
        oos["pred"] = pred
        oos["y_true"] = yte
        oos["test_index"] = test.index

    # 全样本拟合 R²（OLS）
    if cfg.model == "ols":
        r2, adj = res["r2"], res["adj_r2"]
    else:
        pred_full = predict(beta, X)
        m = oos_metrics(y, pred_full)
        r2, adj = m["oos_r2"], np.nan

    return {
        "target": target,
        "fnames": fnames,
        "coef": coef,
        "r2": r2,
        "adj_r2": adj,
        "n": len(y),
        "vif": vif_table(X, fnames),
        "oos": oos,
        "beta_full": beta,
        "X": X,
        "y": y,
    }


# ---------------------------------------------------------------------------
# 报告层
# ---------------------------------------------------------------------------
def fmt_pct(x: float) -> str:
    return f"{x * 100:.2f}%" if pd.notna(x) else "—"


def svg_line_chart(panel: pd.DataFrame, target: str, peers: Sequence[str],
                   width: int = 900, height: int = 360) -> str:
    """简易累计收益 SVG（不依赖 matplotlib）。"""
    cols = [target] + [c for c in peers if c in panel.columns]
    cols = cols[:4]
    ret = np.log(panel[cols] / panel[cols].shift(1)).dropna()
    cum = np.exp(ret.cumsum())
    if cum.empty:
        return "<p>无数据</p>"
    pad_l, pad_r, pad_t, pad_b = 60, 20, 20, 30
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    x = np.linspace(0, w, len(cum))
    ymin, ymax = float(cum.min().min()), float(cum.max().max())
    if ymax <= ymin:
        ymax = ymin + 1e-6

    def ypix(v: float) -> float:
        return pad_t + h - (v - ymin) / (ymax - ymin) * h

    colors = ["#d62728", "#1f77b4", "#2ca02c", "#9467bd"]
    parts = [f'<svg viewBox="0 0 {width} {height}" width="100%" height="auto" '
             f'xmlns="http://www.w3.org/2000/svg">']
    # 网格
    for i in range(5):
        yy = pad_t + h * i / 4
        parts.append(f'<line x1="{pad_l}" y1="{yy}" x2="{pad_l+w}" y2="{yy}" '
                     f'stroke="#eee" stroke-width="1"/>')
    # 折线
    for idx, c in enumerate(cols):
        pts = " ".join(f"{pad_l+xx:.1f},{ypix(v):.1f}" for xx, v in zip(x, cum[c].values))
        parts.append(f'<polyline points="{pts}" fill="none" stroke="{colors[idx % len(colors)]}" '
                     f'stroke-width="2"/>')
    # 图例
    for idx, c in enumerate(cols):
        lx = pad_l + 10 + idx * 160
        parts.append(f'<rect x="{lx}" y="{height-18}" width="10" height="10" fill="{colors[idx % len(colors)]}"/>')
        parts.append(f'<text x="{lx+15}" y="{height-8}" font-size="12" fill="#333">{c}</text>')
    parts.append("</svg>")
    return "".join(parts)


def build_html(cfg: Config, panel: pd.DataFrame, ret: pd.DataFrame,
               corr: Dict[str, pd.DataFrame], model: Dict[str, object],
               leadlag: Dict[str, pd.DataFrame], rolling: Dict[str, pd.Series]) -> str:
    target = display_name(cfg.target)
    peers = [display_name(c) for c in cfg.peers]
    coef = model["coef"]
    oos = model["oos"]

    def table(df: pd.DataFrame) -> str:
        return df.to_html(classes="table", float_format=lambda v: f"{v:.4f}", border=0)

    coef_html = coef.copy()
    coef_html["beta"] = coef_html["beta"].map(lambda v: f"{v:.4f}")
    coef_html["se"] = coef_html["se"].map(lambda v: f"{v:.4f}" if pd.notna(v) else "—")
    coef_html["t"] = coef_html["t"].map(lambda v: f"{v:.2f}" if pd.notna(v) else "—")
    coef_html["p"] = coef_html["p"].map(lambda v: f"{v:.3f}" if pd.notna(v) else "—")

    oos_html = "".join(
        f"<li>{k}: {v:.4f}</li>" for k, v in oos.items()
        if k in ("oos_r2", "mae", "corr", "train_n", "test_n")
    )
    leadlag_html = "".join(
        f"<h4>{peer}</h4>" + table(leadlag[peer]) for peer in leadlag
    )
    rolling_html = "".join(
        f"<tr><td>{peer}</td><td>{s.iloc[-1]:.3f}</td><td>{s.min():.3f}</td><td>{s.max():.3f}</td></tr>"
        for peer, s in rolling.items() if len(s)
    )
    corr_html = "".join(f"<h3>{k}</h3>" + table(v) for k, v in corr.items())

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>{target} 多因子归因报告</title>
<style>
body {{ font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
       max-width: 1100px; margin: 32px auto; padding: 0 20px; color: #222; line-height: 1.6; }}
h1 {{ font-size: 26px; }} h2 {{ border-bottom: 2px solid #eee; padding-bottom: 6px; margin-top: 32px; }}
.table {{ border-collapse: collapse; width: 100%; font-size: 13px; margin: 10px 0; }}
.table th, .table td {{ border: 1px solid #ddd; padding: 6px 8px; text-align: right; }}
.table th {{ background: #f6f6f6; }} .table td:first-child, .table th:first-child {{ text-align: left; }}
.note {{ color: #666; font-size: 12px; }}
code {{ background: #f4f4f4; padding: 2px 5px; border-radius: 3px; }}
</style></head><body>
<h1>{target} 多因子归因 / 拟合报告</h1>
<p class="note">区间：{cfg.start} ~ {cfg.end}；样本：{len(ret)} 个交易日；
模型：{cfg.model.upper()}；因子：{', '.join(model['fnames'])}。</p>
<p><b>拟合方程：</b><code>r_{target} = {coef.iloc[0]['beta']:.4f} + Σ β_i · r_factor_i + ε</code></p>
<p><b>全样本 R²：</b>{model['r2']:.4f}；<b>调整 R²：</b>{model['adj_r2']:.4f}；
<b>样本外：</b>{oos.get('oos_r2', float('nan')):.4f}（MAE {oos.get('mae', float('nan'))*100:.2f}%/日）。</p>
<h2>1. 系数与显著性</h2>
{table(coef_html)}
<p class="note">OLS 的 t/p 值基于正态近似；Ridge/Lasso 不输出 t 值。p&lt;0.05 视为显著。</p>
<h2>2. 相关性</h2>
{corr_html}
<h2>3. 领先滞后（{target}_t vs peer_{{t-k}}）</h2>
{leadlag_html}
<p class="note">k&gt;0 表示 peer 领先；k&lt;0 表示 target 领先；k=0 为同日。</p>
<h2>4. 滚动相关（窗口 {cfg.window} 日）</h2>
<table class="table"><tr><th>因子</th><th>最新</th><th>最小</th><th>最大</th></tr>{rolling_html}</table>
<h2>5. 累计收益</h2>
{svg_line_chart(panel, target, peers)}
<h2>6. VIF（共线性）</h2>
{table(model['vif'])}
<h2>7. 样本外</h2>
<ul>{oos_html}</ul>
<p class="note">数据来源：TradingAgents-AShare / 腾讯 K 线；本报告仅为统计归因，不构成投资建议。</p>
</body></html>"""


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args() -> Config:
    p = argparse.ArgumentParser(description="多因子归因/拟合应用（纯 numpy 实现）")
    p.add_argument("--target", default="603019", help="目标股票代码，默认 603019 中科曙光")
    p.add_argument("--peers", default="688041,688256,300308",
                   help="peer 因子，逗号分隔，默认 688041,688256,300308")
    p.add_argument("--indices", default="sh000300,sh000688",
                   help="指数因子，逗号分隔，默认 沪深300,科创50")
    p.add_argument("--start", default="2023-12-01", help="开始日期 YYYY-MM-DD")
    p.add_argument("--end", default="2026-11-06", help="结束日期 YYYY-MM-DD")
    p.add_argument("--train-end", default="2026-06-30", help="训练集截止日")
    p.add_argument("--window", type=int, default=60, help="滚动相关窗口")
    p.add_argument("--model", choices=["ols", "ridge", "lasso"], default="ols")
    p.add_argument("--alpha", type=float, default=1.0, help="Ridge/Lasso 正则强度")
    p.add_argument("--output-dir", default="reports/factor_model")
    p.add_argument("--html", action="store_true", help="生成 HTML 报告")
    p.add_argument("--no-csv", action="store_true", help="不输出 CSV")
    a = p.parse_args()
    peers = [x.strip() for x in a.peers.split(",") if x.strip()]
    indices = [x.strip() for x in a.indices.split(",") if x.strip()]
    return Config(
        target=a.target, peers=peers, indices=indices, start=a.start, end=a.end,
        train_end=a.train_end, window=a.window, model=a.model, alpha=a.alpha,
        output_dir=Path(a.output_dir), html=a.html, no_csv=a.no_csv,
    )


def main() -> None:
    cfg = parse_args()
    codes = [cfg.target] + cfg.peers + cfg.indices
    print(f"[1/4] 拉取数据：{', '.join(display_name(c) for c in codes)}")
    panel = build_panel(codes, cfg.start, cfg.end)
    ret = log_returns(panel)
    print(f"      对齐后 {len(panel)} 个交易日：{panel.index.min().date()} ~ {panel.index.max().date()}")

    print("[2/4] 计算相关性与模型")
    corr = correlation_tables(ret, display_name(cfg.target), cfg.peers, cfg.indices)
    model = fit_model(cfg, ret)
    leadlag = {display_name(c): lead_lag(ret, display_name(cfg.target), display_name(c))
               for c in cfg.peers if display_name(c) in ret.columns}
    rolling = {display_name(c): rolling_corr(ret, display_name(cfg.target), display_name(c), cfg.window)
               for c in cfg.peers if display_name(c) in ret.columns}

    print("\n=== 全样本相关性 ===")
    print(corr["full"].round(3).to_string())
    print("\n=== 系数 ===")
    print(model["coef"].to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    print(f"\nR²={model['r2']:.4f}  adjR²={model['adj_r2']:.4f}  n={model['n']}")
    if model["oos"]:
        o = model["oos"]
        print(f"样本外：R²={o['oos_r2']:.4f}  MAE={o['mae']*100:.2f}%/日  corr={o['corr']:.3f}  "
              f"train={o['train_n']}  test={o['test_n']}")
    print("\n=== VIF ===")
    print(model["vif"].to_string(index=False, float_format=lambda v: f"{v:.2f}"))
    print("\n=== 领先滞后（目标_t vs peer_{t-k}） ===")
    for peer, df in leadlag.items():
        print(f"-- {peer} --")
        print(df.to_string(index=False, float_format=lambda v: f"{v:.3f}"))

    print("[3/4] 输出文件")
    cfg.output_dir.mkdir(parents=True, exist_ok=True)
    if not cfg.no_csv:
        model["coef"].to_csv(cfg.output_dir / "coefficients.csv", index=False)
        corr["full"].to_csv(cfg.output_dir / "correlation_full.csv")
        model["vif"].to_csv(cfg.output_dir / "vif.csv", index=False)
        for peer, df in leadlag.items():
            df.to_csv(cfg.output_dir / f"leadlag_{peer}.csv", index=False)
        for peer, s in rolling.items():
            s.to_csv(cfg.output_dir / f"rolling_corr_{peer}.csv")
        if model["oos"]:
            pd.DataFrame({
                "y_true": model["oos"]["y_true"],
                "y_pred": model["oos"]["pred"],
            }, index=model["oos"]["test_index"]).to_csv(cfg.output_dir / "oos_predictions.csv")
        print(f"      CSV -> {cfg.output_dir}")

    if cfg.html:
        html = build_html(cfg, panel, ret, corr, model, leadlag, rolling)
        fp = cfg.output_dir / "report.html"
        fp.write_text(html, encoding="utf-8")
        print(f"      HTML -> {fp}")

    print("[4/4] 完成")


if __name__ == "__main__":
    main()
