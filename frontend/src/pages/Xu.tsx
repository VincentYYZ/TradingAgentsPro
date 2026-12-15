import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
    Activity, BarChart3, Briefcase, CalendarClock,
    FileText, Loader2, Play, RefreshCw, Save, Search, Sparkles, TrendingUp,
} from 'lucide-react'
import {
    CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { api } from '@/services/api'
import { sortXuPortfolio, toggleXuSort } from '@/utils/xuPortfolioSort'
import type {
    StockSearchResult, XuChannel, XuCurvesResponse, XuMarketResponse, XuPortfolioItem, XuScanResponse,
    XuSectorCurveResponse, XuSectorRow, XuSectorScanResponse, XuSectorsOverviewResponse,
    XuSimulation, XuStockResponse,
} from '@/types'

// ──────────────────────────── 展示组件 ────────────────────────────
const STATUS_STYLE: Record<string, { text: string; cls: string }> = {
    '100': { text: '100%', cls: 'bg-rose-500/15 text-rose-500 dark:text-rose-400' },
    '70': { text: '70%', cls: 'bg-amber-500/15 text-amber-600 dark:text-amber-400' },
    dunhua: { text: '钝化', cls: 'bg-violet-500/15 text-violet-500 dark:text-violet-400' },
    invalid: { text: '失效', cls: 'bg-slate-500/15 text-slate-500' },
    idle: { text: '未触发', cls: 'bg-sky-500/15 text-sky-600 dark:text-sky-400' },
    none: { text: '—', cls: 'bg-slate-500/10 text-slate-400' },
}

function StatusBadge({ status }: { status?: string }) {
    const s = STATUS_STYLE[status || 'none'] || STATUS_STYLE.none
    return <span className={`inline-flex px-2 py-0.5 rounded-md text-xs font-medium ${s.cls}`}>{s.text}</span>
}

const STATE_COLOR: Record<string, string> = {
    红: 'text-rose-500', 绿: 'text-emerald-500', 粉: 'text-pink-500', 蓝: 'text-sky-500',
}

function TrendBadge({ channel }: { channel?: XuChannel }) {
    if (!channel) return <span className="text-slate-400">—</span>
    return (
        <span className="font-mono text-xs">
            <span className={STATE_COLOR[channel.long?.state] || ''}>{channel.long?.state}</span>
            <span className="text-slate-400">+</span>
            <span className={STATE_COLOR[channel.short?.state] || ''}>{channel.short?.state}</span>
        </span>
    )
}

function PathBadge({ path }: { path?: string }) {
    if (!path) return <span className="text-slate-400">—</span>
    const cls = path.startsWith('结构✅') ? 'text-rose-500' : path.startsWith('趋势✅') ? 'text-rose-400'
        : path.includes('纠错') ? 'text-amber-500' : 'text-slate-400'
    return <span className={`text-xs font-medium ${cls}`}>{path}</span>
}

function PositionBadge({ position }: { position?: string }) {
    if (!position) return <span className="text-slate-400">—</span>
    const cls = position === '满仓' ? 'bg-rose-500/15 text-rose-500'
        : position === '6成' ? 'bg-amber-500/15 text-amber-600 dark:text-amber-400'
            : position === '4成' ? 'bg-sky-500/15 text-sky-600 dark:text-sky-400'
                : 'bg-slate-500/15 text-slate-500'
    return <span className={`inline-flex px-1.5 py-0.5 rounded text-xs ${cls}`}>{position}</span>
}

function AdviceCell({ text, detail }: { text?: string; detail?: string }) {
    if (!text) return <span className="text-slate-400">—</span>
    const cls = text.startsWith('★') ? 'text-rose-500' : text.startsWith('⚠') ? 'text-amber-600 dark:text-amber-400' : 'text-slate-500 dark:text-slate-400'
    return <span className={`text-xs ${cls}`} title={detail || text}>{text}</span>
}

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

function SimulationCell({ sim, sim_text, sim_detail }: {
    sim?: XuSimulation | null; sim_text?: string; sim_detail?: string
}) {
    if (!sim) return <td className="px-2 py-1.5 text-slate-500" title={sim_detail}>{sim_text || '—'}</td>
    const percent = (value: number) => `${(value * 100).toFixed(2)}%`
    const points = (value: number) => `${value >= 0 ? '+' : ''}${(value * 100).toFixed(2)} 个百分点`
    return (
        <td className="px-2 py-1.5 min-w-[17rem] text-xs tabular-nums text-slate-600 dark:text-slate-300">
            <div className="flex flex-wrap gap-x-3">
                <span><strong>策略 {fmtPct(sim.sys_pct * 100)}</strong></span>
                <span>纯趋势 {fmtPct(sim.trend_pct * 100)}</span>
                <span>持有 {fmtPct(sim.bh_pct * 100)}</span>
            </div>
            <div className="text-slate-500">超额：较持有 {points(sim.sys_pct - sim.bh_pct)}，较纯趋势 {points(sim.sys_pct - sim.trend_pct)}</div>
            <details className="mt-1 whitespace-normal max-w-sm">
                <summary className="cursor-pointer text-sky-600 dark:text-sky-400">成交与风险明细（策略 {sim.ops.length} 笔）</summary>
                <div className="mt-1 space-y-1">
                    <p>{sim.start_date} 至 {sim.end_date}（{sim.bars} 根日线）｜策略仓位 {percent(sim.start_pos)} → {percent(sim.pos)}</p>
                    <p>最大回撤：策略 {percent(sim.sys_drawdown)}／纯趋势 {percent(sim.trend_drawdown)}／持有 {percent(sim.bh_drawdown)}</p>
                    <p>累计换手：策略 {percent(sim.sys_turnover)}／纯趋势 {percent(sim.trend_turnover)}</p>
                    {([['策略', sim.ops], ['纯趋势', sim.trend_ops]] as const).map(([label, trades]) => (
                        <div key={label}>
                            <p className="font-medium">{label}成交（{trades.length} 笔）</p>
                            {trades.map(trade => (
                                <p key={trade.date}>{trade.date} {trade.action} @ {trade.price}，{percent(trade.pos_before)} → {percent(trade.pos_after)}
                                    {' '}（{trade.signal_date} 信号：{trade.reason}）</p>
                            ))}
                        </div>
                    ))}
                </div>
            </details>
        </td>
    )
}

function SimulationNote() {
    return <p className="text-xs text-slate-500">逐股模拟，非组合净值。策略与纯趋势按 10／6／4／0 成起步；收盘确认，次日开盘模拟成交（买入成本 0.03%，卖出 0.08%）。持有对照为同期间满仓不动。选择较早的截止日才有后续日线可模拟。</p>
}

function Spinner({ text }: { text: string }) {
    return (
        <div className="flex items-center gap-2 text-sm text-slate-500 py-6 justify-center">
            <Loader2 className="w-4 h-4 animate-spin" /> {text}
        </div>
    )
}

function ErrorBox({ text }: { text: string }) {
    return (
        <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-600 dark:border-rose-900/50 dark:bg-rose-950/30 dark:text-rose-300">
            {text}
        </div>
    )
}

function MiniCurve({ points, dataKey = 'close', color = '#f43f5e', height = 180 }:
{ points: Array<Record<string, unknown>>; dataKey?: string; color?: string; height?: number }) {
    if (!points?.length) return <div className="text-xs text-slate-400 py-8 text-center">暂无曲线数据</div>
    return (
        <ResponsiveContainer width="100%" height={height}>
            <LineChart data={points} margin={{ top: 6, right: 8, bottom: 0, left: -18 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.18)" />
                <XAxis dataKey="date" tick={{ fontSize: 10, fill: '#94a3b8' }} minTickGap={40} />
                <YAxis tick={{ fontSize: 10, fill: '#94a3b8' }} domain={['auto', 'auto']} />
                <Tooltip
                    contentStyle={{ background: 'rgba(15,23,42,0.92)', border: 'none', borderRadius: 8, fontSize: 12, color: '#e2e8f0' }}
                    labelStyle={{ color: '#94a3b8' }}
                />
                <Line type="monotone" dataKey={dataKey} stroke={color} dot={false} strokeWidth={1.6} />
                {points[0]?.ma20 !== undefined && (
                    <Line type="monotone" dataKey="ma20" stroke="#f59e0b" dot={false} strokeWidth={1.1} />
                )}
                {points[0]?.ma60 !== undefined && (
                    <Line type="monotone" dataKey="ma60" stroke="#38bdf8" dot={false} strokeWidth={1.1} />
                )}
            </LineChart>
        </ResponsiveContainer>
    )
}

// 通用表格外壳（表头传 { label, key } 且提供 onSort 时可点击排序）
type TableHead = string | { label: string; key: string }

function Table({ head, children, dense = false, sort, onSort }: {
    head: TableHead[]; children: React.ReactNode; dense?: boolean
    sort?: { key: string; desc: boolean }; onSort?: (key: string) => void
}) {
    return (
        <div className="overflow-x-auto">
            <table className={`w-full text-left ${dense ? 'text-xs' : 'text-sm'}`}>
                <thead>
                    <tr className="text-slate-500 dark:text-slate-400 border-b border-slate-200 dark:border-slate-700/60">
                        {head.map((h, i) => {
                            const item = typeof h === 'string' ? null : h
                            if (!item || !onSort) {
                                return <th key={i} className="px-2 py-2 font-medium whitespace-nowrap">{item ? item.label : h as string}</th>
                            }
                            const active = sort?.key === item.key
                            return (
                                <th key={i} className="px-2 py-2 font-medium whitespace-nowrap">
                                    <button type="button" onClick={() => onSort(item.key)} title="点击排序（再点切换升/降序）"
                                        className={`group inline-flex items-center gap-0.5 hover:text-blue-500 ${active ? 'text-blue-500' : ''}`}>
                                        {item.label}
                                        <span className={`text-[9px] ${active ? '' : 'opacity-0 group-hover:opacity-60'}`}>
                                            {active ? (sort?.desc ? '▼' : '▲') : '⇅'}
                                        </span>
                                    </button>
                                </th>
                            )
                        })}
                    </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800/60">{children}</tbody>
            </table>
        </div>
    )
}

function emptyRow(): JSX.Element {
    return (
        <tr><td colSpan={20} className="px-2 py-6 text-center text-slate-400 text-sm">暂无数据</td></tr>
    )
}

const FWD_OPTIONS = [0, 1, 3, 5, 10, 20]

// ──────────────────────────── 主页面 ────────────────────────────
type TabKey = 'market' | 'sector' | 'stock' | 'portfolio' | 'scan'

const TABS: Array<{ key: TabKey; label: string; icon: typeof Activity }> = [
    { key: 'market', label: '大盘看板', icon: Activity },
    { key: 'sector', label: '板块扫描', icon: BarChart3 },
    { key: 'stock', label: '个股检查', icon: Search },
    { key: 'portfolio', label: '我的持仓', icon: Briefcase },
    { key: 'scan', label: '买点扫描', icon: Sparkles },
]

export default function Xu() {
    const [tab, setTab] = useState<TabKey>('market')
    const [error, setError] = useState('')

    // ── 大盘 ──
    const [market, setMarket] = useState<XuMarketResponse | null>(null)
    const [marketLoading, setMarketLoading] = useState(false)
    const [overview, setOverview] = useState<XuSectorsOverviewResponse | null>(null)
    const [overviewLoading, setOverviewLoading] = useState(false)
    const [overviewSort, setOverviewSort] = useState<{ key: string; desc: boolean }>({ key: 'pct20', desc: true })

    // ── 板块扫描 ──
    const [industries, setIndustries] = useState<string[]>([])
    const [industry, setIndustry] = useState('')
    const [sectorTopN, setSectorTopN] = useState(40)
    const [sectorAsof, setSectorAsof] = useState('')
    const [sectorFwd, setSectorFwd] = useState(0)
    const [sectorSimulate, setSectorSimulate] = useState(false)
    const [sectorScan, setSectorScan] = useState<XuSectorScanResponse | null>(null)
    const [sectorCurve, setSectorCurve] = useState<XuSectorCurveResponse | null>(null)
    const [sectorLoading, setSectorLoading] = useState(false)

    // ── 个股检查 ──
    const [stockInput, setStockInput] = useState('')
    const [stock, setStock] = useState<XuStockResponse | null>(null)
    const [stockMatches, setStockMatches] = useState<StockSearchResult[]>([])
    const [stockLoading, setStockLoading] = useState(false)
    const stockRequest = useRef(0)

    // ── 我的持仓 ──
    const [tokensText, setTokensText] = useState('')
    const [portfolioAsof, setPortfolioAsof] = useState('')
    const [portfolioFwd, setPortfolioFwd] = useState(0)
    const [portfolioSimulate, setPortfolioSimulate] = useState(false)
    const [portfolioItems, setPortfolioItems] = useState<XuPortfolioItem[]>([])
    const [portfolioSort, setPortfolioSort] = useState<{ key: string; desc: boolean }>({ key: '', desc: true })
    const [unresolved, setUnresolved] = useState<string[]>([])
    const [portfolioLoading, setPortfolioLoading] = useState(false)
    const [digestRunning, setDigestRunning] = useState(false)
    const [digestResult, setDigestResult] = useState<string>('')
    const saveTimer = useRef<number | null>(null)

    // ── 买点扫描 ──
    const [scanTopN, setScanTopN] = useState(40)
    const [scanIndustries, setScanIndustries] = useState<string[]>([])
    const [scanAll, setScanAll] = useState(true)
    const [scanResult, setScanResult] = useState<XuScanResponse | null>(null)
    const [scanCurves, setScanCurves] = useState<XuCurvesResponse | null>(null)
    const [scanLoading, setScanLoading] = useState(false)

    // ── 初始化：行业列表 / 服务端持仓 / 本地持仓 ──
    useEffect(() => {
        api.getXuSectors().then(res => {
            setIndustries(res.industries)
            setIndustry(prev => prev || res.industries[0] || '')
        }).catch(e => setError(String(e?.message || e)))
        api.getXuSavedPortfolio().then(async res => {
            let local: string[] = []
            try { local = JSON.parse(localStorage.getItem('xu-portfolio-tokens') || '[]') } catch { local = [] }
            const merged = Array.from(new Set([...(res.tokens || []), ...local]))
            setTokensText(merged.join(' '))
            if (merged.length !== (res.tokens || []).length) {
                try { await api.saveXuPortfolio(merged, true) } catch { /* ignore */ }
            }
        }).catch(() => { /* ignore */ })
    }, [])

    const loadMarket = useCallback(async (force = false) => {
        setMarketLoading(true); setError('')
        try { setMarket(await api.getXuMarket(force)) }
        catch (e) { setError(`大盘数据获取失败：${String((e as Error)?.message || e)}`) }
        finally { setMarketLoading(false) }
    }, [])

    const loadOverview = useCallback(async (force = false) => {
        setOverviewLoading(true); setError('')
        try { setOverview(await api.getXuSectorsOverview({ force })) }
        catch (e) { setError(`板块概览失败：${String((e as Error)?.message || e)}`) }
        finally { setOverviewLoading(false) }
    }, [])

    useEffect(() => {
        if (tab === 'market' && !market) void loadMarket()
        if (tab === 'market' && !overview) void loadOverview()
    }, [tab, market, overview, loadMarket, loadOverview])

    // ── 板块扫描 ──
    const runSectorScan = async (force = false) => {
        if (!industry) return
        setSectorLoading(true); setError('')
        setSectorCurve(null)
        try {
            const res = await api.getXuSectorScan(industry, {
                top_n: sectorTopN, asof: sectorAsof || undefined, fwd_days: sectorFwd,
                simulate: sectorSimulate, force,
            })
            setSectorScan(res)
            try {
                setSectorCurve(await api.getXuSectorCurve(industry, { top_n: sectorTopN, asof: sectorAsof || undefined }))
            } catch { /* 曲线失败不阻塞 */ }
        } catch (e) { setError(`板块扫描失败：${String((e as Error)?.message || e)}`) }
        finally { setSectorLoading(false) }
    }

    // ── 个股检查 ──
    const runStock = async (input = stockInput) => {
        const query = input.trim()
        if (!query) return
        const request = ++stockRequest.current
        setStock(null)
        setStockMatches([])
        setStockLoading(true); setError('')
        try {
            let code = query
            if (!/^\d{6}(?:\.(?:SH|SZ|BJ))?$/i.test(query)) {
                const { results } = await api.searchStocks(query)
                if (request !== stockRequest.current) return
                if (!results.length) {
                    setError(`未找到「${query}」。请试试股票简称、部分名称或代码。`)
                    return
                }
                const exact = results.filter(result => result.name.toUpperCase() === query.toUpperCase())
                if (results.length !== 1 && exact.length !== 1) {
                    setStockMatches(exact.length > 1 ? exact : results)
                    return
                }
                code = (exact[0] || results[0]).symbol
            }
            const result = await api.getXuStock(code)
            if (request === stockRequest.current) setStock(result)
        } catch (e) {
            if (request === stockRequest.current) setError(`个股查询失败：${String((e as Error)?.message || e)}`)
        } finally {
            if (request === stockRequest.current) setStockLoading(false)
        }
    }

    const openStock = (code: string) => {
        setTab('stock')
        setStockInput(code)
        void runStock(code)
    }

    // ── 我的持仓 ──
    const parseTokens = (text: string): string[] =>
        text.split(/[\s,，;；、/|]+/).map(t => t.trim()).filter(Boolean)

    const runPortfolio = async (force = false) => {
        const tokens = parseTokens(tokensText)
        if (!tokens.length) { setError('请先输入持仓（名称或代码，可混排）'); return }
        setPortfolioLoading(true); setError('')
        try {
            const res = await api.getXuPortfolio({
                tokens, asof: portfolioAsof || undefined, fwd_days: portfolioFwd,
                simulate: portfolioSimulate, force,
            })
            setPortfolioItems(res.items || [])
            setUnresolved(res.unresolved || [])
        } catch (e) { setError(`持仓分析失败：${String((e as Error)?.message || e)}`) }
        finally { setPortfolioLoading(false) }
    }

    const persistTokens = useCallback((text: string) => {
        const tokens = parseTokens(text)
        try { localStorage.setItem('xu-portfolio-tokens', JSON.stringify(tokens)) } catch { /* ignore */ }
        if (saveTimer.current) window.clearTimeout(saveTimer.current)
        saveTimer.current = window.setTimeout(() => {
            api.saveXuPortfolio(tokens, false).catch(() => { /* ignore */ })
        }, 800)
    }, [])

    const runDigest = async () => {
        setDigestRunning(true); setError(''); setDigestResult('')
        try {
            const res = await api.runXuDigest(portfolioAsof || undefined)
            setDigestResult(`已生成 ${res.date} 持仓日报：扫描 ${res.scanned} 只 ｜ 趋势 ${res.trend} 只 / 钝化 ${res.dunhua} 只 / 结构 ${res.struct} 只（可在「历史报告」查看）`)
        } catch (e) { setError(`生成持仓日报失败：${String((e as Error)?.message || e)}`) }
        finally { setDigestRunning(false) }
    }

    // ── 买点扫描 ──
    const runScan = async (force = false) => {
        setScanLoading(true); setError('')
        try {
            const inds = scanAll ? undefined : scanIndustries.join(',')
            const res = await api.getXuScan({ top_n: scanTopN, industries: inds, force })
            setScanResult(res)
            try { setScanCurves(await api.getXuCurves({ top_n: scanTopN, industries: inds })) } catch { /* ignore */ }
        } catch (e) { setError(`买点扫描失败：${String((e as Error)?.message || e)}`) }
        finally { setScanLoading(false) }
    }

    // ── 板块概览排序 ──
    const sortedOverview = useMemo(() => {
        const rows = [...(overview?.rows || [])]
        const { key, desc } = overviewSort
        rows.sort((a, b) => {
            const va = (a as Record<string, unknown>)[key]
            const vb = (b as Record<string, unknown>)[key]
            const na = va === null || va === undefined ? -Infinity : typeof va === 'string' ? va : Number(va)
            const nb = vb === null || vb === undefined ? -Infinity : typeof vb === 'string' ? vb : Number(vb)
            if (na === nb) return 0
            return (na > nb ? 1 : -1) * (desc ? -1 : 1)
        })
        return rows
    }, [overview, overviewSort])

    const sortOverview = (key: string) =>
        setOverviewSort(prev => ({ key, desc: prev.key === key ? !prev.desc : true }))

    // ── 持仓汇总排序 ──
    const sortedPortfolio = useMemo(() => sortXuPortfolio(portfolioItems, portfolioSort), [portfolioItems, portfolioSort])

    const sortPortfolio = (key: string) => setPortfolioSort(prev => toggleXuSort(prev, key))

    // ── 渲染 ──
    const renderMarket = () => (
        <div className="space-y-6">
            <div className="flex items-center justify-between">
                <h2 className="font-semibold text-slate-900 dark:text-slate-100">大盘看板</h2>
                <button className="btn-secondary text-xs flex items-center gap-1" onClick={() => { void loadMarket(true); void loadOverview(true) }}>
                    <RefreshCw className="w-3.5 h-3.5" /> 刷新
                </button>
            </div>
            {marketLoading && !market ? <Spinner text="加载大盘数据..." /> : (
                <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4">
                    {(market?.indices || []).map(idx => (
                        <div key={idx.code} className="card space-y-2">
                            <div className="flex items-center justify-between">
                                <div className="font-medium text-slate-900 dark:text-slate-100">{idx.name}</div>
                                <span className="text-xs text-slate-400">{idx.asof}</span>
                            </div>
                            {idx.error ? <div className="text-xs text-rose-500">{idx.error}</div> : (
                                <>
                                    <div className="flex items-baseline gap-2">
                                        <span className="text-xl font-semibold text-slate-900 dark:text-slate-100">{fmt(idx.close)}</span>
                                        <span className={`text-sm ${(idx.pct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(idx.pct)}</span>
                                    </div>
                                    <div className="flex items-center gap-2 text-xs">
                                        <span className="text-slate-400">底部</span><StatusBadge status={idx.bottom_status} />
                                        <span className="text-slate-400">顶部</span><StatusBadge status={idx.top_status} />
                                        <span className="text-slate-400">九转</span><span className="text-slate-500">{idx.td_text || '—'}</span>
                                    </div>
                                    <div className="text-xs text-slate-500 dark:text-slate-400">{idx.trend_text}</div>
                                    <div className="flex items-center gap-2 text-xs">
                                        <PositionBadge position={idx.position} />
                                        <span className="text-slate-500 truncate" title={idx.advice}>{idx.advice}</span>
                                    </div>
                                    {idx.level && <div className="text-[11px] text-slate-400">{idx.level}</div>}
                                </>
                            )}
                        </div>
                    ))}
                    <div className="card space-y-2">
                        <div className="flex items-center gap-2 font-medium text-slate-900 dark:text-slate-100">
                            <FileText className="w-4 h-4 text-blue-500" /> 徐老师日报仓位
                        </div>
                        {market?.report?.found ? (
                            <>
                                <div className="flex items-center gap-2">
                                    <span className="text-xl font-semibold text-rose-500">{market.report.position || '—'}</span>
                                    <span className="text-xs text-slate-400">{market.report.date}</span>
                                </div>
                                {market.report.position_line && <div className="text-[11px] text-slate-500 line-clamp-2">{market.report.position_line}</div>}
                                <ul className="text-[11px] text-slate-500 dark:text-slate-400 space-y-0.5 list-disc pl-4">
                                    {(market.report.key_lines || []).slice(0, 3).map((l, i) => <li key={i} className="line-clamp-2">{l}</li>)}
                                </ul>
                            </>
                        ) : (
                            <div className="text-xs text-slate-400">
                                {market?.report?.error || '未找到日报'}
                                {market?.report?.dir && <div className="mt-1 text-[11px] break-all">目录：{market.report.dir}</div>}
                            </div>
                        )}
                    </div>
                </div>
            )}

            <div className="card space-y-3">
                <div className="flex items-center justify-between">
                    <h3 className="font-medium text-slate-900 dark:text-slate-100">板块概览（31 行业 · 板块自身数据）</h3>
                    <span className="text-xs text-slate-400">{overview?.updated}</span>
                </div>
                {overviewLoading && !overview ? <Spinner text="合成板块等权指数（首次较慢，约 1-3 分钟）..." /> : (
                    <Table dense head={['行业', '收盘', '5日%', '20日%', '广度', '底部', '顶部', '趋势', '仓位', '九转', '建议']}>
                        {sortedOverview.length === 0 ? emptyRow() : sortedOverview.map(row => (
                            <tr key={row.industry} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                                <td className="px-2 py-1.5 font-medium text-slate-700 dark:text-slate-200">
                                    <button className="hover:text-blue-500" onClick={() => { setTab('sector'); setIndustry(row.industry); setTimeout(() => void runSectorScan(false), 0) }}>
                                        {row.industry}
                                    </button>
                                </td>
                                <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(row.close)}</td>
                                <td className={`px-2 py-1.5 ${(row.pct5 || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(row.pct5)}</td>
                                <td className={`px-2 py-1.5 ${(row.pct20 || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(row.pct20)}</td>
                                <td className="px-2 py-1.5 text-slate-500">{row.breadth == null ? '—' : `${row.breadth}%`}</td>
                                <td className="px-2 py-1.5"><StatusBadge status={row.bottom_status} /></td>
                                <td className="px-2 py-1.5"><StatusBadge status={row.top_status} /></td>
                                <td className="px-2 py-1.5 text-[11px] text-slate-500 whitespace-nowrap">{row.trend_text}</td>
                                <td className="px-2 py-1.5"><PositionBadge position={row.position} /></td>
                                <td className="px-2 py-1.5 text-slate-500">{row.td_text}</td>
                                <td className="px-2 py-1.5"><AdviceCell text={row.advice} /></td>
                            </tr>
                        ))}
                    </Table>
                )}
                <div className="flex gap-2 text-xs text-slate-400">
                    <button className="hover:text-blue-500" onClick={() => sortOverview('pct20')}>按 20 日涨幅</button>
                    <button className="hover:text-blue-500" onClick={() => sortOverview('pct5')}>按 5 日涨幅</button>
                    <button className="hover:text-blue-500" onClick={() => sortOverview('breadth')}>按广度</button>
                    <button className="hover:text-blue-500" onClick={() => sortOverview('industry')}>按行业名</button>
                </div>
            </div>
        </div>
    )

    const renderSectorRow = (row: XuSectorRow) => (
        <tr key={row.code} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
            <td className="px-2 py-1.5 font-mono text-slate-500">{row.code}</td>
            <td className="px-2 py-1.5 font-medium text-slate-700 dark:text-slate-200">{row.name}</td>
            <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(row.close)}</td>
            <td className={`px-2 py-1.5 ${(row.pct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(row.pct)}</td>
            <td className="px-2 py-1.5"><StatusBadge status={row.bottom_status} /></td>
            <td className="px-2 py-1.5"><StatusBadge status={row.top_status} /></td>
            <td className="px-2 py-1.5"><PathBadge path={row.active_path} /></td>
            <td className="px-2 py-1.5 text-[11px] text-slate-500 whitespace-nowrap">{row.trend_state}</td>
            <td className="px-2 py-1.5"><PositionBadge position={row.position} /></td>
            <td className="px-2 py-1.5 text-slate-500">{row.td_text}</td>
            <td className="px-2 py-1.5 text-slate-500">{fmt(row.correction_line)}</td>
            <td className="px-2 py-1.5 text-slate-400 text-[11px] max-w-[180px] truncate" title={row.level}>{row.level || '—'}</td>
            <td className="px-2 py-1.5"><AdviceCell text={row.advice} detail={row.verdict} /></td>
            {sectorFwd > 0 && <td className="px-2 py-1.5 text-slate-500" title={row.fwd_detail}>{row.fwd_text || '—'}</td>}
            {sectorSimulate && <SimulationCell {...row} />}
        </tr>
    )

    const renderSector = () => (
        <div className="space-y-6">
            <div className="card space-y-3">
                <div className="flex flex-wrap items-end gap-3">
                    <div>
                        <label className="block text-xs text-slate-500 mb-1">行业</label>
                        <select className="input h-9 min-w-[140px]" value={industry} onChange={e => setIndustry(e.target.value)}>
                            {industries.map(ind => <option key={ind} value={ind}>{ind}</option>)}
                        </select>
                    </div>
                    <div>
                        <label className="block text-xs text-slate-500 mb-1">每行业取前 N（市值）</label>
                        <input type="number" min={5} max={200} className="input h-9 w-24" value={sectorTopN} onChange={e => setSectorTopN(Number(e.target.value) || 40)} />
                    </div>
                    <div>
                        <label className="block text-xs text-slate-500 mb-1">回测截止日</label>
                        <input type="date" className="input h-9" value={sectorAsof} onChange={e => setSectorAsof(e.target.value)} />
                    </div>
                    <div>
                        <label className="block text-xs text-slate-500 mb-1">回测观察</label>
                        <select className="input h-9" value={sectorFwd} onChange={e => setSectorFwd(Number(e.target.value))}>
                            {FWD_OPTIONS.map(n => <option key={n} value={n}>{n === 0 ? '关闭' : `截止日后 ${n} 日`}</option>)}
                        </select>
                    </div>
                    <label className="flex items-center gap-1.5 text-xs text-slate-500 h-9">
                        <input type="checkbox" checked={sectorSimulate} onChange={e => setSectorSimulate(e.target.checked)} />
                        规则模拟
                    </label>
                    <button className="btn-primary h-9 flex items-center gap-1.5 text-sm" disabled={sectorLoading || !industry} onClick={() => void runSectorScan(false)}>
                        {sectorLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4" />} 扫描
                    </button>
                    <button className="btn-secondary h-9 text-sm flex items-center gap-1" disabled={sectorLoading || !industry} onClick={() => void runSectorScan(true)}>
                        <RefreshCw className="w-3.5 h-3.5" /> 强制刷新
                    </button>
                </div>
                {sectorAsof && <div className="text-xs text-slate-400">回测口径：K线截断到截止日再跑全套分析；成分股与市值排名仍用当前快照。</div>}
                {sectorSimulate && <SimulationNote />}
            </div>

            {sectorLoading && <Spinner text="扫描中（首次需拉取成分股K线，可能 1-3 分钟）..." />}
            {sectorScan && !sectorScan.error && (
                <>
                    <div className="flex flex-wrap gap-2 text-xs">
                        {Object.entries(sectorScan.stats || {}).map(([k, v]) => (
                            <span key={k} className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800">
                                <StatusBadge status={k} /> <span className="text-slate-600 dark:text-slate-300">{v} 只</span>
                            </span>
                        ))}
                        <span className="inline-flex items-center px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 text-slate-500">
                            成分 {sectorScan.members} · 分析 {sectorScan.count} · asof {sectorScan.asof}
                        </span>
                    </div>

                    {sectorCurve && !sectorCurve.error && (
                        <div className="card space-y-2">
                            <div className="flex items-center justify-between">
                                <h3 className="font-medium text-slate-900 dark:text-slate-100">{sectorScan.industry} · 板块等权曲线</h3>
                                <div className="flex items-center gap-3 text-xs">
                                    <span className="text-slate-500">{sectorCurve.trend_text}</span>
                                    <PositionBadge position={sectorCurve.position} />
                                    <StatusBadge status={sectorCurve.bottom_status} />
                                    <span className="text-slate-400">成分 {sectorCurve.members} · 广度 {sectorCurve.breadth == null ? '—' : `${sectorCurve.breadth}%`}</span>
                                </div>
                            </div>
                            <MiniCurve points={sectorCurve.curve as unknown as Array<Record<string, unknown>>} />
                            <div className="flex gap-4 text-[11px] text-slate-400">
                                <span><span className="inline-block w-3 h-0.5 bg-rose-500 align-middle" /> 板块指数</span>
                                <span><span className="inline-block w-3 h-0.5 bg-amber-500 align-middle" /> MA20</span>
                                <span><span className="inline-block w-3 h-0.5 bg-sky-400 align-middle" /> MA60</span>
                                <span className="text-slate-500">{sectorCurve.advice}</span>
                            </div>
                        </div>
                    )}

                    <div className="card space-y-3">
                        <h3 className="font-medium text-slate-900 dark:text-slate-100">成分股结构明细（{sectorScan.count} 只）</h3>
                        <Table dense head={['代码', '名称', '现价', '涨跌%', '底部', '顶部', '路径', '趋势', '仓位', '九转', '纠错线', '级别', '建议',
                            ...(sectorFwd > 0 ? [`回测${sectorFwd}日`] : []), ...(sectorSimulate ? ['模拟对照'] : [])]}>
                            {sectorScan.rows.length === 0 ? emptyRow() : sectorScan.rows.map(renderSectorRow)}
                        </Table>
                    </div>

                    <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                        <div className="card space-y-2">
                            <h3 className="font-medium text-rose-500 text-sm">第一梯队 · 底部结构（{sectorScan.first_tier.length}）</h3>
                            <div className="flex flex-wrap gap-2">
                                {sectorScan.first_tier.slice(0, 40).map(r => (
                                    <span key={r.code} className="text-xs px-2 py-1 rounded-lg bg-rose-500/10 text-rose-500 cursor-pointer"
                                        onClick={() => openStock(r.code)}>
                                        {r.name} <span className="opacity-70">{r.bottom_status === '100' ? '100%' : '70%'}</span>
                                    </span>
                                ))}
                                {sectorScan.first_tier.length === 0 && <span className="text-xs text-slate-400">暂无</span>}
                            </div>
                        </div>
                        <div className="card space-y-2">
                            <h3 className="font-medium text-violet-500 text-sm">第二梯队 · 底部钝化（{sectorScan.second_tier.length}）</h3>
                            <div className="flex flex-wrap gap-2">
                                {sectorScan.second_tier.slice(0, 40).map(r => (
                                    <span key={r.code} className="text-xs px-2 py-1 rounded-lg bg-violet-500/10 text-violet-500 cursor-pointer"
                                        onClick={() => openStock(r.code)}>
                                        {r.name}
                                    </span>
                                ))}
                                {sectorScan.second_tier.length === 0 && <span className="text-xs text-slate-400">暂无</span>}
                            </div>
                        </div>
                    </div>
                </>
            )}
            {sectorScan?.error && <ErrorBox text={sectorScan.error} />}
        </div>
    )

    const StructCard = ({ title, s }: { title: string; s?: XuStockResponse['bottom'] }) => {
        if (!s) return null
        return (
            <div className="card space-y-2">
                <div className="flex items-center gap-2">
                    <span className="font-medium text-slate-900 dark:text-slate-100 text-sm">{title}</span>
                    <StatusBadge status={s.status} />
                </div>
                <div className="text-xs text-slate-500 dark:text-slate-400">{s.label}</div>
                <div className="grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
                    <div className="text-slate-400">失效线(DIF)</div><div className="text-slate-600 dark:text-slate-300">{fmt(s.fail_line, 3)}</div>
                    <div className="text-slate-400">纠错线</div><div className="text-slate-600 dark:text-slate-300">{fmt(s.correction_line)}</div>
                    <div className="text-slate-400">级别</div><div className="text-slate-600 dark:text-slate-300">{s.level || '—'}</div>
                    <div className="text-slate-400">DIF 转折</div><div className="text-slate-600 dark:text-slate-300">{s.turned ? (s.turn_date || '是') : '否'}</div>
                    <div className="text-slate-400">金叉/死叉</div><div className="text-slate-600 dark:text-slate-300">{s.golden ? (s.golden_date || '是') : '否'}</div>
                    {s.corrected !== null && s.corrected !== undefined && (
                        <><div className="text-slate-400">是否纠错</div><div className={s.corrected ? 'text-amber-500' : 'text-slate-600 dark:text-slate-300'}>{s.corrected ? '已纠错' : '未纠错'}</div></>
                    )}
                </div>
                {s.ref && (
                    <div className="text-[11px] text-slate-400 border-t border-slate-100 dark:border-slate-800 pt-2">
                        参照段：{s.ref.seg_start} ~ {s.ref.seg_end}（极值 {fmt(s.ref.ext)} / 收盘 {fmt(s.ref.ext_close)} / DIF {fmt(s.ref.ext_dif, 3)}）
                    </div>
                )}
                {s.floor && (
                    <div className="text-[11px] text-sky-500">
                        地板参照：{fmt(s.floor.ext_close)}（收盘）/ {fmt(s.floor.ext)}（{title.includes('底') ? '低' : '高'}点）· {s.floor.ext_date}
                    </div>
                )}
                {(s.deeper_refs?.length || 0) > 0 && (
                    <div className="text-[11px] text-slate-400">
                        更深参照：{s.deeper_refs!.map(r => `${r.date}(${fmt(r.ext_close)})`).join('、')}
                    </div>
                )}
            </div>
        )
    }

    const renderStock = () => (
        <div className="space-y-6">
            <div className="card space-y-3">
                <form className="flex flex-wrap items-center gap-3" onSubmit={e => { e.preventDefault(); void runStock() }}>
                    <div className="relative flex-1 min-w-[220px]">
                        <Search aria-hidden="true" className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
                        <input className="input pl-9 h-10 w-full" aria-label="股票名称或代码" autoComplete="off"
                            placeholder="输入名称或代码（如 比亚迪 / 002594.SZ）"
                            value={stockInput} disabled={stockLoading} onChange={e => {
                                setStockInput(e.target.value)
                                setStockMatches([])
                                setError('')
                            }} />
                    </div>
                    <button type="submit" className="btn-primary h-10 px-5 flex items-center gap-1.5" disabled={stockLoading || !stockInput.trim()}>
                        {stockLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Search className="w-4 h-4" />} 搜索并分析
                    </button>
                </form>
                {stockMatches.length > 0 && (
                    <div className="space-y-2">
                        <p className="text-xs text-slate-500" role="status">找到多个匹配结果，请选择要分析的股票：</p>
                        <ul className="max-h-60 overflow-y-auto divide-y divide-slate-200 dark:divide-slate-700 border border-slate-200 dark:border-slate-700 rounded-lg">
                            {stockMatches.map(result => (
                                <li key={result.symbol}>
                                    <button type="button"
                                        className="w-full flex items-baseline gap-3 px-3 py-2 text-left hover:bg-slate-50 dark:hover:bg-slate-800/60"
                                        onClick={() => { setStockInput(result.name); void runStock(result.symbol) }}>
                                        <span className="text-sm font-medium text-slate-900 dark:text-slate-100">{result.name}</span>
                                        <span className="text-xs font-mono text-slate-500">{result.symbol}</span>
                                    </button>
                                </li>
                            ))}
                        </ul>
                    </div>
                )}
                <div className="text-xs text-slate-400">全量徐氏分析：参照段 / 失效线 / 纠错线 / 级别 / 九转 / 均线 / 反弹框 + 双路径判定 + 操作计划</div>
            </div>

            {stockLoading && <Spinner text="查询分析中..." />}
            {stock && !stock.error && (
                <>
                    <div className="card space-y-3">
                        <div className="flex flex-wrap items-center justify-between gap-3">
                            <div className="flex items-baseline gap-3">
                                <span className="text-xl font-bold text-slate-900 dark:text-slate-100">{stock.name}</span>
                                <span className="font-mono text-sm text-slate-500">{stock.code}</span>
                                <span className="text-lg font-semibold text-slate-900 dark:text-slate-100">{fmt(stock.close)}</span>
                                <span className={`text-sm ${(stock.pct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(stock.pct)}</span>
                                {stock.industry && <span className="text-xs px-2 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-500">{stock.industry}</span>}
                            </div>
                            <span className="text-xs text-slate-400">asof {stock.asof}</span>
                        </div>
                        <div className={`text-sm font-medium ${stock.verdict?.startsWith('★') ? 'text-rose-500' : stock.verdict?.startsWith('⚠') ? 'text-amber-600 dark:text-amber-400' : 'text-slate-600 dark:text-slate-300'}`}>
                            {stock.verdict}
                        </div>
                        <div className="flex flex-wrap items-center gap-3 text-xs">
                            <span className="inline-flex items-center gap-1"><PathBadge path={stock.structure_path} /><span className="text-slate-400">结构路径</span></span>
                            <span className="inline-flex items-center gap-1"><PathBadge path={stock.trend_path} /><span className="text-slate-400">趋势路径</span></span>
                            <span className="inline-flex items-center gap-1"><span className="text-slate-400">当前路径</span><PathBadge path={stock.active_path} /></span>
                        </div>
                        <div className="rounded-lg bg-slate-50 dark:bg-slate-800/60 px-3 py-2 text-sm text-slate-700 dark:text-slate-200">{stock.advice}</div>
                    </div>

                    <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                        <StructCard title="底部结构" s={stock.bottom} />
                        <StructCard title="顶部结构" s={stock.top} />
                        <div className="card space-y-2">
                            <div className="font-medium text-slate-900 dark:text-slate-100 text-sm">多空通道（仿交易师口径）</div>
                            <div className="flex items-center gap-2 text-sm"><TrendBadge channel={stock.channel} /><PositionBadge position={stock.position} /></div>
                            <div className="text-xs text-slate-500">{stock.trend_text}</div>
                            <div className="grid grid-cols-2 gap-x-3 gap-y-1 text-xs pt-1">
                                <div className="text-slate-400">短线</div>
                                <div className="text-slate-600 dark:text-slate-300">
                                    <span className={STATE_COLOR[stock.channel?.short?.state || '']}>{stock.channel?.short?.state}</span>
                                    <span className="text-slate-400"> · 上轨 {fmt(stock.channel?.short?.upper)} / 下轨 {fmt(stock.channel?.short?.lower)}</span>
                                </div>
                                <div className="text-slate-400">长线</div>
                                <div className="text-slate-600 dark:text-slate-300">
                                    <span className={STATE_COLOR[stock.channel?.long?.state || '']}>{stock.channel?.long?.state}</span>
                                    <span className="text-slate-400"> · 上轨 {fmt(stock.channel?.long?.upper)} / 下轨 {fmt(stock.channel?.long?.lower)}</span>
                                </div>
                                <div className="text-slate-400">翻转于</div><div className="text-slate-600 dark:text-slate-300">{stock.channel?.short?.since_date || '—'} / {stock.channel?.long?.since_date || '—'}</div>
                                <div className="text-slate-400">DIF / DEA / 柱</div>
                                <div className="text-slate-600 dark:text-slate-300">{fmt(stock.dif, 3)} / {fmt(stock.dea, 3)} / <span className={stock.bar_color === '红' ? 'text-rose-500' : 'text-emerald-500'}>{fmt(stock.bar, 3)}</span></div>
                                <div className="text-slate-400">九转</div><div className="text-slate-600 dark:text-slate-300">{stock.td_text}（底 {stock.td_bottom} / 顶 {stock.td_top}）</div>
                                <div className="text-slate-400">量比(5/20)</div><div className="text-slate-600 dark:text-slate-300">{fmt(stock.vol_ratio_5_20)}</div>
                            </div>
                        </div>
                    </div>

                    <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                        <div className="card space-y-2 lg:col-span-2">
                            <div className="font-medium text-slate-900 dark:text-slate-100 text-sm">近一年走势</div>
                            <MiniCurve points={(stock.index || []) as unknown as Array<Record<string, unknown>>} />
                        </div>
                        <div className="space-y-4">
                            <div className="card space-y-2">
                                <div className="font-medium text-slate-900 dark:text-slate-100 text-sm">均线 / 多头排列</div>
                                <div className="grid grid-cols-3 gap-x-2 gap-y-1 text-xs">
                                    {Object.entries(stock.ma || {}).map(([k, v]) => (
                                        <span key={k} className="text-slate-500">{k.toUpperCase()} <span className="text-slate-700 dark:text-slate-200">{fmt(v)}</span></span>
                                    ))}
                                </div>
                                <div className="text-xs text-slate-500">
                                    {stock.bull ? '多头排列' : '非多头排列'} · 价上MA20 {stock.above20 ? '✓' : '✗'} · 价上MA60 {stock.above60 ? '✓' : '✗'}
                                </div>
                            </div>
                            {stock.rebound_box && (
                                <div className="card space-y-2">
                                    <div className="font-medium text-slate-900 dark:text-slate-100 text-sm">反弹框</div>
                                    <div className="grid grid-cols-2 gap-x-2 gap-y-1 text-xs text-slate-600 dark:text-slate-300">
                                        <span className="text-slate-400">高</span><span>{fmt(stock.rebound_box.high)}</span>
                                        <span className="text-slate-400">75%</span><span>{fmt(stock.rebound_box.p75)}</span>
                                        <span className="text-slate-400">50%</span><span>{fmt(stock.rebound_box.p50)}</span>
                                        <span className="text-slate-400">25%</span><span>{fmt(stock.rebound_box.p25)}</span>
                                        <span className="text-slate-400">低</span><span>{fmt(stock.rebound_box.low)}</span>
                                    </div>
                                </div>
                            )}
                            <div className="card space-y-1 text-xs text-slate-500">
                                <div>最近低点：{stock.last_low ? `${stock.last_low.low}（${stock.last_low.date}）` : '—'}</div>
                                <div>最近高点：{stock.last_high ? `${stock.last_high.high}（${stock.last_high.date}）` : '—'}</div>
                            </div>
                        </div>
                    </div>
                </>
            )}
            {stock?.error && <ErrorBox text={stock.error} />}
        </div>
    )

    const renderPortfolio = () => (
        <div className="space-y-6">
            <div className="card space-y-3">
                <div className="flex items-center gap-2">
                    <Briefcase className="w-4 h-4 text-blue-500" />
                    <h3 className="font-medium text-slate-900 dark:text-slate-100">我的持仓（名称或代码混排，空格/逗号/换行分隔）</h3>
                </div>
                <textarea
                    className="input w-full min-h-[92px] font-mono text-xs leading-5"
                    placeholder="例如：比亚迪 603019 600519.SH 浪潮信息"
                    value={tokensText}
                    onChange={e => { setTokensText(e.target.value); persistTokens(e.target.value) }}
                />
                <div className="flex flex-wrap items-center gap-3">
                    <div>
                        <label className="block text-xs text-slate-500 mb-1">回测截止日</label>
                        <input type="date" className="input h-9" value={portfolioAsof} onChange={e => setPortfolioAsof(e.target.value)} />
                    </div>
                    <div>
                        <label className="block text-xs text-slate-500 mb-1">回测观察</label>
                        <select className="input h-9" value={portfolioFwd} onChange={e => setPortfolioFwd(Number(e.target.value))}>
                            {FWD_OPTIONS.map(n => <option key={n} value={n}>{n === 0 ? '关闭' : `截止日后 ${n} 日`}</option>)}
                        </select>
                    </div>
                    <label className="flex items-center gap-1.5 text-xs text-slate-500 h-9">
                        <input type="checkbox" checked={portfolioSimulate} onChange={e => setPortfolioSimulate(e.target.checked)} />
                        规则模拟
                    </label>
                    <button className="btn-primary h-9 px-4 text-sm flex items-center gap-1.5" disabled={portfolioLoading} onClick={() => void runPortfolio(false)}>
                        {portfolioLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4" />} 分析持仓
                    </button>
                    <button className="btn-secondary h-9 px-3 text-sm flex items-center gap-1" onClick={() => { void api.saveXuPortfolio(parseTokens(tokensText), false).then(() => setDigestResult('持仓清单已保存到服务端')) }}>
                        <Save className="w-3.5 h-3.5" /> 保存清单
                    </button>
                    <button className="btn-secondary h-9 px-3 text-sm flex items-center gap-1" disabled={digestRunning} onClick={() => void runDigest()}>
                        {digestRunning ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CalendarClock className="w-3.5 h-3.5" />} 生成持仓日报
                    </button>
                </div>
                {digestResult && <div className="text-xs text-emerald-600 dark:text-emerald-400">{digestResult}</div>}
                {unresolved.length > 0 && <div className="text-xs text-amber-600 dark:text-amber-400">未识别：{unresolved.join('、')}</div>}
            </div>

            {portfolioLoading && <Spinner text="分析持仓中..." />}
            {portfolioSimulate && <SimulationNote />}
            {portfolioItems.length > 0 && (
                <div className="card space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                        <h3 className="font-medium text-slate-900 dark:text-slate-100">持仓徐氏指标汇总（{portfolioItems.length} 只）</h3>
                        <span className="text-xs text-slate-400">点击表头排序，再点切换升/降序</span>
                    </div>
                    <Table dense sort={portfolioSort} onSort={sortPortfolio} head={[
                        { label: '代码', key: 'code' }, { label: '名称', key: 'name' }, { label: '行业', key: 'industry' },
                        { label: '现价', key: 'close' }, { label: '涨跌%', key: 'pct' }, { label: '状态', key: 'verdict' },
                        { label: '建议', key: 'advice' }, { label: '路径', key: 'active_path' }, { label: '趋势', key: 'trend_state' },
                        { label: '仓位', key: 'position' }, { label: '底部', key: 'bottom_status' }, { label: '顶部', key: 'top_status' },
                        { label: 'DIF', key: 'dif' }, { label: '失效线', key: 'fail_line' }, { label: '纠错线', key: 'correction_line' },
                        { label: '九转', key: 'td_text' }, { label: '量比', key: 'vol_ratio_5_20' }, { label: '级别', key: 'level' },
                        ...(portfolioFwd > 0 ? [{ label: `回测${portfolioFwd}日`, key: 'fwd_text' }] : []),
                        ...(portfolioSimulate ? [{ label: '模拟对照', key: 'sim_text' }] : []),
                    ]}>
                        {sortedPortfolio.map(it => (
                            <tr key={it.code} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                                <td className="px-2 py-1.5 font-mono text-slate-500">{it.code}</td>
                                <td className="px-2 py-1.5 font-medium text-slate-700 dark:text-slate-200">{it.name}</td>
                                <td className="px-2 py-1.5 text-slate-500">{it.industry || '—'}</td>
                                <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(it.close)}</td>
                                <td className={`px-2 py-1.5 ${(it.pct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(it.pct)}</td>
                                <td className="px-2 py-1.5 max-w-[260px] truncate" title={it.verdict}>{it.verdict}</td>
                                <td className="px-2 py-1.5"><AdviceCell text={it.advice} detail={it.verdict} /></td>
                                <td className="px-2 py-1.5"><PathBadge path={it.active_path} /></td>
                                <td className="px-2 py-1.5 text-[11px] text-slate-500 whitespace-nowrap">{it.trend_state}</td>
                                <td className="px-2 py-1.5"><PositionBadge position={it.position} /></td>
                                <td className="px-2 py-1.5"><StatusBadge status={it.bottom_status} /></td>
                                <td className="px-2 py-1.5"><StatusBadge status={it.top_status} /></td>
                                <td className="px-2 py-1.5 text-slate-500">{fmt(it.dif, 3)}</td>
                                <td className="px-2 py-1.5 text-slate-500">{fmt(it.fail_line, 3)}</td>
                                <td className="px-2 py-1.5 text-slate-500">{fmt(it.correction_line)}</td>
                                <td className="px-2 py-1.5 text-slate-500">{it.td_text}</td>
                                <td className="px-2 py-1.5 text-slate-500">{fmt(it.vol_ratio_5_20)}</td>
                                <td className="px-2 py-1.5 text-slate-400 text-[11px] max-w-[160px] truncate" title={it.level}>{it.level || '—'}</td>
                                {portfolioFwd > 0 && <td className="px-2 py-1.5 text-slate-500" title={it.fwd_detail}>{it.fwd_text || '—'}</td>}
                                {portfolioSimulate && <SimulationCell {...it} />}
                            </tr>
                        ))}
                    </Table>
                </div>
            )}
        </div>
    )

    const renderScan = () => (
        <div className="space-y-6">
            <div className="card space-y-3">
                <div className="flex flex-wrap items-end gap-3">
                    <div>
                        <label className="block text-xs text-slate-500 mb-1">每行业取前 N（市值）</label>
                        <input type="number" min={5} max={120} className="input h-9 w-24" value={scanTopN} onChange={e => setScanTopN(Number(e.target.value) || 40)} />
                    </div>
                    <label className="flex items-center gap-1.5 text-xs text-slate-500 h-9">
                        <input type="checkbox" checked={scanAll} onChange={e => setScanAll(e.target.checked)} />
                        全部 31 个行业
                    </label>
                    {!scanAll && (
                        <div className="max-h-28 overflow-y-auto border border-slate-200 dark:border-slate-700 rounded-lg p-2 flex flex-wrap gap-x-3 gap-y-1 max-w-[560px]">
                            {industries.map(ind => (
                                <label key={ind} className="flex items-center gap-1 text-xs text-slate-600 dark:text-slate-300">
                                    <input type="checkbox" checked={scanIndustries.includes(ind)}
                                        onChange={e => setScanIndustries(prev => e.target.checked ? [...prev, ind] : prev.filter(x => x !== ind))} />
                                    {ind}
                                </label>
                            ))}
                        </div>
                    )}
                    <button className="btn-primary h-9 px-4 text-sm flex items-center gap-1.5" disabled={scanLoading} onClick={() => void runScan(false)}>
                        {scanLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />} 开始扫描
                    </button>
                    <button className="btn-secondary h-9 text-sm flex items-center gap-1" disabled={scanLoading} onClick={() => void runScan(true)}>
                        <RefreshCw className="w-3.5 h-3.5" /> 强制刷新
                    </button>
                </div>
                <div className="text-xs text-slate-400">全市场扫描：31 行业 × 市值前 N 只 → 行业汇总 + 第一梯队（100%/70%）+ 第二梯队（钝化）+ 行业曲线对比（首次较慢，约 3-8 分钟）</div>
            </div>

            {scanLoading && <Spinner text="扫描全市场中（首次需拉取大量K线，请耐心等待）..." />}
            {scanResult && (
                <>
                    <div className="flex flex-wrap gap-2 text-xs">
                        {Object.entries(scanResult.stats || {}).map(([k, v]) => (
                            <span key={k} className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800">
                                <StatusBadge status={k} /> <span className="text-slate-600 dark:text-slate-300">{v} 只</span>
                            </span>
                        ))}
                        <span className="inline-flex items-center px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 text-slate-500">
                            共分析 {scanResult.count} 只 · {scanResult.updated}
                        </span>
                    </div>

                    <div className="card space-y-3">
                        <h3 className="font-medium text-slate-900 dark:text-slate-100">行业汇总（按 100% / 70% / 钝化 排序）</h3>
                        <Table dense head={['行业', '总数', '★100%', '70%', '钝化', '领涨']}>
                            {scanResult.summary.length === 0 ? emptyRow() : scanResult.summary.map(s => (
                                <tr key={s.industry} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                                    <td className="px-2 py-1.5 font-medium text-slate-700 dark:text-slate-200">{s.industry}</td>
                                    <td className="px-2 py-1.5 text-slate-500">{s.total}</td>
                                    <td className="px-2 py-1.5 text-rose-500 font-medium">{s.s100}</td>
                                    <td className="px-2 py-1.5 text-amber-500">{s.s70}</td>
                                    <td className="px-2 py-1.5 text-violet-500">{s.dunhua}</td>
                                    <td className="px-2 py-1.5 text-slate-500">{s.lead}</td>
                                </tr>
                            ))}
                        </Table>
                    </div>

                    <div className="card space-y-3">
                        <h3 className="font-medium text-rose-500 text-sm">第一梯队 · 100%/70%（{scanResult.first_tier.length}）</h3>
                        <Table dense head={['代码', '名称', '行业', '现价', '涨跌%', '底部', '顶部', '趋势', '仓位', '纠错线', '九转', '建议']}>
                            {scanResult.first_tier.length === 0 ? emptyRow() : scanResult.first_tier.slice(0, 200).map(r => (
                                <tr key={`${r.industry}-${r.code}`} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                                    <td className="px-2 py-1.5 font-mono text-slate-500">{r.code}</td>
                                    <td className="px-2 py-1.5 font-medium text-slate-700 dark:text-slate-200">{r.name}</td>
                                    <td className="px-2 py-1.5 text-slate-500">{r.industry}</td>
                                    <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(r.close)}</td>
                                    <td className={`px-2 py-1.5 ${(r.pct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(r.pct)}</td>
                                    <td className="px-2 py-1.5"><StatusBadge status={r.bottom_status} /></td>
                                    <td className="px-2 py-1.5"><StatusBadge status={r.top_status} /></td>
                                    <td className="px-2 py-1.5 text-[11px] text-slate-500">{r.trend_state}</td>
                                    <td className="px-2 py-1.5"><PositionBadge position={r.position} /></td>
                                    <td className="px-2 py-1.5 text-slate-500">{fmt(r.correction_line)}</td>
                                    <td className="px-2 py-1.5 text-slate-500">{r.td_text}</td>
                                    <td className="px-2 py-1.5"><AdviceCell text={r.advice} /></td>
                                </tr>
                            ))}
                        </Table>
                    </div>

                    <div className="card space-y-3">
                        <h3 className="font-medium text-violet-500 text-sm">第二梯队 · 底部钝化（{scanResult.second_tier.length}）</h3>
                        <Table dense head={['代码', '名称', '行业', '现价', '涨跌%', '级别', '纠错线', '失效线', '九转', '建议']}>
                            {scanResult.second_tier.length === 0 ? emptyRow() : scanResult.second_tier.slice(0, 200).map(r => (
                                <tr key={`${r.industry}-${r.code}`} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                                    <td className="px-2 py-1.5 font-mono text-slate-500">{r.code}</td>
                                    <td className="px-2 py-1.5 font-medium text-slate-700 dark:text-slate-200">{r.name}</td>
                                    <td className="px-2 py-1.5 text-slate-500">{r.industry}</td>
                                    <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(r.close)}</td>
                                    <td className={`px-2 py-1.5 ${(r.pct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(r.pct)}</td>
                                    <td className="px-2 py-1.5 text-slate-400 text-[11px] max-w-[200px] truncate" title={r.level}>{r.level || '—'}</td>
                                    <td className="px-2 py-1.5 text-slate-500">{fmt(r.correction_line)}</td>
                                    <td className="px-2 py-1.5 text-slate-500">{fmt(r.fail_line, 3)}</td>
                                    <td className="px-2 py-1.5 text-slate-500">{r.td_text}</td>
                                    <td className="px-2 py-1.5"><AdviceCell text={r.advice} /></td>
                                </tr>
                            ))}
                        </Table>
                    </div>

                    {scanCurves && scanCurves.curves.length > 0 && (
                        <div className="card space-y-3">
                            <h3 className="font-medium text-slate-900 dark:text-slate-100">行业曲线对比（近 120 日归一）</h3>
                            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
                                {scanCurves.curves.slice(0, 12).map(c => (
                                    <div key={c.industry} className="space-y-1">
                                        <div className="flex items-center justify-between text-xs">
                                            <span className="text-slate-600 dark:text-slate-300">{c.industry}</span>
                                            <span className="flex items-center gap-2">
                                                <StatusBadge status={c.bottom_status} />
                                                <span className={(c.pct20 || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}>{fmtPct(c.pct20)}</span>
                                            </span>
                                        </div>
                                        <MiniCurve points={c.points as unknown as Array<Record<string, unknown>>} dataKey="value" color="#38bdf8" height={110} />
                                    </div>
                                ))}
                            </div>
                        </div>
                    )}
                </>
            )}
        </div>
    )

    return (
        <div className="space-y-6">
            <div className="flex items-center justify-between">
                <div>
                    <h1 className="text-2xl font-bold text-slate-900 dark:text-slate-100 flex items-center gap-2">
                        <TrendingUp className="w-6 h-6 text-rose-500" /> 徐老师选股
                    </h1>
                    <p className="text-slate-500 dark:text-slate-400 mt-1 text-sm">
                        徐小明课程体系 · 结构量化标准（钝化 → DIF转折70% → 金叉100% → 纠错）+ 多空通道；技术面推演，不构成投资建议
                    </p>
                </div>
            </div>

            <div className="flex flex-wrap gap-2">
                {TABS.map(t => {
                    const Icon = t.icon
                    const active = tab === t.key
                    return (
                        <button key={t.key} onClick={() => setTab(t.key)}
                            className={`flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-sm transition-colors ${
                                active
                                    ? 'bg-rose-500/10 text-rose-500 font-medium ring-1 ring-rose-500/30'
                                    : 'text-slate-500 hover:text-slate-700 hover:bg-slate-100 dark:text-slate-400 dark:hover:text-slate-200 dark:hover:bg-slate-800'
                            }`}>
                            <Icon className="w-4 h-4" /> {t.label}
                        </button>
                    )
                })}
            </div>

            {error && <ErrorBox text={error} />}

            {tab === 'market' && renderMarket()}
            {tab === 'sector' && renderSector()}
            {tab === 'stock' && renderStock()}
            {tab === 'portfolio' && renderPortfolio()}
            {tab === 'scan' && renderScan()}
        </div>
    )
}
