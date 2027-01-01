import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
    Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { Flame, Loader2, RefreshCw } from 'lucide-react'
import { api } from '@/services/api'
import LimitUpKlineModal, { type LimitUpKlineTarget } from '@/components/LimitUpKlineModal'
import { IndicatorCells } from '@/components/XuIndicators'
import type { LimitUpIndicatorsResponse, LimitUpOverviewResponse, LimitUpRangeResponse, LimitUpStock } from '@/types'

function fmt(v: unknown, digits = 2): string {
    if (v === null || v === undefined || v === '') return '—'
    const n = Number(v)
    if (Number.isNaN(n)) return String(v)
    return n.toFixed(digits)
}

function fmtPct(v: unknown): string {
    if (v === null || v === undefined) return '—'
    const n = Number(v)
    if (Number.isNaN(n)) return '—'
    return `${n >= 0 ? '+' : ''}${n.toFixed(2)}%`
}

function fmtYi(v: unknown): string {
    if (v === null || v === undefined) return '—'
    const n = Number(v)
    if (Number.isNaN(n)) return '—'
    return `${(n / 1e8).toFixed(2)}亿`
}

function StatCard({ label, value, sub, tone = 'slate' }: { label: string; value: string; sub?: string; tone?: 'red' | 'green' | 'slate' | 'amber' | 'blue' }) {
    const color = tone === 'red' ? 'text-rose-500'
        : tone === 'green' ? 'text-emerald-500'
            : tone === 'amber' ? 'text-amber-500'
                : tone === 'blue' ? 'text-sky-500' : 'text-slate-900 dark:text-slate-100'
    return (
        <div className="card">
            <div className="text-xs text-slate-400">{label}</div>
            <div className={`text-2xl font-semibold mt-1 ${color}`}>{value}</div>
            {sub && <div className="text-[11px] text-slate-400 mt-1">{sub}</div>}
        </div>
    )
}

type TabKey = 'zt' | 'zb' | 'dt' | 'yzt'

const TABS: Array<{ key: TabKey; label: string }> = [
    { key: 'zt', label: '涨停池' },
    { key: 'zb', label: '炸板池' },
    { key: 'dt', label: '跌停池' },
    { key: 'yzt', label: '昨日涨停今日表现' },
]

const INDICATOR_HEADERS = ['指标日', '复权收盘', '底部', '顶部', '趋势', '模型基准', '九转', '路径', '观察', '5/20均量比', 'DIF', '纠错线', '级别']

function groupPoolByIndustry(pool: LimitUpStock[]) {
    const groups = new Map<string, LimitUpStock[]>()
    for (const stock of pool) {
        const industry = (stock.industry || '').trim() || '其他'
        const bucket = groups.get(industry)
        if (bucket) bucket.push(stock)
        else groups.set(industry, [stock])
    }
    return [...groups.entries()]
        .map(([industry, stocks]) => ({ industry, stocks }))
        .sort((a, b) => b.stocks.length - a.stocks.length || a.industry.localeCompare(b.industry, 'zh-Hans-CN'))
}

function RangeStockList({ title, pool, kind, onSelect }: {
    title: string
    pool: LimitUpStock[]
    kind: 'zt' | 'dt'
    onSelect: (stock: LimitUpStock) => void
}) {
    const groups = groupPoolByIndustry(pool)
    const tone = kind === 'zt' ? 'text-rose-500' : 'text-emerald-500'
    return (
        <div className="min-w-0 rounded-lg border border-slate-200/70 dark:border-slate-700/60 p-2">
            <div className={`text-xs font-medium ${tone}`}>{title}（{pool.length} 只）</div>
            {pool.length === 0 ? (
                <div className="py-3 text-xs text-slate-400">暂无</div>
            ) : (
                <div className="mt-2 space-y-2 max-h-64 overflow-y-auto pr-1">
                    {groups.map(group => (
                        <div key={group.industry}>
                            <div className="text-[11px] font-medium text-slate-500 dark:text-slate-400">
                                {group.industry}（{group.stocks.length}）
                            </div>
                            <div className="mt-1 flex flex-wrap gap-1">
                                {group.stocks.map(stock => (
                                    <button key={stock.code} type="button"
                                        className="inline-flex items-center gap-1 rounded border border-slate-200 dark:border-slate-700 px-1.5 py-0.5 text-[11px] hover:border-blue-400 hover:text-blue-500"
                                        onClick={() => onSelect(stock)}>
                                        <span className="font-medium">{stock.name}</span>
                                        <span className="font-mono text-[10px] text-slate-400">{stock.code}</span>
                                        {kind === 'zt' && !!stock.limit_days && <span className="text-rose-500">{stock.limit_days}板</span>}
                                        {kind === 'dt' && !!stock.dt_days && <span className="text-emerald-500">{stock.dt_days}板</span>}
                                    </button>
                                ))}
                            </div>
                        </div>
                    ))}
                </div>
            )}
        </div>
    )
}

export default function LimitUp() {
    const [data, setData] = useState<LimitUpOverviewResponse | null>(null)
    const [loading, setLoading] = useState(false)
    const [refreshing, setRefreshing] = useState(false)
    const [error, setError] = useState('')
    const [date, setDate] = useState('')
    const [tab, setTab] = useState<TabKey>('zt')
    const [klineTarget, setKlineTarget] = useState<LimitUpKlineTarget | null>(null)
    const [indicators, setIndicators] = useState<LimitUpIndicatorsResponse | null>(null)
    const [indicatorLoading, setIndicatorLoading] = useState(false)
    const [indicatorError, setIndicatorError] = useState('')
    const [rangeStart, setRangeStart] = useState('')
    const [rangeEnd, setRangeEnd] = useState('')
    const [rangeData, setRangeData] = useState<LimitUpRangeResponse | null>(null)
    const [rangeLoading, setRangeLoading] = useState(false)
    const [rangeError, setRangeError] = useState('')
    const [expandedDays, setExpandedDays] = useState<Set<string>>(new Set())
    const loadSequence = useRef(0)
    const rangeSequence = useRef(0)

    const load = useCallback(async (d?: string) => {
        const sequence = ++loadSequence.current
        setLoading(true); setError('')
        try {
            const res = await api.getLimitUpOverview(d)
            if (sequence !== loadSequence.current) return
            setData(res)
            if (res.date) setDate(res.date)
            if (res.error && !res.zt_pool?.length) setError(res.error)
        } catch (e) {
            if (sequence === loadSequence.current) setError(String((e as Error)?.message || e))
        } finally {
            if (sequence === loadSequence.current) setLoading(false)
        }
    }, [])

    useEffect(() => { void load() }, [load])

    useEffect(() => {
        if (!data?.dates?.length || rangeStart || rangeEnd) return
        const dates = [...data.dates].sort()
        setRangeStart(dates[Math.max(0, dates.length - 10)])
        setRangeEnd(dates[dates.length - 1])
    }, [data, rangeStart, rangeEnd])

    const loadRange = useCallback(async (start: string, end: string) => {
        if (!start || !end) return
        if (start > end) {
            setRangeError('开始日期不能晚于结束日期')
            setRangeData(null)
            return
        }
        const sequence = ++rangeSequence.current
        setRangeLoading(true); setRangeError(''); setRangeData(null)
        try {
            const res = await api.getLimitUpRange(start, end)
            if (sequence !== rangeSequence.current) return
            setRangeData(res)
            setExpandedDays(new Set(res.days.map(day => day.date)))
            if (res.error && !res.days?.length) setRangeError(res.error)
        } catch (e) {
            if (sequence === rangeSequence.current) setRangeError(String((e as Error)?.message || e))
        } finally {
            if (sequence === rangeSequence.current) setRangeLoading(false)
        }
    }, [])

    useEffect(() => {
        if (rangeStart && rangeEnd) void loadRange(rangeStart, rangeEnd)
    }, [rangeStart, rangeEnd, loadRange])

    useEffect(() => {
        let active = true
        setIndicators(null); setIndicatorError('')
        if (!data?.date || data.error) {
            setIndicatorLoading(false)
            return () => { active = false }
        }
        setIndicatorLoading(true)
        api.getLimitUpIndicators(data.date).then(result => {
            if (active && result.date === data.date) setIndicators(result)
        }).catch(e => {
            if (active) setIndicatorError(String((e as Error)?.message || e))
        }).finally(() => {
            if (active) setIndicatorLoading(false)
        })
        return () => { active = false }
    }, [data])

    const refresh = async () => {
        setRefreshing(true); setError('')
        try {
            const res = await api.refreshLimitUp(date || undefined)
            await load(res.date || date)
            if (rangeStart && rangeEnd) await loadRange(rangeStart, rangeEnd)
        } catch (e) {
            setError(String((e as Error)?.message || e))
        } finally {
            setRefreshing(false)
        }
    }

    const stats = data?.stats
    const ztCodes = useMemo(() => new Set((data?.zt_pool || []).map(s => s.code)), [data])

    const filterList = useCallback((list: LimitUpStock[] | undefined) => {
        return [...(list || [])]
    }, [])

    const ztRows = useMemo(() => {
        const rows = filterList(data?.zt_pool)
        rows.sort((a, b) => (b.limit_days || 0) - (a.limit_days || 0) || (a.first_seal || '').localeCompare(b.first_seal || ''))
        return rows
    }, [data, filterList])

    const zbRows = useMemo(() => filterList(data?.zb_pool), [data, filterList])
    const dtRows = useMemo(() => filterList(data?.dt_pool), [data, filterList])
    const yztRows = useMemo(() => {
        const rows = filterList(data?.yzt_pool)
        rows.sort((a, b) => (b.pct || 0) - (a.pct || 0))
        return rows
    }, [data, filterList])

    const history = useMemo(() => [...(data?.history || [])].sort((a, b) => a.date.localeCompare(b.date)), [data])
    const historyChart = useMemo(() => history.map(h => ({
        date: h.date.slice(5),
        涨停: h.zt_count,
        炸板: h.zb_count,
        跌停: h.dt_count,
        炸板率: h.break_rate,
    })), [history])

    const ladderChart = useMemo(() => {
        const ladder = stats?.ladder || {}
        return Object.keys(ladder)
            .map(k => ({ name: `${k}板`, count: ladder[k] }))
            .sort((a, b) => parseInt(a.name) - parseInt(b.name))
    }, [stats])

    const maxIndCount = useMemo(() => Math.max(1, ...(stats?.industry_dist || []).map(x => x.count)), [stats])

    const renderTable = () => {
        const th = 'px-2 py-2 font-medium whitespace-nowrap text-slate-500 dark:text-slate-400'
        const td = 'px-2 py-1.5 whitespace-nowrap'
        const renderIndicators = (stock: LimitUpStock) => {
            const ind = indicators && indicators.date === data?.date ? indicators.items[stock.code] : null
            return (
                <>
                    <td className={`${td} text-slate-500`}>{ind?.asof || (indicatorLoading ? '…' : '—')}</td>
                    <IndicatorCells ind={ind} loading={indicatorLoading} />
                    <td className={`${td} text-slate-400`} title={ind?.level || ''}>{ind?.level || (indicatorLoading ? '…' : '—')}</td>
                </>
            )
        }
        if (tab === 'zt') {
            return (
                <table className="w-full text-left text-xs">
                    <thead><tr className="border-b border-slate-200 dark:border-slate-700/60">
                        {['代码', '名称', '板块', '连板', '几天几板', '涨跌幅', '统计价', '封板资金', '炸板次数', '首封', '最后封板', '换手率%', '行业', ...INDICATOR_HEADERS].map(h => <th key={h} className={th}>{h}</th>)}
                    </tr></thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800/60">
                        {ztRows.length === 0 ? <tr><td colSpan={13 + INDICATOR_HEADERS.length} className="px-2 py-6 text-center text-slate-400">暂无数据</td></tr>
                            : ztRows.map(s => (
                                <tr key={s.code} className="cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/40"
                                    onClick={() => setKlineTarget({ code: s.code, name: s.name, industry: s.industry, board: s.board, pct: s.pct, limit_days: s.limit_days })}>
                                    <td className={`${td} font-mono text-slate-500`}>{s.code}</td>
                                    <td className={`${td} font-medium text-slate-700 dark:text-slate-200`}>{s.name}</td>
                                    <td className={`${td} text-slate-500`}>{s.board}</td>
                                    <td className={td}><span className="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-500 font-medium">{s.limit_days}板</span></td>
                                    <td className={`${td} text-slate-500`}>{s.zt_stat || '—'}</td>
                                    <td className={`${td} text-rose-500`}>{fmtPct(s.pct)}</td>
                                    <td className={`${td} text-slate-600 dark:text-slate-300`}>{fmt(s.price)}</td>
                                    <td className={`${td} text-amber-600 dark:text-amber-400`}>{fmtYi(s.seal_fund)}</td>
                                    <td className={`${td} text-slate-500`}>{s.break_times ?? 0}</td>
                                    <td className={`${td} text-slate-500`}>{s.first_seal || '—'}</td>
                                    <td className={`${td} text-slate-500`}>{s.last_seal || '—'}</td>
                                    <td className={`${td} text-slate-500`}>{fmt(s.turnover)}</td>
                                    <td className={`${td} text-slate-500`}>{s.industry || '—'}</td>
                                    {renderIndicators(s)}
                                </tr>
                            ))}
                    </tbody>
                </table>
            )
        }
        if (tab === 'zb') {
            return (
                <table className="w-full text-left text-xs">
                    <thead><tr className="border-b border-slate-200 dark:border-slate-700/60">
                        {['代码', '名称', '板块', '涨跌幅', '炸板次数', '首封', '振幅%', '涨速', '换手率%', '行业', ...INDICATOR_HEADERS].map(h => <th key={h} className={th}>{h}</th>)}
                    </tr></thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800/60">
                        {zbRows.length === 0 ? <tr><td colSpan={10 + INDICATOR_HEADERS.length} className="px-2 py-6 text-center text-slate-400">暂无数据</td></tr>
                            : zbRows.map(s => (
                                <tr key={s.code} className="cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/40"
                                    onClick={() => setKlineTarget({ code: s.code, name: s.name, industry: s.industry, board: s.board, pct: s.pct, limit_days: s.limit_days })}>
                                    <td className={`${td} font-mono text-slate-500`}>{s.code}</td>
                                    <td className={`${td} font-medium text-slate-700 dark:text-slate-200`}>{s.name}</td>
                                    <td className={`${td} text-slate-500`}>{s.board}</td>
                                    <td className={`${td} ${(s.pct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(s.pct)}</td>
                                    <td className={`${td} text-slate-500`}>{s.break_times ?? 0}</td>
                                    <td className={`${td} text-slate-500`}>{s.first_seal || '—'}</td>
                                    <td className={`${td} text-slate-500`}>{fmt(s.amplitude)}</td>
                                    <td className={`${td} text-slate-500`}>{fmt(s.speed)}</td>
                                    <td className={`${td} text-slate-500`}>{fmt(s.turnover)}</td>
                                    <td className={`${td} text-slate-500`}>{s.industry || '—'}</td>
                                    {renderIndicators(s)}
                                </tr>
                            ))}
                    </tbody>
                </table>
            )
        }
        if (tab === 'dt') {
            return (
                <table className="w-full text-left text-xs">
                    <thead><tr className="border-b border-slate-200 dark:border-slate-700/60">
                        {['代码', '名称', '板块', '涨跌幅', '连续跌停', '开板次数', '封单资金', '最后封板', '换手率%', '行业', ...INDICATOR_HEADERS].map(h => <th key={h} className={th}>{h}</th>)}
                    </tr></thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800/60">
                        {dtRows.length === 0 ? <tr><td colSpan={10 + INDICATOR_HEADERS.length} className="px-2 py-6 text-center text-slate-400">暂无数据</td></tr>
                            : dtRows.map(s => (
                                <tr key={s.code} className="cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/40"
                                    onClick={() => setKlineTarget({ code: s.code, name: s.name, industry: s.industry, board: s.board, pct: s.pct, limit_days: s.limit_days })}>
                                    <td className={`${td} font-mono text-slate-500`}>{s.code}</td>
                                    <td className={`${td} font-medium text-slate-700 dark:text-slate-200`}>{s.name}</td>
                                    <td className={`${td} text-slate-500`}>{s.board}</td>
                                    <td className={`${td} text-emerald-500`}>{fmtPct(s.pct)}</td>
                                    <td className={`${td} text-slate-500`}>{s.dt_days ?? 0}</td>
                                    <td className={`${td} text-slate-500`}>{s.open_times ?? 0}</td>
                                    <td className={`${td} text-slate-500`}>{fmtYi(s.seal_fund)}</td>
                                    <td className={`${td} text-slate-500`}>{s.last_seal || '—'}</td>
                                    <td className={`${td} text-slate-500`}>{fmt(s.turnover)}</td>
                                    <td className={`${td} text-slate-500`}>{s.industry || '—'}</td>
                                    {renderIndicators(s)}
                                </tr>
                            ))}
                    </tbody>
                </table>
            )
        }
        return (
            <table className="w-full text-left text-xs">
                <thead><tr className="border-b border-slate-200 dark:border-slate-700/60">
                    {['代码', '名称', '板块', '今日涨跌', '昨连板', '昨封板时间', '振幅%', '换手率%', '行业', '今日状态', ...INDICATOR_HEADERS].map(h => <th key={h} className={th}>{h}</th>)}
                </tr></thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800/60">
                    {yztRows.length === 0 ? <tr><td colSpan={10 + INDICATOR_HEADERS.length} className="px-2 py-6 text-center text-slate-400">暂无数据</td></tr>
                        : yztRows.map(s => {
                            const promoted = ztCodes.has(s.code)
                            return (
                                <tr key={s.code} className="cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/40"
                                    onClick={() => setKlineTarget({ code: s.code, name: s.name, industry: s.industry, board: s.board, pct: s.pct, limit_days: s.limit_days })}>
                                    <td className={`${td} font-mono text-slate-500`}>{s.code}</td>
                                    <td className={`${td} font-medium text-slate-700 dark:text-slate-200`}>{s.name}</td>
                                    <td className={`${td} text-slate-500`}>{s.board}</td>
                                    <td className={`${td} ${(s.pct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(s.pct)}</td>
                                    <td className={`${td} text-slate-500`}>{s.y_limit_days ?? 0}板</td>
                                    <td className={`${td} text-slate-500`}>{s.y_first_seal || '—'}</td>
                                    <td className={`${td} text-slate-500`}>{fmt(s.amplitude)}</td>
                                    <td className={`${td} text-slate-500`}>{fmt(s.turnover)}</td>
                                    <td className={`${td} text-slate-500`}>{s.industry || '—'}</td>
                                    <td className={td}>{promoted
                                        ? <span className="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-500">晋级涨停</span>
                                        : <span className="text-slate-400">未晋级</span>}</td>
                                    {renderIndicators(s)}
                                </tr>
                            )
                        })}
                </tbody>
            </table>
        )
    }

    const activeCount = tab === 'zt' ? ztRows.length : tab === 'zb' ? zbRows.length : tab === 'dt' ? dtRows.length : yztRows.length

    const rangeDays = rangeData?.days || []
    const rangeDaysDesc = [...rangeDays].reverse()
    const rangeChart = rangeDays.map(day => ({
        date: day.date.slice(5), 涨停: day.zt_count, 跌停: day.dt_count,
    }))
    const rangeTotals = useMemo(() => {
        let zt = 0
        let dt = 0
        const industryCounts = new Map<string, number>()
        for (const day of rangeDays) {
            zt += day.zt_count
            dt += day.dt_count
            for (const item of day.zt_industries || []) {
                industryCounts.set(item.industry, (industryCounts.get(item.industry) || 0) + item.count)
            }
        }
        const topIndustry = [...industryCounts.entries()]
            .map(([industry, count]) => ({ industry, count }))
            .sort((a, b) => b.count - a.count || a.industry.localeCompare(b.industry, 'zh-Hans-CN'))[0] || null
        return { zt, dt, topIndustry }
    }, [rangeDays])
    const allRangeExpanded = rangeDays.length > 0 && rangeDays.every(day => expandedDays.has(day.date))
    const toggleRangeDay = (day: string) => {
        setExpandedDays(prev => {
            const next = new Set(prev)
            if (next.has(day)) next.delete(day)
            else next.add(day)
            return next
        })
    }
    const setAllRangeExpanded = (expanded: boolean) => {
        setExpandedDays(expanded ? new Set(rangeDays.map(day => day.date)) : new Set())
    }

    return (
        <div className="space-y-6">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2">
                    <Flame className="w-5 h-5 text-rose-500" />
                    <div>
                        <h1 className="text-xl font-semibold text-slate-900 dark:text-slate-100">涨停统计</h1>
                        <div className="text-xs text-slate-400">仅统计沪深主板 · 交易日 08:00–20:00 每 10 分钟自动统计 · 涨停 / 炸板 / 跌停 / 昨日涨停表现 · 点击股票查看近一个月日线</div>
                    </div>
                </div>
                <div className="flex items-center gap-2">
                    <select className="input h-9" value={date} onChange={e => { setDate(e.target.value); void load(e.target.value) }}>
                        {(data?.dates || []).length === 0 && <option value="">暂无历史</option>}
                        {[...(data?.dates || [])].reverse().map(d => <option key={d} value={d}>{d}</option>)}
                    </select>
                    <button className="btn-secondary h-9 px-3 text-sm flex items-center gap-1" onClick={() => void load(date || undefined)} disabled={loading}>
                        {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <RefreshCw className="w-4 h-4" />} 读取
                    </button>
                    <button className="btn-primary h-9 px-3 text-sm flex items-center gap-1" onClick={() => void refresh()} disabled={refreshing}>
                        {refreshing ? <Loader2 className="w-4 h-4 animate-spin" /> : <RefreshCw className="w-4 h-4" />} 刷新数据
                    </button>
                </div>
            </div>

            {error && <div className="card text-sm text-rose-500">{error}</div>}
            {loading && !data ? <div className="card text-sm text-slate-400">加载涨停统计...</div> : data && stats && (
                <>
                    <div className="card space-y-4">
                        <div className="flex flex-wrap items-start justify-between gap-3">
                            <div>
                                <h2 className="font-medium text-slate-900 dark:text-slate-100">区间涨跌停看板</h2>
                                <div className="text-xs text-slate-400">
                                    选择时间段，查看每个交易日涨停/跌停股票、数量及行业分布（仅沪深主板 · 已缓存交易日）
                                </div>
                            </div>
                            <div className="flex flex-wrap items-center gap-2 text-xs">
                                <select className="input h-8" aria-label="区间开始日期" value={rangeStart} onChange={e => setRangeStart(e.target.value)}>
                                    {[...(data.dates || [])].sort().map(d => <option key={d} value={d}>{d}</option>)}
                                </select>
                                <span className="text-slate-400">至</span>
                                <select className="input h-8" aria-label="区间结束日期" value={rangeEnd} onChange={e => setRangeEnd(e.target.value)}>
                                    {[...(data.dates || [])].sort().map(d => <option key={d} value={d}>{d}</option>)}
                                </select>
                                <button type="button" className="btn-secondary h-8 px-2.5"
                                    disabled={rangeLoading || !rangeStart || !rangeEnd}
                                    onClick={() => void loadRange(rangeStart, rangeEnd)}>
                                    {rangeLoading ? <Loader2 className="w-3.5 h-3.5 animate-spin inline" /> : null} 查询
                                </button>
                                <button type="button" className="btn-secondary h-8 px-2.5" onClick={() => {
                                    const dates = [...(data.dates || [])].sort()
                                    if (!dates.length) return
                                    setRangeStart(dates[Math.max(0, dates.length - 5)])
                                    setRangeEnd(dates[dates.length - 1])
                                }}>近5日</button>
                                <button type="button" className="btn-secondary h-8 px-2.5" onClick={() => {
                                    const dates = [...(data.dates || [])].sort()
                                    if (!dates.length) return
                                    setRangeStart(dates[Math.max(0, dates.length - 10)])
                                    setRangeEnd(dates[dates.length - 1])
                                }}>近10日</button>
                                <button type="button" className="btn-secondary h-8 px-2.5" onClick={() => {
                                    const dates = [...(data.dates || [])].sort()
                                    if (!dates.length) return
                                    setRangeStart(dates[0]); setRangeEnd(dates[dates.length - 1])
                                }}>全部</button>
                            </div>
                        </div>
                        {rangeError && <div className="text-sm text-rose-500" role="alert">{rangeError}</div>}
                        {rangeLoading && !rangeData ? (
                            <div className="text-sm text-slate-400 flex items-center gap-2"><Loader2 className="w-4 h-4 animate-spin" /> 加载区间看板...</div>
                        ) : rangeData && (
                            <>
                                <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                                    <StatCard label="区间交易日" value={`${rangeData.count} 天`} sub={`${rangeData.start} ~ ${rangeData.end}`} />
                                    <StatCard label="累计涨停" value={`${rangeTotals.zt} 只`} sub={`日均 ${rangeData.count ? (rangeTotals.zt / rangeData.count).toFixed(1) : '0'} 只`} tone="red" />
                                    <StatCard label="累计跌停" value={`${rangeTotals.dt} 只`} sub={`日均 ${rangeData.count ? (rangeTotals.dt / rangeData.count).toFixed(1) : '0'} 只`} tone="green" />
                                    <StatCard label="涨停最多行业" value={rangeTotals.topIndustry?.industry || '—'} sub={rangeTotals.topIndustry ? `累计 ${rangeTotals.topIndustry.count} 次` : '暂无'} tone="blue" />
                                </div>
                                {rangeChart.length > 0 && (
                                    <div className="rounded-lg border border-slate-200/70 dark:border-slate-700/60 p-3">
                                        <div className="text-xs font-medium text-slate-500 dark:text-slate-400 mb-2">每日涨跌停数量</div>
                                        <ResponsiveContainer width="100%" height={220}>
                                            <BarChart data={rangeChart} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
                                                <CartesianGrid strokeDasharray="3 3" stroke="#94a3b8" strokeOpacity={0.2} />
                                                <XAxis dataKey="date" tick={{ fontSize: 10 }} interval="preserveStartEnd" minTickGap={16} />
                                                <YAxis tick={{ fontSize: 10 }} width={32} allowDecimals={false} />
                                                <Tooltip contentStyle={{ fontSize: 12 }} />
                                                <Bar dataKey="涨停" fill="#ef4444" radius={[3, 3, 0, 0]} />
                                                <Bar dataKey="跌停" fill="#10b981" radius={[3, 3, 0, 0]} />
                                            </BarChart>
                                        </ResponsiveContainer>
                                        <div className="flex gap-4 text-xs text-slate-500">
                                            <span><span className="inline-block w-2 h-2 rounded-full bg-rose-500 mr-1" />涨停</span>
                                            <span><span className="inline-block w-2 h-2 rounded-full bg-emerald-500 mr-1" />跌停</span>
                                        </div>
                                    </div>
                                )}
                                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
                                    <span>共 {rangeData.count} 个交易日 · 点击日期可展开/收起股票明细 · 点击股票查看蜡烛图</span>
                                    <button type="button" className="btn-secondary h-7 px-2.5 text-xs" onClick={() => setAllRangeExpanded(!allRangeExpanded)}>
                                        {allRangeExpanded ? '全部收起' : '全部展开'}
                                    </button>
                                </div>
                                <div className="space-y-3">
                                    {rangeDaysDesc.length === 0 ? (
                                        <div className="py-6 text-center text-sm text-slate-400">所选时间段暂无缓存数据</div>
                                    ) : rangeDaysDesc.map(day => {
                                        const expanded = expandedDays.has(day.date)
                                        return (
                                            <div key={day.date} className="rounded-xl border border-slate-200/80 dark:border-slate-700/60 overflow-hidden">
                                                <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 bg-slate-50 dark:bg-slate-800/50">
                                                    <div className="flex flex-wrap items-center gap-2">
                                                        <button type="button" className="font-mono text-sm font-semibold text-slate-800 dark:text-slate-100 hover:text-blue-500"
                                                            aria-expanded={expanded} onClick={() => toggleRangeDay(day.date)}>
                                                            {day.date}
                                                        </button>
                                                        <span className="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-500 text-xs font-medium">涨停 {day.zt_count}</span>
                                                        <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-500 text-xs font-medium">跌停 {day.dt_count}</span>
                                                        {!!day.max_height && <span className="text-xs text-slate-500">最高 {day.max_height} 板</span>}
                                                    </div>
                                                    <button type="button" className="text-xs text-slate-500 hover:text-blue-500"
                                                        onClick={() => toggleRangeDay(day.date)}>
                                                        {expanded ? '收起' : '展开'}
                                                    </button>
                                                </div>
                                                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 p-3">
                                                    <div>
                                                        <div className="text-xs font-medium text-rose-500">涨停行业分布</div>
                                                        <div className="mt-1 flex flex-wrap gap-1">
                                                            {day.zt_industries.length ? day.zt_industries.map(item => (
                                                                <span key={item.industry} className="inline-flex items-center gap-1 rounded bg-rose-500/10 px-1.5 py-0.5 text-[11px] text-rose-600 dark:text-rose-400">
                                                                    {item.industry}<strong>{item.count}</strong>
                                                                </span>
                                                            )) : <span className="text-xs text-slate-400">暂无</span>}
                                                        </div>
                                                    </div>
                                                    <div>
                                                        <div className="text-xs font-medium text-emerald-500">跌停行业分布</div>
                                                        <div className="mt-1 flex flex-wrap gap-1">
                                                            {day.dt_industries.length ? day.dt_industries.map(item => (
                                                                <span key={item.industry} className="inline-flex items-center gap-1 rounded bg-emerald-500/10 px-1.5 py-0.5 text-[11px] text-emerald-600 dark:text-emerald-400">
                                                                    {item.industry}<strong>{item.count}</strong>
                                                                </span>
                                                            )) : <span className="text-xs text-slate-400">暂无</span>}
                                                        </div>
                                                    </div>
                                                </div>
                                                {expanded && (
                                                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3 px-3 pb-3">
                                                        <RangeStockList title="涨停股票" pool={day.zt_pool} kind="zt"
                                                            onSelect={stock => setKlineTarget({ code: stock.code, name: stock.name, industry: stock.industry, board: stock.board, pct: stock.pct, limit_days: stock.limit_days })} />
                                                        <RangeStockList title="跌停股票" pool={day.dt_pool} kind="dt"
                                                            onSelect={stock => setKlineTarget({ code: stock.code, name: stock.name, industry: stock.industry, board: stock.board, pct: stock.pct })} />
                                                    </div>
                                                )}
                                            </div>
                                        )
                                    })}
                                </div>
                            </>
                        )}
                    </div>

                    <div className="text-xs text-slate-400">
                        统计日期：{data.date} · 更新时间：{data.updated} · 数据源：{data.source || '东财涨停池'}
                    </div>

                    <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-7 gap-4">
                        <StatCard label="涨停家数" value={`${stats.zt_count}`} sub={`沪深主板 ${stats.zt_tradable_count} 只`} tone="red" />
                        <StatCard label="炸板家数" value={`${stats.zb_count}`} sub={`炸板率 ${fmt(stats.break_rate, 1)}%`} tone="amber" />
                        <StatCard label="跌停家数" value={`${stats.dt_count}`} tone="green" />
                        <StatCard label="最高连板" value={`${stats.max_height}板`} sub={`连板梯队 ${Object.entries(stats.ladder).map(([k, v]) => `${k}板${v}`).join(' / ') || '—'}`} tone="blue" />
                        <StatCard label="晋级率" value={`${fmt(stats.promotion_rate, 1)}%`} sub={`昨涨停 ${stats.yzt_count} → 晋级 ${stats.promoted_count}`} />
                        <StatCard label="昨日涨停今日均涨" value={fmtPct(stats.yzt_avg_pct)} sub={`上涨 ${stats.yzt_up_count} / ${stats.yzt_count}`} tone={(stats.yzt_avg_pct || 0) >= 0 ? 'red' : 'green'} />
                        <StatCard label="涨停/炸板比" value={`${stats.zt_count}:${stats.zb_count}`} sub="封板质量" />
                    </div>

                    <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
                        <div className="card xl:col-span-2 space-y-3">
                            <div className="font-medium text-slate-900 dark:text-slate-100 text-sm">每日涨停 / 炸板 / 跌停趋势</div>
                            <ResponsiveContainer width="100%" height={260}>
                                <LineChart data={historyChart} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
                                    <CartesianGrid strokeDasharray="3 3" stroke="#94a3b8" strokeOpacity={0.2} />
                                    <XAxis dataKey="date" tick={{ fontSize: 10 }} interval="preserveStartEnd" minTickGap={20} />
                                    <YAxis tick={{ fontSize: 10 }} width={32} allowDecimals={false} />
                                    <Tooltip contentStyle={{ fontSize: 12 }} />
                                    <Line type="monotone" dataKey="涨停" stroke="#ef4444" strokeWidth={2} dot={false} />
                                    <Line type="monotone" dataKey="炸板" stroke="#f59e0b" strokeWidth={2} dot={false} />
                                    <Line type="monotone" dataKey="跌停" stroke="#10b981" strokeWidth={2} dot={false} />
                                </LineChart>
                            </ResponsiveContainer>
                            <div className="flex gap-4 text-xs text-slate-500">
                                <span><span className="inline-block w-2 h-2 rounded-full bg-rose-500 mr-1" />涨停</span>
                                <span><span className="inline-block w-2 h-2 rounded-full bg-amber-500 mr-1" />炸板</span>
                                <span><span className="inline-block w-2 h-2 rounded-full bg-emerald-500 mr-1" />跌停</span>
                            </div>
                        </div>
                        <div className="card space-y-3">
                            <div className="font-medium text-slate-900 dark:text-slate-100 text-sm">连板梯队</div>
                            <ResponsiveContainer width="100%" height={200}>
                                <BarChart data={ladderChart} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                                    <CartesianGrid strokeDasharray="3 3" stroke="#94a3b8" strokeOpacity={0.2} />
                                    <XAxis dataKey="name" tick={{ fontSize: 11 }} />
                                    <YAxis tick={{ fontSize: 10 }} width={28} allowDecimals={false} />
                                    <Tooltip contentStyle={{ fontSize: 12 }} />
                                    <Bar dataKey="count" fill="#ef4444" radius={[4, 4, 0, 0]} />
                                </BarChart>
                            </ResponsiveContainer>
                            <div className="space-y-1 text-[11px] text-slate-500 max-h-28 overflow-y-auto">
                                {Object.entries(stats.ladder_detail || {}).sort((a, b) => Number(b[0]) - Number(a[0])).map(([k, names]) => (
                                    <div key={k}><span className="text-rose-500 font-medium">{k}板</span>：{names.join('、')}</div>
                                ))}
                            </div>
                        </div>
                    </div>

                    <div className="card space-y-3">
                        <div className="font-medium text-slate-900 dark:text-slate-100 text-sm">涨停行业分布</div>
                        <div className="space-y-1.5">
                            {(stats.industry_dist || []).slice(0, 15).map(it => (
                                <div key={it.industry} className="flex items-center gap-2 text-xs">
                                    <div className="w-24 shrink-0 text-slate-600 dark:text-slate-300 truncate" title={it.industry}>{it.industry}</div>
                                    <div className="flex-1 h-3 rounded bg-slate-100 dark:bg-slate-800 overflow-hidden">
                                        <div className="h-full rounded bg-rose-500/70" style={{ width: `${Math.max(4, it.count / maxIndCount * 100)}%` }} />
                                    </div>
                                    <div className="w-8 text-right text-slate-500">{it.count}</div>
                                    <div className="w-20 text-right text-amber-600 dark:text-amber-400">{fmtYi(it.seal_fund)}</div>
                                </div>
                            ))}
                        </div>
                    </div>

                    <div className="card space-y-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-1 flex-wrap">
                                {TABS.map(t => (
                                    <button key={t.key} onClick={() => setTab(t.key)}
                                        className={`px-3 py-1.5 rounded-md text-xs font-medium ${tab === t.key ? 'bg-rose-500 text-white' : 'bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-700'}`}>
                                        {t.label}
                                    </button>
                                ))}
                            </div>
                            <div className="flex items-center gap-3 text-xs text-slate-500">
                                <span>统计范围：沪深主板（已剔除科创/创业板/北交所）</span>
                                <span>共 {activeCount} 只</span>
                                <span className="text-slate-400">点击股票行查看日线蜡烛图</span>
                            </div>
                        </div>
                        <div className="text-xs text-slate-400">
                            徐氏指标按所选统计日的前复权日线计算；复权收盘和纠错线不直接等同于不复权统计价。盘中数据待收盘确认。
                            {indicatorLoading && ' 指标计算中，历史日期首次加载可能较慢…'}
                            {indicatorError && ` 指标加载失败：${indicatorError}`}
                            {!indicatorLoading && indicators?.missing.length ? ` ${indicators.missing.length} 只因K线不足或数据不可用暂不显示指标。` : ''}
                            {!indicatorLoading && indicators?.updated ? ` 指标缓存更新：${indicators.updated}` : ''}
                        </div>
                        <div className="overflow-x-auto">{renderTable()}</div>
                    </div>
                </>
            )}
            <LimitUpKlineModal target={klineTarget} onClose={() => setKlineTarget(null)} />
        </div>
    )
}
