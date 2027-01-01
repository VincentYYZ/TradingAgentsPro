import { useState } from 'react'
import { Loader2, Sparkles } from 'lucide-react'
import { api } from '@/services/api'
import { StatusBadge } from '@/components/XuIndicators'
import type { XuScreenPlan, XuScreenResponse } from '@/types/xuPortfolioScreen'

const examples = [
    '选出电子板块最近收盘形成结构的股票',
    '选出汽车板块最近10个交易日跌幅超过5%，并且形成底部结构的股票',
]

function describe(plan: XuScreenPlan): string[] {
    const tags = [plan.industry
        ? `${plan.industry_source === 'em' ? '东财二级' : '申万一级'} · ${plan.industry}`
        : '全部持仓行业']
    tags.push(plan.start ? `${plan.start} 至 ${plan.end}`
        : `${plan.end ? `截至 ${plan.end}` : '最新缓存收盘'}${plan.sessions ? ` · 最近 ${plan.sessions} 个交易日` : ''}`)
    if (plan.structure) {
        const side = plan.side === 'bottom' ? '底部' : plan.side === 'top' ? '顶部' : '顶部或底部'
        tags.push(plan.structure === 'formed'
            ? `${plan.start || plan.sessions ? '区间内' : '指定/最新收盘日'}新形成${side}结构`
            : `截止日仍有${side}结构`)
    }
    if (plan.decline_pct != null) tags.push(`区间净跌幅 ${plan.decline_op === 'gt' ? '>' : '≥'} ${plan.decline_pct}%`)
    return tags
}

export default function XuPortfolioScreen({ tokens, onStock }: { tokens: string[]; onStock: (code: string) => void }) {
    const [prompt, setPrompt] = useState('')
    const [result, setResult] = useState<XuScreenResponse>()
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState('')
    const [scope, setScope] = useState('')
    const scopeKey = tokens.join(',')
    const current = scope === scopeKey ? result : undefined

    const search = async (plan?: XuScreenPlan) => {
        if (busy || !tokens.length || !prompt.trim()) return
        setBusy(true)
        setError('')
        setScope(scopeKey)
        if (!plan) setResult(undefined)
        try {
            setResult(plan ? await api.runXuPortfolioScreen(plan, tokens) : await api.screenXuPortfolio(prompt.trim(), tokens))
        } catch (e) {
            setError(e instanceof Error ? e.message : '筛选失败，请重试。')
        } finally {
            setBusy(false)
        }
    }
    const changePrompt = (value: string) => {
        setPrompt(value)
        setResult(undefined)
        setError('')
    }

    return <section className="card space-y-3" aria-label="持仓智能筛选">
        <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-sky-500" aria-hidden="true" />
            <h3 className="font-medium text-slate-900 dark:text-slate-100">持仓智能筛选</h3>
            <span className="text-xs text-slate-500">我的持仓 · {tokens.length} 项</span>
        </div>
        <p className="text-xs text-slate-500">用自然语言组合行业、日期、跌幅和结构。只查当前持仓，按已完成的前复权日线筛选，不修改持仓。</p>
        <form className="space-y-2" onSubmit={e => { e.preventDefault(); void search() }}>
            <textarea className="input w-full min-h-20 py-2 text-sm" aria-label="持仓筛选条件" maxLength={300}
                value={prompt} disabled={busy} onChange={e => changePrompt(e.target.value)} placeholder={examples[1]} />
            <div className="flex flex-wrap items-center gap-2">
                <button className="btn-primary h-9 px-4 text-sm" disabled={busy || !tokens.length || !prompt.trim()}>
                    {busy ? <span className="inline-flex items-center gap-1"><Loader2 className="h-4 w-4 animate-spin" /> 查询中</span> : '筛选持仓'}
                </button>
                {examples.map((example, i) => <button type="button" key={example} disabled={busy}
                    className="rounded-md border border-slate-200 px-2 py-1 text-xs text-sky-600 dark:border-slate-700 dark:text-sky-400"
                    title={example} onClick={() => changePrompt(example)}>{i ? '示例：跌幅 + 结构' : '示例：行业 + 结构'}</button>)}
                {!tokens.length && <span className="text-xs text-amber-600">请先在「我的持仓」填写股票。</span>}
            </div>
        </form>
        {error && <p role="alert" className="text-sm text-rose-600 dark:text-rose-400">{error}</p>}
        {current && <div className="space-y-3" aria-live="polite">
            <div className="space-y-2 rounded-lg bg-slate-50 p-3 text-xs dark:bg-slate-800/70">
                <p className="font-medium">{current.status === 'review' ? '请核对助手拆解的条件（尚未查询）' : '本次查询条件'} · 全部条件同时满足</p>
                <div className="flex flex-wrap gap-2">
                    {describe(current.plan).map(tag => <span key={tag} className="rounded border border-slate-200 px-2 py-1 dark:border-slate-700">{tag}</span>)}
                </div>
                {current.status === 'review' && <button className="btn-primary px-3 py-1.5 text-xs" disabled={busy}
                    onClick={() => void search(current.plan)}>确认并查询</button>}
            </div>
            {current.status === 'complete' && <>
                <p className="text-sm text-slate-600 dark:text-slate-300">
                    {current.start === current.end ? current.end : `${current.start} 至 ${current.end}`} · {current.holdings_count} 项持仓中 {current.rows.length} 只符合
                    {current.skipped.length > 0 && ` · ${current.skipped.length} 项未能核对`}
                </p>
                <p className="text-xs text-slate-500">上证日线缓存至 {current.latest_cached}，行业按当前分类。区间跌幅按首尾收盘计算，不是最大回撤；区间内形成的结构可能已纠错。</p>
                {current.rows.length > 0 ? <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs whitespace-nowrap">
                        <thead className="text-slate-500"><tr>
                            {['股票', '行业', '收盘', '当日涨跌', '区间涨跌', '底部', '顶部', 'DIF', '九转 / 趋势', '结构依据'].map(label =>
                                <th key={label} scope="col" className="px-2 py-2 font-medium">{label}</th>)}
                        </tr></thead>
                        <tbody>{current.rows.map(row => <tr key={row.code} className="border-t border-slate-100 dark:border-slate-800">
                            <td className="px-2 py-2"><button type="button" className="text-sky-600 hover:underline dark:text-sky-400" onClick={() => onStock(row.code)}>
                                {row.name} <span className="text-slate-400">{row.code}</span>
                            </button></td>
                            <td className="px-2 py-2">{row.industry || '—'}</td>
                            <td className="px-2 py-2 tabular-nums">{row.close.toFixed(2)}</td>
                            <td className="px-2 py-2 tabular-nums">{row.pct == null ? '—' : `${row.pct.toFixed(2)}%`}</td>
                            <td className="px-2 py-2 tabular-nums">{row.interval_pct == null ? '—' : `${row.interval_pct.toFixed(2)}%`}</td>
                            <td className="px-2 py-2"><StatusBadge status={row.bottom_status} /></td>
                            <td className="px-2 py-2"><StatusBadge status={row.top_status} /></td>
                            <td className="px-2 py-2 tabular-nums">{row.dif.toFixed(3)}</td>
                            <td className="px-2 py-2">{row.td_text} / {row.trend_state}</td>
                            <td className="px-2 py-2">
                                {row.evidence.length ? row.evidence.map(event => <div key={`${event.side}-${event.date}`}>
                                    {event.date || '日期未知'} {event.side === 'top' ? '顶部' : '底部'} <StatusBadge status={event.status} />
                                </div>) : '—'}
                                {row.partial_history && <span className="text-amber-600">区间部分交易日未核对</span>}
                            </td>
                        </tr>)}</tbody>
                    </table>
                </div> : <p className="text-sm text-slate-500">已核对的持仓中没有符合全部条件的股票。</p>}
                {current.skipped.length > 0 && <details className="text-xs text-amber-700 dark:text-amber-400">
                    <summary className="cursor-pointer">查看未能核对的股票</summary>
                    <ul className="mt-1 space-y-1">{current.skipped.map((item, i) =>
                        <li key={`${item.code || item.name}-${i}`}>{item.name}{item.code && item.name !== item.code ? ` (${item.code})` : ''} · {item.reason}</li>)}</ul>
                    <p className="mt-2">如缺少日线，可先在「我的持仓」运行分析，再重试筛选。</p>
                </details>}
            </>}
        </div>}
    </section>
}
