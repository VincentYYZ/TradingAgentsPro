import {
    CartesianGrid, ComposedChart, Line, LineChart, ReferenceLine,
    ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { Activity, CircleDot, MoveUpRight } from 'lucide-react'
import type { ForecastDashboard } from '@/types/forecast'
import { MODEL_META, endpointPrice, modelName, number, percent, predictionChart, returnChart, simpleReturn } from '@/utils/forecast'

export function PredictionChart({ data }: { data: ForecastDashboard }) {
    const latest = data.latest
    if (!latest) return <div className="forecast-empty forecast-panel">此回测没有匹配的独立预测。不会混用其他股票池、数据快照或权重的结果。</div>
    const ensemble = latest.records.find(record => record.model === 'ensemble')
    const chronos = latest.records.find(record => record.model === 'chronos')
    const chart = predictionChart(data)
    const low = chronos ? endpointPrice(chronos, '0.1') : null
    const median = chronos ? endpointPrice(chronos, '0.5') : null
    const high = chronos ? endpointPrice(chronos, '0.9') : null
    const name = data.symbols.find(stock => stock.symbol === data.selected_symbol)?.name
    return (
        <div className="forecast-forecast-grid">
            <section className="forecast-panel forecast-chart-panel">
                <div className="forecast-section-heading">
                    <div><span className="forecast-eyebrow">PRICE PROJECTION</span><h2>{name} · 未来 {data.summary.dataset.horizon} 日预测</h2></div>
                    <span className="forecast-badge is-neutral">前复权价格 / 元</span>
                </div>
                <div className="forecast-chart-legend">
                    <span><i style={{ background: '#94a3b8' }} />历史收盘</span>
                    {['kronos', 'chronos', 'lightgbm', 'ensemble'].filter(model => latest.records.some(row => row.model === model)).map(model =>
                        <span key={model}><i style={{ background: MODEL_META[model].color }} />{modelName(model)}{model === 'lightgbm' || model === 'ensemble' ? '终点' : ''}</span>,
                    )}
                </div>
                <div className="forecast-price-chart" role="img" aria-label={`${name}历史收盘价与模型预测价格对比`}>
                    <ResponsiveContainer width="100%" height="100%">
                        <ComposedChart data={chart} margin={{ top: 20, right: 22, left: 0, bottom: 4 }}>
                            <CartesianGrid stroke="var(--fc-line)" vertical={false} strokeDasharray="3 5" />
                            <XAxis dataKey="date" tickFormatter={date => date.slice(5)} minTickGap={35} tick={{ fill: 'var(--fc-muted)', fontSize: 11 }} axisLine={false} tickLine={false} />
                            <YAxis domain={['auto', 'auto']} width={52} tick={{ fill: 'var(--fc-muted)', fontSize: 11 }} tickFormatter={value => number(value, 0)} axisLine={false} tickLine={false} />
                            <Tooltip contentStyle={{ background: 'var(--fc-surface)', border: '1px solid var(--fc-line)', borderRadius: 10, fontSize: 12 }} formatter={(value: number, key: string) => [number(value), key === 'actual' ? '历史收盘' : modelName(key)]} />
                            <ReferenceLine x={latest.origin} stroke="var(--fc-muted)" strokeDasharray="4 4" label={{ value: '预测起点', position: 'insideTopLeft', fill: 'var(--fc-muted)', fontSize: 11 }} />
                            <Line type="linear" dataKey="actual" stroke="#94a3b8" strokeWidth={2} dot={false} isAnimationActive={false} connectNulls={false} />
                            <Line type="linear" dataKey="kronos" stroke={MODEL_META.kronos.color} strokeWidth={2.5} dot={{ r: 3, strokeWidth: 0 }} isAnimationActive={false} connectNulls={false} />
                            <Line type="linear" dataKey="chronos" stroke={MODEL_META.chronos.color} strokeWidth={2.5} dot={{ r: 3, strokeWidth: 0 }} isAnimationActive={false} connectNulls={false} />
                            <Line dataKey="lightgbm" stroke={MODEL_META.lightgbm.color} strokeWidth={0} dot={{ r: 5, fill: MODEL_META.lightgbm.color, stroke: 'var(--fc-surface)', strokeWidth: 2 }} isAnimationActive={false} />
                            <Line dataKey="ensemble" stroke={MODEL_META.ensemble.color} strokeWidth={0} dot={{ r: 6, fill: MODEL_META.ensemble.color, stroke: 'var(--fc-surface)', strokeWidth: 2 }} isAnimationActive={false} />
                        </ComposedChart>
                    </ResponsiveContainer>
                </div>
                <p className="forecast-chart-footnote">历史截至 {latest.origin}；LightGBM 与融合只显示第 {data.summary.dataset.horizon} 日终点，不构造每日路径。</p>
            </section>
            <aside className="forecast-target-panel">
                <div className="forecast-target-label"><CircleDot size={16} />融合预测终点</div>
                <span className="forecast-target-date">{latest.target_date} 收盘 · 研究预测</span>
                <div className="forecast-target-price"><small>¥</small>{number(ensemble?.predicted_price)}<MoveUpRight size={24} /></div>
                <div className={`forecast-target-return ${(ensemble?.predicted_return ?? 0) >= 0 ? 'is-up' : 'is-down'}`}>
                    {ensemble ? `${ensemble.predicted_return >= 0 ? '+' : ''}${percent(simpleReturn(ensemble.predicted_return))}` : '--'}
                    <span>相对起点收盘 {number(ensemble?.anchor_close)} 元</span>
                </div>
                <div className="forecast-risk-box">
                    <div><Activity size={14} />Chronos-2 终点风险区间<span>名义 80%</span></div>
                    <div className="forecast-risk-range"><span /><i style={{ left: low != null && median != null && high != null && high > low ? `${(median - low) / (high - low) * 100}%` : '50%' }} /></div>
                    <div className="forecast-quantiles">
                        {[['Q10', low], ['Q50', median], ['Q90', high]].map(([label, value]) => (
                            <div key={String(label)}><span>{label}</span><strong>{number(value as number | null)}</strong></div>
                        ))}
                    </div>
                </div>
                <div className="forecast-probability"><span>上涨概率</span><strong>未校准</strong></div>
                <p>分位数不等于上涨概率。这里的区间不是融合模型置信区间，也不代表最大回撤。</p>
            </aside>
        </div>
    )
}

export function BacktestChart({ data, model }: { data: ForecastDashboard; model: string }) {
    const points = returnChart(data.backtest.records, model)
    return (
        <div className="forecast-return-chart" role="img" aria-label="逐起点未来五日对数收益：实际与预测对比">
            <ResponsiveContainer width="100%" height="100%">
                <LineChart data={points} margin={{ top: 14, right: 20, left: 0, bottom: 0 }}>
                    <CartesianGrid vertical={false} stroke="var(--fc-line)" strokeDasharray="3 5" />
                    <XAxis dataKey="date" tickFormatter={date => date.slice(5)} minTickGap={35} tick={{ fill: 'var(--fc-muted)', fontSize: 11 }} axisLine={false} tickLine={false} />
                    <YAxis width={48} tick={{ fill: 'var(--fc-muted)', fontSize: 11 }} axisLine={false} tickLine={false} />
                    <ReferenceLine y={0} stroke="var(--fc-muted)" strokeDasharray="4 4" />
                    <Tooltip contentStyle={{ background: 'var(--fc-surface)', border: '1px solid var(--fc-line)', borderRadius: 10, fontSize: 12 }} formatter={(value: number, key: string) => [`${number(value)}（×100）`, key === 'actual' ? '实际对数收益' : '预测对数收益']} />
                    <Line type="linear" dataKey="actual" stroke="#94a3b8" strokeWidth={2} dot={false} isAnimationActive={false} />
                    <Line type="linear" dataKey="predicted" stroke={MODEL_META[model]?.color ?? '#3b82f6'} strokeWidth={2} dot={false} isAnimationActive={false} />
                </LineChart>
            </ResponsiveContainer>
        </div>
    )
}
