#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
factor_model_service.py
=======================
把 factor_model_app 包装成一个网页服务。

启动：
  cd /home/ai/data1/Learning/TradingAgents-AShare
  .venv/bin/python -m uvicorn factor_model_service:app --app-dir scripts --host 0.0.0.0 --port 8010

打开：
  http://127.0.0.1:8010

功能：
  GET  /          参数表单
  POST /analyze   运行多因子分析，返回 HTML 报告
  GET  /healthz   健康检查
"""

from __future__ import annotations

import sys
import threading
from datetime import datetime
from html import escape
from pathlib import Path
from typing import List

from fastapi import FastAPI, Form
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

# 让 `uvicorn factor_model_service:app --app-dir scripts` 能 import 同目录模块
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from factor_model_app import (  # noqa: E402
    Config,
    build_html,
    build_panel,
    correlation_tables,
    display_name,
    fit_model,
    lead_lag,
    log_returns,
    rolling_corr,
)
from factor_search import ROOT, run_experiment  # noqa: E402
from scripts.factor_search_data import UNIVERSE  # noqa: E402
from scripts.factor_live import ASSETS, router as dashboard_router  # noqa: E402

app = FastAPI(title="多因子归因服务", version="1.0")
SEARCH_REPORTS = ROOT / "reports" / "factor_search"
SEARCH_LOCK = threading.Lock()
app.mount("/factor-search", StaticFiles(directory=SEARCH_REPORTS, check_dir=False),
          name="factor-search")
app.mount("/dashboard-assets", StaticFiles(directory=ASSETS), name="dashboard-assets")
app.include_router(dashboard_router)

DEFAULTS = {
    "target": "603019",
    "peers": "688041,688256,300308",
    "indices": "sh000300,sh000688",
    "start": "2023-12-01",
    "end": "2026-11-06",
    "train_end": "2026-06-30",
    "window": "60",
    "model": "ols",
    "alpha": "1.0",
}


def _split(s: str) -> List[str]:
    return [x.strip() for x in s.replace("，", ",").split(",") if x.strip()]


def home_page() -> str:
    d = DEFAULTS
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>多因子归因服务</title>
<style>
  :root {{ --bg:#f6f7f9; --card:#fff; --line:#e3e6ea; --text:#1f2328; --muted:#6b7280; --accent:#2563eb; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--text);
         font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif; }}
  .wrap {{ max-width:980px; margin:0 auto; padding:36px 20px 60px; }}
  h1 {{ font-size:26px; margin:0 0 6px; }}
  .sub {{ color:var(--muted); font-size:14px; margin-bottom:24px; }}
  .card {{ background:var(--card); border:1px solid var(--line); border-radius:12px;
           padding:24px; box-shadow:0 1px 2px rgba(0,0,0,.03); }}
  .grid {{ display:grid; grid-template-columns:1fr 1fr; gap:16px 20px; }}
  @media(max-width:720px) {{ .grid {{ grid-template-columns:1fr; }} }}
  label {{ display:block; font-size:13px; color:#374151; margin-bottom:6px; font-weight:600; }}
  input, select {{ width:100%; padding:9px 11px; border:1px solid #d1d5db; border-radius:8px;
                   font-size:14px; background:#fff; }}
  input:focus, select:focus {{ outline:none; border-color:var(--accent); box-shadow:0 0 0 3px rgba(37,99,235,.12); }}
  .hint {{ color:var(--muted); font-size:12px; margin-top:5px; }}
  .full {{ grid-column:1 / -1; }}
  button {{ margin-top:22px; width:100%; padding:12px 16px; border:0; border-radius:9px;
            background:var(--accent); color:#fff; font-size:15px; font-weight:700; cursor:pointer; }}
  button:hover {{ background:#1d4ed8; }}
  .note {{ margin-top:18px; color:var(--muted); font-size:12px; line-height:1.7; }}
  .badge {{ display:inline-block; background:#eef2ff; color:#3730a3; border-radius:999px;
            padding:2px 10px; font-size:12px; margin-right:6px; }}
  .row {{ display:flex; gap:10px; flex-wrap:wrap; margin-top:10px; }}
  .row a {{ color:var(--accent); font-size:13px; text-decoration:none; }}
</style></head><body>
<div class="wrap">
  <h1>多因子归因服务</h1>
  <div class="sub">用海光信息、寒武纪、中际旭创、沪深300、科创50 的日收益，解释/拟合中科曙光（或任意 A 股）的日收益。</div>
  <p style="margin-bottom:24px"><a href="/dashboard" style="color:#2563eb;font-weight:600">
    打开走势对比与实时行情看板 →</a> · 真实价格 / 同期估计 / 下一日预测 · 可刷新行情</p>

  <form class="card" method="post" action="/analyze">
    <div class="grid">
      <div>
        <label>目标股票</label>
        <input name="target" value="{d['target']}" placeholder="如 603019">
        <div class="hint">默认 603019 中科曙光</div>
      </div>
      <div>
        <label>Peer 因子（逗号分隔）</label>
        <input name="peers" value="{d['peers']}" placeholder="688041,688256,300308">
        <div class="hint">默认 海光信息、寒武纪、中际旭创</div>
      </div>
      <div>
        <label>指数因子（逗号分隔）</label>
        <input name="indices" value="{d['indices']}" placeholder="sh000300,sh000688">
        <div class="hint">默认 沪深300、科创50</div>
      </div>
      <div>
        <label>模型</label>
        <select name="model">
          <option value="ols" {"selected" if d['model']=="ols" else ""}>OLS（可看 t/p 值）</option>
          <option value="ridge" {"selected" if d['model']=="ridge" else ""}>Ridge（抗共线性）</option>
          <option value="lasso" {"selected" if d['model']=="lasso" else ""}>Lasso（自动选因子）</option>
        </select>
        <div class="hint">Ridge/Lasso 用 alpha 控制正则强度</div>
      </div>
      <div>
        <label>开始日期</label>
        <input name="start" value="{d['start']}" placeholder="YYYY-MM-DD">
      </div>
      <div>
        <label>结束日期</label>
        <input name="end" value="{d['end']}" placeholder="YYYY-MM-DD">
      </div>
      <div>
        <label>训练集截止日</label>
        <input name="train_end" value="{d['train_end']}" placeholder="YYYY-MM-DD">
        <div class="hint">之后的数据做样本外检验</div>
      </div>
      <div>
        <label>滚动相关窗口（日）</label>
        <input name="window" value="{d['window']}" placeholder="60">
      </div>
      <div>
        <label>Ridge/Lasso alpha</label>
        <input name="alpha" value="{d['alpha']}" placeholder="1.0">
      </div>
      <div class="full">
        <button type="submit">开始分析</button>
      </div>
    </div>
    <div class="note">
      <span class="badge">数据</span>腾讯 K 线（TradingAgents-AShare）
      <span class="badge">模型</span>纯 numpy 实现 OLS / Ridge / Lasso
      <span class="badge">输出</span>系数、t/p、R²、VIF、领先滞后、滚动相关、样本外
      <br>说明：这是统计归因/拟合，不是预测；不构成投资建议。
    </div>
  </form>

  <section class="card" style="margin-top:22px">
    <h2 style="margin-top:0">组合优化 · 滚动验证</h2>
    <p>扩充至 {len(UNIVERSE)} 个候选因子，测试个股/指数/行业ETF的单因子、双因子与多因子组。
      同期归因与下一日预测独立训练；按验证误差选组合，不按历史贴合程度挑赢家。</p>
    <p><a href="/optimization">打开最近一次优化报告与曲线 →</a></p>
    <form action="/optimize" method="post" onsubmit="this.querySelector('button').disabled=true;
      this.querySelector('button').textContent='正在滚动验证，请稍候…'">
      <div class="grid">
        <div><label>起始日期（需已有缓存）</label>
          <input type="date" name="start" value="{d['start']}" required></div>
        <div><label>结束日期（需已有缓存）</label>
          <input type="date" name="end" value="{d['end']}" required></div>
        <div><label>隔离留出有效交易日</label>
          <input type="number" name="holdout" value="63" min="21" max="126" required></div>
      </div>
      <button type="submit">重新搜索组合（仅本地缓存）</button>
    </form>
    <p class="note">不会发起外部网络请求，不会交易。新日期需先用 CLI 获取复权行情缓存。
      全流程通常需数十秒。旧页面的分析使用不复权数据，不能与新报告直接比较。
      尾部历史曾在前序分析中查看过，不能视为完全未见样本。</p>
  </section>

  <div class="row">
    <a href="/docs">API 文档</a>
    <a href="/healthz">健康检查</a>
  </div>
</div>
</body></html>"""


def error_page(msg: str) -> str:
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>分析失败</title><style>
body{{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;max-width:760px;margin:60px auto;padding:0 20px;color:#222}}
pre{{background:#f6f8fa;padding:16px;border-radius:8px;white-space:pre-wrap;word-break:break-word}}
a{{color:#2563eb}}</style></head><body>
<h2>分析失败</h2><pre>{escape(msg)}</pre><p><a href="/">← 返回修改参数</a></p>
</body></html>"""


def run_analysis(cfg: Config) -> str:
    codes = [cfg.target] + cfg.peers + cfg.indices
    panel = build_panel(codes, cfg.start, cfg.end)
    ret = log_returns(panel)
    target = display_name(cfg.target)

    corr = correlation_tables(ret, target, cfg.peers, cfg.indices)
    model = fit_model(cfg, ret)
    leadlag = {
        display_name(c): lead_lag(ret, target, display_name(c))
        for c in cfg.peers if display_name(c) in ret.columns
    }
    rolling = {
        display_name(c): rolling_corr(ret, target, display_name(c), cfg.window)
        for c in cfg.peers if display_name(c) in ret.columns
    }

    html = build_html(cfg, panel, ret, corr, model, leadlag, rolling)
    back = ('<p style="margin-top:28px"><a href="/" style="color:#2563eb;font-size:14px">'
            '← 返回修改参数</a></p>')
    return html.replace("</body>", back + "</body>")


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse(home_page())


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True, "service": "factor-model", "version": "1.0"}


@app.get("/optimization")
def optimization():
    reports = sorted(SEARCH_REPORTS.glob("*/report.html"),
                     key=lambda path: path.stat().st_mtime, reverse=True)
    if not reports:
        return HTMLResponse(error_page("尚未生成组合优化报告，请在首页运行搜索。"),
                            status_code=404)
    return RedirectResponse(f"/factor-search/{reports[0].parent.name}/report.html")


@app.post("/optimize")
async def optimize(start: str = Form("2023-12-01"),
                   end: str = Form("2026-11-06"), holdout: int = Form(63)):
    if not 21 <= holdout <= 126:
        return HTMLResponse(error_page("留出天数须在21到126之间。"), status_code=422)
    if not SEARCH_LOCK.acquire(blocking=False):
        return HTMLResponse(error_page("已有组合搜索正在运行，请稍后重试。"), status_code=409)
    output = SEARCH_REPORTS / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    try:
        await run_in_threadpool(run_experiment, output, start, end, holdout, True)
        return RedirectResponse(f"/factor-search/{output.name}/report.html", status_code=303)
    except (ValueError, RuntimeError, OSError) as exc:
        return HTMLResponse(error_page(f"搜索失败：{exc}"), status_code=400)
    finally:
        SEARCH_LOCK.release()


@app.post("/analyze", response_class=HTMLResponse)
async def analyze(
    target: str = Form(DEFAULTS["target"]),
    peers: str = Form(DEFAULTS["peers"]),
    indices: str = Form(DEFAULTS["indices"]),
    start: str = Form(DEFAULTS["start"]),
    end: str = Form(DEFAULTS["end"]),
    train_end: str = Form(DEFAULTS["train_end"]),
    window: int = Form(60),
    model: str = Form("ols"),
    alpha: float = Form(1.0),
) -> HTMLResponse:
    cfg = Config(
        target=target.strip(),
        peers=_split(peers),
        indices=_split(indices),
        start=start.strip(),
        end=end.strip(),
        train_end=train_end.strip(),
        window=int(window),
        model=model,
        alpha=float(alpha),
        output_dir=Path("reports/factor_model"),
        html=True,
    )
    try:
        html = await run_in_threadpool(run_analysis, cfg)
        return HTMLResponse(html)
    except Exception as exc:  # noqa: BLE001
        return HTMLResponse(error_page(f"{type(exc).__name__}: {exc}"), status_code=500)
