import { useCallback, useEffect, useMemo, useState } from 'react'
import {
    Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Line, LineChart,
    ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import {
    Activity, ArrowDownRight, ArrowUpRight, BarChart3, Globe2, Landmark,
    Loader2, RefreshCw, Timer,
} from 'lucide-react'
import { api } from '@/services/api'
import type {
    MacroBasisItem, MacroCnMarketResponse, MacroEtfItem, MacroFlowItem, MacroFundsResponse,
    MacroFutureVariety, MacroFuturesResponse, MacroHoldersResponse, MacroIndexQuote, MacroIvItem,
    MacroMonthlyResponse, MacroOptionsResponse, MacroOverseasItem, MacroOverseasResponse,
    MacroPcrItem, MacroRatesResponse, MacroSparkPoint, MacroValuationResponse,
} from '@/types'

// ──────────────────────────── 工具 ────────────────────────────
const UP = 'text-rose-500 dark:text-rose-400'
const DOWN = 'text-emerald-600 dark:text-emerald-400'
const FLAT = 'text-slate-500 dark:text-slate-400'

const chgCls = (v?: number | null) => (v == null ? FLAT : v > 0 ? UP : v < 0 ? DOWN : FLAT)

function fmtNum(v?: number | null, digits = 2): string {
    if (v == null || Number.isNaN(v)) return '—'
    return v.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function fmtSigned(v?: number | null, digits = 2, suffix = ''): string {
    if (v == null || Number.isNaN(v)) return '—'
    return `${v > 0 ? '+' : ''}${fmtNum(v, digits)}${suffix}`
}

/** 亿元 → 自动折算万亿 */
function fmtYi(v?: number | null): string {
    if (v == null) return '—'
    if (Math.abs(v) >= 10000) return `${fmtNum(v / 10000, 2)} 万亿`
    return `${fmtNum(v, 0)} 亿`
}

const TOOLTIP_STYLE = {
    background: 'rgba(15,23,42,0.92)', border: 'none', borderRadius: 8,
    color: '#e2e8f0', fontSize: 12, padding: '6px 10px',
} as const

// ──────────────────────────── 基础组件 ────────────────────────────
function MiniSpark({ points, color = '#38bdf8', height = 44 }: {
    points?: MacroSparkPoint[]; color?: string; height?: number
}) {
    if (!points || points.length < 2) return <div style={{ height }} />
    return (
        <ResponsiveContainer width="100%" height={height}>
            <AreaChart data={points} margin={{ top: 2, right: 0, bottom: 0, left: 0 }}>
                <Area type="monotone" dataKey="v" stroke={color} strokeWidth={1.5}
                    fill={color} fillOpacity={0.12} dot={false} isAnimationActive={false} />
            </AreaChart>
        </ResponsiveContainer>
    )
}

function Panel({ title, subtitle, right, children, className = '' }: {
    title: string; subtitle?: string; right?: React.ReactNode; children: React.ReactNode; className?: string
}) {
    return (
        <section className={`card ${className}`}>
            <div className="flex items-start justify-between gap-3 mb-3">
                <div>
                    <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">{title}</h2>
                    {subtitle && <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">{subtitle}</p>}
                </div>
                {right}
            </div>
            {children}
        </section>
    )
}

function Loading({ label = '加载中…' }: { label?: string }) {
    return (
        <div className="flex items-center gap-2 py-6 justify-center text-sm text-slate-400">
            <Loader2 className="w-4 h-4 animate-spin" />
            {label}
        </div>
    )
}

function ErrMsg({ msg }: { msg: string }) {
    return <div className="py-3 text-xs text-amber-600 dark:text-amber-400 break-all">数据获取失败：{msg}</div>
}

function StatCard({ label, value, unit, pct, spark, color = '#38bdf8', note, sub }: {
    label: string; value: string; unit?: string; pct?: number | null
    spark?: MacroSparkPoint[]; color?: string; note?: string; sub?: string
}) {
    return (
        <div className="rounded-xl border border-slate-200 dark:border-slate-700/70 bg-white dark:bg-slate-900/60 px-3 py-2.5 flex flex-col gap-1 min-w-0">
            <div className="flex items-center justify-between gap-1">
                <span className="text-xs text-slate-500 dark:text-slate-400 truncate" title={label}>{label}</span>
                {pct != null && (
                    <span className={`text-xs font-medium ${chgCls(pct)} flex items-center gap-0.5 flex-shrink-0`}>
                        {pct > 0 ? <ArrowUpRight className="w-3 h-3" /> : pct < 0 ? <ArrowDownRight className="w-3 h-3" /> : null}
                        {fmtSigned(pct, 2, '%')}
                    </span>
                )}
            </div>
            <div className="flex items-baseline gap-1 min-w-0">
                <span className="text-xl font-bold font-mono tabular-nums text-slate-900 dark:text-slate-50 truncate">{value}</span>
                {unit && <span className="text-[11px] text-slate-400 flex-shrink-0">{unit}</span>}
            </div>
            {sub && <div className="text-[11px] text-slate-400 truncate">{sub}</div>}
            <MiniSpark points={spark} color={color} />
            {note && <div className="text-[10px] text-slate-400 truncate" title={note}>{note}</div>}
        </div>
    )
}

interface RefreshToken { n: number; force: boolean }

function useMacroSection<T>(fetcher: (force: boolean) => Promise<T>, token: RefreshToken) {
    const [data, setData] = useState<T | null>(null)
    const [error, setError] = useState<string | null>(null)
    const [loading, setLoading] = useState(true)
    const [at, setAt] = useState('')

    useEffect(() => {
        let cancelled = false
        setLoading(true)
        fetcher(token.force)
            .then((d) => {
                if (cancelled) return
                setData(d); setError(null)
                setAt(new Date().toLocaleTimeString('zh-CN', { hour12: false }))
            })
            .catch((e) => { if (!cancelled) setError(e instanceof Error ? e.message : String(e)) })
            .finally(() => { if (!cancelled) setLoading(false) })
        return () => { cancelled = true }
    }, [fetcher, token])

    return { data, error, loading, at }
}

// ──────────────────────────── 1. 海外环境 ────────────────────────────
function OverseasSection({ token }: { token: RefreshToken }) {
    const fetcher = useCallback((f: boolean) => api.getMacroOverseas(f), [])
    const { data, error, loading } = useMacroSection<MacroOverseasResponse>(fetcher, token)

    const colorOf = (it: MacroOverseasItem) => {
        if (it.key === 'vix') return '#a855f7'
        if (it.key === 'ust10y') return '#f59e0b'
        if (it.key === 'dxy' || it.key === 'cnh') return '#38bdf8'
        if (it.key === 'a50' || it.key === 'hsi' || it.key === 'hstech' || it.key === 'hxc') return '#f43f5e'
        if (it.key === 'copper' || it.key === 'oil') return '#eab308'
        return '#38bdf8'
    }

    return (
        <Panel title="海外环境" subtitle="美元 / 汇率 / 美债 / 纳指 / 半导体 / VIX / A50期货 / 中概 / 商品"
            right={data?.errors?.length ? <span className="text-[11px] text-amber-500">部分标的缺失：{data.errors.join(', ')}</span> : null}>
            {loading && !data ? <Loading /> : error && !data ? <ErrMsg msg={error} /> : (
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-2.5">
                    {data?.items.map((it) => (
                        <StatCard key={it.key} label={it.name}
                            value={fmtNum(it.value, it.value != null && Math.abs(it.value) < 100 ? 3 : 2)}
                            unit={it.unit}
                            pct={it.pct}
                            spark={it.spark}
                            color={colorOf(it)}
                            sub={it.extra?.implied_rate != null ? `隐含利率 ${fmtNum(it.extra.implied_rate, 2)}%` : undefined}
                            note={it.note || (it.stale ? '陈旧数据（本次拉取失败）' : undefined)}
                        />
                    ))}
                </div>
            )}
        </Panel>
    )
}

// ──────────────────────────── 2. 国内大盘 ────────────────────────────
function BreadthBar({ up, down, flat }: { up: number; down: number; flat: number }) {
    const total = Math.max(up + down + flat, 1)
    return (
        <div>
            <div className="flex h-4 rounded-md overflow-hidden bg-slate-200 dark:bg-slate-700">
                <div className="bg-rose-500/80" style={{ width: `${(up / total) * 100}%` }} />
                <div className="bg-slate-400/70" style={{ width: `${(flat / total) * 100}%` }} />
                <div className="bg-emerald-500/80" style={{ width: `${(down / total) * 100}%` }} />
            </div>
            <div className="mt-1.5 flex justify-between text-xs">
                <span className={UP}>上涨 {up}</span>
                <span className={FLAT}>平盘 {flat}</span>
                <span className={DOWN}>下跌 {down}</span>
            </div>
        </div>
    )
}

function IndexCard({ q }: { q: MacroIndexQuote }) {
    return (
        <div className="rounded-lg border border-slate-200 dark:border-slate-700/70 bg-white dark:bg-slate-900/60 px-2.5 py-2">
            <div className="text-[11px] text-slate-500 dark:text-slate-400">{q.name}</div>
            <div className={`text-lg font-bold font-mono tabular-nums ${chgCls(q.pct)}`}>{fmtNum(q.price, 2)}</div>
            <div className={`text-[11px] font-mono ${chgCls(q.pct)}`}>{fmtSigned(q.pct, 2, '%')}</div>
        </div>
    )
}

function CnMarketSection({ token }: { token: RefreshToken }) {
    const fetcher = useCallback((f: boolean) => api.getMacroCnMarket(f), [])
    const { data, error, loading } = useMacroSection<MacroCnMarketResponse>(fetcher, token)
    const b = data?.breadth

    return (
        <Panel title="国内大盘" subtitle="指数 / 两市成交额 / 涨跌家数 / 涨停温度 / 上证走势">
            {loading && !data ? <Loading /> : error && !data ? <ErrMsg msg={error} /> : data && (
                <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                    <div className="lg:col-span-2 space-y-3">
                        <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                            {data.indices.map((q) => <IndexCard key={q.code} q={q} />)}
                        </div>
                        <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm">
                            <div>
                                <span className="text-slate-400 text-xs mr-1">两市成交额</span>
                                <span className="font-mono font-semibold text-slate-900 dark:text-slate-100">{fmtYi(data.turnover.total)}</span>
                                <span className="text-[11px] text-slate-400 ml-1">(沪 {fmtYi(data.turnover.sh)} / 深 {fmtYi(data.turnover.sz)})</span>
                            </div>
                            {b && (
                                <>
                                    <div className="text-xs">
                                        <span className="text-slate-400 mr-1">涨停</span>
                                        <span className={`font-mono font-semibold ${UP}`}>{b.limit_up ?? '—'}</span>
                                        {b.limit_up_lianban != null && <span className="text-[11px] text-slate-400 ml-1">含连板 {b.limit_up_lianban}</span>}
                                    </div>
                                    <div className="text-xs">
                                        <span className="text-slate-400 mr-1">跌停(近似)</span>
                                        <span className={`font-mono font-semibold ${DOWN}`}>{b.limit_down ?? '—'}</span>
                                    </div>
                                </>
                            )}
                        </div>
                        {b ? <BreadthBar up={b.up} down={b.down} flat={b.flat} /> : data.breadth_error ? <ErrMsg msg={data.breadth_error} /> : null}
                    </div>
                    <div>
                        <div className="text-xs text-slate-400 mb-1">上证指数 · 近 90 交易日</div>
                        {data.trend?.points?.length ? (
                            <ResponsiveContainer width="100%" height={180}>
                                <AreaChart data={data.trend.points} margin={{ top: 4, right: 4, bottom: 0, left: -18 }}>
                                    <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.2)" />
                                    <XAxis dataKey="d" tick={{ fontSize: 10, fill: '#94a3b8' }} interval={Math.max(Math.floor((data.trend.points.length || 90) / 6), 0)} tickLine={false} axisLine={false} />
                                    <YAxis domain={['auto', 'auto']} tick={{ fontSize: 10, fill: '#94a3b8' }} tickLine={false} axisLine={false} width={48} />
                                    <Tooltip contentStyle={TOOLTIP_STYLE} />
                                    <Area type="monotone" dataKey="v" stroke="#f43f5e" strokeWidth={1.6} fill="#f43f5e" fillOpacity={0.08} dot={false} isAnimationActive={false} name="收盘" />
                                </AreaChart>
                            </ResponsiveContainer>
                        ) : <div className="text-xs text-slate-400 py-8 text-center">暂无走势数据</div>}
                    </div>
                </div>
            )}
        </Panel>
    )
}

// ──────────────────────────── 3. 机构行为 · 期指 ────────────────────────────
const VAR_COLORS: Record<string, string> = { IF: '#f43f5e', IH: '#f59e0b', IC: '#38bdf8', IM: '#a855f7' }

function NetShortChart({ varieties }: { varieties: MacroFutureVariety[] }) {
    const data = varieties.map((v) => ({ name: `${v.code} ${v.name}`, code: v.code, net: v.net_short, chg: v.net_short_chg }))
    return (
        <ResponsiveContainer width="100%" height={170}>
            <BarChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: -10 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.2)" vertical={false} />
                <XAxis dataKey="name" tick={{ fontSize: 10, fill: '#94a3b8' }} tickLine={false} axisLine={false} />
                <YAxis tick={{ fontSize: 10, fill: '#94a3b8' }} tickLine={false} axisLine={false} width={56} />
                <Tooltip contentStyle={TOOLTIP_STYLE} formatter={(v: number) => [`${fmtNum(v, 0)} 手`, '净空单']} />
                <Bar dataKey="net" radius={[4, 4, 0, 0]} maxBarSize={46}>
                    {data.map((d) => <Cell key={d.code} fill={VAR_COLORS[d.code] || '#38bdf8'} fillOpacity={0.75} />)}
                </Bar>
            </BarChart>
        </ResponsiveContainer>
    )
}

function SeatsTable({ variety }: { variety: MacroFutureVariety }) {
    return (
        <div className="overflow-x-auto">
            <table className="w-full text-xs">
                <thead>
                    <tr className="text-slate-400 border-b border-slate-200 dark:border-slate-700">
                        <th className="text-left py-1.5 font-medium">席位</th>
                        <th className="text-right py-1.5 font-medium">多单</th>
                        <th className="text-right py-1.5 font-medium">多单增减</th>
                        <th className="text-right py-1.5 font-medium">空单</th>
                        <th className="text-right py-1.5 font-medium">空单增减</th>
                    </tr>
                </thead>
                <tbody className="font-mono tabular-nums">
                    {variety.seats.map((s, i) => (
                        <tr key={i} className="border-b border-slate-100 dark:border-slate-800/60">
                            <td className="py-1.5 text-slate-700 dark:text-slate-300 font-sans">{s.name}</td>
                            <td className="py-1.5 text-right text-slate-700 dark:text-slate-300">{fmtNum(s.long, 0)}</td>
                            <td className={`py-1.5 text-right ${chgCls(s.long_chg)}`}>{fmtSigned(s.long_chg, 0)}</td>
                            <td className="py-1.5 text-right text-slate-700 dark:text-slate-300">{fmtNum(s.short, 0)}</td>
                            <td className={`py-1.5 text-right ${chgCls(s.short_chg)}`}>{fmtSigned(s.short_chg, 0)}</td>
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    )
}

function FuturesSection({ token }: { token: RefreshToken }) {
    const fetcher = useCallback((f: boolean) => api.getMacroFutures(f), [])
    const { data, error, loading } = useMacroSection<MacroFuturesResponse>(fetcher, token)
    const [active, setActive] = useState('IF')

    const pos = data?.positions
    const basis = data?.basis
    const activeVariety = pos?.varieties.find((v) => v.code === active) || pos?.varieties[0]

    const basisRows = useMemo(() => {
        if (!basis?.history) return []
        const map = new Map<string, Record<string, number | string>>()
        for (const [code, pts] of Object.entries(basis.history)) {
            for (const p of pts) {
                const row = map.get(p.d) || { d: p.d }
                row[code] = p.v
                map.set(p.d, row)
            }
        }
        return Array.from(map.values())
    }, [basis])

    return (
        <Panel title="机构行为 · 股指期货" subtitle="中金所前20席位多空持仓及增减（关注哪些.md 极高优先级）">
            {loading && !data ? <Loading label="加载期指持仓/基差…" /> : error && !data ? <ErrMsg msg={error} /> : data && (
                <div className="space-y-4">
                    {pos ? (
                        <>
                            <div className="flex items-center gap-2 text-xs text-slate-400">
                                <span className="badge bg-slate-100 dark:bg-slate-800 text-slate-500 dark:text-slate-400">持仓日期 {pos.date}</span>
                                <span>净空单 = 前20席位空头合计 − 多头合计；变化 = 较上一交易日</span>
                            </div>
                            <div className="overflow-x-auto">
                                <table className="w-full text-xs">
                                    <thead>
                                        <tr className="text-slate-400 border-b border-slate-200 dark:border-slate-700">
                                            <th className="text-left py-1.5 font-medium">品种</th>
                                            <th className="text-left py-1.5 font-medium">主力合约</th>
                                            <th className="text-right py-1.5 font-medium">多头持仓</th>
                                            <th className="text-right py-1.5 font-medium">空头持仓</th>
                                            <th className="text-right py-1.5 font-medium">净空单</th>
                                            <th className="text-right py-1.5 font-medium">净空变化</th>
                                            <th className="text-right py-1.5 font-medium">空头增减</th>
                                        </tr>
                                    </thead>
                                    <tbody className="font-mono tabular-nums">
                                        {pos.varieties.map((v) => (
                                            <tr key={v.code} className="border-b border-slate-100 dark:border-slate-800/60">
                                                <td className="py-2">
                                                    <span className="font-sans font-semibold" style={{ color: VAR_COLORS[v.code] }}>{v.code}</span>
                                                    <span className="font-sans text-slate-500 ml-1">{v.name}</span>
                                                </td>
                                                <td className="py-2 text-slate-500">{v.contract}</td>
                                                <td className="py-2 text-right text-slate-700 dark:text-slate-300">{fmtNum(v.long, 0)}</td>
                                                <td className="py-2 text-right text-slate-700 dark:text-slate-300">{fmtNum(v.short, 0)}</td>
                                                <td className="py-2 text-right font-semibold text-slate-900 dark:text-slate-100">{fmtNum(v.net_short, 0)}</td>
                                                <td className={`py-2 text-right font-semibold ${chgCls(v.net_short_chg)}`}>{fmtSigned(v.net_short_chg, 0)}</td>
                                                <td className={`py-2 text-right ${chgCls(v.short_chg)}`}>{fmtSigned(v.short_chg, 0)}</td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                                <div>
                                    <div className="text-xs text-slate-400 mb-1">净空单（手）</div>
                                    <NetShortChart varieties={pos.varieties} />
                                </div>
                                <div>
                                    <div className="flex items-center gap-2 mb-1">
                                        <span className="text-xs text-slate-400">席位明细</span>
                                        <div className="flex gap-1">
                                            {pos.varieties.map((v) => (
                                                <button key={v.code} onClick={() => setActive(v.code)}
                                                    className={`px-2 py-0.5 rounded text-[11px] font-medium transition-colors ${activeVariety?.code === v.code
                                                        ? 'bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900'
                                                        : 'bg-slate-100 dark:bg-slate-800 text-slate-500 hover:text-slate-800 dark:hover:text-slate-200'}`}>
                                                    {v.code}
                                                </button>
                                            ))}
                                        </div>
                                    </div>
                                    {activeVariety && <SeatsTable variety={activeVariety} />}
                                </div>
                            </div>
                        </>
                    ) : <ErrMsg msg={data.positions_error || '持仓数据不可用'} />}

                    {basis ? (
                        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 pt-2 border-t border-slate-100 dark:border-slate-800">
                            <div className="space-y-2">
                                <div className="text-xs text-slate-400">主力基差（期货 − 现货，负值 = 贴水）</div>
                                {basis.items.map((it: MacroBasisItem) => (
                                    <div key={it.code} className="flex items-center justify-between text-sm">
                                        <span className="text-slate-500">
                                            <span className="font-semibold" style={{ color: VAR_COLORS[it.code] }}>{it.code}</span> {it.name}
                                        </span>
                                        <span className="font-mono tabular-nums">
                                            <span className="text-slate-700 dark:text-slate-300">{fmtNum(it.basis, 1)} 点</span>
                                            <span className={`ml-2 ${chgCls(it.basis_rate)}`}>{fmtSigned(it.basis_rate, 2, '%')}</span>
                                        </span>
                                    </div>
                                ))}
                                <div className="text-[10px] text-slate-400">口径：新浪主力连续日线 vs 指数收盘（{basis.items[0]?.date}）</div>
                            </div>
                            <div className="lg:col-span-2">
                                <div className="text-xs text-slate-400 mb-1">基差率走势（%，近 60 交易日）</div>
                                <ResponsiveContainer width="100%" height={170}>
                                    <LineChart data={basisRows} margin={{ top: 4, right: 4, bottom: 0, left: -14 }}>
                                        <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.2)" />
                                        <XAxis dataKey="d" tick={{ fontSize: 10, fill: '#94a3b8' }} interval={Math.max(Math.floor(basisRows.length / 6), 0)} tickLine={false} axisLine={false} />
                                        <YAxis tick={{ fontSize: 10, fill: '#94a3b8' }} tickLine={false} axisLine={false} width={52} />
                                        <Tooltip contentStyle={TOOLTIP_STYLE} formatter={(v: number) => [`${fmtNum(v, 2)}%`, '']} />
                                        {Object.keys(VAR_COLORS).map((code) => (
                                            <Line key={code} type="monotone" dataKey={code} stroke={VAR_COLORS[code]} strokeWidth={1.6} dot={false} isAnimationActive={false} connectNulls />
                                        ))}
                                    </LineChart>
                                </ResponsiveContainer>
                            </div>
                        </div>
                    ) : <ErrMsg msg={data.basis_error || '基差数据不可用'} />}
                </div>
            )}
        </Panel>
    )
}

// ──────────────────────────── 4. 期权 ────────────────────────────
function PcrTable({ items }: { items: MacroPcrItem[] }) {
    return (
        <div className="overflow-x-auto">
            <table className="w-full text-xs">
                <thead>
                    <tr className="text-slate-400 border-b border-slate-200 dark:border-slate-700">
                        <th className="text-left py-1.5 font-medium">标的</th>
                        <th className="text-right py-1.5 font-medium">认购成交</th>
                        <th className="text-right py-1.5 font-medium">认沽成交</th>
                        <th className="text-right py-1.5 font-medium">成交PCR</th>
                        <th className="text-right py-1.5 font-medium">持仓PCR</th>
                    </tr>
                </thead>
                <tbody className="font-mono tabular-nums">
                    {items.map((p) => (
                        <tr key={p.name} className="border-b border-slate-100 dark:border-slate-800/60">
                            <td className="py-1.5 font-sans text-slate-700 dark:text-slate-300">{p.name}股指期权</td>
                            <td className="py-1.5 text-right text-slate-500">{fmtNum(p.call_vol, 0)}</td>
                            <td className="py-1.5 text-right text-slate-500">{fmtNum(p.put_vol, 0)}</td>
                            <td className={`py-1.5 text-right font-semibold ${p.vol_pcr != null && p.vol_pcr > 1 ? DOWN : UP}`}>{fmtNum(p.vol_pcr, 2)}</td>
                            <td className="py-1.5 text-right text-slate-700 dark:text-slate-300">{fmtNum(p.oi_pcr, 2)}</td>
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    )
}

function OptionsSection({ token }: { token: RefreshToken }) {
    const fetcher = useCallback((f: boolean) => api.getMacroOptions(f), [])
    const { data, error, loading } = useMacroSection<MacroOptionsResponse>(fetcher, token)

    return (
        <Panel title="期权 · 隐含波动率与 PCR" subtitle="QVIX（越高 = 风险定价越贵）/ 股指期权认沽认购比">
            {loading && !data ? <Loading /> : error && !data ? <ErrMsg msg={error} /> : data && (
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                    <div>
                        {data.iv?.items?.length ? (
                            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
                                {data.iv.items.map((it: MacroIvItem) => (
                                    <StatCard key={it.key} label={`${it.name} QVIX`}
                                        value={fmtNum(it.value, 2)} pct={it.pct} spark={it.spark}
                                        color="#a855f7" note={it.date ? `数据日 ${it.date}` : undefined} />
                                ))}
                            </div>
                        ) : <ErrMsg msg={data.iv_error || 'QVIX 数据不可用'} />}
                    </div>
                    <div>
                        <div className="text-xs text-slate-400 mb-1.5">股指期权 PCR（认沽/认购）</div>
                        {data.pcr?.items?.length ? <PcrTable items={data.pcr.items} /> : <ErrMsg msg={data.pcr_error || 'PCR 数据不可用'} />}
                        <div className="mt-2 text-[10px] text-slate-400">PCR &gt; 1 表示认沽成交/持仓多于认购，偏防御情绪；仅作辅助观察。</div>
                    </div>
                </div>
            )}
        </Panel>
    )
}

// ──────────────────────────── 5. 资金面 ────────────────────────────
function EtfTable({ items, historyDays }: { items: MacroEtfItem[]; historyDays: number }) {
    return (
        <div className="overflow-x-auto">
            <table className="w-full text-xs">
                <thead>
                    <tr className="text-slate-400 border-b border-slate-200 dark:border-slate-700">
                        <th className="text-left py-1.5 font-medium">ETF</th>
                        <th className="text-right py-1.5 font-medium">最新价</th>
                        <th className="text-right py-1.5 font-medium">涨跌幅</th>
                        <th className="text-right py-1.5 font-medium">份额(亿份)</th>
                        <th className="text-right py-1.5 font-medium">份额变化</th>
                        <th className="text-right py-1.5 font-medium">成交额</th>
                        <th className="text-right py-1.5 font-medium">折溢价</th>
                    </tr>
                </thead>
                <tbody className="font-mono tabular-nums">
                    {items.map((it) => {
                        const chg = it.chg20 ?? it.chg5 ?? it.chg
                        const chgLabel = it.chg20 != null ? '20日' : it.chg5 != null ? '5日' : it.chg_days != null && it.chg_days > 1 ? `${it.chg_days}日` : ''
                        return (
                            <tr key={it.code} className="border-b border-slate-100 dark:border-slate-800/60">
                                <td className="py-1.5">
                                    <span className="font-sans text-slate-700 dark:text-slate-300">{it.name}</span>
                                    <span className="text-slate-400 ml-1.5">{it.code}</span>
                                </td>
                                <td className="py-1.5 text-right text-slate-700 dark:text-slate-300">{fmtNum(it.price, 3)}</td>
                                <td className={`py-1.5 text-right ${chgCls(it.pct)}`}>{fmtSigned(it.pct, 2, '%')}</td>
                                <td className="py-1.5 text-right text-slate-700 dark:text-slate-300">{fmtNum(it.shares, 1)}</td>
                                <td className={`py-1.5 text-right ${chgCls(chg)}`}>
                                    {chg != null && chgLabel ? `${fmtSigned(chg, 2)} (${chgLabel})` : '—'}
                                </td>
                                <td className="py-1.5 text-right text-slate-500">{it.amount != null ? `${fmtNum(it.amount, 1)} 亿` : '—'}</td>
                                <td className="py-1.5 text-right text-slate-500">{it.discount != null ? `${fmtNum(it.discount, 2)}%` : '—'}</td>
                            </tr>
                        )
                    })}
                </tbody>
            </table>
            <div className="mt-1.5 text-[10px] text-slate-400">
                份额变化为「接入以来」累计快照（已积累 {historyDays} 天）；5日/20日净申购将随每日快照自动生成。净申购 ≈ 份额变化 × 净值。
            </div>
        </div>
    )
}

function FundsSection({ token }: { token: RefreshToken }) {
    const fetcher = useCallback((f: boolean) => api.getMacroFunds(f), [])
    const { data, error, loading } = useMacroSection<MacroFundsResponse>(fetcher, token)

    return (
        <Panel title="资金面 · 两融 / ETF / 北向" subtitle="杠杆资金 + 宽基ETF份额 + 沪深股通">
            {loading && !data ? <Loading label="加载两融/ETF/北向…" /> : error && !data ? <ErrMsg msg={error} /> : data && (
                <div className="space-y-4">
                    <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                        <div>
                            {data.margin ? (
                                <>
                                    <div className="flex flex-wrap items-baseline gap-x-5 gap-y-1 mb-2">
                                        <div>
                                            <span className="text-xs text-slate-400 mr-1">两市融资余额</span>
                                            <span className="text-lg font-bold font-mono text-slate-900 dark:text-slate-50">{fmtYi(data.margin.total_balance)}</span>
                                        </div>
                                        <div className="text-xs text-slate-400">
                                            沪 {fmtYi(data.margin.sse_balance)} · 深 {fmtYi(data.margin.szse?.balance)} · 数据日 {data.margin.date}
                                        </div>
                                    </div>
                                    <ResponsiveContainer width="100%" height={150}>
                                        <LineChart data={data.margin.history} margin={{ top: 4, right: 4, bottom: 0, left: -14 }}>
                                            <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.2)" />
                                            <XAxis dataKey="d" tick={{ fontSize: 10, fill: '#94a3b8' }} interval={Math.max(Math.floor(data.margin.history.length / 6), 0)} tickLine={false} axisLine={false} />
                                            <YAxis domain={['auto', 'auto']} tick={{ fontSize: 10, fill: '#94a3b8' }} tickLine={false} axisLine={false} width={58} />
                                            <Tooltip contentStyle={TOOLTIP_STYLE} />
                                            <Line type="monotone" dataKey="balance" stroke="#f59e0b" strokeWidth={1.6} dot={false} isAnimationActive={false} name="沪市融资余额(亿)" />
                                            <Line type="monotone" dataKey="buy" stroke="#38bdf8" strokeWidth={1.2} dot={false} isAnimationActive={false} name="沪市融资买入额(亿)" />
                                        </LineChart>
                                    </ResponsiveContainer>
                                </>
                            ) : <ErrMsg msg={data.margin_error || '两融数据不可用'} />}
                        </div>
                        <div>
                            {data.northbound?.summary?.length ? (
                                <>
                                    <div className="text-xs text-slate-400 mb-1.5">沪深股通（北向净买入自 2024-08 起停披，展示成分股涨跌）</div>
                                    <table className="w-full text-xs mb-2">
                                        <thead>
                                            <tr className="text-slate-400 border-b border-slate-200 dark:border-slate-700">
                                                <th className="text-left py-1 font-medium">通道</th>
                                                <th className="text-right py-1 font-medium">上涨</th>
                                                <th className="text-right py-1 font-medium">下跌</th>
                                                <th className="text-right py-1 font-medium">参考指数</th>
                                                <th className="text-right py-1 font-medium">指数涨跌</th>
                                            </tr>
                                        </thead>
                                        <tbody className="font-mono tabular-nums">
                                            {data.northbound.summary.filter((s) => s.dir === '北向').map((s) => (
                                                <tr key={s.board} className="border-b border-slate-100 dark:border-slate-800/60">
                                                    <td className="py-1.5 font-sans text-slate-700 dark:text-slate-300">{s.board}</td>
                                                    <td className={`py-1.5 text-right ${UP}`}>{s.up ?? '—'}</td>
                                                    <td className={`py-1.5 text-right ${DOWN}`}>{s.down ?? '—'}</td>
                                                    <td className="py-1.5 text-right font-sans text-slate-500">{s.index}</td>
                                                    <td className={`py-1.5 text-right ${chgCls(s.index_pct)}`}>{fmtSigned(s.index_pct, 2, '%')}</td>
                                                </tr>
                                            ))}
                                        </tbody>
                                    </table>
                                    {data.northbound.hist?.length ? (
                                        <>
                                            <div className="text-xs text-slate-400 mb-1">北向成交净买额（历史，停披前）</div>
                                            <ResponsiveContainer width="100%" height={110}>
                                                <AreaChart data={data.northbound.hist} margin={{ top: 2, right: 4, bottom: 0, left: -14 }}>
                                                    <XAxis dataKey="d" tick={{ fontSize: 10, fill: '#94a3b8' }} interval={Math.max(Math.floor(data.northbound.hist.length / 5), 0)} tickLine={false} axisLine={false} />
                                                    <YAxis tick={{ fontSize: 10, fill: '#94a3b8' }} tickLine={false} axisLine={false} width={50} />
                                                    <Tooltip contentStyle={TOOLTIP_STYLE} formatter={(v: number) => [`${fmtNum(v, 2)} 亿`, '净买额']} />
                                                    <Area type="monotone" dataKey="v" stroke="#f43f5e" strokeWidth={1.4} fill="#f43f5e" fillOpacity={0.08} dot={false} isAnimationActive={false} />
                                                </AreaChart>
                                            </ResponsiveContainer>
                                        </>
                                    ) : null}
                                    {data.northbound.note && <div className="text-[10px] text-slate-400 mt-1">{data.northbound.note}</div>}
                                </>
                            ) : <ErrMsg msg={data.northbound_error || '北向数据不可用'} />}
                        </div>
                    </div>
                    <div>
                        <div className="text-xs text-slate-400 mb-1.5">宽基 ETF 份额（{data.etf?.date}）</div>
                        {data.etf?.items?.length ? <EtfTable items={data.etf.items} historyDays={data.etf.history_days} /> : <ErrMsg msg={data.etf_error || 'ETF 数据不可用'} />}
                    </div>
                </div>
            )}
        </Panel>
    )
}

// ──────────────────────────── 6. 利率与宏观 ────────────────────────────
function RatesMacroSection({ token }: { token: RefreshToken }) {
    const ratesFetcher = useCallback((f: boolean) => api.getMacroRates(f), [])
    const monthlyFetcher = useCallback((f: boolean) => api.getMacroMonthly(f), [])
    const rates = useMacroSection<MacroRatesResponse>(ratesFetcher, token)
    const monthly = useMacroSection<MacroMonthlyResponse>(monthlyFetcher, token)

    const moneyRows = useMemo(() => {
        const m = monthly.data?.money
        if (!m) return []
        return m.months.map((mo, i) => ({ m: mo, m1: m.m1[i], m2: m.m2[i] }))
    }, [monthly.data])

    return (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <Panel title="银行间利率" subtitle="回购定盘利率（FR007 为银行间 7 天回购，FDR007 即 DR007 定盘口径）">
                {rates.loading && !rates.data ? <Loading /> : rates.error && !rates.data ? <ErrMsg msg={rates.error} /> : rates.data && (
                    <div className="space-y-3">
                        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                            {rates.data.items.map((it) => (
                                <div key={it.key} className="rounded-lg border border-slate-200 dark:border-slate-700/70 bg-white dark:bg-slate-900/60 px-2.5 py-2">
                                    <div className="text-[11px] text-slate-500 dark:text-slate-400 truncate">{it.name}</div>
                                    <div className="text-lg font-bold font-mono text-slate-900 dark:text-slate-50">{fmtNum(it.value, 3)}%</div>
                                    <div className={`text-[11px] font-mono ${chgCls(it.chg)}`}>{fmtSigned(it.chg, 3)}</div>
                                </div>
                            ))}
                        </div>
                        <ResponsiveContainer width="100%" height={140}>
                            <LineChart data={rates.data.history} margin={{ top: 4, right: 4, bottom: 0, left: -18 }}>
                                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.2)" />
                                <XAxis dataKey="d" tick={{ fontSize: 10, fill: '#94a3b8' }} interval={Math.max(Math.floor(rates.data.history.length / 6), 0)} tickLine={false} axisLine={false} />
                                <YAxis domain={['auto', 'auto']} tick={{ fontSize: 10, fill: '#94a3b8' }} tickLine={false} axisLine={false} width={44} />
                                <Tooltip contentStyle={TOOLTIP_STYLE} formatter={(v: number) => [`${fmtNum(v, 3)}%`, '']} />
                                <Line type="monotone" dataKey="fr007" stroke="#38bdf8" strokeWidth={1.6} dot={false} isAnimationActive={false} name="FR007" connectNulls />
                                <Line type="monotone" dataKey="fdr007" stroke="#a855f7" strokeWidth={1.6} dot={false} isAnimationActive={false} name="FDR007" connectNulls />
                            </LineChart>
                        </ResponsiveContainer>
                        <div className="text-[10px] text-slate-400">{rates.data.note || `数据日 ${rates.data.date}`}</div>
                    </div>
                )}
            </Panel>

            <Panel title="宏观月度" subtitle="社融增量（亿元）与 M1/M2 同比（%）">
                {monthly.loading && !monthly.data ? <Loading /> : monthly.error && !monthly.data ? <ErrMsg msg={monthly.error} /> : monthly.data && (
                    <div className="space-y-3">
                        {monthly.data.shrzgm?.length ? (
                            <>
                                <div className="text-xs text-slate-400">社会融资规模增量</div>
                                <ResponsiveContainer width="100%" height={130}>
                                    <BarChart data={monthly.data.shrzgm} margin={{ top: 4, right: 4, bottom: 0, left: -10 }}>
                                        <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.2)" vertical={false} />
                                        <XAxis dataKey="month" tick={{ fontSize: 10, fill: '#94a3b8' }} tickLine={false} axisLine={false} />
                                        <YAxis tick={{ fontSize: 10, fill: '#94a3b8' }} tickLine={false} axisLine={false} width={54} />
                                        <Tooltip contentStyle={TOOLTIP_STYLE} formatter={(v: number) => [`${fmtNum(v, 0)} 亿`, '社融增量']} />
                                        <Bar dataKey="value" fill="#38bdf8" fillOpacity={0.75} radius={[3, 3, 0, 0]} maxBarSize={26} />
                                    </BarChart>
                                </ResponsiveContainer>
                            </>
                        ) : monthly.data.shrzgm_error ? <ErrMsg msg={monthly.data.shrzgm_error} /> : null}
                        {moneyRows.length ? (
                            <>
                                <div className="text-xs text-slate-400">M1 / M2 同比</div>
                                <ResponsiveContainer width="100%" height={130}>
                                    <LineChart data={moneyRows} margin={{ top: 4, right: 4, bottom: 0, left: -18 }}>
                                        <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.2)" />
                                        <XAxis dataKey="m" tick={{ fontSize: 10, fill: '#94a3b8' }} tickLine={false} axisLine={false} />
                                        <YAxis tick={{ fontSize: 10, fill: '#94a3b8' }} tickLine={false} axisLine={false} width={40} />
                                        <Tooltip contentStyle={TOOLTIP_STYLE} formatter={(v: number) => [`${fmtNum(v, 1)}%`, '']} />
                                        <Line type="monotone" dataKey="m1" stroke="#f43f5e" strokeWidth={1.6} dot={false} isAnimationActive={false} name="M1同比" connectNulls />
                                        <Line type="monotone" dataKey="m2" stroke="#38bdf8" strokeWidth={1.6} dot={false} isAnimationActive={false} name="M2同比" connectNulls />
                                    </LineChart>
                                </ResponsiveContainer>
                            </>
                        ) : monthly.data.money_error ? <ErrMsg msg={monthly.data.money_error} /> : null}
                    </div>
                )}
            </Panel>
        </div>
    )
}

// ──────────────────────────── 7. 板块资金流 ────────────────────────────
function FlowsSection({ token }: { token: RefreshToken }) {
    const fetcher = useCallback((f: boolean) => api.getMacroFlows(f), [])
    const { data, error, loading } = useMacroSection<{ updated: string; items: MacroFlowItem[] }>(fetcher, token)

    const chartData = useMemo(() => {
        if (!data?.items?.length) return []
        const top = data.items.slice(0, 10)
        const bottom = data.items.slice(-5)
        return [...top, ...bottom].map((i) => ({ name: i.name, net: i.net ?? 0 }))
    }, [data])

    return (
        <Panel title="板块资金流" subtitle="东财行业主力净流入（亿元）· 前10 与 后5">
            {loading && !data ? <Loading /> : error && !data ? <ErrMsg msg={error} /> : data && (
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                    <div>
                        <ResponsiveContainer width="100%" height={280}>
                            <BarChart data={chartData} layout="vertical" margin={{ top: 4, right: 12, bottom: 0, left: 10 }}>
                                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.2)" horizontal={false} />
                                <XAxis type="number" tick={{ fontSize: 10, fill: '#94a3b8' }} tickLine={false} axisLine={false} />
                                <YAxis type="category" dataKey="name" tick={{ fontSize: 10, fill: '#94a3b8' }} width={70} tickLine={false} axisLine={false} />
                                <Tooltip contentStyle={TOOLTIP_STYLE} formatter={(v: number) => [`${fmtNum(v, 2)} 亿`, '主力净额']} />
                                <Bar dataKey="net" radius={[0, 3, 3, 0]} maxBarSize={14}>
                                    {chartData.map((d, i) => (
                                        <Cell key={i} fill={d.net >= 0 ? '#f43f5e' : '#10b981'} fillOpacity={0.75} />
                                    ))}
                                </Bar>
                            </BarChart>
                        </ResponsiveContainer>
                    </div>
                    <div className="overflow-x-auto">
                        <table className="w-full text-xs">
                            <thead>
                                <tr className="text-slate-400 border-b border-slate-200 dark:border-slate-700">
                                    <th className="text-left py-1.5 font-medium">行业</th>
                                    <th className="text-right py-1.5 font-medium">涨跌幅</th>
                                    <th className="text-right py-1.5 font-medium">主力净额</th>
                                    <th className="text-right py-1.5 font-medium">流入/流出</th>
                                    <th className="text-right py-1.5 font-medium">领涨股</th>
                                </tr>
                            </thead>
                            <tbody className="font-mono tabular-nums">
                                {(data.items || []).slice(0, 12).map((i) => (
                                    <tr key={i.name} className="border-b border-slate-100 dark:border-slate-800/60">
                                        <td className="py-1.5 font-sans text-slate-700 dark:text-slate-300">{i.name}</td>
                                        <td className={`py-1.5 text-right ${chgCls(i.pct)}`}>{fmtSigned(i.pct, 2, '%')}</td>
                                        <td className={`py-1.5 text-right font-semibold ${chgCls(i.net)}`}>{fmtSigned(i.net, 2)}</td>
                                        <td className="py-1.5 text-right text-slate-500">{fmtNum(i.inflow, 0)}/{fmtNum(i.outflow, 0)}</td>
                                        <td className="py-1.5 text-right font-sans text-slate-500">{i.leader} <span className={chgCls(i.leader_pct)}>{fmtSigned(i.leader_pct, 1, '%')}</span></td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </div>
            )}
        </Panel>
    )
}

// ──────────────────────────── 8. 产业资本 & 估值 ────────────────────────────
function HoldersValuationSection({ token }: { token: RefreshToken }) {
    const holdersFetcher = useCallback((f: boolean) => api.getMacroHolders(false, f), [])
    const valFetcher = useCallback((f: boolean) => api.getMacroValuation(f), [])
    const holders = useMacroSection<MacroHoldersResponse>(holdersFetcher, token)
    const valuation = useMacroSection<MacroValuationResponse>(valFetcher, token)

    const [ggcg, setGgcg] = useState<MacroHoldersResponse['ggcg']>(null)
    const [ggcgLoading, setGgcgLoading] = useState(false)
    const [ggcgErr, setGgcgErr] = useState<string | null>(null)

    useEffect(() => {
        if (holders.data?.ggcg) setGgcg(holders.data.ggcg)
    }, [holders.data])

    const loadGgcg = () => {
        setGgcgLoading(true); setGgcgErr(null)
        api.getMacroHolders(true)
            .then((d) => { if (d.ggcg) setGgcg(d.ggcg); else setGgcgErr(d.ggcg_error || '暂无数据') })
            .catch((e) => setGgcgErr(e instanceof Error ? e.message : String(e)))
            .finally(() => setGgcgLoading(false))
    }

    return (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <Panel title="产业资本 · 回购与增减持" subtitle="近 45 天公告（回购金额单位：亿元）">
                {holders.loading && !holders.data ? <Loading /> : holders.error && !holders.data ? <ErrMsg msg={holders.error} /> : holders.data && (
                    <div className="space-y-3">
                        {holders.data.repurchase ? (
                            <>
                                <div className="flex items-baseline gap-5">
                                    <div>
                                        <span className="text-xs text-slate-400 mr-1">近45天回购公告</span>
                                        <span className="text-lg font-bold font-mono text-slate-900 dark:text-slate-50">{holders.data.repurchase.count}</span>
                                        <span className="text-xs text-slate-400 ml-1">家</span>
                                    </div>
                                    <div>
                                        <span className="text-xs text-slate-400 mr-1">已回购金额合计</span>
                                        <span className="text-lg font-bold font-mono text-slate-900 dark:text-slate-50">{fmtNum(holders.data.repurchase.amount, 1)}</span>
                                        <span className="text-xs text-slate-400 ml-1">亿</span>
                                    </div>
                                </div>
                                <table className="w-full text-xs">
                                    <thead>
                                        <tr className="text-slate-400 border-b border-slate-200 dark:border-slate-700">
                                            <th className="text-left py-1 font-medium">股票</th>
                                            <th className="text-right py-1 font-medium">已回购金额(亿)</th>
                                            <th className="text-right py-1 font-medium">进度</th>
                                            <th className="text-right py-1 font-medium">公告日</th>
                                        </tr>
                                    </thead>
                                    <tbody className="font-mono tabular-nums">
                                        {holders.data.repurchase.rows.map((r) => (
                                            <tr key={r.code + r.date} className="border-b border-slate-100 dark:border-slate-800/60">
                                                <td className="py-1 font-sans text-slate-700 dark:text-slate-300">{r.name} <span className="text-slate-400">{r.code}</span></td>
                                                <td className="py-1 text-right font-semibold text-slate-700 dark:text-slate-300">{fmtNum(r.amount, 2)}</td>
                                                <td className="py-1 text-right font-sans text-slate-500">{r.progress}</td>
                                                <td className="py-1 text-right text-slate-500">{r.date}</td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </>
                        ) : <ErrMsg msg={holders.data.repurchase_error || '回购数据不可用'} />}

                        <div className="pt-2 border-t border-slate-100 dark:border-slate-800">
                            <div className="flex items-center justify-between mb-1.5">
                                <span className="text-xs text-slate-400">股东增减持（近45天公告）</span>
                                {!ggcg && (
                                    <button onClick={loadGgcg} disabled={ggcgLoading}
                                        className="flex items-center gap-1 px-2 py-1 rounded-md text-[11px] bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-700 disabled:opacity-50">
                                        {ggcgLoading ? <Loader2 className="w-3 h-3 animate-spin" /> : <Timer className="w-3 h-3" />}
                                        {ggcgLoading ? '拉取中（首次约30~60s）' : '加载增减持'}
                                    </button>
                                )}
                            </div>
                            {ggcgErr && <div className="text-[11px] text-amber-500">{ggcgErr}</div>}
                            {holders.data.ggcg_hint && !ggcg && <div className="text-[10px] text-slate-400">{holders.data.ggcg_hint}</div>}
                            {ggcg && (
                                <>
                                    <div className="text-xs text-slate-500 mb-1">增持 {ggcg.increase} 起 · 减持 {ggcg.decrease} 起</div>
                                    <table className="w-full text-xs">
                                        <thead>
                                            <tr className="text-slate-400 border-b border-slate-200 dark:border-slate-700">
                                                <th className="text-left py-1 font-medium">股票</th>
                                                <th className="text-left py-1 font-medium">股东</th>
                                                <th className="text-right py-1 font-medium">方向</th>
                                                <th className="text-right py-1 font-medium">数量(万股)</th>
                                                <th className="text-right py-1 font-medium">占总股本</th>
                                                <th className="text-right py-1 font-medium">公告日</th>
                                            </tr>
                                        </thead>
                                        <tbody className="font-mono tabular-nums">
                                            {ggcg.rows.map((r, i) => (
                                                <tr key={i} className="border-b border-slate-100 dark:border-slate-800/60">
                                                    <td className="py-1 font-sans text-slate-700 dark:text-slate-300">{r.name}</td>
                                                    <td className="py-1 font-sans text-slate-500 max-w-[160px] truncate" title={r.holder}>{r.holder}</td>
                                                    <td className={`py-1 text-right font-sans font-medium ${r.dir === '增持' ? UP : DOWN}`}>{r.dir}</td>
                                                    <td className="py-1 text-right text-slate-700 dark:text-slate-300">{fmtNum(r.shares, 1)}</td>
                                                    <td className="py-1 text-right text-slate-500">{r.ratio != null ? `${fmtNum(r.ratio, 3)}%` : '—'}</td>
                                                    <td className="py-1 text-right text-slate-500">{r.date}</td>
                                                </tr>
                                            ))}
                                        </tbody>
                                    </table>
                                </>
                            )}
                        </div>
                    </div>
                )}
            </Panel>

            <Panel title="指数估值" subtitle="中证指数官网 · 市盈率与股息率（数据日见卡片）">
                {valuation.loading && !valuation.data ? <Loading /> : valuation.error && !valuation.data ? <ErrMsg msg={valuation.error} /> : valuation.data && (
                    <div className="space-y-3">
                        <div className="grid grid-cols-2 gap-2.5">
                            {valuation.data.items.map((it) => (
                                <div key={it.code} className="rounded-lg border border-slate-200 dark:border-slate-700/70 bg-white dark:bg-slate-900/60 px-3 py-2">
                                    <div className="flex items-center justify-between">
                                        <span className="text-xs text-slate-500 dark:text-slate-400">{it.name}</span>
                                        <span className="text-[10px] text-slate-400">{it.date}</span>
                                    </div>
                                    <div className="mt-1 flex items-baseline gap-1.5">
                                        <span className="text-xl font-bold font-mono text-slate-900 dark:text-slate-50">{fmtNum(it.pe1, 2)}</span>
                                        <span className="text-[11px] text-slate-400">倍 PE</span>
                                    </div>
                                    <div className="text-[11px] text-slate-400 mt-0.5">PE(扣非口径) {fmtNum(it.pe2, 2)} · 股息率 {fmtNum(it.dy1, 2)}%</div>
                                </div>
                            ))}
                        </div>
                        {valuation.data.hist?.length ? (
                            <>
                                <div className="text-xs text-slate-400">沪深300 市盈率（近 20 交易日）</div>
                                <ResponsiveContainer width="100%" height={110}>
                                    <AreaChart data={valuation.data.hist} margin={{ top: 2, right: 4, bottom: 0, left: -14 }}>
                                        <XAxis dataKey="d" tick={{ fontSize: 10, fill: '#94a3b8' }} interval={Math.max(Math.floor(valuation.data.hist.length / 5), 0)} tickLine={false} axisLine={false} />
                                        <YAxis domain={['auto', 'auto']} tick={{ fontSize: 10, fill: '#94a3b8' }} tickLine={false} axisLine={false} width={44} />
                                        <Tooltip contentStyle={TOOLTIP_STYLE} formatter={(v: number) => [`${fmtNum(v, 2)} 倍`, 'PE']} />
                                        <Area type="monotone" dataKey="v" stroke="#38bdf8" strokeWidth={1.5} fill="#38bdf8" fillOpacity={0.1} dot={false} isAnimationActive={false} />
                                    </AreaChart>
                                </ResponsiveContainer>
                            </>
                        ) : null}
                    </div>
                )}
            </Panel>
        </div>
    )
}

// ──────────────────────────── 页面 ────────────────────────────
export default function Macro() {
    const [token, setToken] = useState<RefreshToken>({ n: 0, force: false })
    const [auto, setAuto] = useState(false)
    const [refreshing, setRefreshing] = useState(false)

    const refresh = useCallback((force: boolean) => {
        setRefreshing(true)
        setToken((t) => ({ n: t.n + 1, force }))
        window.setTimeout(() => setRefreshing(false), 800)
    }, [])

    useEffect(() => {
        if (!auto) return
        const id = window.setInterval(() => setToken((t) => ({ n: t.n + 1, force: false })), 60_000)
        return () => window.clearInterval(id)
    }, [auto])

    return (
        <div className="space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-sky-500 via-blue-500 to-indigo-500 flex items-center justify-center shadow-lg shadow-blue-500/20">
                        <Globe2 className="w-5 h-5 text-white" />
                    </div>
                    <div>
                        <h1 className="text-xl font-bold text-slate-900 dark:text-slate-100">宏观数据</h1>
                        <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                            海外环境 · 国内大盘 · 机构行为（期指/期权）· 资金面（两融/ETF/北向）· 利率与宏观 · 板块资金流 · 产业资本与估值
                        </p>
                    </div>
                </div>
                <div className="flex items-center gap-2">
                    <label className="flex items-center gap-1.5 text-xs text-slate-500 dark:text-slate-400 cursor-pointer select-none">
                        <input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)}
                            className="accent-blue-500" />
                        <Timer className="w-3.5 h-3.5" />
                        60s 自动刷新
                    </label>
                    <button onClick={() => refresh(true)} disabled={refreshing}
                        className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm font-medium bg-blue-600 text-white hover:bg-blue-500 disabled:opacity-60 transition-colors">
                        {refreshing ? <Loader2 className="w-4 h-4 animate-spin" /> : <RefreshCw className="w-4 h-4" />}
                        强制刷新
                    </button>
                </div>
            </div>

            <OverseasSection token={token} />
            <CnMarketSection token={token} />
            <FuturesSection token={token} />
            <OptionsSection token={token} />
            <FundsSection token={token} />
            <RatesMacroSection token={token} />
            <FlowsSection token={token} />
            <HoldersValuationSection token={token} />

            <div className="flex items-center gap-4 text-[11px] text-slate-400 pb-2">
                <span className="flex items-center gap-1"><Activity className="w-3 h-3" />数据源：中金所 / 上交所 / 深交所 / 中证指数 / 东财 / 新浪 / 腾讯 / Yahoo Finance</span>
                <span className="flex items-center gap-1"><Landmark className="w-3 h-3" />仅供研究参考，不构成投资建议</span>
                <span className="flex items-center gap-1"><BarChart3 className="w-3 h-3" />缓存：盘口类 2~10 分钟 · 月度类 6~12 小时</span>
            </div>
        </div>
    )
}
