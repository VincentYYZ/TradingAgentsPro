import { useEffect, useState } from 'react'
import { AlertCircle, ArrowRight, CalendarDays, ChevronLeft, ChevronRight, Download, History, Loader2 } from 'lucide-react'
import { CartesianGrid, ComposedChart, Line, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api } from '@/services/api'
import type { ForecastDashboard, HistoricalReplay } from '@/types/forecast'
import { MODEL_META, modelName, number, percent, replayChart, simpleReturn } from '@/utils/forecast'

export default function ForecastReplay({ dashboard }: { dashboard: ForecastDashboard }) {
    const [replay, setReplay] = useState<HistoricalReplay | null>(null)
    const [origin, setOrigin] = useState('')
    const [loading, setLoading] = useState(true)
    const [error, setError] = useState('')
    const [retry, setRetry] = useState(0)
    const [historyDays, setHistoryDays] = useState(0)
    const [visible, setVisible] = useState<string[] | null>(null)

    useEffect(() => {
        const controller = new AbortController()
        async function load() {
            setLoading(true)
            setError('')
            try {
                const result = await api.getForecastReplay({
                    experiment: dashboard.experiment.id, symbol: dashboard.selected_symbol,
                    origin: origin || undefined,
                }, controller.signal)
                if (!controller.signal.aborted) {
                    if (!result?.nodes || result.mode !== 'saved_historical_replay') {
                        throw new Error('回放 API 尚未加载，请使用已更新的预览服务。')
                    }
                    setReplay(result)
                }
            } catch (reason) {
                if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '无法读取历史节点')
            } finally {
                if (!controller.signal.aborted) setLoading(false)
            }
        }
        void load()
        return () => controller.abort()
    }, [dashboard.experiment.id, dashboard.selected_symbol, origin, retry])

    const stock = dashboard.symbols.find(item => item.symbol === dashboard.selected_symbol)
    const date = origin || replay?.origin || ''
    const nodes = replay?.nodes ?? []
    const index = nodes.findIndex(node => node.origin === date)
    const shown = visible ?? replay?.records.filter(row =>
        ['kronos', 'chronos', 'lightgbm', 'ensemble'].includes(row.model) || dashboard.summary.config.models.includes(row.model),
    ).map(row => row.model) ?? []
    const focus = replay?.metrics.find(row => row.model === 'ensemble') ?? replay?.metrics[0]
    const points = replay ? replayChart(replay, historyDays) : []
    const toggle = (model: string) => setVisible(shown.includes(model) ? shown.filter(name => name !== model) : [...shown, model])
    const download = () => {
        if (!replay || error || loading) return
        const url = URL.createObjectURL(new Blob([JSON.stringify(replay, null, 2)], { type: 'application/json;charset=utf-8' }))
        const link = document.createElement('a')
        link.href = url
        link.download = `replay_${replay.experiment_id}_${replay.symbol}_${replay.origin}.json`
        link.click()
        setTimeout(() => URL.revokeObjectURL(url), 1000)
    }

    return (
        <section className="forecast-view-stack forecast-replay" aria-label="历史节点回放">
            <div className="forecast-panel">
                <div className="forecast-section-heading">
                    <div><span className="forecast-eyebrow">HISTORICAL ORIGIN REPLAY</span><h2><History size={17} />选择一个历史节点，核对后来的真实走势</h2><p>读取已保存的历史滚动预测；未来真实价格只用于评估，不作为模型输入，不会重训或改变权重。</p></div>
                    <span className="forecast-badge is-neutral">{nodes.length || '--'} 个已保存节点</span>
                </div>
                <div className="forecast-replay-controls">
                    <label className="forecast-select-label"><CalendarDays size={15} />预测日期
                        <input type="date" aria-label="历史预测日期" value={date} disabled={loading}
                            min={nodes[0]?.origin} max={nodes[nodes.length - 1]?.origin}
                            onChange={event => setOrigin(event.target.value)} />
                    </label>
                    <label className="forecast-select-label">已有节点
                        <select aria-label="已有历史节点" value={date} disabled={loading || !nodes.length} onChange={event => setOrigin(event.target.value)}>
                            {index < 0 && <option value={date}>{date || '正在读取'} · 暂无保存预测</option>}
                            {nodes.map(node => <option value={node.origin} key={node.origin}>{node.origin} · {node.split === 'test' ? '测试集' : '验证集'}</option>)}
                        </select>
                    </label>
                    <div className="forecast-replay-navigation">
                        <button type="button" className="forecast-button" aria-label="上一个历史节点" disabled={loading || index <= 0} onClick={() => setOrigin(nodes[index - 1].origin)}><ChevronLeft size={15} /></button>
                        <span>{index < 0 ? '--' : index + 1} / {nodes.length}</span>
                        <button type="button" className="forecast-button" aria-label="下一个历史节点" disabled={loading || index < 0 || index >= nodes.length - 1} onClick={() => setOrigin(nodes[index + 1].origin)}><ChevronRight size={15} /></button>
                    </div>
                    <button type="button" className="forecast-button forecast-replay-export" disabled={!replay || loading || !!error} onClick={download}><Download size={14} />导出节点 JSON</button>
                </div>
                <p className="forecast-chart-footnote">未保存预测的日期不能回放；停牌或缺失价格保留为空。按交易所日历选择后 {dashboard.summary.dataset.horizon} 个交易日，不按自然日插值。</p>
            </div>

            {loading && <div className="forecast-replay-loading" role="status"><Loader2 size={18} className="animate-spin" />正在对齐历史预测与真实行情…</div>}
            {error && <div className="forecast-error" role="alert"><AlertCircle size={22} /><div><h2>该节点暂时无法回放</h2><p>{error}</p><p>可从“已有节点”选择其他日期。不会以当前拟合的结果替代历史预测。</p></div><button type="button" className="forecast-button" onClick={() => setRetry(value => value + 1)}>重试</button></div>}
            {replay && !loading && !error && (
                <div className="forecast-view-stack forecast-replay-result" data-origin={replay.origin}>
                    <div className="forecast-kpi-grid">
                        <div className="forecast-kpi"><span>预测起点真实收盘</span><strong>{number(replay.anchor_close)}<small>元</small></strong><p>{replay.origin} · 前复权收盘价</p></div>
                        <div className="forecast-kpi"><span>第 {replay.horizon} 日真实收盘</span><strong>{number(focus?.actual_price)}<small>元</small></strong><p>{replay.target_date} · 已实现价格</p></div>
                        <div className="forecast-kpi"><span>真实 {replay.horizon} 日区间收益</span><strong>{focus?.actual_return == null ? '--' : percent(simpleReturn(focus.actual_return))}</strong><p>根据起点与终点真实收盘计算</p></div>
                        <div className="forecast-kpi is-caution"><span>{focus ? modelName(focus.model) : '模型'}终点绝对偏差</span><strong>{focus?.price_error == null ? '--' : number(Math.abs(focus.price_error))}<small>元</small></strong><p>绝对百分误差 {percent(focus?.absolute_percentage_error)}</p></div>
                    </div>
                    <div className="forecast-panel">
                        <div className="forecast-section-heading">
                            <div><span className="forecast-eyebrow">FORECAST VS. REALIZED PRICE</span><h2>{stock?.name} · {replay.origin} <ArrowRight size={14} /> {replay.target_date}</h2></div>
                            <label className="forecast-select-label">曲线范围<select aria-label="历史回放曲线范围" value={historyDays} onChange={event => setHistoryDays(Number(event.target.value))}><option value={0}>仅预测窗口</option><option value={20}>含此前 20 个交易日</option><option value={59}>含此前 59 个交易日</option></select></label>
                        </div>
                        <div className="forecast-replay-models" aria-label="切换可见模型">
                            <span className="forecast-note"><i style={{ background: 'var(--fc-text)' }} />真实收盘曲线</span>
                            {replay.records.map(row => <button type="button" key={row.model} aria-label={`显示${modelName(row.model)}`} aria-pressed={shown.includes(row.model)} className={shown.includes(row.model) ? 'is-visible' : ''} onClick={() => toggle(row.model)}><i style={{ background: MODEL_META[row.model]?.color ?? '#3b82f6' }} />{modelName(row.model)}</button>)}
                        </div>
                        <div className="forecast-replay-chart" role="img" aria-label={`${stock?.name}在${replay.origin}节点的预测价格与之后真实收盘曲线`}>
                            <ResponsiveContainer width="100%" height="100%">
                                <ComposedChart data={points} margin={{ top: 25, right: 25, left: 0, bottom: 5 }}>
                                    <CartesianGrid vertical={false} stroke="var(--fc-line)" strokeDasharray="3 5" />
                                    <XAxis dataKey="date" tickFormatter={value => value.slice(5)} minTickGap={15} tick={{ fill: 'var(--fc-muted)', fontSize: 11 }} axisLine={false} tickLine={false} />
                                    <YAxis domain={['auto', 'auto']} width={58} tickFormatter={value => number(value, 1)} tick={{ fill: 'var(--fc-muted)', fontSize: 11 }} axisLine={false} tickLine={false} />
                                    <Tooltip contentStyle={{ background: 'var(--fc-surface)', border: '1px solid var(--fc-line)', borderRadius: 8, fontSize: 12 }} formatter={(value: number, key: string) => [`¥ ${number(value)}`, key === 'actual' ? '真实收盘' : key === 'history' ? '节点前收盘' : modelName(key)]} />
                                    <ReferenceArea x1={replay.origin} x2={replay.target_date} fill="var(--fc-brand)" fillOpacity={0.035} />
                                    <ReferenceLine x={replay.origin} stroke="var(--fc-muted)" strokeDasharray="4 4" label={{ value: '预测起点', fill: 'var(--fc-muted)', fontSize: 11, position: 'insideTopRight' }} />
                                    <Line dataKey="history" stroke="#94a3b8" strokeWidth={2} dot={false} connectNulls={false} isAnimationActive={false} />
                                    <Line dataKey="actual" stroke="var(--fc-text)" strokeWidth={2.7} dot={{ r: 3, fill: 'var(--fc-text)', strokeWidth: 0 }} connectNulls={false} isAnimationActive={false} />
                                    {replay.records.filter(row => shown.includes(row.model)).map(row => <Line
                                        key={row.model} dataKey={row.model} type="linear"
                                        stroke={MODEL_META[row.model]?.color ?? '#3b82f6'} strokeWidth={row.price_path?.length ? 2 : 0}
                                        strokeDasharray="5 3" dot={{ r: row.price_path?.length ? 3 : 5, fill: MODEL_META[row.model]?.color ?? '#3b82f6', stroke: 'var(--fc-surface)', strokeWidth: 1.5 }}
                                        connectNulls={false} isAnimationActive={false}
                                    />)}
                                </ComposedChart>
                            </ResponsiveContainer>
                        </div>
                        <p className="forecast-chart-footnote">实线为真实价格、虚线为有每日输出的模型预测；仅预测终点的模型只显示圆点。真实行情可用 {replay.observed_future} / {replay.horizon} 日；{replay.split === 'test' ? '测试集' : '验证集'}节点。</p>
                    </div>
                    <div className="forecast-panel">
                        <div className="forecast-section-heading"><div><span className="forecast-eyebrow">NODE-LEVEL ERRORS</span><h2>这个历史节点，预测与真实相差多少？</h2></div><span className="forecast-badge is-neutral">价格误差单位：元</span></div>
                        <div className="forecast-table-scroll"><table className="forecast-table">
                            <thead><tr><th>模型</th><th>预测终点</th><th>真实终点</th><th>终点偏差（预测−真实）</th><th>绝对百分误差</th><th>每日路径 RMSE / MAE</th><th>监督标签截止</th></tr></thead>
                            <tbody>{replay.metrics.map(metric => {
                                const record = replay.records.find(row => row.model === metric.model)!
                                return <tr key={metric.model} className={metric.model === 'ensemble' ? 'is-emphasized' : ''}>
                                    <td><span className="forecast-model-name"><i style={{ background: MODEL_META[metric.model]?.color }} />{modelName(metric.model)}</span></td>
                                    <td>{number(metric.predicted_price)}</td><td>{number(metric.actual_price)}</td>
                                    <td>{metric.price_error != null && metric.price_error > 0 ? '+' : ''}{number(metric.price_error)}</td>
                                    <td>{percent(metric.absolute_percentage_error)}</td>
                                    <td>{metric.path_points ? `${number(metric.path_rmse)} / ${number(metric.path_mae)}（${metric.path_points} 日）` : '--（仅终点）'}</td>
                                    <td>{record.train_cutoff ?? '零样本 · 上游截止未知'}{record.warnings?.length ? ' · 原始 K 线告警' : ''}</td>
                                </tr>
                            })}</tbody>
                        </table></div>
                        <p className="forecast-chart-footnote">路径误差仅比较预测起点之后、真实价格可用的交易日，不包含共同起点，也不把仅有终点的模型扩展成每日曲线。这是价格预测回放，不是策略净值。</p>
                    </div>
                </div>
            )}
        </section>
    )
}
