import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
    Activity, BarChart3, Briefcase, FileText, Loader2, Plus, RefreshCw, Search, Star, Trash2, TrendingUp,
} from 'lucide-react'
import {
    CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { api } from '@/services/api'
import type {
    XuCurvesResponse, XuMarketResponse, XuPortfolioItem, XuPortfolioResponse, XuRow, XuScanResponse,
    XuSectorCurveResponse, XuSectorResponse, XuSectorsOverviewResponse, XuStockResponse, XuStructureSide,
} from '@/types'

// ─────────────────────────── 通用小组件 ───────────────────────────

// 状态/建议文案的语义配色：卖出=绿（A股习惯）、买入=红、警示/纠错=琥珀、离场=绿
const TONE_SELL = 'font-medium text-emerald-600 dark:text-emerald-400'
const TONE_BUY = 'font-medium text-rose-500 dark:text-rose-400'
const TONE_WARN = 'font-medium text-amber-600 dark:text-amber-400'

function verdictTone(text?: string | null): string {
    const t = text ?? ''
    if (!t) return ''
    if (t.includes('卖出') || t.includes('减仓')) return TONE_SELL
    if (t.includes('⚠') || t.includes('试错')) return TONE_WARN
    if (t.includes('买入') || t.includes('买点') || t.includes('买回') || t.includes('共振')) return TONE_BUY
    if (t.includes('纠错')) return TONE_WARN
    if (t.includes('离场')) return TONE_SELL
    return ''
}

const STATUS_STYLE: Record<string, string> = {
    '100': 'bg-emerald-100 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300',
    '70': 'bg-teal-100 text-teal-700 dark:bg-teal-500/10 dark:text-teal-300',
    dunhua: 'bg-amber-100 text-amber-700 dark:bg-amber-500/10 dark:text-amber-300',
    idle: 'bg-slate-100 text-slate-500 dark:bg-slate-700/50 dark:text-slate-400',
    invalid: 'bg-rose-100 text-rose-600 dark:bg-rose-500/10 dark:text-rose-300',
    none: 'bg-slate-100 text-slate-400 dark:bg-slate-700/50 dark:text-slate-500',
}

const STATUS_TEXT: Record<string, string> = {
    '100': '★结构100%',
    '70': '结构70%',
    dunhua: '钝化',
    idle: '未触发',
    invalid: '失效',
    none: '无',
}

function StructureBadge({ side }: { side: XuStructureSide | undefined }) {
    if (!side) return null
    const cls = STATUS_STYLE[side.status] ?? STATUS_STYLE.none
    return (
        <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${cls}`}>
            {STATUS_TEXT[side.status] ?? side.status}
        </span>
    )
}

function Card({ children, className = '' }: { children: React.ReactNode; className?: string }) {
    return (
        <div className={`rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-700 dark:bg-slate-800/60 ${className}`}>
            {children}
        </div>
    )
}

function Spinner({ text }: { text: string }) {
    return (
        <div className="flex items-center gap-2 py-6 text-sm text-slate-500 dark:text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin" /> {text}
        </div>
    )
}

function ErrorBox({ message }: { message: string }) {
    return (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-600 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300">
            {message}
        </div>
    )
}

// 扫描表的排序键（与「我的持仓」表一致的优先级口径）
const STRUCT_RANK: Record<string, number> = { '100%': 0, '70%': 1, '钝化': 2, '未触发': 3, '失效': 4, '—': 5 }
const POS_RANK: Record<string, number> = { '满仓': 0, '6成': 1, '4成': 2, '空仓': 3 }
const PATH_RANK_T: Record<string, number> = { '结构': 0, '趋势': 1, '等待': 2 }
const STRUCT_STATUS: Record<string, XuStructureSide['status']> = {
    '100%': '100', '70%': '70', '钝化': 'dunhua', '未触发': 'idle', '失效': 'invalid', '—': 'none',
}

function stockSortValue(row: XuRow, col: string): number | string {
    const v = (row as Record<string, unknown>)[col]
    switch (col) {
        case '现价': case '涨跌%': case 'DIF': case '失效线': case '纠错线': case '市值(亿)':
            return typeof v === 'number' ? v : parseFloat(String(v ?? '')) || 0
        case '量比':
            return typeof v === 'number' ? v : parseFloat(String(v ?? '').replace(/[^0-9.]/g, '')) || 0
        case '底部结构': case '顶部结构':
            return STRUCT_RANK[String(v ?? '—')] ?? 9
        case '仓位':
            return POS_RANK[String(v ?? '')] ?? 9
        case '路径':
            return PATH_RANK_T[String(v ?? '')] ?? 9
        case '趋势': {
            const t = String(v ?? '')
            return (t.includes('短已过') ? 0 : 10) + (t.includes('长已过') ? 0 : 1)
        }
        case '九转': {
            const m1 = /底(\d+)/.exec(String(v ?? ''))
            const m2 = /顶(\d+)/.exec(String(v ?? ''))
            return (m1 ? Number(m1[1]) : 0) * 100 + (m2 ? Number(m2[1]) : 0)
        }
        case '回测': case '规则模拟':
            return parseFloat(String(v ?? '').replace(/[^0-9.+-]/g, '')) || 0
        default:
            return String(v ?? '')
    }
}

function StockTable({ rows, columns }: { rows: XuRow[]; columns: (keyof XuRow)[] }) {
    const [sortKey, setSortKey] = useState('')
    const [sortAsc, setSortAsc] = useState(true)
    const sorted = useMemo(() => {
        if (!sortKey) return rows
        const arr = [...rows]
        arr.sort((a, b) => {
            const va = stockSortValue(a, sortKey)
            const vb = stockSortValue(b, sortKey)
            const cmp = typeof va === 'number' && typeof vb === 'number'
                ? va - vb
                : String(va).localeCompare(String(vb), 'zh')
            return sortAsc ? cmp : -cmp
        })
        return arr
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [rows, sortKey, sortAsc])
    const toggleSort = (c: string) => {
        if (sortKey === c) setSortAsc(!sortAsc)
        else { setSortKey(c); setSortAsc(!['涨跌%', '回测', '规则模拟'].includes(c)) }
    }
    if (!rows.length) return <p className="py-3 text-sm text-slate-400">（无数据）</p>
    return (
        <div className="overflow-x-auto">
            <table className="w-full">
                <thead>
                    <tr className="border-b border-slate-200 dark:border-slate-700">
                        {columns.map(h => (
                            <th key={String(h)} className="py-2 px-3 text-left text-xs font-medium text-slate-500 dark:text-slate-400">
                                <button onClick={() => toggleSort(String(h))} title="点击排序（再点切换升降序）"
                                    className="flex items-center gap-0.5 transition-colors hover:text-blue-500">
                                    {String(h)}
                                    <span className={sortKey === String(h) ? 'text-[10px] text-blue-500' : 'text-[10px] text-slate-300 dark:text-slate-600'}>
                                        {sortKey === String(h) ? (sortAsc ? '▲' : '▼') : '⇅'}
                                    </span>
                                </button>
                            </th>
                        ))}
                    </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-700/60">
                    {sorted.map((r, i) => (
                        <tr key={i} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                            {columns.map(c => {
                                const v = r[c]
                                const isStatus = c === '状态'
                                const isAdvice = c === '建议'
                                const isTD = c === '九转'
                                const isFwd = c === '回测'
                                const isSim = c === '规则模拟'
                                const isStruct = c === '底部结构' || c === '顶部结构'
                                const isPath = c === '路径'
                                const tdText = isTD && v != null ? String(v) : ''
                                const fwdText = (isFwd || isSim) && v != null ? String(v) : ''
                                const tdCls = isTD
                                    ? (tdText.includes('9') ? 'font-medium text-rose-500'
                                        : tdText === '—' || !tdText ? 'text-slate-400' : 'text-amber-500')
                                    : ''
                                const fwdCls = (isFwd || isSim)
                                    ? (fwdText.startsWith('+') ? 'font-medium text-rose-500'
                                        : fwdText.startsWith('-') ? 'font-medium text-emerald-500' : 'text-slate-400')
                                    : ''
                                const title = (isStatus || isAdvice) ? (v != null ? String(v) : undefined)
                                    : isFwd ? String(r['回测详情'] ?? (v ?? ''))
                                        : isSim ? String(r['规则模拟详情'] ?? (v ?? '')) : undefined
                                const cellCls = (isStatus || isAdvice)
                                    ? 'max-w-[260px]'
                                    : `text-slate-700 dark:text-slate-200 ${tdCls} ${fwdCls}`
                                const content = v === null || v === undefined ? '—' : String(v)
                                const tone = (isStatus || isAdvice) ? verdictTone(content) : ''
                                return (
                                    <td key={String(c)} title={title} className={`py-2 px-3 text-sm ${cellCls}`}>
                                        {isStruct ? (
                                            <StructureBadge side={{ status: STRUCT_STATUS[content] ?? 'none', label: content }} />
                                        ) : isPath ? (
                                            <span className={`rounded-full px-2 py-0.5 text-xs ${
                                                content === '结构'
                                                    ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300'
                                                    : content === '趋势'
                                                        ? 'bg-blue-100 text-blue-700 dark:bg-blue-500/10 dark:text-blue-300'
                                                        : 'bg-slate-100 text-slate-500 dark:bg-slate-700/50 dark:text-slate-400'
                                            }`}>{content}</span>
                                        ) : (isStatus || isAdvice) ? (
                                            <span className={`block truncate ${tone || 'text-slate-600 dark:text-slate-300'}`}>{content}</span>
                                        ) : content}
                                    </td>
                                )
                            })}
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    )
}

// ─────────────────────────── 大盘 ───────────────────────────

function MarketTab() {
    const [data, setData] = useState<XuMarketResponse | null>(null)
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState('')

    const load = useCallback(async (force = false) => {
        setLoading(true); setError('')
        try {
            setData(await api.getXuMarket(force))
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e))
        } finally {
            setLoading(false)
        }
    }, [])

    const [overview, setOverview] = useState<XuSectorsOverviewResponse | null>(null)
    const [ovLoading, setOvLoading] = useState(false)
    const [ovError, setOvError] = useState('')

    const loadOverview = useCallback(async (force = false) => {
        setOvLoading(true); setOvError('')
        try {
            setOverview(await api.getXuSectorsOverview(undefined, force))
        } catch (e) {
            setOvError(e instanceof Error ? e.message : String(e))
        } finally {
            setOvLoading(false)
        }
    }, [])

    useEffect(() => { void load() }, [load])
    useEffect(() => { void loadOverview() }, [loadOverview])

    if (loading && !data) return <Spinner text="拉取大盘数据..." />
    if (error && !data) return <ErrorBox message={error} />

    return (
        <div className="space-y-5">
            <div className="flex justify-end">
                <button onClick={() => void load(true)}
                    className="flex items-center gap-1.5 px-3 py-1.5 text-sm rounded-lg bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-400 dark:hover:bg-slate-700">
                    <RefreshCw className="h-3.5 w-3.5" /> 刷新
                </button>
            </div>
            {error && <ErrorBox message={error} />}
            <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                {(data?.indices ?? []).map(idx => (
                    <Card key={idx.code}>
                        <div className="flex items-baseline justify-between">
                            <h3 className="font-semibold text-slate-800 dark:text-slate-100">{idx.name}</h3>
                            <span className={`text-sm font-medium ${(idx.pct ?? 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>
                                {(idx.pct ?? 0) >= 0 ? '+' : ''}{idx.pct}%
                            </span>
                        </div>
                        <p className="mt-1 text-2xl font-semibold text-slate-800 dark:text-slate-100">{idx.close}</p>
                        <div className="mt-2 space-y-1.5 text-sm">
                            <div className="flex items-center gap-2">
                                <StructureBadge side={idx.bottom} />
                                <span className="text-slate-500 dark:text-slate-400">底部</span>
                            </div>
                            <p className="text-xs leading-relaxed text-slate-500 dark:text-slate-400">{idx.bottom?.label}</p>
                            {idx.bottom?.fail_line != null && (
                                <p className="text-xs text-slate-400">失效线 {Number(idx.bottom.fail_line).toFixed(1)} · DIF {idx.dif} · 九转 {idx.td_text ?? '—'}</p>
                            )}
                            {idx.channel && (
                                <p className="text-xs text-slate-400">
                                    通道：长线{idx.channel.long.state} + 短线{idx.channel.short.state} → 仓位 {idx.channel.position}
                                </p>
                            )}
                        </div>
                    </Card>
                ))}
            </div>

            <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                <Card>
                    <h3 className="mb-2 text-sm font-medium text-slate-500 dark:text-slate-400">徐老师日报仓位</h3>
                    {data?.report?.found ? (
                        <>
                            <p className="text-2xl font-semibold text-blue-500">{data.report.position ?? '未解析'}</p>
                            <p className="mt-1 text-xs text-slate-400">来源：{data.report.date}</p>
                        </>
                    ) : (
                        <p className="text-sm text-slate-400">{data?.report?.error ?? '未找到日报'}</p>
                    )}
                </Card>
                <Card>
                    <h3 className="mb-2 text-sm font-medium text-slate-500 dark:text-slate-400">多空通道（仿交易师口径）</h3>
                    <p className="text-lg font-semibold text-slate-800 dark:text-slate-100">{data?.trend?.state}</p>
                    <p className="mt-1 text-xs text-slate-400">四象限仓位 {data?.trend?.pos}</p>
                    {data?.trend?.gap_text && (
                        <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">过线距离：{data.trend.gap_text}</p>
                    )}
                    {data?.trend?.short_upper != null && (
                        <p className="mt-1 text-xs text-slate-400">
                            短线 上轨 {data.trend.short_upper} / 下轨 {data.trend.short_lower} · 长线 上轨 {data.trend.long_upper} / 下轨 {data.trend.long_lower}
                        </p>
                    )}
                    <p className="mt-1 text-xs text-slate-400">{data?.trend?.note}</p>
                </Card>
                <Card>
                    <h3 className="mb-2 text-sm font-medium text-slate-500 dark:text-slate-400">日报要点</h3>
                    <ul className="space-y-1 text-xs leading-relaxed text-slate-500 dark:text-slate-400">
                        {(data?.report?.key_lines ?? []).slice(0, 4).map((l, i) => (
                            <li key={i} className="truncate" title={l}>· {l}</li>
                        ))}
                    </ul>
                </Card>
            </div>

            <Card>
                <div className="mb-3 flex flex-wrap items-center gap-3">
                    <h3 className="font-semibold text-slate-800 dark:text-slate-100">板块概览（板块自身数据）</h3>
                    <span className="text-xs text-slate-400">
                        31 个申万一级行业的等权合成指数（只看板块、不看个股）{overview?.rows[0]?.asof ? ` · 截至 ${overview.rows[0].asof}` : ''} · 首次加载约 1 分钟
                    </span>
                    <button onClick={() => void loadOverview(true)} disabled={ovLoading}
                        className="flex h-8 items-center gap-1.5 rounded-lg bg-slate-100 px-3 text-xs text-slate-600 transition-colors hover:bg-slate-200 disabled:opacity-50 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700">
                        {ovLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />} 刷新
                    </button>
                </div>
                {ovError && <ErrorBox message={ovError} />}
                {ovLoading && !overview && <Spinner text="合成 31 个板块指数中（首次约 1 分钟）..." />}
                {overview && (
                    <div className="overflow-x-auto">
                        <table className="w-full">
                            <thead>
                                <tr className="border-b border-slate-200 dark:border-slate-700">
                                    {['板块', '成员', '5日%', '20日%', '广度%', '底部结构', '趋势', '仓位', '九转', '建议'].map(h => (
                                        <th key={h} className="py-2 px-3 text-left text-xs font-medium text-slate-500 dark:text-slate-400">{h}</th>
                                    ))}
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-100 dark:divide-slate-700/60">
                                {overview.rows.map(r => (
                                    <tr key={r.industry} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                                        <td className="py-2 px-3 text-sm font-medium text-slate-700 dark:text-slate-200">{r.industry}</td>
                                        <td className="py-2 px-3 text-sm text-slate-500">{r.members ?? '—'}</td>
                                        <td className={`py-2 px-3 text-sm ${(r.pct5 ?? 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>
                                            {r.pct5 == null ? '—' : `${r.pct5 >= 0 ? '+' : ''}${r.pct5}%`}
                                        </td>
                                        <td className={`py-2 px-3 text-sm ${(r.pct20 ?? 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>
                                            {r.pct20 == null ? '—' : `${r.pct20 >= 0 ? '+' : ''}${r.pct20}%`}
                                        </td>
                                        <td className="py-2 px-3 text-sm text-slate-500">{r.breadth == null ? '—' : `${r.breadth}%`}</td>
                                        <td className="py-2 px-3">
                                            {r.bottom_status ? (
                                                <StructureBadge side={{ status: r.bottom_status as XuStructureSide['status'], label: r.bottom_label ?? '' }} />
                                            ) : '—'}
                                        </td>
                                        <td className="max-w-[220px] truncate py-2 px-3 text-xs text-slate-600 dark:text-slate-300" title={r.trend_text ?? ''}>{r.trend_text ?? '—'}</td>
                                        <td className="py-2 px-3 text-sm font-medium text-slate-700 dark:text-slate-200">{r.position ?? '—'}</td>
                                        <td className="py-2 px-3 text-sm text-slate-500">{r.td_text ?? '—'}</td>
                                        <td className="max-w-[280px] py-2 px-3 text-sm">
                                            <span className={`block truncate ${verdictTone(r.advice) || 'text-slate-600 dark:text-slate-300'}`}
                                                title={r.advice ?? ''}>{r.advice ?? r.error ?? '—'}</span>
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                )}
            </Card>
        </div>
    )
}

// ─────────────────────────── 板块 ───────────────────────────

function SectorTab({ industries }: { industries: { name: string; count: number }[] }) {
    const [industry, setIndustry] = useState('计算机')
    const [topN, setTopN] = useState(40)
    const [asof, setAsof] = useState('')
    const [fwdDays, setFwdDays] = useState(0)
    const [simulate, setSimulate] = useState(false)
    const todayStr = useMemo(() => {
        const d = new Date()
        return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    }, [])
    const [scan, setScan] = useState<XuSectorResponse | null>(null)
    const [curve, setCurve] = useState<XuSectorCurveResponse | null>(null)
    const [loading, setLoading] = useState(false)
    const [curveLoading, setCurveLoading] = useState(false)
    const [error, setError] = useState('')

    const runScan = async () => {
        setLoading(true); setError(''); setScan(null); setCurve(null)
        try {
            setScan(await api.getXuSector(industry, topN, asof || undefined, fwdDays, simulate))
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e))
        } finally {
            setLoading(false)
        }
    }

    const runCurve = async () => {
        setCurveLoading(true); setError('')
        try {
            setCurve(await api.getXuSectorCurve(industry, undefined, asof || undefined))
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e))
        } finally {
            setCurveLoading(false)
        }
    }

    const chartData = useMemo(() => {
        if (!curve || curve.error) return []
        return curve.dates.map((d, i) => ({
            date: d.slice(5),
            close: curve.close[i],
            ma20: curve.ma20[i],
            ma60: curve.ma60[i],
        }))
    }, [curve])

    return (
        <div className="space-y-5">
            <Card>
                <div className="flex flex-wrap items-end gap-3">
                    <div>
                        <label className="mb-1 block text-xs text-slate-500 dark:text-slate-400">申万一级行业</label>
                        <select value={industry} onChange={e => setIndustry(e.target.value)}
                            className="h-10 w-48 rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200">
                            {industries.map(it => (
                                <option key={it.name} value={it.name}>{it.name}（{it.count}）</option>
                            ))}
                        </select>
                    </div>
                    <div>
                        <label className="mb-1 block text-xs text-slate-500 dark:text-slate-400">取市值前 N 只</label>
                        <input type="number" value={topN} min={10} max={500} step={10}
                            onChange={e => setTopN(Number(e.target.value) || 40)}
                            className="h-10 w-28 rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200" />
                    </div>
                    <div>
                        <label className="mb-1 block text-xs text-slate-500 dark:text-slate-400">截止日期（回测，留空=最新）</label>
                        <div className="flex items-center gap-2">
                            <input type="date" value={asof} max={todayStr}
                                onChange={e => setAsof(e.target.value)}
                                className="h-10 rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200" />
                            {asof && (
                                <button onClick={() => setAsof('')} title="清除（回到最新）"
                                    className="text-xs text-slate-400 hover:text-rose-500">清除</button>
                            )}
                        </div>
                    </div>
                    <div>
                        <label className="mb-1 block text-xs text-slate-500 dark:text-slate-400">回测观察（截止日后）</label>
                        <select value={fwdDays} onChange={e => setFwdDays(Number(e.target.value))}
                            className="h-10 rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200">
                            <option value={0}>不观察</option>
                            {[1, 3, 5, 10, 20].map(d => <option key={d} value={d}>+{d} 个交易日</option>)}
                        </select>
                    </div>
                    <label className="flex h-10 cursor-pointer items-center gap-2 text-sm text-slate-600 dark:text-slate-300"
                        title="从截止日出发，逐日按规则链模拟：结构买卖 → 纠错 → 趋势离场（二元仓位、收盘价成交、窗口=截止日后60根）">
                        <input type="checkbox" checked={simulate} onChange={e => setSimulate(e.target.checked)}
                            className="h-4 w-4" />
                        按规则模拟
                    </label>
                    {fwdDays > 0 && !asof && (
                        <p className="text-xs text-amber-600 dark:text-amber-400">
                            ⚠ 回测观察需要先设置「<b>截止日期</b>」——没有起点就没有"之后的K线"，「回测」列会是「—」。
                        </p>
                    )}
                    <button onClick={() => void runScan()} disabled={loading}
                        className="flex h-10 items-center gap-1.5 rounded-lg bg-blue-500 px-4 text-sm text-white transition-colors hover:bg-blue-600 disabled:opacity-50">
                        {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
                        扫描该行业
                    </button>
                    <button onClick={() => void runCurve()} disabled={curveLoading}
                        className="flex h-10 items-center gap-1.5 rounded-lg bg-slate-100 px-4 text-sm text-slate-600 transition-colors hover:bg-slate-200 disabled:opacity-50 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700">
                        {curveLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : <TrendingUp className="h-4 w-4" />}
                        拉取板块曲线
                    </button>
                </div>
                <p className="mt-2 text-xs text-slate-400">
                    口径：徐氏结构（钝化 → DIF转折70% → 金叉100%）＋ 多空通道（趋势/仓位）；板块曲线为成分股等权合成指数（申万官方指数无公开行情接口）。
                    「趋势」列：<b>未过(差x%)</b>=距突破还差 x%，<b>已过(距破x%)</b>=距破位还有 x%（短=短线 EMA(H/L,25)、长=长线 EMA(H/L,90)）。
                    回测：设定「截止日期」后按该日截断K线重算（结构/趋势/仓位均为该日状态）；成分股与市值排名仍用当前快照（历史成分无法回溯）。
                    「回测」列（选择「回测观察」后出现）：截止日后 N 个交易日的表现——<b>收益%｜之后那天的结构状态</b>；<b>*</b>=K线不足 N 日；悬停看期间最高/最低收盘与是否触发纠错线。
                    「规则模拟」列（勾选后出现）：从截止日出发按规则链逐日模拟——起始仓位按截止日「仓位标准」（空仓则空仓，6成/4成按满仓简化），
                    卖出=顶部结构100%/跌破底部纠错线/跌破短期趋势，买入=顶部纠错/底部结构100%/站上短期趋势；显示<b>系统收益%｜操作笔数</b>，悬停看「系统 vs 机械持有」与完整操作时间线（窗口=截止日后60根K线）。
                </p>
            </Card>

            {error && <ErrorBox message={error} />}

            {scan && !scan.error && (
                <Card>
                    <div className="mb-3 flex flex-wrap items-center gap-3">
                        <h3 className="font-semibold text-slate-800 dark:text-slate-100">
                            {scan.industry} · 成分股结构（{scan.count} 只，截至 {scan.asof}）
                        </h3>
                        <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-xs text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300">
                            ★100% × {scan.counts['100%'] ?? 0}
                        </span>
                        <span className="rounded-full bg-teal-100 px-2 py-0.5 text-xs text-teal-700 dark:bg-teal-500/10 dark:text-teal-300">
                            70% × {scan.counts['70%'] ?? 0}
                        </span>
                        <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs text-amber-700 dark:bg-amber-500/10 dark:text-amber-300">
                            钝化 × {scan.counts['钝化'] ?? 0}
                        </span>
                    </div>
                    <StockTable rows={scan.rows} columns={simulate
                        ? ['代码', '名称', '现价', '涨跌%', '状态', '建议', '趋势', '仓位', '路径', '底部结构', '顶部结构', 'DIF', '失效线', '纠错线', '九转', '量比', '级别', '规则模拟']
                        : fwdDays > 0
                            ? ['代码', '名称', '现价', '涨跌%', '状态', '建议', '趋势', '仓位', '路径', '底部结构', '顶部结构', 'DIF', '失效线', '纠错线', '九转', '量比', '级别', '回测']
                            : ['代码', '名称', '现价', '涨跌%', '状态', '建议', '趋势', '仓位', '路径', '底部结构', '顶部结构', 'DIF', '失效线', '纠错线', '九转', '量比', '级别']} />
                </Card>
            )}
            {scan?.error && <ErrorBox message={scan.error} />}

            {curve && !curve.error && (
                <Card>
                    <div className="mb-2 flex flex-wrap items-baseline gap-3">
                        <h3 className="font-semibold text-slate-800 dark:text-slate-100">
                            {curve.industry} · 板块等权曲线
                        </h3>
                        <span className="text-xs text-slate-400">
                            {curve.members} 只成分 · 截至 {curve.asof} · 5日 {curve.pct5 ?? '—'}% · 20日 {curve.pct20 ?? '—'}% · 广度 {curve.breadth ?? '—'}%
                        </span>
                    </div>
                    <div className="mb-3 flex items-center gap-2 text-sm">
                        <StructureBadge side={{ status: curve.structure.status as XuStructureSide['status'], label: curve.structure.label }} />
                        <span className="text-slate-500 dark:text-slate-400">{curve.structure.label}</span>
                    </div>
                    <div className="h-72 w-full">
                        <ResponsiveContainer width="100%" height="100%">
                            <LineChart data={chartData} margin={{ top: 5, right: 20, bottom: 5, left: 0 }}>
                                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.2)" />
                                <XAxis dataKey="date" tick={{ fontSize: 11 }} minTickGap={40} />
                                <YAxis domain={['auto', 'auto']} tick={{ fontSize: 11 }} width={56} />
                                <Tooltip />
                                <Legend />
                                <Line type="monotone" dataKey="close" name="板块指数" stroke="#3b82f6" dot={false} strokeWidth={2} />
                                <Line type="monotone" dataKey="ma20" name="MA20" stroke="#f59e0b" dot={false} strokeWidth={1.2} />
                                <Line type="monotone" dataKey="ma60" name="MA60" stroke="#10b981" dot={false} strokeWidth={1.2} />
                            </LineChart>
                        </ResponsiveContainer>
                    </div>
                </Card>
            )}
            {curve?.error && <ErrorBox message={curve.error} />}

            {!scan && !curve && !loading && !curveLoading && (
                <Card className="text-center">
                    <BarChart3 className="mx-auto mb-2 h-8 w-8 text-slate-300 dark:text-slate-600" />
                    <p className="text-sm text-slate-400">选择行业后点击「扫描该行业」看成分股结构明细，或「拉取板块曲线」看等权合成曲线与板块自身结构。</p>
                </Card>
            )}
        </div>
    )
}

// ─────────────────────────── 个股 ───────────────────────────

function StockTab() {
    const [code, setCode] = useState('比亚迪')
    const [data, setData] = useState<XuStockResponse | null>(null)
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState('')

    const run = async () => {
        if (!code.trim()) return
        setLoading(true); setError(''); setData(null)
        try {
            setData(await api.getXuStock(code.trim()))
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e))
        } finally {
            setLoading(false)
        }
    }

    return (
        <div className="space-y-5">
            <Card>
                <div className="flex flex-wrap items-end gap-3">
                    <div>
                        <label className="mb-1 block text-xs text-slate-500 dark:text-slate-400">股票名称或代码</label>
                        <input value={code} onChange={e => setCode(e.target.value)}
                            onKeyDown={e => { if (e.key === 'Enter') void run() }}
                            placeholder="如：比亚迪 / 中科曙光 / 002594"
                            className="h-10 w-64 rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200" />
                    </div>
                    <button onClick={() => void run()} disabled={loading}
                        className="flex h-10 items-center gap-1.5 rounded-lg bg-blue-500 px-4 text-sm text-white transition-colors hover:bg-blue-600 disabled:opacity-50">
                        {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
                        分析
                    </button>
                </div>
            </Card>

            {error && <ErrorBox message={error} />}
            {loading && <Spinner text="拉取K线并计算结构..." />}

            {data && (
                <>
                    <Card>
                        <div className="flex flex-wrap items-baseline justify-between gap-2">
                            <h3 className="text-lg font-semibold text-slate-800 dark:text-slate-100">
                                {data.name}（{data.code}） <span className="text-sm font-normal text-slate-400">{data.asof}</span>
                            </h3>
                            <span className={`text-lg font-medium ${(data.pct ?? 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>
                                {data.close}（{(data.pct ?? 0) >= 0 ? '+' : ''}{data.pct}%）
                            </span>
                        </div>
                        <p className="mt-2 text-sm font-medium text-blue-500 dark:text-blue-300">{data.verdict}</p>
                        <div className="mt-3 grid grid-cols-2 gap-4 text-sm md:grid-cols-4">
                            <div>
                                <p className="text-xs text-slate-400">底部结构</p>
                                <StructureBadge side={data.bottom} />
                            </div>
                            <div>
                                <p className="text-xs text-slate-400">顶部结构</p>
                                <StructureBadge side={data.top} />
                            </div>
                            <div>
                                <p className="text-xs text-slate-400">DIF / DEA / 柱</p>
                                <p className="text-slate-700 dark:text-slate-200">{data.dif} / {data.dea} / {data.bar}（{data.bar_color}）</p>
                            </div>
                            <div>
                                <p className="text-xs text-slate-400">九转 / 量比</p>
                                <p className="text-slate-700 dark:text-slate-200" title={`原始计数：底${data.td_bottom}/顶${data.td_top}（6 起显示；9=成立；续N=9 后延续 N 天）`}>
                                    {data.td_text ?? '—'} · {data.vol_ratio_5_20 ?? '—'}
                                </p>
                            </div>
                        </div>
                    </Card>

                    {data.paths && (
                        <Card>
                            <div className="mb-2 flex flex-wrap items-center gap-3">
                                <h4 className="text-sm font-medium text-slate-500 dark:text-slate-400">
                                    双路径判定（趋势为王，结构修边）
                                </h4>
                                <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${
                                    data.paths.active === '结构'
                                        ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300'
                                        : data.paths.active === '趋势'
                                            ? 'bg-blue-100 text-blue-700 dark:bg-blue-500/10 dark:text-blue-300'
                                            : 'bg-slate-100 text-slate-500 dark:bg-slate-700/50 dark:text-slate-400'
                                }`}>
                                    当前路径：{data.paths.active}
                                </span>
                            </div>
                            <ul className="space-y-1.5 text-sm">
                                <li>
                                    <span className="text-slate-400">结构路径：</span>
                                    <span className="text-slate-700 dark:text-slate-200">{data.paths.structure_path}</span>
                                </li>
                                <li>
                                    <span className="text-slate-400">趋势路径：</span>
                                    <span className="text-slate-700 dark:text-slate-200">{data.paths.trend_path}</span>
                                </li>
                            </ul>
                            {data.trend?.short_upper != null && (
                                <div className="mt-3 grid grid-cols-2 gap-3 text-xs md:grid-cols-4">
                                    <div>
                                        <p className="text-slate-400">四象限仓位</p>
                                        <p className="text-base font-semibold text-slate-800 dark:text-slate-100">{data.trend.position ?? '—'}</p>
                                    </div>
                                    <div>
                                        <p className="text-slate-400">长线（粉/蓝）</p>
                                        <p className="text-slate-700 dark:text-slate-200">
                                            {data.trend.long_state} · 上轨 {data.trend.long_upper} / 下轨 {data.trend.long_lower}
                                        </p>
                                    </div>
                                    <div>
                                        <p className="text-slate-400">短线（红/绿）</p>
                                        <p className="text-slate-700 dark:text-slate-200">
                                            {data.trend.short_state} · 上轨 {data.trend.short_upper} / 下轨 {data.trend.short_lower}
                                        </p>
                                    </div>
                                    <div>
                                        <p className="text-slate-400">下一次翻转</p>
                                        <p className="text-slate-700 dark:text-slate-200">
                                            短线→{data.trend.short_flip_to} 差 {data.trend.short_flip_gap}
                                            {data.trend.short_flip_gap_pct != null ? `（${data.trend.short_flip_gap_pct}%）` : ''} ·
                                            长线→{data.trend.long_flip_to} 差 {data.trend.long_flip_gap}
                                            {data.trend.long_flip_gap_pct != null ? `（${data.trend.long_flip_gap_pct}%）` : ''}
                                        </p>
                                    </div>
                                </div>
                            )}
                            <p className="mt-2 text-xs text-slate-400">原则：{data.paths.rule}</p>
                        </Card>
                    )}

                    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                        <Card>
                            <h4 className="mb-2 text-sm font-medium text-slate-500 dark:text-slate-400">结构细节</h4>
                            <ul className="space-y-1.5 text-sm text-slate-600 dark:text-slate-300">
                                <li>状态：{data.bottom?.label}</li>
                                {data.bottom?.ref && (
                                    <li>
                                        主参照：{data.bottom.ref.ext_date} 低 {data.bottom.ref.ext} / 收 {data.bottom.ref.ext_close}
                                        （DIF {data.bottom.ref.ext_dif?.toFixed?.(2) ?? data.bottom.ref.ext_dif}）
                                    </li>
                                )}
                                {data.bottom?.fail_line != null && (
                                    <li>失效线：<b>{Number(data.bottom.fail_line).toFixed(3)}</b>
                                        （缓冲 {data.bottom.buffer != null ? (data.bottom.buffer >= 0 ? '+' : '') + Number(data.bottom.buffer).toFixed(3) : '—'}，
                                        深层 {data.bottom.fail_line2 != null ? Number(data.bottom.fail_line2).toFixed(3) : '—'}）</li>
                                )}
                                {data.bottom?.floor && (
                                    <li>地板参照（未触发）：{data.bottom.floor.ext_date} 收 {data.bottom.floor.ext_close} / 低 {data.bottom.floor.ext}
                                        （DIF 条件{data.bottom.floor.dif_ok ? '满足' : '暂不满足'}）</li>
                                )}
                                {data.bottom?.turned && <li>DIF 转折（70%）：{data.bottom.turn_date}</li>}
                                {data.bottom?.golden && <li>金叉（100%）：{data.bottom.golden_date}</li>}
                                {data.bottom?.correction_line != null && (
                                    <li>纠错线（收盘价）：<b>{data.bottom.correction_line}</b> —— 收盘越线即纠错</li>
                                )}
                                {data.bottom?.level && <li>{data.bottom.level}</li>}
                                {data.bottom?.deeper_refs && data.bottom.deeper_refs.length > 0 && (
                                    <li className="text-xs text-slate-400">
                                        更深参照：{data.bottom.deeper_refs.map(r => `${r.date} 低${r.ext}（DIF ${r.dif?.toFixed?.(2) ?? r.dif}）`).join('；')}
                                    </li>
                                )}
                            </ul>
                        </Card>
                        <Card>
                            <h4 className="mb-2 text-sm font-medium text-slate-500 dark:text-slate-400">均线 / 反弹框</h4>
                            <ul className="space-y-1.5 text-sm text-slate-600 dark:text-slate-300">
                                <li>MA5 {data.ma?.ma5 ?? '—'} / MA10 {data.ma?.ma10 ?? '—'} / MA20 {data.ma?.ma20 ?? '—'} / MA30 {data.ma?.ma30 ?? '—'}</li>
                                <li>MA60 {data.ma?.ma60 ?? '—'} / MA120 {data.ma?.ma120 ?? '—'} / MA250 {data.ma?.ma250 ?? '—'}</li>
                                <li>多头排列：{data.bull ? '是' : '否'} · 站上MA20：{data.above20 ? '是' : '否'} · 站上MA60：{data.above60 ? '是' : '否'}</li>
                                {data.rebound_box && (
                                    <li>反弹框（{data.rebound_box.high} → {data.rebound_box.low}）：
                                        25% {data.rebound_box.p25} / 50% {data.rebound_box.p50} / 75% {data.rebound_box.p75}</li>
                                )}
                            </ul>
                            <h4 className="mb-1 mt-4 text-sm font-medium text-slate-500 dark:text-slate-400">操作计划模板（7.13 课）</h4>
                            <pre className="whitespace-pre-wrap rounded-lg bg-slate-50 p-3 text-xs leading-relaxed text-slate-600 dark:bg-slate-900/60 dark:text-slate-300">
{`标的：${data.name}（${data.code}）
买点：${data.bottom?.status === '100' ? '结构100%（金叉完成）' : data.bottom?.status === '70' ? '结构70%（先买一半，金叉补足）' : data.bottom?.status === 'dunhua' ? '等 DIF 转折（70%）' : '等条件触发'}
止损/纠错：${data.bottom?.correction_line != null ? `收盘价 < ${data.bottom.correction_line}` : `失效线 ${data.bottom?.fail_line ?? '—'}`}
止盈：${data.rebound_box ? `25% ${data.rebound_box.p25} / 50% ${data.rebound_box.p50} / 75% ${data.rebound_box.p75}` : '按密集区/反弹框'}
仓位：大盘标准（徐老师框架）内分批`}
                            </pre>
                        </Card>
                    </div>
                </>
            )}
        </div>
    )
}

// ─────────────────────────── 买点扫描 ───────────────────────────

function ScanTab({ industries }: { industries: { name: string; count: number }[] }) {
    const [topN, setTopN] = useState(40)
    const [selected, setSelected] = useState<string[]>([])
    const [data, setData] = useState<XuScanResponse | null>(null)
    const [curves, setCurves] = useState<XuCurvesResponse | null>(null)
    const [loading, setLoading] = useState(false)
    const [curvesLoading, setCurvesLoading] = useState(false)
    const [error, setError] = useState('')

    const run = async () => {
        setLoading(true); setError(''); setData(null)
        try {
            const inds = selected.length ? selected.join(',') : undefined
            setData(await api.getXuScan(topN, inds))
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e))
        } finally {
            setLoading(false)
        }
    }

    const runCurves = async () => {
        setCurvesLoading(true); setError(''); setCurves(null)
        try {
            const inds = selected.length ? selected.join(',') : undefined
            setCurves(await api.getXuCurves(topN, inds))
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e))
        } finally {
            setCurvesLoading(false)
        }
    }

    const curveChart = useMemo(() => {
        if (!curves) return { data: [] as Record<string, string | number | null>[], keys: [] as string[] }
        const keys = Object.keys(curves.series)
        const dateSet = new Set<string>()
        keys.forEach(k => Object.keys(curves.series[k]).forEach(d => dateSet.add(d)))
        const dates = Array.from(dateSet).sort()
        const data = dates.map(d => {
            const row: Record<string, string | number | null> = { date: d.slice(5) }
            keys.forEach(k => { row[k] = curves.series[k]?.[d] ?? null })
            return row
        })
        return { data, keys }
    }, [curves])

    const PALETTE = ['#3b82f6', '#f59e0b', '#10b981', '#ef4444', '#8b5cf6', '#06b6d4', '#f97316', '#84cc16', '#ec4899', '#14b8a6']

    return (
        <div className="space-y-5">
            <Card>
                <div className="flex flex-wrap items-end gap-3">
                    <div>
                        <label className="mb-1 block text-xs text-slate-500 dark:text-slate-400">每行业取前 N 只</label>
                        <input type="number" value={topN} min={10} max={200} step={10}
                            onChange={e => setTopN(Number(e.target.value) || 40)}
                            className="h-10 w-28 rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200" />
                    </div>
                    <div className="min-w-[280px] flex-1">
                        <label className="mb-1 block text-xs text-slate-500 dark:text-slate-400">指定行业（不选 = 全部 31 行业）</label>
                        <select multiple value={selected} onChange={e => setSelected(Array.from(e.target.selectedOptions, o => o.value))}
                            className="h-[88px] w-full rounded-lg border border-slate-200 bg-white px-2 py-1 text-sm text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200">
                            {industries.map(it => (
                                <option key={it.name} value={it.name}>{it.name}</option>
                            ))}
                        </select>
                    </div>
                    <button onClick={() => void run()} disabled={loading}
                        className="flex h-10 items-center gap-1.5 rounded-lg bg-blue-500 px-4 text-sm text-white transition-colors hover:bg-blue-600 disabled:opacity-50">
                        {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Star className="h-4 w-4" />}
                        开始扫描
                    </button>
                    <button onClick={() => void runCurves()} disabled={curvesLoading}
                        className="flex h-10 items-center gap-1.5 rounded-lg bg-slate-100 px-4 text-sm text-slate-600 transition-colors hover:bg-slate-200 disabled:opacity-50 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700">
                        {curvesLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : <TrendingUp className="h-4 w-4" />}
                        拉取板块曲线对比
                    </button>
                </div>
                <p className="mt-2 text-xs text-slate-400">
                    全市场首次扫描需拉取K线（每行业前 N 只，带缓存；31 行业 × 40 只约 1~2 分钟）。
                </p>
            </Card>

            {error && <ErrorBox message={error} />}
            {loading && <Spinner text="全市场扫描中（首次较慢，之后有缓存）..." />}

            {data && (
                <>
                    <Card>
                        <h3 className="mb-3 font-semibold text-slate-800 dark:text-slate-100">行业汇总（{data.count} 只）</h3>
                        <StockTable rows={data.summary} columns={['板块', '总数', '★100%', '70%', '钝化', '未触发', '失效', '领涨']} />
                    </Card>
                    <Card>
                        <h3 className="mb-3 font-semibold text-slate-800 dark:text-slate-100">第一梯队（结构 100% / 70%）</h3>
                        <StockTable rows={data.first_tier} columns={['代码', '名称', '板块', '现价', '涨跌%', '状态', '建议', '趋势', '仓位', '路径', '底部结构', '顶部结构', 'DIF', '失效线', '纠错线', '九转', '量比', '级别']} />
                    </Card>
                    <Card>
                        <h3 className="mb-3 font-semibold text-slate-800 dark:text-slate-100">第二梯队（钝化待转折）</h3>
                        <StockTable rows={data.dunhua} columns={['代码', '名称', '板块', '现价', '涨跌%', '状态', '建议', '趋势', '仓位', '路径', '底部结构', '顶部结构', 'DIF', '失效线', '纠错线', '九转', '量比', '级别']} />
                    </Card>
                </>
            )}

            {curves && curveChart.keys.length > 0 && (
                <Card>
                    <h3 className="mb-3 font-semibold text-slate-800 dark:text-slate-100">
                        各行业板块曲线对比（等权合成，近 120 个交易日归一）
                    </h3>
                    <div className="h-80 w-full">
                        <ResponsiveContainer width="100%" height="100%">
                            <LineChart data={curveChart.data} margin={{ top: 5, right: 20, bottom: 5, left: 0 }}>
                                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.2)" />
                                <XAxis dataKey="date" tick={{ fontSize: 11 }} minTickGap={40} />
                                <YAxis domain={['auto', 'auto']} tick={{ fontSize: 11 }} width={56} />
                                <Tooltip />
                                <Legend wrapperStyle={{ fontSize: 12 }} />
                                {curveChart.keys.map((k, i) => (
                                    <Line key={k} type="monotone" dataKey={k} stroke={PALETTE[i % PALETTE.length]}
                                        dot={false} strokeWidth={1.4} connectNulls />
                                ))}
                            </LineChart>
                        </ResponsiveContainer>
                    </div>
                    <div className="mt-4 overflow-x-auto">
                        <table className="w-full">
                            <thead>
                                <tr className="border-b border-slate-200 dark:border-slate-700">
                                    {['板块', '成分', '5日%', '20日%', '今日广度%', '板块结构'].map(h => (
                                        <th key={h} className="py-2 px-3 text-left text-xs font-medium text-slate-500 dark:text-slate-400">{h}</th>
                                    ))}
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-100 dark:divide-slate-700/60">
                                {curves.rows.map(r => (
                                    <tr key={r.industry} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                                        <td className="py-2 px-3 text-sm text-slate-700 dark:text-slate-200">{r.industry}</td>
                                        <td className="py-2 px-3 text-sm text-slate-500">{r.members}</td>
                                        <td className={`py-2 px-3 text-sm ${(r.pct5 ?? 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{r.pct5 ?? '—'}%</td>
                                        <td className={`py-2 px-3 text-sm ${(r.pct20 ?? 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{r.pct20 ?? '—'}%</td>
                                        <td className="py-2 px-3 text-sm text-slate-500">{r.breadth ?? '—'}%</td>
                                        <td className="max-w-[260px] truncate py-2 px-3 text-sm text-slate-600 dark:text-slate-300">{r.structure}</td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </Card>
            )}
        </div>
    )
}

// ─────────────────────────── 我的持仓 ───────────────────────────

const XU_PORTFOLIO_KEY = 'xu-portfolio'

// 持仓分析结果的内存缓存（切换标签页不丢；仅在清单/参数变化或点「刷新」时重新加载）
let portfolioCache: { key: string; at: number; data: XuPortfolioResponse } | null = null

function portfolioCacheKey(tokens: string[], asof: string, fwdDays: number, simulate: boolean): string {
    return `${tokens.join(',')}|${asof}|${fwdDays}|${simulate ? 1 : 0}`
}

function loadPortfolioTokens(): string[] {
    try {
        const raw = localStorage.getItem(XU_PORTFOLIO_KEY)
        const arr: unknown = raw ? JSON.parse(raw) : []
        return Array.isArray(arr) ? arr.map(String) : []
    } catch {
        return []
    }
}

function savePortfolioTokens(tokens: string[]) {
    try {
        localStorage.setItem(XU_PORTFOLIO_KEY, JSON.stringify(tokens))
    } catch {
        // localStorage 不可用时忽略（仅本次会话内有效）
    }
}

// URL 导入持仓：/xu?portfolio=名称1,代码2,...（模块加载时执行，合并去重后清理地址栏参数）
function importPortfolioFromUrl(): boolean {
    try {
        const params = new URLSearchParams(window.location.search)
        const raw = params.get('portfolio')
        if (!raw) return false
        const parts = raw.split(/[,\s，、;；]+/).map(s => s.trim()).filter(Boolean)
        if (parts.length) {
            savePortfolioTokens(Array.from(new Set([...loadPortfolioTokens(), ...parts])))
        }
        params.delete('portfolio')
        const qs = params.toString()
        window.history.replaceState({}, '', window.location.pathname + (qs ? `?${qs}` : ''))
        return true
    } catch {
        return false
    }
}

const XU_URL_IMPORTED = importPortfolioFromUrl()

function PortfolioTab() {
    const [tokens, setTokens] = useState<string[]>(() => loadPortfolioTokens())
    const [input, setInput] = useState('')
    const [asof, setAsof] = useState('')
    const [fwdDays, setFwdDays] = useState(0)
    const [simulate, setSimulate] = useState(false)
    const todayStr = useMemo(() => {
        const d = new Date()
        return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    }, [])
    const [data, setData] = useState<XuPortfolioResponse | null>(null)
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState('')

    const [loadedAt, setLoadedAt] = useState<number | null>(null)

    const refresh = useCallback(async (list: string[], force = false) => {
        if (!list.length) {
            setData(null); portfolioCache = null; setLoadedAt(null)
            return
        }
        const key = portfolioCacheKey(list, asof, fwdDays, simulate)
        if (!force && portfolioCache?.key === key) {
            // 命中内存缓存：切换标签页/返回时秒开，不重新分析
            setData(portfolioCache.data); setLoadedAt(portfolioCache.at)
            return
        }
        setLoading(true); setError('')
        try {
            const resp = await api.getXuPortfolio(list, force, asof || undefined, fwdDays, simulate)
            const at = Date.now()
            portfolioCache = { key, at, data: resp }
            setData(resp); setLoadedAt(at)
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e))
        } finally {
            setLoading(false)
        }
    }, [asof, fwdDays, simulate])

    const syncedRef = useRef(false)
    const syncToServer = useCallback(async (list: string[]) => {
        try {
            const r = await api.saveXuPortfolioSaved(list, false)
            // 服务端会把名称/代码归一化为 6 位代码并去重，若发生变化则同步回本地
            if (r?.tokens && (r.tokens.length !== list.length || r.tokens.some((t, i) => t !== list[i]))) {
                setTokens(r.tokens); savePortfolioTokens(r.tokens)
            }
        } catch {
            // 服务端不可用时忽略（本地 localStorage 仍生效）
        }
    }, [])

    useEffect(() => {
        const boot = async () => {
            let list = loadPortfolioTokens()
            if (!syncedRef.current) {
                syncedRef.current = true
                try {
                    // 与服务端保存的清单合并（服务端可用接口导入/分享）
                    const srv = await api.getXuPortfolioSaved()
                    const merged = Array.from(new Set([...list, ...(srv.tokens ?? [])]))
                    if (merged.length !== list.length) {
                        list = merged
                        setTokens(list); savePortfolioTokens(list)
                        void syncToServer(list)
                    }
                } catch {
                    // 离线时忽略
                }
            }
            if (list.length) void refresh(list)
        }
        void boot()
    }, [refresh, syncToServer])

    const addTokens = () => {
        const parts = input.split(/[,\s，、;；\n]+/).map(s => s.trim()).filter(Boolean)
        if (!parts.length) return
        const merged = Array.from(new Set([...tokens, ...parts]))
        setTokens(merged); savePortfolioTokens(merged); setInput('')
        void syncToServer(merged)
        void refresh(merged)
    }

    const removeToken = (t: string) => {
        const merged = tokens.filter(x => x !== t)
        setTokens(merged); savePortfolioTokens(merged)
        void syncToServer(merged)
        if (merged.length) void refresh(merged)
        else setData(null)
    }

    const clearAll = () => {
        setTokens([]); savePortfolioTokens([]); setData(null)
        void syncToServer([])
    }

    // ── 持仓日报 ──
    const [digestLoading, setDigestLoading] = useState(false)
    const [digestMsg, setDigestMsg] = useState('')
    const runDigest = async () => {
        setDigestLoading(true); setDigestMsg('')
        try {
            const r = await api.generateXuDigest(asof || undefined)
            setDigestMsg(`已生成 ${r.trade_date} 持仓日报：趋势 ${r.counts.trend} 只 / 底部钝化 ${r.counts.dunhua} 只 / 底部结构 ${r.counts.struct} 只`)
        } catch (e) {
            setDigestMsg(e instanceof Error ? e.message : String(e))
        } finally {
            setDigestLoading(false)
        }
    }

    // ── 表头排序 ──
    const [sortKey, setSortKey] = useState('')
    const [sortAsc, setSortAsc] = useState(true)
    const STATUS_RANK: Record<string, number> = { '100': 0, '70': 1, dunhua: 2, idle: 3, invalid: 4, none: 5 }
    const PATH_RANK: Record<string, number> = { '结构': 0, '趋势': 1, '等待': 2 }

    const sortValue = (it: XuPortfolioItem, key: string): number | string => {
        switch (key) {
            case '名称': return it.name
            case '代码': return it.code
            case '行业': return it.industry ?? '~'
            case '现价': return it.close
            case '涨跌%': return it.pct ?? 0
            case '状态': return it.verdict
            case '建议': return it.advice ?? ''
            case '趋势': return (it.short_state === '红' ? 0 : 10) + (it.long_state === '粉' ? 0 : 1)
            case '仓位': return -(it.position_pct ?? -1)
            case '路径': return PATH_RANK[it.active_path] ?? 9
            case '底部': return STATUS_RANK[it.bottom_status] ?? 9
            case '顶部': return STATUS_RANK[it.top_status] ?? 9
            case 'DIF': return it.dif
            case '失效线': return it.fail_line ?? -Infinity
            case '纠错线': return it.correction_line ?? -Infinity
            case '九转': return it.td_bottom * 100 + it.td_top
            case '量比': return it.vol_ratio ?? -1
            case '级别': return it.level ?? ''
            case '回测': return parseFloat(String(it.fwd_text ?? '').replace(/[^0-9.+-]/g, '')) || 0
            default: return 0
        }
    }

    const sortedItems = useMemo(() => {
        if (!data?.items) return []
        if (!sortKey) return data.items
        const arr = [...data.items]
        arr.sort((a, b) => {
            const va = sortValue(a, sortKey), vb = sortValue(b, sortKey)
            const cmp = typeof va === 'number' && typeof vb === 'number'
                ? va - vb
                : String(va).localeCompare(String(vb), 'zh')
            return sortAsc ? cmp : -cmp
        })
        return arr
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [data, sortKey, sortAsc])

    const toggleSort = (key: string) => {
        if (sortKey === key) setSortAsc(!sortAsc)
        else { setSortKey(key); setSortAsc(!['涨跌%', '回测', '量比'].includes(key)) }
    }

    return (
        <div className="space-y-5">
            <Card>
                <label className="mb-1 block text-xs text-slate-500 dark:text-slate-400">
                    输入股票名称或代码（可一次输入多个：逗号 / 空格 / 换行分隔）
                </label>
                <div className="flex flex-wrap items-start gap-3">
                    <textarea
                        value={input}
                        onChange={e => setInput(e.target.value)}
                        onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); addTokens() } }}
                        placeholder="如：比亚迪 603019 600519.SH 浪潮信息（Ctrl/⌘ + Enter 快速添加）"
                        className="h-20 w-full max-w-2xl rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
                    />
                    <div className="flex flex-wrap gap-2">
                        <button onClick={addTokens}
                            className="flex h-10 items-center gap-1.5 rounded-lg bg-blue-500 px-4 text-sm text-white transition-colors hover:bg-blue-600">
                            <Plus className="h-4 w-4" /> 添加并追踪
                        </button>
                        <button onClick={() => void refresh(tokens, true)} disabled={!tokens.length || loading}
                            title="重新分析全部持仓（服务端缓存也会强制刷新）"
                            className="flex h-10 items-center gap-1.5 rounded-lg bg-slate-100 px-4 text-sm text-slate-600 transition-colors hover:bg-slate-200 disabled:opacity-50 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700">
                            {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />} 刷新
                        </button>
                        {loadedAt && !loading && (
                            <span className="flex h-10 items-center text-xs text-slate-400"
                                title="当前显示的是缓存结果（切换标签页不重算）；点「刷新」重新分析">
                                缓存于 {new Date(loadedAt).toLocaleTimeString('zh-CN', { hour12: false })} · 切页不重算
                            </span>
                        )}
                        <button onClick={clearAll} disabled={!tokens.length}
                            className="flex h-10 items-center gap-1.5 rounded-lg bg-slate-100 px-4 text-sm text-slate-600 transition-colors hover:bg-slate-200 disabled:opacity-50 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700">
                            <Trash2 className="h-4 w-4" /> 清空
                        </button>
                    </div>
                </div>
                <div className="mt-3 flex flex-wrap items-end gap-3">
                    <div>
                        <label className="mb-1 block text-xs text-slate-500 dark:text-slate-400">截止日期（回测，留空=最新）</label>
                        <div className="flex items-center gap-2">
                            <input type="date" value={asof} max={todayStr}
                                onChange={e => setAsof(e.target.value)}
                                className="h-10 rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200" />
                            {asof && (
                                <button onClick={() => setAsof('')} title="清除（回到最新）"
                                    className="text-xs text-slate-400 hover:text-rose-500">清除</button>
                            )}
                        </div>
                    </div>
                    <div>
                        <label className="mb-1 block text-xs text-slate-500 dark:text-slate-400">回测观察（截止日后）</label>
                        <select value={fwdDays} onChange={e => setFwdDays(Number(e.target.value))}
                            className="h-10 rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200">
                            <option value={0}>不观察</option>
                            {[1, 3, 5, 10, 20].map(d => <option key={d} value={d}>+{d} 个交易日</option>)}
                        </select>
                    </div>
                    <label className="flex h-10 cursor-pointer items-center gap-2 text-sm text-slate-600 dark:text-slate-300"
                        title="从截止日出发，逐日按规则链模拟：结构买卖 → 纠错 → 趋势离场（二元仓位、收盘价成交、窗口=截止日后60根）">
                        <input type="checkbox" checked={simulate} onChange={e => setSimulate(e.target.checked)}
                            className="h-4 w-4" />
                        按规则模拟
                    </label>
                    <button onClick={() => void runDigest()} disabled={digestLoading}
                        title="汇总当日「形成趋势」与「出现底部钝化」的持仓（含行业），写入 Reports"
                        className="flex h-10 items-center gap-1.5 rounded-lg bg-slate-100 px-4 text-sm text-slate-600 transition-colors hover:bg-slate-200 disabled:opacity-50 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700">
                        {digestLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : <FileText className="h-4 w-4" />}
                        生成持仓日报
                    </button>
                    <p className="text-xs text-slate-400">
                        设定截止日期后，每只持仓按该日截断重算（结构/趋势/仓位均为该日状态）；回测观察=截止日后 N 日的机械持有表现，按规则模拟=逐日按规则链操作的系统表现。
                    </p>
                </div>
                {(fwdDays > 0 || simulate) && !asof && (
                    <p className="mt-2 text-xs text-amber-600 dark:text-amber-400">
                        ⚠ 回测观察 / 按规则模拟都需要先设置「<b>截止日期</b>」（起点）——没有起点就没有"之后的K线"可计算，对应列会显示「—」。
                    </p>
                )}
                {digestMsg && (
                    <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
                        {digestMsg}　<a href="/reports" className="text-blue-500 hover:underline">去 Reports 查看 →</a>
                    </p>
                )}
                <p className="mt-2 text-xs text-slate-400">
                    列表保存在浏览器本地（localStorage）；名称/代码自动解析。指标口径：徐氏结构（钝化 → DIF转折70% → 金叉100% → 纠错线）＋
                    <span className="text-slate-500 dark:text-slate-400">双路径（有结构按结构买，没结构就过趋势买）</span>——
                    「趋势」列显示是否过趋势及距离：<b>未过(差x%)</b>=距突破还差 x%，<b>已过(距破x%)</b>=距破位还有 x%（短=短线 EMA(H/L,25)、长=长线 EMA(H/L,90)）；
                    「仓位」列按四象限判定（长粉+短红=满仓 / 长粉+短绿=6成 / 长蓝+短红=4成 / 长蓝+短绿=空仓），「路径」列指示当前走哪条路。
                    「截止日期 + 回测观察」与板块扫描同口径：按截止日截断重算，选择观察天数后显示「回测」列（收益%｜之后那天的结构状态，悬停看详情）。
                </p>
            </Card>

            {error && <ErrorBox message={error} />}
            {loading && <Spinner text="分析持仓中..." />}

            {data && data.unresolved.length > 0 && (
                <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-700 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300">
                    未能解析：{data.unresolved.join('、')}
                </div>
            )}

            {data && data.items.length > 0 && (
                <Card>
                    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                        <h3 className="font-semibold text-slate-800 dark:text-slate-100">我的持仓（{data.count} 只）</h3>
                        <span className="text-xs text-slate-400">数据截至 {data.items[0]?.asof}</span>
                    </div>
                    <div className="overflow-x-auto">
                        <table className="w-full">
                            <thead>
                                <tr className="border-b border-slate-200 dark:border-slate-700">
                                    {['名称', '代码', '行业', '现价', '涨跌%', '状态', '建议', '趋势', '仓位', '路径', '底部', '顶部', 'DIF', '失效线', '纠错线', '九转', '量比', '级别', ...(fwdDays > 0 ? ['回测'] : []), ...(simulate ? ['规则模拟'] : []), '操作'].map(h => (
                                        <th key={h} className="py-2 px-3 text-left text-xs font-medium text-slate-500 dark:text-slate-400">
                                            {h === '操作' ? h : (
                                                <button onClick={() => toggleSort(h)} title="点击排序（再点切换升降序）"
                                                    className="flex items-center gap-0.5 transition-colors hover:text-blue-500">
                                                    {h}
                                                    <span className={sortKey === h ? 'text-[10px] text-blue-500' : 'text-[10px] text-slate-300 dark:text-slate-600'}>
                                                        {sortKey === h ? (sortAsc ? '▲' : '▼') : '⇅'}
                                                    </span>
                                                </button>
                                            )}
                                        </th>
                                    ))}
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-100 dark:divide-slate-700/60">
                                {sortedItems.map((it: XuPortfolioItem) => (
                                    <tr key={it.code} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                                        <td className="py-2 px-3 text-sm font-medium text-slate-700 dark:text-slate-200">{it.name}</td>
                                        <td className="py-2 px-3 text-sm text-slate-500">{it.code}</td>
                                        <td className="py-2 px-3 text-sm text-slate-500">{it.industry ?? '—'}</td>
                                        <td className="py-2 px-3 text-sm text-slate-700 dark:text-slate-200">{it.close}</td>
                                        <td className={`py-2 px-3 text-sm ${(it.pct ?? 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>
                                            {(it.pct ?? 0) >= 0 ? '+' : ''}{it.pct}%
                                        </td>
                                        <td className="max-w-[240px] py-2 px-3 text-sm">
                                            <span className={`block truncate ${verdictTone(it.verdict) || 'text-slate-600 dark:text-slate-300'}`} title={it.verdict}>{it.verdict}</span>
                                        </td>
                                        <td className="max-w-[240px] py-2 px-3 text-sm">
                                            <span className={`block truncate ${verdictTone(it.advice) || 'text-slate-600 dark:text-slate-300'}`} title={it.advice ?? undefined}>{it.advice ?? '—'}</span>
                                        </td>
                                        <td className="py-2 px-3 text-sm" title={it.trend_state}>
                                            <span className={
                                                it.short_state === '红'
                                                    ? 'text-rose-500'
                                                    : it.short_state === '绿'
                                                        ? 'text-emerald-500'
                                                        : 'text-slate-400'
                                            }>{it.trend_short}</span>
                                        </td>
                                        <td className="py-2 px-3 text-sm font-medium text-slate-700 dark:text-slate-200" title={it.trend_state}>
                                            {it.position ?? '—'}
                                        </td>
                                        <td className="py-2 px-3 text-sm" title={`${it.structure_path}\n${it.trend_path}`}>
                                            <span className={`rounded-full px-2 py-0.5 text-xs ${
                                                it.active_path === '结构'
                                                    ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300'
                                                    : it.active_path === '趋势'
                                                        ? 'bg-blue-100 text-blue-700 dark:bg-blue-500/10 dark:text-blue-300'
                                                        : 'bg-slate-100 text-slate-500 dark:bg-slate-700/50 dark:text-slate-400'
                                            }`}>{it.active_path}</span>
                                        </td>
                                        <td className="py-2 px-3">
                                            <StructureBadge side={{ status: it.bottom_status, label: it.bottom_label }} />
                                        </td>
                                        <td className="py-2 px-3">
                                            <StructureBadge side={{ status: it.top_status, label: it.top_label }} />
                                        </td>
                                        <td className="py-2 px-3 text-sm text-slate-600 dark:text-slate-300">{it.dif}</td>
                                        <td className="py-2 px-3 text-sm text-slate-600 dark:text-slate-300">{it.fail_line ?? '—'}</td>
                                        <td className="py-2 px-3 text-sm text-slate-600 dark:text-slate-300">{it.correction_line ?? '—'}</td>
                                        <td className="py-2 px-3 text-sm text-slate-500"
                                            title={`原始计数：底${it.td_bottom}/顶${it.td_top}（6 起显示；9=成立；续N=9 后延续 N 天）`}>
                                            <span className={it.td_text?.includes('9') ? 'font-medium text-rose-500'
                                                : it.td_text && it.td_text !== '—' ? 'text-amber-500' : 'text-slate-400'}>
                                                {it.td_text ?? '—'}
                                            </span>
                                        </td>
                                        <td className="py-2 px-3 text-sm text-slate-500">{it.vol_ratio ?? '—'}</td>
                                        <td className="max-w-[200px] truncate py-2 px-3 text-xs text-slate-400" title={it.level ?? ''}>{it.level ?? '—'}</td>
                                        {fwdDays > 0 && (
                                            <td className="py-2 px-3 text-sm" title={it.fwd_detail ?? undefined}>
                                                <span className={it.fwd_text?.startsWith('+') ? 'font-medium text-rose-500'
                                                    : it.fwd_text?.startsWith('-') ? 'font-medium text-emerald-500' : 'text-slate-400'}>
                                                    {it.fwd_text ?? '—'}
                                                </span>
                                            </td>
                                        )}
                                        {simulate && (
                                            <td className="py-2 px-3 text-sm" title={it.sim_detail ?? undefined}>
                                                <span className={it.sim_text?.startsWith('+') ? 'font-medium text-rose-500'
                                                    : it.sim_text?.startsWith('-') ? 'font-medium text-emerald-500' : 'text-slate-400'}>
                                                    {it.sim_text ?? '—'}
                                                </span>
                                            </td>
                                        )}
                                        <td className="py-2 px-3">
                                            <button onClick={() => removeToken(it.token)} title="移除"
                                                className="rounded p-1 text-slate-400 transition-colors hover:text-rose-500">
                                                <Trash2 className="h-3.5 w-3.5" />
                                            </button>
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </Card>
            )}

            {!tokens.length && !loading && (
                <Card className="text-center">
                    <Briefcase className="mx-auto mb-2 h-8 w-8 text-slate-300 dark:text-slate-600" />
                    <p className="text-sm text-slate-400">
                        输入你的持仓（名称或代码均可，一次多个），点「添加并追踪」——之后每次打开页面都会自动刷新这些股票的徐老师指标。
                    </p>
                </Card>
            )}
        </div>
    )
}

// ─────────────────────────── 主页面 ───────────────────────────

const TABS = [
    { key: 'market', label: '大盘看板', icon: Activity },
    { key: 'sector', label: '板块扫描', icon: BarChart3 },
    { key: 'stock', label: '个股检查', icon: Search },
    { key: 'portfolio', label: '我的持仓', icon: Briefcase },
    { key: 'scan', label: '买点扫描', icon: Star },
] as const

type TabKey = (typeof TABS)[number]['key']

export default function Xu() {
    const [tab, setTab] = useState<TabKey>(() => XU_URL_IMPORTED ? 'portfolio' : 'market')
    const [industries, setIndustries] = useState<{ name: string; count: number }[]>([])
    const [sectorErr, setSectorErr] = useState('')

    useEffect(() => {
        api.getXuSectors()
            .then(r => setIndustries(r.industries ?? []))
            .catch(e => setSectorErr(e instanceof Error ? e.message : String(e)))
    }, [])

    return (
        <div className="space-y-6">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                    <h1 className="text-xl font-semibold text-slate-800 dark:text-slate-100">徐老师选股</h1>
                    <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
                        徐小明课程体系：结构量化（钝化 → DIF 转折 70% → 金叉/死叉 100% → 纠错）· 申万 31 一级行业 · 腾讯/新浪/申万直连数据
                    </p>
                </div>
            </div>

            <div className="flex flex-wrap gap-2">
                {TABS.map(t => {
                    const Icon = t.icon
                    const active = tab === t.key
                    return (
                        <button key={t.key} onClick={() => setTab(t.key)}
                            className={`flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-sm transition-colors ${
                                active
                                    ? 'bg-blue-500 text-white'
                                    : 'bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700'
                            }`}>
                            <Icon className="h-4 w-4" /> {t.label}
                        </button>
                    )
                })}
            </div>

            {sectorErr && tab !== 'market' && <ErrorBox message={`行业列表加载失败：${sectorErr}`} />}
            {tab === 'market' && <MarketTab />}
            {tab === 'sector' && <SectorTab industries={industries} />}
            {tab === 'stock' && <StockTab />}
            {tab === 'portfolio' && <PortfolioTab />}
            {tab === 'scan' && <ScanTab industries={industries} />}
        </div>
    )
}
