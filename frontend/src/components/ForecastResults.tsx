import { useState } from 'react'
import { AlertTriangle, ArrowRight, CheckCircle2, Fingerprint, ShieldCheck } from 'lucide-react'
import type { ForecastDashboard } from '@/types/forecast'
import { MODEL_META, endpointPrice, modelName, number, percent, simpleReturn } from '@/utils/forecast'
import { BacktestChart } from './ForecastCharts'

export function PredictionTable({ data }: { data: ForecastDashboard }) {
    if (!data.latest) return null
    return (
        <section className="forecast-panel">
            <div className="forecast-section-heading"><div><span className="forecast-eyebrow">INDEPENDENT OUTPUTS</span><h2>同一预测起点，不同模型判断</h2></div><span className="forecast-note">{data.latest.origin} <ArrowRight size={12} /> {data.latest.target_date}</span></div>
            <div className="forecast-table-scroll">
                <table className="forecast-table">
                    <thead><tr><th>模型</th><th>预测终点价格</th><th>预测区间收益</th><th>Q10 / Q90 终点价</th><th>监督训练标签截止</th><th>状态</th></tr></thead>
                    <tbody>{data.latest.records.map(record => (
                        <tr key={record.model} className={record.model === 'ensemble' ? 'is-emphasized' : ''}>
                            <td><span className="forecast-model-name"><i style={{ background: MODEL_META[record.model]?.color }} />{modelName(record.model)}</span></td>
                            <td className="forecast-numeric">¥ {number(record.predicted_price)}</td>
                            <td className={`forecast-numeric ${record.predicted_return > 0 ? 'forecast-up' : record.predicted_return < 0 ? 'forecast-down' : ''}`}>{record.predicted_return > 0 ? '+' : ''}{percent(simpleReturn(record.predicted_return))}</td>
                            <td className="forecast-numeric">{Object.keys(record.quantiles).length ? `${number(endpointPrice(record, '0.1'))} / ${number(endpointPrice(record, '0.9'))}` : '--'}</td>
                            <td>{record.train_cutoff ?? '零样本 · 上游截止未知'}</td>
                            <td>{record.warnings?.length ? <span className="forecast-warning-text"><AlertTriangle size={13} />原始 K 线告警</span> : <span className="forecast-small-status"><CheckCircle2 size={13} />已记录</span>}</td>
                        </tr>
                    ))}</tbody>
                </table>
            </div>
            <p className="forecast-chart-footnote">表中区间收益 = exp(预测对数收益) − 1；评估仍使用对数收益。所有价格均为前复权口径，不是可直接成交的报价。</p>
        </section>
    )
}

export function BacktestResults({ data, onSplit }: { data: ForecastDashboard; onSplit: (split: 'test' | 'validation') => void }) {
    const [model, setModel] = useState('ensemble')
    const metrics = data.summary.metrics[data.split] ?? {}
    const names = [...new Set([...data.summary.config.models, 'ensemble', 'ridge', 'historical_mean', 'zero'])].filter(name => metrics[name])
    const selected = names.includes(model) ? model : names[0]
    const zero = metrics.zero?.rmse_log_return
    const maxError = Math.max(...Object.values(metrics).map(value => value.rmse_log_return), 0.001)
    const stock = data.symbols.find(item => item.symbol === data.selected_symbol)
    return (
        <div className="forecast-view-stack">
            <section className="forecast-panel">
                <div className="forecast-section-heading">
                    <div><span className="forecast-eyebrow">WALK-FORWARD EVALUATION</span><h2>用相同样本，检验预测能力</h2><p>指标覆盖实验股票池全部 {data.symbols.length} 只股票，不随上方单只股票切换而变化。</p></div>
                    <div className="forecast-segment" aria-label="评价数据分区">
                        <button type="button" className={data.split === 'validation' ? 'is-active' : ''} onClick={() => onSplit('validation')}>验证集</button>
                        <button type="button" className={data.split === 'test' ? 'is-active' : ''} onClick={() => onSplit('test')}>测试集</button>
                    </div>
                </div>
                <div className="forecast-evaluation-meta"><span>{data.backtest.first_origin} — {data.backtest.last_origin}</span><span>RMSE / MAE 越低越好</span><span>5 日标签重叠，误差不相互独立</span></div>
                <div className="forecast-table-scroll">
                    <table className="forecast-table forecast-metrics-table">
                        <thead><tr><th>模型</th><th>收益 RMSE</th><th>收益 MAE</th><th>方向准确率</th><th>IC / RankIC</th><th>80% 区间覆盖率</th><th>样本数</th></tr></thead>
                        <tbody>{names.map(name => {
                            const row = metrics[name]
                            return (
                                <tr key={name} className={name === 'ensemble' ? 'is-emphasized' : ''}>
                                    <td><span className="forecast-model-name"><i style={{ background: MODEL_META[name]?.color }} />{modelName(name)}</span></td>
                                    <td><div className="forecast-metric-cell"><strong>{number(row.rmse_log_return, 5)}</strong><span style={{ width: `${row.rmse_log_return / maxError * 100}%`, background: MODEL_META[name]?.color }} /></div></td>
                                    <td className="forecast-numeric">{number(row.mae_log_return, 5)}</td>
                                    <td className="forecast-numeric">{percent(row.direction_accuracy, 1)}</td>
                                    <td className="forecast-numeric">{number(row.ic, 3)} / {number(row.rank_ic, 3)}</td>
                                    <td className="forecast-numeric">{percent(row.interval_coverage_80, 1)}</td>
                                    <td className="forecast-numeric">{row.n}</td>
                                </tr>
                            )
                        })}</tbody>
                    </table>
                </div>
                <p className="forecast-chart-footnote">误差为十进制对数收益单位；IC / RankIC 按预测起点计算横截面相关。零收益不产生方向信号，所以方向准确率为“--”。</p>
                {zero != null && metrics.ensemble && (
                    <div className="forecast-evaluation-verdict">
                        <ShieldCheck size={19} />
                        <div><strong>{metrics.ensemble.rmse_log_return < zero ? '此分区集成误差低于零收益参照，仍需进一步验证。' : '此分区集成未跑赢零收益参照，不应据此启动自动交易。'}</strong><p>验证分数可用于模型选择；测试分数用于最终检查，不能看完测试结果再反复挑权重。</p></div>
                    </div>
                )}
            </section>
            <section className="forecast-panel">
                <div className="forecast-section-heading">
                    <div><span className="forecast-eyebrow">RETURN, NOT PRICE CORRELATION</span><h2>{stock?.name} · 逐起点预测与实际收益</h2></div>
                    <label className="forecast-select-label">对比模型<select aria-label="收益对比模型" value={selected} onChange={event => setModel(event.target.value)}>{names.map(name => <option key={name} value={name}>{modelName(name)}</option>)}</select></label>
                </div>
                <div className="forecast-chart-legend"><span><i style={{ background: '#94a3b8' }} />实际收益</span><span><i style={{ background: MODEL_META[selected]?.color }} />{modelName(selected)}预测</span><span>纵轴：{data.summary.dataset.horizon} 日对数收益 × 100</span></div>
                <BacktestChart data={data} model={selected} />
                <p className="forecast-chart-footnote">{data.backtest.origin_count} 个预测起点；每个点对应其后 {data.summary.dataset.horizon} 个交易日收益。这不是策略净值，也不是在首日一次性预测整段未来。</p>
            </section>
            <section className="forecast-panel">
                <div className="forecast-section-heading"><div><span className="forecast-eyebrow">EXECUTION SCENARIO</span><h2>{stock?.name} · 扣成本情景</h2></div><span className="forecast-badge is-neutral">始终使用测试段</span></div>
                <p className="forecast-note">下一交易日开盘进入、目标日收盘退出，单只股票不重叠持仓，单边成本 {data.summary.config.cost_bps_per_side} bps。以下不是实盘可执行回测。</p>
                <div className="forecast-table-scroll"><table className="forecast-table"><thead><tr><th>模型</th><th>交易次数</th><th>净累计收益</th><th>最大回撤</th></tr></thead><tbody>
                    {names.map(name => {
                        const scenario = data.summary.execution_scenario[`${name}:${data.selected_symbol}`]
                        return scenario ? <tr key={name}><td>{modelName(name)}</td><td>{scenario.trades}</td><td>{percent(scenario.net_total_return)}</td><td>{percent(scenario.max_drawdown)}</td></tr> : null
                    })}
                </tbody></table></div>
                <p className="forecast-chart-footnote">未建模涨跌停、流动性、滑点、税费和退市；采用复权价格，尚需公司行动记账才能解释为可交易的原始价格盈亏。</p>
            </section>
        </div>
    )
}

export function ForecastAudit({ data }: { data: ForecastDashboard }) {
    const { summary } = data
    const maxBars = Math.max(...data.symbols.map(stock => stock.observed_bars))
    return (
        <div className="forecast-view-stack">
            <div className="forecast-audit-grid">
                <section className="forecast-panel">
                    <div className="forecast-section-heading"><div><span className="forecast-eyebrow">DATA COVERAGE</span><h2>每只股票，保留真实可用历史</h2></div></div>
                    {data.symbols.map(stock => <div className="forecast-stock-coverage" key={stock.symbol}>
                        <div><strong>{stock.name}</strong><code>{stock.symbol}</code><span>{stock.observed_bars.toLocaleString()} 条</span></div>
                        <div className="forecast-coverage-track"><span style={{ width: `${stock.observed_bars / maxBars * 100}%` }} /></div>
                        <p>{stock.first} <ArrowRight size={12} /> {stock.last}</p>
                    </div>)}
                    <p className="forecast-note">较晚上市的股票自然不足五年。不补造历史；停牌导致的空缺不会作为“零收益”填入。</p>
                </section>
                <section className="forecast-panel">
                    <div className="forecast-section-heading"><div><span className="forecast-eyebrow">INPUT FINGERPRINTS</span><h2>实验输入指纹</h2></div><Fingerprint size={22} /></div>
                    {(['bars', 'calendar', 'factors'] as const).map(key => {
                        const entry = summary.audit[key]
                        return entry ? <div className="forecast-fingerprint" key={key}><span>{entry.path}<small>{number(entry.bytes / 1024, 1)} KB</small></span><code>{entry.sha256}</code></div> : null
                    })}
                    <div className="forecast-inline-notice is-positive"><CheckCircle2 size={14} />行情与交易日历在读取时校验 SHA256；异常快照不会进入图表。</div>
                </section>
            </div>
            <section className="forecast-panel">
                <div className="forecast-section-heading"><div><span className="forecast-eyebrow">CAUSAL FEATURES</span><h2>本次实验的 {summary.dataset.feature_count} 个特征</h2></div><span className="forecast-badge is-neutral">{number(summary.dataset.labeled_rows, 0)} 条成熟标签</span></div>
                <div className="forecast-feature-tags is-code">{data.feature_names.map(name => <code key={name}>{name}</code>)}</div>
                {!data.feature_names.length && <p className="forecast-note">本实验未保留特征表，不能还原特征列。</p>}
            </section>
            <div className="forecast-audit-grid">
                <section className="forecast-panel">
                    <div className="forecast-section-heading"><div><span className="forecast-eyebrow">RECORDED RUNTIME</span><h2>实验环境与模型版本</h2></div><span className="forecast-badge is-neutral">{summary.device}</span></div>
                    <div className="forecast-package-grid">{Object.entries(summary.packages).map(([name, version]) => <div key={name}><span>{name}</span><code>{version ?? '未安装'}</code></div>)}</div>
                    {data.latest?.records.filter(row => summary.config.models.includes(row.model)).map(row => <details className="forecast-version" key={row.model}><summary>{modelName(row.model)} · 查看模型版本</summary><code>{row.model_version}</code></details>)}
                </section>
                <section className="forecast-panel">
                    <div className="forecast-section-heading"><div><span className="forecast-eyebrow">RESEARCH GUARDRAILS</span><h2>需要保留的边界条件</h2></div><ShieldCheck size={22} /></div>
                    <ul className="forecast-guardrails">
                        <li>基础模型的预训练数据截止未知，历史零样本评分不能证明行情未被预训练见过。</li>
                        <li>当前前复权快照不等于按历史时点还原的公司行动数据库。</li>
                        <li>仅 {data.symbols.length} 只股票，且五日标签重叠，不能把样本量当作独立观测数。</li>
                        <li>原始生成 K 线的约束异常会保留并标记，不静默修正。</li>
                        <li>EXAONE Finance、样本外堆叠、概率校准与自动交易均未启用。</li>
                    </ul>
                    <div className="forecast-quality-list">{Object.entries(summary.predictions_with_quality_warnings ?? {}).filter(([, count]) => count > 0).map(([name, count]) => <div key={name}><AlertTriangle size={14} /><span>{modelName(name)}</span><strong>{count} 条预测含质量告警</strong></div>)}</div>
                </section>
            </div>
        </div>
    )
}
