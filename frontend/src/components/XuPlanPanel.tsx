import { useState, type FormEvent } from 'react'
import { ArrowUpRight, Loader2, Play } from 'lucide-react'
import { api } from '@/services/api'
import type { PlanPosition, XuPlan } from '@/types/xuPlan'

const fields = [
    ['days', '区间天数', 20, 10, 120],
    ['sector_count', '行业数', 3, 1, 6],
    ['per_sector', '行业前 N 只', 10, 1, 30],
    ['ceiling', '总仓上限 %', 100, 0, 100],
    ['stock_cap', '单股上限 %', 10, 1, 100],
    ['sector_cap', '行业上限 %', 25, 1, 100],
] as const

function positions(text: string): PlanPosition[] {
    if (!text.trim()) throw new Error('请填写全部持仓，或选择仅筛选、空仓推演。')
    const rows = text.trim().split(/\n+/).map((line, i) => {
        const [code, pct, price, entry, ...extra] = line.trim().split(/[\s,，]+/)
        const weight = Number(pct?.replace(/%$/, ''))
        const cost = Number(price)
        if (!/^(00|30|60|68)\d{4}$/.test(code) || !(weight > 0 && weight <= 100)
            || !(cost > 0 && cost <= 1000000) || extra.length
            || (entry && (!/^\d{4}-\d{2}-\d{2}$/.test(entry) || !Number.isFinite(Date.parse(entry))
                || new Date(entry).toISOString().slice(0, 10) !== entry))) {
            throw new Error(`第 ${i + 1} 行有误，格式：沪深代码 仓位百分数 成本 入场日期（可选）`)
        }
        return { code, weight, cost, entry }
    })
    if (rows.length > 100) throw new Error('每次最多分析 100 笔持仓。')
    return rows
}

const pct = (n?: number | null) => n == null ? '—' : `${Number(n.toFixed(4))}%`
const td = 'px-3 py-2.5 whitespace-nowrap text-left'
const table = 'w-full text-xs tabular-nums text-slate-600 dark:text-slate-300 [&_th]:font-medium [&_th]:text-slate-400 [&_tr]:border-b [&_tr]:border-slate-100 dark:[&_tr]:border-slate-800'

export default function XuPlanPanel({ onStock }: { onStock: (code: string) => void }) {
    const [mode, setMode] = useState('watch')
    const [input, setInput] = useState('')
    const [manual, setManual] = useState(false)
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState('')
    const [result, setResult] = useState<XuPlan | null>(null)
    const [industry, setIndustry] = useState('')
    const [showAll, setShowAll] = useState(false)

    async function run(event: FormEvent<HTMLFormElement>) {
        event.preventDefault()
        const form = new FormData(event.currentTarget)
        const num = (key: string) => Number(form.get(key))
        setError('')
        setBusy(true)
        try {
            const data = await api.getXuPlan({
                positions: mode === 'held' ? positions(input) : [], cash_only: mode === 'cash',
                days: num('days'), sector_count: num('sector_count'), per_sector: num('per_sector'),
                ceiling: num('ceiling'), stock_cap: num('stock_cap'), sector_cap: num('sector_cap'),
                report_pct: manual ? num('report_pct') : null,
            })
            setIndustry('')
            setShowAll(false)
            setResult(data)
        } catch (e) {
            setError((e as Error).message || '推演失败，请检查行情数据。')
        } finally {
            setBusy(false)
        }
    }

    const stockLink = (s: { code: string; name: string }) => (
        <button type="button" onClick={() => onStock(s.code)} className="inline-flex items-center gap-1 text-sky-600 dark:text-sky-400 hover:underline">
            {s.name} {s.name !== s.code && s.code}<ArrowUpRight size={12} />
        </button>
    )
    const rows = result?.stocks.filter(s => (!industry || s.industry === industry)
        && (showAll || (s.reasons.length && !s.veto))) ?? []
    const b = result?.budget
    return (
        <div className="space-y-4">
            <form className="card space-y-4" onSubmit={run} onChange={() => { setResult(null); setError('') }}>
                <fieldset disabled={busy} className="space-y-4 min-w-0">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                        <div>
                            <h2 className="font-medium">日线联动推演</h2>
                            <p className="text-xs text-slate-500 mt-1">上证定仓位，东财二级行业定范围，个股用前复权日线。只做收盘复核，不下单。</p>
                        </div>
                        <button className="btn-primary text-sm flex items-center gap-2" type="submit">
                            {busy ? <Loader2 className="animate-spin" size={16} /> : <Play size={16} />}
                            {busy ? '正在核对行情…' : '运行推演'}
                        </button>
                    </div>
                    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
                        {([['watch', '仅筛选'], ['cash', '空仓推演'], ['held', '填报持仓']] as const).map(([key, label]) =>
                            <label key={key} className="flex gap-1.5 items-center">
                                <input type="radio" name="mode" checked={mode === key} onChange={() => setMode(key)} />{label}
                            </label>)}
                        <label className="flex gap-1.5 items-center">
                            <input type="checkbox" checked={manual} onChange={e => setManual(e.target.checked)} />手填日报仓位替代通道基准
                        </label>
                        {manual && <label>日报仓位 <input className="input w-20" name="report_pct" type="number" required min="0" max="100" /> %</label>}
                    </div>
                    {mode === 'held' && <label className="block text-xs text-slate-500 space-y-2">
                        <span>每行：六位代码、占总资产百分数、当前可比成本、入场日期（可选），用空格分隔。请填完整仓位，现金不填，不会覆盖「我的持仓」。</span>
                        <textarea className="input w-full font-mono text-sm" rows={3} value={input}
                            onChange={e => setInput(e.target.value)} placeholder="例如：600000 8.5 12.30 2026-11-25" />
                    </label>}
                    <div className="grid grid-cols-2 sm:grid-cols-3 xl:grid-cols-6 gap-3">
                        {fields.map(([key, label, initial, min, max]) => (
                            <label key={key} className="text-xs text-slate-500">{label}
                                <input name={key} type="number" className="input mt-1 w-full" defaultValue={initial} min={min} max={max} required />
                            </label>
                        ))}
                    </div>
                </fieldset>
                <details className="text-xs text-slate-500 leading-6">
                    <summary className="cursor-pointer">筛选与风控口径 · 数值阈值是模型参数，不是老师实盘指令</summary>
                    <p>短线绿：优先区间跌幅大的行业，观察底部结构和缩量超跌（从区间收盘高点回落至少 15%、净跌幅占路径至少 45%、5/20 均量比低于 1）。单独超跌或钝化加 9 仅观察，转折或短线翻红才触发。</p>
                    <p>短线红：优先区间涨幅大的行业，检查上涨后的 20 日横盘突破（振幅不超 10%）、突破前 5/10/20/30 日均线集结（间距不超 3%）及当日过趋势。大阳线实体至少 3%。</p>
                    <p>按行业市值前 N 只筛选。新信号依行业与个股区间排名分配；单股、行业上限只约束新增。已有仓位先退出再按比例压缩，卖出未确认不腾出额度。</p>
                    <p>10% 止损用日内低点回看，入场日只用收盘。三倍止盈以上证入场日收盘近似，同期上证须上涨。未填日期仅看最后一日低点。不是实时监控，需另核重大利空、分时结构和成交条件。</p>
                </details>
            </form>
            {error && <p role="alert" className="text-sm text-rose-500">{error}</p>}
            {result && b && <>
                <section className="card space-y-3">
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                        <h3 className="font-medium">上证 {result.market.close} · {result.market.trend} · {result.strong ? '强势筛选' : '弱势筛选'}（短线模型）</h3>
                        <span className="text-xs text-slate-500">{result.start} 至 {result.asof} 收盘</span>
                    </div>
                    <div className="grid grid-cols-2 sm:grid-cols-3 xl:grid-cols-6 gap-3 tabular-nums">
                        {([['通道基准', result.market.baseline], [result.market.report_pct == null ? '有效总仓上限' : '日报约束后上限', b.cap],
                            ['已持有', b.held], ['超出上限', b.held == null ? null : b.excess], ['可新增额度', b.held == null ? null : b.budget],
                            ['本次模拟新增', b.held == null ? null : b.added]] as const).map(([label, value]) =>
                            <div key={label}><div className="text-xs text-slate-500">{label}</div><strong className="text-xl">{pct(value)}</strong></div>)}
                    </div>
                    <div className="text-xs text-slate-500">底部：{result.market.bottom} / 顶部：{result.market.top}</div>
                    {result.market.report_pct != null && <p className="text-xs text-amber-600">使用手填日报 {pct(result.market.report_pct)}，并非系统识别或自动核实。</p>}
                    {b.pause && <p className="text-sm text-amber-600">{b.pause}。{b.blocked > 0 && `不可确认卖出的部分仍超出 ${pct(b.blocked)}。`}</p>}
                    {result.warning && result.warning !== b.pause && <p className="text-xs text-amber-600">{result.warning}</p>}
                </section>
                {result.holdings.length > 0 && <section className="card space-y-3">
                    <h3 className="font-medium">持仓复核 · 止损与止盈</h3>
                    <div className="overflow-x-auto">
                        <table className={table}>
                            <thead><tr>{['股票', '持仓 → 模拟目标', '成本 / 收盘', '止损线', '个股 / 同期上证', '核对事项'].map(t => <th key={t} className={td}>{t}</th>)}</tr></thead>
                            <tbody>{result.holdings.map(h => <tr key={h.code}>
                                <td className={td}>{stockLink(h)}</td>
                                <td className={td}>{pct(h.weight)} → {pct(h.target)}</td>
                                <td className={td}>{h.cost} / {h.close ?? '—'}</td>
                                <td className={td}>{h.stop ?? '—'}</td>
                                <td className={td}>{pct(h.gain)} / {pct(h.market_gain)}</td>
                                <td className={`min-w-52 px-3 py-2 ${h.exit || h.locked || h.target < h.weight ? 'text-amber-600' : ''}`}>{h.notes.join('；') || '未触发'}</td>
                            </tr>)}</tbody>
                        </table>
                    </div>
                </section>}
                <section className="card space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                        <h3 className="font-medium">行业与个股 · 核对 {result.stocks.length} 只</h3>
                        <label className="text-xs flex items-center gap-1.5"><input type="checkbox" checked={showAll} onChange={e => setShowAll(e.target.checked)} />显示未入选与排除项</label>
                    </div>
                    <div className="flex flex-wrap gap-2">
                        {[{ industry: '', change: 0, count: 0 }, ...result.sectors].map(s =>
                            <button key={s.industry} className={`rounded-lg text-xs px-3 py-2 ${industry === s.industry ? 'bg-rose-500/10 text-rose-500' : 'bg-slate-500/10'}`}
                                onClick={() => setIndustry(s.industry)} aria-pressed={industry === s.industry}>
                                {s.industry ? `${s.industry}  ${pct(s.change)} · ${s.count} 只` : '全部行业'}
                            </button>)}
                    </div>
                    {rows.length ? <div className="overflow-x-auto">
                        <table className={table}>
                            <thead><tr>{['股票', '行业', '收盘', '区间涨跌', '形态与触发原因', '状态', '模拟新增'].map(t => <th key={t} className={td}>{t}</th>)}</tr></thead>
                            <tbody>{rows.map(s => <tr key={s.code}>
                                <td className={td}>{stockLink(s)}</td><td className={td}>{s.industry}</td>
                                <td className={td}>{s.close}</td><td className={td}>{pct(s.change)}</td>
                                <td className="min-w-48 px-3 py-2">{s.reasons.join('；') || '未匹配当日条件'}</td>
                                <td className={td}>{s.status}</td><td className={td}>{s.add ? pct(s.add) : '—'}</td>
                            </tr>)}</tbody>
                        </table>
                    </div> : <p className="text-sm text-slate-500">当前范围内没有符合条件的股票。</p>}
                    {result.skipped.length > 0 && <details className="text-xs text-amber-600">
                        <summary className="cursor-pointer">行情缺失或交易日未对齐，跳过 {result.skipped.length} 只</summary>{result.skipped.join('、')}
                    </details>}
                </section>
            </>}
        </div>
    )
}
