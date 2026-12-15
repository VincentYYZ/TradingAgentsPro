"""HTML and Markdown reporting for validation-selected factor models."""

from __future__ import annotations

from html import escape

import numpy as np
import pandas as pd

from scripts.factor_search_data import NAMES
from scripts.factor_profiles import SUGON, Profile, get_profile


LABELS = {
    "selected": "验证集最优组合",
    "original5": "原五因子（正确重训）",
    "haiguang_only": "仅海光",
    "zero_return": "零收益 / 昨收基线",
    "historical_mean": "历史均值基线",
    "target_ar1": "曙光自身AR(1)",
}


def model_name(spec: dict) -> str:
    factors = " + ".join(NAMES.get(code, code) for code in spec["factors"])
    window = f"{spec['window']}日" if spec["window"] else "扩展窗口"
    return f"{factors}；{spec['model'].upper()} α={spec['alpha']:g}；{window}"


def chart(frame: pd.DataFrame, columns: dict, ylabel: str) -> str:
    colors = ("#111827", "#2563eb", "#d97706", "#9ca3af")
    width, height, left, top, w, h = 960, 340, 62, 26, 865, 250
    values = frame[list(columns)]
    lower, upper = float(values.min().min()), float(values.max().max())
    span = max(upper - lower, 1e-6)
    lower, upper = lower - span * 0.05, upper + span * 0.05
    pieces = [f'<svg role="img" aria-label="{escape(ylabel)}" viewBox="0 0 {width} {height}"'
              ' style="width:100%;height:auto">']
    for i in range(5):
        y = top + h * i / 4
        value = upper - (upper - lower) * i / 4
        pieces.append(f'<line x1="{left}" y1="{y}" x2="{left+w}" y2="{y}" stroke="#e5e7eb"/>'
                      f'<text x="{left-8}" y="{y+4}" text-anchor="end" font-size="11">{value:.1f}</text>')
    for i, (column, label) in enumerate(columns.items()):
        points = []
        for j, (day, value) in enumerate(frame[column].items()):
            if not np.isfinite(value):
                continue
            x = left + w * j / max(len(frame) - 1, 1)
            y = top + h * (upper - value) / (upper - lower)
            points.append(f"{x:.2f},{y:.2f}")
        pieces.append(f'<polyline fill="none" stroke="{colors[i]}" stroke-width="2" '
                      f'points="{" ".join(points)}"><title>{escape(label)}</title></polyline>'
                      f'<text x="{left+210*i}" y="328" fill="{colors[i]}" font-size="12">'
                      f'{escape(label)}</text>')
    pieces.append(f'<text x="{left}" y="298" font-size="11">{frame.index[0].date()}</text>'
                  f'<text x="{left+w}" y="298" text-anchor="end" font-size="11">'
                  f'{frame.index[-1].date()}</text></svg>')
    return "".join(pieces)


def metric_table(result: dict, profile: Profile = SUGON) -> pd.DataFrame:
    labels = {**LABELS, "original5": "原五因子（正确重训）" if profile == SUGON else "行业五因子基线",
              "peer_only": f"仅{NAMES[profile.peer]}", "target_ar1": f"{profile.name}自身AR(1)"}
    rows = []
    for name, item in result["evaluations"].items():
        m = item["metrics"]
        rows.append({
            "模型": labels[name], "R²": m["r2"],
            "相对零收益MSE改善": m["skill_vs_zero"],
            "MAE(百分点/日)": m["mae_pct"], "RMSE(百分点/日)": m["rmse_pct"],
            "方向准确率(%)": m["direction_pct"],
        })
    return pd.DataFrame(rows)


def conclusions(results: dict, profile: Profile = SUGON) -> list[str]:
    lines = []
    for mode, result in results.items():
        m = result["evaluations"]["selected"]["metrics"]
        original = result["evaluations"]["original5"]["metrics"]
        gain = 100 * (1 - m["mse"] / original["mse"])
        name = "同期归因" if mode == "nowcast" else "下一日预测"
        lines.append(
            f"{name}：{model_name(result['winner'])}。本轮留出 R²={m['r2']:.4f}，"
            f"MAE={m['mae_pct']:.3f}个百分点/日；相对五因子基线MSE改善 {gain:+.1f}%。"
        )
        if mode == "nowcast" and "haiguang_only" in result["evaluations"]:
            simple = result["evaluations"]["haiguang_only"]["metrics"]
            lines.append(
                f"同期的仅海光基线留出 R²={simple['r2']:.4f}，"
                f"MAE={simple['mae_pct']:.3f}个百分点/日。"
                "扩充因子不保证胜过简单模型；仍保留验证选出的配置，不按留出结果重选。"
            )
    m = results["forecast"]["evaluations"]["selected"]["metrics"]
    if m["skill_vs_zero"] <= 0:
        lines.append("下一日模型仍未跑赢“明天不变”的零收益基线，不能宣称具有预测优势。")
    else:
        lines.append("下一日模型在本轮留出上优于零收益基线，但单个短样本不足以证明稳定alpha。")
    lines.append(
        "“最优”仅指本次候选池和参数网格中验证误差最小，不是全局最优、因果权重或投资建议。"
    )
    return lines


def render(results: dict, audit: dict, experiment: dict) -> tuple[str, str]:
    profile = get_profile(experiment.get("target", SUGON.target))
    notes = [
        "两类任务分开训练：同期用 r(t)，下一日用 r(t-1) 训练和评估，绝不复用同期系数。",
        "所有组合使用相同有效日期；按指数交易日对齐，不填充停牌缺口；先计算收益和滞后再删缺失。",
        "前复权价格统一快照；腾讯等差前复权不是严格总回报，不能与旧不复权报告直接比较。",
        "前段训练、四段42日滚动验证；验证和留出均每21样本重训；只按验证MSE选模型，尾部不参与选择。",
        "留出期每21个有效样本重训，仅使用当时已知的标签，属于滚动一步评估，不是起点一次预测整个未来。",
        ("本轮尾部虽隔离，但前序会话已看过这些历史日期，因此并非完全未见样本；最终需未来纸面跟踪。"
         if experiment.get("prior_holdout_exposure", True) else
         "尾部数据未参与本轮配置选择，但仍为历史回测且候选池按当前关系选定；最终需未来纸面跟踪。"),
        "搜索越多，验证赢家越容易偶然胜出；未做多重检验校正，也未估计置信区间；收益不等于可交易利润。",
        "指数/ETF可能含目标及候选个股成分，存在共同暴露与共线性；beta和出现频率不等于因果贡献。",
        "当前候选池由今天的产业关系选定，有事后选股偏差；未处理历史成分变化或交易成本。",
        "未作行情跨源核验；大幅变动会列入审计而非自动删去；无自动交易。",
    ]
    summary = conclusions(results, profile)
    sections, markdown = [], [f"# {profile.name}因子组合优化实验", ""]
    markdown.extend(f"- {line}" for line in summary)
    markdown.extend(["", "## 方法与边界", *[f"- {line}" for line in notes]])
    for mode, result in results.items():
        title = "同期拟合（不是提前预测）" if mode == "nowcast" else "下一日预测（昨日因子重训）"
        rank = result["ranking"].head(15).copy()
        rank["组合"] = rank["factors"].map(
            lambda value: " + ".join(NAMES.get(c, c) for c in value.split(","))
        )
        rank["验证RMSE(百分点)"] = np.sqrt(rank["cv_mse"]) * 100
        columns = ["组合", "model", "alpha", "window", "cv_skill_vs_zero",
                   "验证RMSE(百分点)", "cv_positive_folds"]
        coefficients = result["evaluations"]["selected"]["coefficients"]
        latest = coefficients[-1]
        betas = pd.DataFrame([
            {"因子": NAMES.get(c, c), "代码": c, "最新beta": b,
             "留出重训非零次数": sum(abs(r["beta"].get(c, 0)) > 1e-8 for r in coefficients)}
            for c, b in latest["beta"].items()
        ])
        pred = result["predictions"]
        charts = chart(pred, {
            "wealth_actual_return": "真实有效日累计净值",
            "wealth_selected": "最优组合累计净值",
            "wealth_original5": "五因子基线累计净值",
            "wealth_zero_return": "零收益累计净值",
        }, "有效日累计净值")
        charts += chart(pred, {
            "actual_price": "真实前复权价",
            "one_step_price": "昨收锚定的一步估计价",
        }, "前复权价格（元）")
        table = metric_table(result, profile)
        sections.append(
            f"<section><h2>{title}</h2><p>{escape(model_name(result['winner']))}</p>"
            f"<p>有效样本 {result['sample_n']}；剔除日历行 {result['dropped_calendar_rows']}；"
            f"验证 {result['validation_start']} 至 {result['validation_end']}；"
            f"隔离留出 {result['holdout_start']} 至 {result['holdout_end']}。</p>"
            f"<h3>隔离留出检验（未据此重新选组合）</h3><div class='scroll'>"
            f"{table.to_html(index=False, border=0, float_format=lambda x: f'{x:.4f}')}</div>"
            f"<h3>曲线对比</h3>{charts}"
            "<p class='note'>累计曲线仅对共同有效样本日收益连乘，100为共同锚点；有缺失时不等于完整持有净值。"
            "一步估计价每天使用真实昨收作锚，视觉上容易贴合，不能据此认定有预测力。"
            "看收益误差和零收益基线，而非价格曲线相关。</p>"
            f"<h3>验证排行榜 · 前15名 / 共{result['trials']}种配置</h3>"
            f"<div class='scroll'>{rank[columns].to_html(index=False, border=0, float_format=lambda x: f'{x:.4f}')}</div>"
            "<p class='note'>window=0为扩展窗口；正则强度采用标准化后的平均损失口径，与旧脚本alpha不可直接比较。</p>"
            f"<h3>最后一次重训系数</h3><p>共{len(coefficients)}次重训；"
            f"训练截止 {latest['train_end']}；截距 "
            f"{latest['intercept']:.6f}（日对数收益）。</p>"
            f"{betas.to_html(index=False, border=0, float_format=lambda x: f'{x:.4f}')}"
            "<p>系数表示控制其他因子后的统计敏感度，不是“影响占比”。</p>"
            f"<p><a href='{mode}_ranking.csv'>完整验证排行榜CSV</a> · "
            f"<a href='{mode}_predictions.csv'>真实/估计曲线CSV</a></p></section>"
        )
        markdown.extend([
            "", f"## {title}", "", model_name(result["winner"]),
            f"验证：{result['validation_start']} ~ {result['validation_end']}；"
            f"留出：{result['holdout_start']} ~ {result['holdout_end']}。",
            "", "```text", table.to_string(index=False), "```",
            "", "验证前15名（按MSE排序）：", "```text",
            rank[columns].to_string(index=False), "```",
        ])
    pool = pd.DataFrame([
        {"代码": code, "名称": NAMES.get(code, code),
         "起始": item["first"], "截止": item["last"]}
        for code, item in audit["series"].items()
    ]).to_html(index=False, border=0)
    excluded = escape(json_string(audit["excluded"]))
    html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(profile.name)} · 因子组合优化</title><style>
body{{font-family:"PingFang SC","Microsoft YaHei",sans-serif;color:#1f2328;
background:#f6f7f9;margin:0;padding:24px;line-height:1.7}}
main{{max-width:1120px;margin:auto}}h1{{font-size:26px}}section,.intro{{padding:22px;
background:white;border:1px solid #e3e6ea;border-radius:12px;margin:20px 0}}
table{{border-collapse:collapse;width:100%;font-size:12px}}td,th{{border:1px solid
#e5e7eb;padding:7px;text-align:right}}th{{background:#f6f7f9}}td:first-child{{text-align:left}}
.scroll{{overflow-x:auto}}a{{color:#2563eb}}.note{{color:#666;font-size:12px}}
svg text{{font-family:inherit}}@media(max-width:600px){{body{{padding:8px}}
section,.intro{{padding:12px}}h1{{font-size:22px}}}}
</style></head><body><main>
<h1>{escape(profile.name)} · 因子组合优化</h1>
<p><a href="/">返回分析首页</a> · <a href="summary.json">实验JSON</a> ·
<a href="prices.csv">数据快照CSV</a> · <a href="summary.md">中文报告</a></p>
<div class="intro"><h2>本次结果</h2><ul>
{''.join(f'<li>{escape(line)}</li>' for line in summary)}</ul>
<p>实验ID {escape(experiment['id'])}；行情 {audit['actual_start']} 至 {audit['actual_end']}；
候选因子 {len(audit['series'])-1}；同一期数据快照，两种任务独立选模。</p></div>
{''.join(sections)}
<section><h2>验证方法与不能推导的结论</h2><ol>
{''.join(f'<li>{escape(line)}</li>' for line in notes)}</ol></section>
<section><h2>候选池与数据审计</h2>{pool}<p>剔除因子：{excluded}</p>
<p>异常大幅波动 {len(audit['large_moves_for_review'])} 条，明细见 summary.json；
原始请求URL、下载时间、SHA256与缺失情况均在JSON中保存。</p></section>
</main></body></html>"""
    return html, "\n".join(markdown) + "\n"


def json_string(value: dict) -> str:
    return str(value) if value else "无"
