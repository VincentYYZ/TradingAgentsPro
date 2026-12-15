import { useEffect, useState } from 'react'
import { AlertCircle, ArrowRight, Database, Download, Layers3, Loader2, Network, RefreshCw, ShieldCheck } from 'lucide-react'
import { api } from '@/services/api'
import type { ForecastDashboard, ForecastExperiment } from '@/types/forecast'
import { number } from '@/utils/forecast'
import ForecastPipeline from '@/components/ForecastPipeline'
import ForecastReplay from '@/components/ForecastReplay'
import { PredictionChart } from '@/components/ForecastCharts'
import { BacktestResults, ForecastAudit, PredictionTable } from '@/components/ForecastResults'
import './Forecast.css'

const TABS = [
    { id: 'overview', label: '预测总览' },
    { id: 'replay', label: '历史节点回放' },
    { id: 'evaluation', label: '滚动验证' },
    { id: 'audit', label: '数据与审计' },
] as const

export default function Forecast() {
    const [data, setData] = useState<ForecastDashboard | null>(null)
    const [experiments, setExperiments] = useState<ForecastExperiment[]>([])
    const [experiment, setExperiment] = useState('')
    const [symbol, setSymbol] = useState('')
    const [split, setSplit] = useState<'test' | 'validation'>('test')
    const [tab, setTab] = useState<(typeof TABS)[number]['id']>('overview')
    const [refresh, setRefresh] = useState(0)
    const [loading, setLoading] = useState(true)
    const [error, setError] = useState('')

    useEffect(() => {
        const controller = new AbortController()
        async function load() {
            setLoading(true)
            setError('')
            try {
                const [catalog, dashboard] = await Promise.all([
                    api.getForecastExperiments(controller.signal),
                    api.getForecastDashboard({ experiment: experiment || undefined, symbol: symbol || undefined, split }, controller.signal),
                ])
                if (controller.signal.aborted) return
                if (!dashboard?.experiment || !Array.isArray(catalog?.experiments)) {
                    throw new Error('预测 API 尚未加载。新增路由需要后端重启；请使用已更新的服务地址。')
                }
                setExperiments(catalog.experiments.filter(item => item.kind === 'backtest'))
                setData(dashboard)
            } catch (reason) {
                if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '读取实验失败')
            } finally {
                if (!controller.signal.aborted) setLoading(false)
            }
        }
        void load()
        return () => controller.abort()
    }, [experiment, symbol, split, refresh])

    const download = () => {
        if (!data) return
        const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json;charset=utf-8' }))
        const link = document.createElement('a')
        link.href = url
        link.download = `forecast_${data.experiment.id}_${data.selected_symbol}_${data.split}.json`
        link.click()
        setTimeout(() => URL.revokeObjectURL(url), 1000)
    }
    const metrics = data?.summary.metrics.test
    const belowBaseline = metrics?.ensemble && metrics?.zero
        ? metrics.ensemble.rmse_log_return < metrics.zero.rmse_log_return : null
    const observedBars = data?.symbols.reduce((sum, stock) => sum + stock.observed_bars, 0)

    return (
        <div className="forecast-workbench">
            <header className="forecast-hero">
                <div className="forecast-hero-copy">
                    <span className="forecast-eyebrow"><Network size={14} />FORECAST / RESEARCH WORKBENCH</span>
                    <h1>多模型预测工作台<span>从数据到判断，每一步都可追溯。</span></h1>
                    <p>Kronos-base + Chronos-2 + LightGBM<span className="forecast-hero-divider">/</span>零样本推理 · 监督学习 · 集成对照</p>
                </div>
                <div className="forecast-header-actions">
                    <span className="forecast-readonly"><i />只读本地实验</span>
                    <div>
                        <button type="button" className="forecast-button" onClick={() => setRefresh(value => value + 1)} disabled={loading}>
                            {loading ? <Loader2 size={15} className="animate-spin" /> : <RefreshCw size={15} />}刷新结果
                        </button>
                        <button type="button" className="forecast-button is-primary" onClick={download} disabled={!data || loading || !!error}><Download size={15} />导出实验 JSON</button>
                    </div>
                </div>
            </header>

            <div className="forecast-toolbar">
                <label className="forecast-select-label">滚动实验
                    <select aria-label="选择滚动实验" value={experiment || data?.experiment.id || ''} disabled={loading} onChange={event => { setExperiment(event.target.value); setSymbol('') }}>
                        {!experiments.length && <option value="">等待本地实验</option>}
                        {experiments.map(item => <option key={item.id} value={item.id}>{item.id}</option>)}
                    </select>
                </label>
                <div className="forecast-symbol-tabs" aria-label="研究股票">
                    {data?.symbols.map(stock => (
                        <button type="button" key={stock.symbol} disabled={loading} aria-pressed={data.selected_symbol === stock.symbol} className={data.selected_symbol === stock.symbol ? 'is-active' : ''} onClick={() => setSymbol(stock.symbol)}>
                            {stock.name}<small>{stock.symbol.slice(2)}</small>
                        </button>
                    ))}
                </div>
                <span className="forecast-toolbar-caption">{tab === 'replay' ? '历史节点与目标日期见回放区' : data?.latest ? <>最新预测 {data.latest.origin}<ArrowRight size={12} />{data.latest.target_date}</> : '实验快照 · 非实时行情'}</span>
            </div>

            {error && <div className="forecast-error" role="alert"><AlertCircle size={24} /><div><h2>暂时无法读取预测实验</h2><p>{error}</p><p>刷新只读取本地文件，不会重新训练模型或抓取行情。</p></div><button type="button" className="forecast-button" onClick={() => setRefresh(value => value + 1)}>重新读取</button></div>}
            {!data && loading && <div className="forecast-loading" role="status"><Loader2 size={28} className="animate-spin" /><strong>正在读取本地实验快照</strong><span>加载预测、验证指标与数据审计信息</span></div>}

            {data && !error && (
                <div className={`forecast-content ${loading ? 'is-loading' : ''}`} aria-busy={loading}>
                    {loading && <div className="forecast-refresh-status" role="status"><Loader2 size={13} className="animate-spin" />正在切换实验数据…</div>}
                    <div className="forecast-kpi-grid">
                        <div className="forecast-kpi"><span><Database size={15} />标准化历史日线</span><strong>{number(observedBars, 0)}<small>条</small></strong><p>{data.symbols.length} 只科技股 · 前复权 · 保留停牌缺口</p></div>
                        <div className="forecast-kpi"><span><Layers3 size={15} />输入与预测窗口</span><strong>{data.summary.dataset.context}<ArrowRight size={19} />{data.summary.dataset.horizon}<small>交易日</small></strong><p>{data.summary.dataset.feature_count} 个因果特征 · 不做基础模型微调</p></div>
                        <div className="forecast-kpi"><span><Network size={15} />独立预测模型</span><strong>{data.summary.config.models.length}<small>个模型 / 1 个融合输出</small></strong><p>EXAONE Finance 预留对照，尚未接入</p></div>
                        <div className="forecast-kpi is-caution"><span><ShieldCheck size={15} />测试集融合 RMSE</span><strong>{number(metrics?.ensemble?.rmse_log_return, 4)}</strong><p>{belowBaseline === null ? '暂无可比测试指标' : belowBaseline ? '低于零收益参照，仍待更多数据验证' : `未超越零收益参照 ${number(metrics?.zero?.rmse_log_return, 4)}`}</p></div>
                    </div>

                    <ForecastPipeline data={data} />

                    <div className="forecast-view-tabs" role="tablist" aria-label="预测看板视图">
                        {TABS.map(item => <button key={item.id} type="button" role="tab" aria-selected={tab === item.id} aria-controls={`forecast-view-${item.id}`} id={`forecast-tab-${item.id}`} className={tab === item.id ? 'is-active' : ''} onClick={() => setTab(item.id)}>{item.label}{item.id === 'overview' && <span>{data.summary.config.models.length} MODELS</span>}</button>)}
                        <span className="forecast-note">实验生成于 {new Date(data.summary.created_at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })}（上海）</span>
                    </div>
                    <div id={`forecast-view-${tab}`} role="tabpanel" aria-labelledby={`forecast-tab-${tab}`} className="forecast-view-stack">
                        {tab === 'overview' && <><PredictionChart data={data} /><PredictionTable data={data} /></>}
                        {tab === 'replay' && <ForecastReplay key={`${data.experiment.id}:${data.selected_symbol}`} dashboard={data} />}
                        {tab === 'evaluation' && <BacktestResults data={data} onSplit={setSplit} />}
                        {tab === 'audit' && <ForecastAudit data={data} />}
                    </div>
                    <footer className="forecast-footer"><ShieldCheck size={15} /><p>研究基线，不是买卖建议。预训练数据截止未知；当前历史评分不能证明严格未见样本。不会自动下单、重训或联网取数。</p><span>{data.experiment.id}</span></footer>
                    {data.warnings.length > 0 && <p className="forecast-note">已跳过 {data.warnings.length} 个不完整实验目录；仅展示完整快照。</p>}
                </div>
            )}
        </div>
    )
}
