import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
    Activity,
    FileText, Loader2, Play, RefreshCw, Repeat, Search, Sparkles, Star, TrendingUp, X,
} from 'lucide-react'
import {
    CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { api } from '@/services/api'
import XuStockCandles from '@/components/XuStockCandles'
import XuStockValuation from '@/components/XuStockValuation'
import XuPlanPanel from '@/components/XuPlanPanel'
import XuPeriodReview from '@/components/XuPeriodReview'
import XuStockCandleModal from '@/components/XuStockCandleModal'
import { AdviceCell, IndicatorCells, PathBadge, PositionBadge, StatusBadge } from '@/components/XuIndicators'
import type { XuStockCandleTarget } from '@/components/XuStockCandleModal'
import { favoriteNamesText, groupXuFavorites } from '@/utils/xuFavorites'
import { latestXuQuote } from '@/utils/xuQuote'
import {
    mapWithConcurrency, matchStockCandidates, parseStockTokens, replaceStockToken, stockCodeOf,
} from '@/utils/xuStockQuery'
import {
    describeStockFilter, matchesStockFilter, toggleFilterOption,
} from '@/utils/xuStockFilter'
import type { DunhuaFilter, PositionFilter, StructureFilter } from '@/utils/xuStockFilter'
import type {
    StockSearchResult, XuChannel, XuCurvesResponse, XuEmIndustryStocksResponse, XuMarketResponse, XuScanResponse, XuSectorRotationResponse, XuSectorsLiveResponse, XuVolumePoolIndustryResponse,
    XuSectorScanResponse, XuSectorsOverviewResponse,
    XuStockFavoritesSnapshot, XuStockResponse,
} from '@/types'

// ──────────────────────────── 展示组件 ────────────────────────────
function LeaderTag({ rankCap, rankVol, volText = '成交量第一' }: { rankCap?: number; rankVol?: number; volText?: string }) {
    const isCapLeader = rankCap != null && rankCap <= 20
    if (!isCapLeader && rankVol !== 1) return null
    return (
        <span className="inline-flex items-center gap-1 ml-1 align-middle">
            {isCapLeader && <span className="px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-600 dark:text-amber-400 text-[10px] font-medium">市值前20</span>}
            {rankVol === 1 && <span className="px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-600 dark:text-sky-400 text-[10px] font-medium">{volText}</span>}
        </span>
    )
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

function FilterChip({ active, children, onClick }: { active: boolean; children: React.ReactNode; onClick: () => void }) {
    return (
        <button type="button" aria-pressed={active} onClick={onClick}
            className={`px-2 py-1 rounded-md border text-xs transition-colors ${active ? 'border-blue-500 bg-blue-500/10 text-blue-600 dark:text-blue-400 font-medium' : 'border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300 hover:border-blue-400'}`}>
            {children}
        </button>
    )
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

const LEGACY_STOCK_FAVORITES_KEY = 'xu-stock-favorites'
type StockFavorite = { code: string; name: string; industry?: string }
type StockRow = { token: string; data: XuStockResponse }
type StockIssue = { token: string; reason: string; candidates?: StockSearchResult[] }
type ResolvedStockToken = { token: string; code?: string; candidates?: StockSearchResult[]; error?: string }
type StockFilterMeta = { title: string; scanned: number; matched: number; asof?: string; note: string; conditions: string[] }
type StockEntry = { token: string; code: string; name?: string }
type StockRead = {
    kind: 'query' | 'filter'
    read: (refresh: boolean) => Promise<{ rows: StockRow[]; issues: StockIssue[]; meta?: StockFilterMeta }>
}

async function fetchStockRows(entries: StockEntry[], issues: StockIssue[]): Promise<StockRow[]> {
    if (!entries.length) return []
    const res = await api.getXuPortfolio({ tokens: entries.map(entry => entry.code) })
    const byCode = new Map((res.items || []).map(data => [stockCodeOf(data.code) || data.code, data]))
    const rows: StockRow[] = []
    for (const entry of entries) {
        const data = byCode.get(entry.code)
        if (data && !data.error) {
            const named = entry.name && (!data.name || data.name === data.code) ? { ...data, name: entry.name } : data
            rows.push({ token: entry.token, data: named })
        } else {
            issues.push({ token: entry.token, reason: data?.error || '未取得该股的日线分析结果' })
        }
    }
    return rows
}

function loadLegacyStockFavorites(): StockFavorite[] {
    try {
        const saved: unknown = JSON.parse(localStorage.getItem(LEGACY_STOCK_FAVORITES_KEY) || '[]')
        if (!Array.isArray(saved)) return []
        const valid = saved.filter((item): item is StockFavorite =>
            typeof item?.code === 'string' && /^\d{6}$/.test(item.code) && typeof item?.name === 'string' && !!item.name.trim())
        return valid.length === saved.length ? valid : []
    } catch {
        return []
    }
}

async function copyTextToClipboard(text: string) {
    try {
        if (navigator.clipboard?.writeText) {
            await navigator.clipboard.writeText(text)
            return
        }
    } catch {
        // fall through to legacy copy for browsers without clipboard permission
    }
    const textarea = document.createElement('textarea')
    textarea.value = text
    textarea.setAttribute('readonly', '')
    textarea.style.position = 'fixed'
    textarea.style.opacity = '0'
    document.body.appendChild(textarea)
    textarea.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(textarea)
    if (!ok) throw new Error('复制失败')
}

// ──────────────────────────── 主页面 ────────────────────────────
type TabKey = 'market' | 'plan' | 'rotation' | 'stock' | 'scan'

const TABS: Array<{ key: TabKey; label: string; icon: typeof Activity }> = [
    { key: 'market', label: '大盘看板', icon: Activity },
    { key: 'plan', label: '联动推演', icon: TrendingUp },
    { key: 'rotation', label: '板块轮动', icon: Repeat },
    { key: 'stock', label: '个股检查', icon: Search },
    { key: 'scan', label: '结构扫描', icon: Sparkles },
]

export default function Xu() {
    const [tab, setTab] = useState<TabKey>('market')
    const [error, setError] = useState('')

    // ── 大盘 ──
    const [market, setMarket] = useState<XuMarketResponse | null>(null)
    const [marketLoading, setMarketLoading] = useState(false)
    const [marketError, setMarketError] = useState('')
    const marketPending = useRef(false)
    const [overview, setOverview] = useState<XuSectorsOverviewResponse | null>(null)
    const [overviewLoading, setOverviewLoading] = useState(false)
    const [overviewError, setOverviewError] = useState('')
    const overviewPending = useRef(false)
    const [sectorLive, setSectorLive] = useState<XuSectorsLiveResponse | null>(null)
    const [sectorLiveLoading, setSectorLiveLoading] = useState(false)
    const [sectorLiveError, setSectorLiveError] = useState('')
    const sectorLivePending = useRef(false)
    // ── 板块轮动 ──
    const [rotation, setRotation] = useState<XuSectorRotationResponse | null>(null)
    const [rotationLoading, setRotationLoading] = useState(false)
    const [rotationDays, setRotationDays] = useState(60)
    const [rotationStart, setRotationStart] = useState('')
    const [rotationEnd, setRotationEnd] = useState('')
    const [overviewSort, setOverviewSort] = useState<{ key: string; desc: boolean }>({ key: 'mktcap', desc: true })
    const [emIndustry, setEmIndustry] = useState('')
    const emPanelRef = useRef<HTMLDivElement | null>(null)
    const [emStocks, setEmStocks] = useState<XuEmIndustryStocksResponse | null>(null)
    const [emPool, setEmPool] = useState<XuVolumePoolIndustryResponse | null>(null)
    const [emStocksLoading, setEmStocksLoading] = useState(false)
    const [candleTarget, setCandleTarget] = useState<XuStockCandleTarget | null>(null)

    // ── 行业列表 ──
    const [industries, setIndustries] = useState<string[]>([])

    // ── 个股检查 ──
    const [stockInput, setStockInput] = useState('')
    const [stockRows, setStockRows] = useState<StockRow[]>([])
    const [stockIssues, setStockIssues] = useState<StockIssue[]>([])
    const [stockExpanded, setStockExpanded] = useState<Set<string>>(new Set())
    const [stockLoading, setStockLoading] = useState(false)
    const [stockRefreshing, setStockRefreshing] = useState(false)
    const [stockRefreshError, setStockRefreshError] = useState('')
    const [stockUpdatedAt, setStockUpdatedAt] = useState<number | null>(null)
    const [stockDetailRefresh, setStockDetailRefresh] = useState(0)
    const stockRead = useRef<StockRead | null>(null)
    const stockReadPending = useRef(false)
    const stockReadStarted = useRef(0)
    const [filterClass, setFilterClass] = useState<'sw' | 'em'>('sw')
    const [filterIndustries, setFilterIndustries] = useState<string[]>([])
    const [filterDunhua, setFilterDunhua] = useState<DunhuaFilter[]>([])
    const [filterStructure, setFilterStructure] = useState<StructureFilter[]>([])
    const [filterPosition, setFilterPosition] = useState<PositionFilter[]>([])
    const [emIndustries, setEmIndustries] = useState<string[]>([])
    const [filterMeta, setFilterMeta] = useState<StockFilterMeta | null>(null)
    const [stockNotes, setStockNotes] = useState<Record<string, string>>({})
    const [stockNoteStatus, setStockNoteStatus] = useState<Record<string, 'saving' | 'saved' | 'error'>>({})
    const noteTimers = useRef<Record<string, number>>({})
    const notesLoaded = useRef(false)
    const [stockFavorites, setStockFavorites] = useState<StockFavorite[]>([])
    const [favoriteSnapshot, setFavoriteSnapshot] = useState<XuStockFavoritesSnapshot | null>(null)
    const [favoriteReadLoading, setFavoriteReadLoading] = useState(false)
    const [favoriteReadError, setFavoriteReadError] = useState('')
    const favoriteReadPending = useRef(false)
    const favoriteListBusy = useRef(false)
    const favoriteIndicatorRequest = useRef(0)
    const [favoritesLoading, setFavoritesLoading] = useState(true)
    const [favoritesError, setFavoritesError] = useState('')
    const [favoriteCopyStatus, setFavoriteCopyStatus] = useState<'idle' | 'copied' | 'error'>('idle')
    const [holdings, setHoldings] = useState<StockFavorite[]>([])
    const [holdingsLoading, setHoldingsLoading] = useState(true)
    const [holdingsError, setHoldingsError] = useState('')
    const [holdingsSaving, setHoldingsSaving] = useState(false)
    const [favoriteMenu, setFavoriteMenu] = useState<{ x: number; y: number; item: StockFavorite } | null>(null)
    const holdingsLoaded = useRef(false)
    const stockRequest = useRef(0)

    // ── 买点扫描 ──
    const [scanTopN, setScanTopN] = useState(40)
    const [scanIndustries, setScanIndustries] = useState<string[]>([])
    const [scanAll, setScanAll] = useState(true)
    const [scanResult, setScanResult] = useState<XuScanResponse | null>(null)
    const [scanCurves, setScanCurves] = useState<XuCurvesResponse | null>(null)
    const [scanLoading, setScanLoading] = useState(false)
    const [eventsOnly, setEventsOnly] = useState(false)
    const firstTier = (scanResult?.first_tier || []).filter(r => !eventsOnly || r.bottom_event)
    const secondTier = (scanResult?.second_tier || []).filter(r => !eventsOnly || r.bottom_nine)

    // ── 初始化：行业列表 ──
    useEffect(() => {
        api.getXuSectors().then(res => {
            setIndustries(res.industries)
        }).catch(e => setError(String(e?.message || e)))
    }, [])

    useEffect(() => {
        if (tab !== 'stock' || notesLoaded.current) return
        notesLoaded.current = true
        api.getXuStockNotes().then(res => setStockNotes(res.notes || {})).catch(() => { /* ignore */ })
    }, [tab])

    useEffect(() => {
        if (filterClass !== 'em' || emIndustries.length) return
        api.getXuEmIndustries().then(res => {
            setEmIndustries((res.industries || [])
                .filter(item => (item.mktcap ?? 0) >= 1200)
                .map(item => item.industry))
        }).catch(e => setError(`东财行业列表失败：${String((e as Error)?.message || e)}`))
    }, [filterClass, emIndustries])

    const invalidateFavoriteRead = useCallback(() => {
        ++favoriteIndicatorRequest.current
        favoriteReadPending.current = false
        setFavoriteReadLoading(false)
    }, [])

    const loadFavoriteIndicators = useCallback(async (force = false) => {
        if (favoriteListBusy.current || favoriteReadPending.current) return
        const request = ++favoriteIndicatorRequest.current
        favoriteReadPending.current = true
        setFavoriteReadLoading(true)
        try {
            const result = await api.getXuStockFavoriteIndicators(force)
            if (request !== favoriteIndicatorRequest.current) return
            if (result.favorites) setStockFavorites(result.favorites)
            setFavoriteSnapshot(result)
            setFavoriteReadError('')
        } catch (e) {
            if (request === favoriteIndicatorRequest.current) setFavoriteReadError(`收藏数据刷新失败：${String((e as Error)?.message || e)}`)
        } finally {
            if (request === favoriteIndicatorRequest.current) {
                favoriteReadPending.current = false
                setFavoriteReadLoading(false)
            }
        }
    }, [])

    const loadStockFavorites = useCallback(async () => {
        if (favoriteListBusy.current) return
        favoriteListBusy.current = true
        invalidateFavoriteRead()
        setFavoritesLoading(true)
        setFavoritesError('')
        try {
            const legacy = loadLegacyStockFavorites()
            const result = legacy.length
                ? await api.addXuStockFavorites(legacy)
                : await api.getXuStockFavorites()
            setStockFavorites(result.items)
            if (legacy.length) {
                try { localStorage.removeItem(LEGACY_STOCK_FAVORITES_KEY) } catch { /* keep the legacy copy */ }
            }
        } catch (e) {
            setFavoritesError(`收藏加载失败：${String((e as Error)?.message || e)}`)
        } finally {
            favoriteListBusy.current = false
            setFavoritesLoading(false)
        }
        void loadFavoriteIndicators()
    }, [invalidateFavoriteRead, loadFavoriteIndicators])

    useEffect(() => { void loadStockFavorites() }, [loadStockFavorites])

    const loadHoldings = useCallback(async () => {
        setHoldingsLoading(true)
        setHoldingsError('')
        try {
            const res = await api.getXuInspectionHoldings()
            setHoldings(res.items || [])
        } catch (e) {
            setHoldingsError(`我的持仓加载失败：${String((e as Error)?.message || e)}`)
        } finally {
            setHoldingsLoading(false)
        }
    }, [])

    useEffect(() => {
        if (tab !== 'stock' || holdingsLoaded.current) return
        holdingsLoaded.current = true
        void loadHoldings()
    }, [tab, loadHoldings])

    const loadMarket = useCallback(async (force = false) => {
        if (marketPending.current) return
        marketPending.current = true
        setMarketLoading(true)
        try {
            setMarket(await api.getXuMarket(force))
            setMarketError('')
        } catch (e) {
            setMarketError(`大盘数据获取失败：${String((e as Error)?.message || e)}`)
        } finally {
            marketPending.current = false
            setMarketLoading(false)
        }
    }, [])

    const loadOverview = useCallback(async (force = false) => {
        if (overviewPending.current) return
        overviewPending.current = true
        setOverviewLoading(true)
        try {
            setOverview(await api.getXuEmSectorsOverview({ force }))
            setOverviewError('')
        } catch (e) {
            setOverviewError(`板块概览失败：${String((e as Error)?.message || e)}`)
        } finally {
            overviewPending.current = false
            setOverviewLoading(false)
        }
    }, [])

    const loadSectorLive = useCallback(async (force = false) => {
        if (sectorLivePending.current) return
        sectorLivePending.current = true
        setSectorLiveLoading(true)
        try {
            const res = await api.getXuEmSectorsLive({ force })
            setSectorLive(res)
            setSectorLiveError(res.error || '')
        } catch (e) {
            setSectorLiveError(`实时板块涨幅失败：${String((e as Error)?.message || e)}`)
        } finally {
            sectorLivePending.current = false
            setSectorLiveLoading(false)
        }
    }, [])

    const openEmIndustry = useCallback(async (ind: string) => {
        setEmIndustry(ind); setEmStocks(null); setEmPool(null); setEmStocksLoading(true); setError('')
        window.setTimeout(() => {
            try { emPanelRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }) } catch { /* ignore */ }
        }, 60)
        try {
            const [stocksRes, poolRes] = await Promise.all([
                api.getXuEmIndustryStocks(ind),
                api.getXuVolumePoolIndustry(ind).catch(() => null),
            ])
            setEmStocks(stocksRes)
            setEmPool(poolRes)
        }
        catch (e) { setError(`行业精选股票失败：${String((e as Error)?.message || e)}`) }
        finally { setEmStocksLoading(false) }
    }, [])

    const loadRotation = useCallback(async (force = false) => {
        setRotationLoading(true); setError('')
        try {
            setRotation(await api.getXuSectorRotation({
                days: rotationDays,
                start: rotationStart || undefined,
                end: rotationEnd || undefined,
                force,
            }))
        } catch (e) { setError(`板块轮动数据失败：${String((e as Error)?.message || e)}`) }
        finally { setRotationLoading(false) }
    }, [rotationDays, rotationStart, rotationEnd])

    useEffect(() => {
        if (tab === 'rotation' && !rotation) void loadRotation()
    }, [tab, rotation, loadRotation])

    useEffect(() => {
        if (tab !== 'market') return
        const refreshSnapshots = () => {
            if (document.hidden) return
            void loadMarket()
            void loadOverview()
        }
        const refreshLive = () => {
            if (!document.hidden) void loadSectorLive()
        }
        const refreshVisible = () => {
            refreshSnapshots()
            refreshLive()
        }
        refreshVisible()
        const snapshotTimer = window.setInterval(refreshSnapshots, 60_000)
        const liveTimer = window.setInterval(refreshLive, 30_000)
        document.addEventListener('visibilitychange', refreshVisible)
        return () => {
            window.clearInterval(snapshotTimer)
            window.clearInterval(liveTimer)
            document.removeEventListener('visibilitychange', refreshVisible)
        }
    }, [tab, loadMarket, loadOverview, loadSectorLive])

    // ── 个股检查 ──
    const executeStockRead = useCallback(async (source: StockRead, refresh: boolean) => {
        const request = ++stockRequest.current
        stockReadPending.current = true
        stockReadStarted.current = Date.now()
        if (refresh) {
            setStockRefreshing(true)
        } else {
            stockRead.current = source
            setStockRows([])
            setStockIssues([])
            setStockExpanded(new Set())
            setFilterMeta(null)
            setStockUpdatedAt(null)
            setStockRefreshing(false)
            setStockLoading(true)
            setError('')
        }
        setStockRefreshError('')
        try {
            const result = await source.read(refresh)
            if (request !== stockRequest.current) return
            setStockRows(result.rows)
            setStockIssues(result.issues)
            setFilterMeta(result.meta || null)
            setStockUpdatedAt(Date.now())
        } catch (e) {
            if (request !== stockRequest.current) return
            const message = String((e as Error)?.message || e)
            const action = refresh ? '刷新' : source.kind === 'filter' ? '板块筛选' : '个股查询'
            setStockRefreshError(`${action}失败：${message}`)
        } finally {
            if (request === stockRequest.current) {
                stockReadPending.current = false
                setStockRefreshing(false)
                setStockLoading(false)
            }
        }
    }, [])

    const refreshStockPage = useCallback((manual = false) => {
        if (manual) void loadFavoriteIndicators(true)
        setStockDetailRefresh(prev => prev + 1)
        const source = stockRead.current
        if (!source || stockReadPending.current) return
        // Broad sector scans track the backend's ten-minute snapshot cycle.
        if (!manual && source.kind === 'filter' && Date.now() - stockReadStarted.current < 10 * 60_000) return
        void executeStockRead(source, true)
    }, [executeStockRead, loadFavoriteIndicators])

    useEffect(() => {
        if (tab !== 'stock') return
        const refreshQuotes = () => {
            if (!document.hidden) void loadFavoriteIndicators()
        }
        const refreshAnalysis = () => {
            if (!document.hidden) refreshStockPage()
        }
        const refreshVisible = () => {
            refreshQuotes()
            refreshAnalysis()
        }
        refreshVisible()
        const analysisTimer = window.setInterval(refreshAnalysis, 60_000)
        const quoteTimer = window.setInterval(refreshQuotes, 15_000)
        document.addEventListener('visibilitychange', refreshVisible)
        return () => {
            window.clearInterval(analysisTimer)
            window.clearInterval(quoteTimer)
            document.removeEventListener('visibilitychange', refreshVisible)
        }
    }, [tab, loadFavoriteIndicators, refreshStockPage])

    const runStockQuery = (input = stockInput) => {
        const tokens = parseStockTokens(input)
        if (!tokens.length) return
        let resolved: ResolvedStockToken[] | undefined
        void executeStockRead({ kind: 'query', read: async refresh => {
            const resolvedTokens = resolved ?? await mapWithConcurrency<string, ResolvedStockToken>(tokens, 4, async token => {
                const code = stockCodeOf(token)
                if (code) return { token, code, candidates: [] as StockSearchResult[] }
                try {
                    const { results } = await api.searchStocks(token)
                    return { token, ...matchStockCandidates(token, results) }
                } catch (e) {
                    return { token, error: `搜索失败：${String((e as Error)?.message || e)}` }
                }
            })
            if (!resolvedTokens.some(item => item.error)) resolved = resolvedTokens
            const issues: StockIssue[] = []
            const entries: StockEntry[] = []
            const seenCodes = new Set<string>()
            for (const item of resolvedTokens) {
                if (item.code) {
                    if (seenCodes.has(item.code)) continue
                    seenCodes.add(item.code)
                    entries.push({ token: item.token, code: item.code })
                } else if (item.error) {
                    issues.push({ token: item.token, reason: item.error })
                } else if (item.candidates?.length) {
                    issues.push({ token: item.token, reason: 'ambiguous', candidates: item.candidates })
                } else {
                    issues.push({ token: item.token, reason: 'not_found' })
                }
            }
            const rows = await fetchStockRows(entries, issues)
            if (refresh && !rows.length && (entries.length || resolvedTokens.some(item => item.error))) {
                throw new Error('暂未取得个股分析结果')
            }
            return { rows, issues }
        } }, false)
    }

    const openStock = (code: string) => {
        setTab('stock')
        setStockInput(code)
        void runStockQuery(code)
    }

    const chooseStockCandidate = (token: string, symbol: string) => {
        const nextInput = replaceStockToken(stockInput, token, symbol)
        setStockInput(nextInput)
        void runStockQuery(nextInput)
    }

    const saveStockNoteNow = useCallback(async (code: string, text: string) => {
        setStockNoteStatus(prev => ({ ...prev, [code]: 'saving' }))
        try {
            await api.saveXuStockNote(code, text)
            setStockNoteStatus(prev => ({ ...prev, [code]: 'saved' }))
        } catch {
            setStockNoteStatus(prev => ({ ...prev, [code]: 'error' }))
        }
    }, [])

    const updateStockNote = (code: string, text: string) => {
        setStockNotes(prev => ({ ...prev, [code]: text }))
        setStockNoteStatus(prev => ({ ...prev, [code]: 'saving' }))
        const timers = noteTimers.current
        if (timers[code]) window.clearTimeout(timers[code])
        timers[code] = window.setTimeout(() => {
            delete timers[code]
            void saveStockNoteNow(code, text)
        }, 600)
    }

    const flushStockNote = (code: string, text: string) => {
        const timers = noteTimers.current
        if (!timers[code]) return
        window.clearTimeout(timers[code])
        delete timers[code]
        void saveStockNoteNow(code, text)
    }

    const addHolding = async (item: StockFavorite) => {
        setFavoriteMenu(null)
        setHoldingsSaving(true); setHoldingsError('')
        try {
            const res = await api.addXuInspectionHoldings([{ code: item.code, name: item.name }])
            setHoldings(res.items || [])
        } catch (e) {
            setHoldingsError(`添加持仓失败：${String((e as Error)?.message || e)}`)
        } finally {
            setHoldingsSaving(false)
        }
    }

    const removeHolding = async (item: StockFavorite) => {
        setFavoriteMenu(null)
        setHoldingsSaving(true); setHoldingsError('')
        try {
            const res = await api.removeXuInspectionHolding(item.code)
            setHoldings(res.items || [])
        } catch (e) {
            setHoldingsError(`移除持仓失败：${String((e as Error)?.message || e)}`)
        } finally {
            setHoldingsSaving(false)
        }
    }

    const toggleStockExpanded = (code: string) => {
        setStockExpanded(prev => {
            const next = new Set(prev)
            if (next.has(code)) next.delete(code)
            else next.add(code)
            return next
        })
    }

    const runStockFilter = () => {
        if (!filterIndustries.length) { setError('请先选择至少一个板块'); return }
        const selected = [...filterIndustries]
        void executeStockRead({ kind: 'filter', read: async refresh => {
            const candidates: Array<{ code: string; name?: string; bottom_status?: string | null; top_status?: string | null; position?: string | null }> = []
            const seen = new Set<string>()
            const issues: StockIssue[] = []
            const dates = new Set<string>()
            if (filterClass === 'sw') {
                const results = await mapWithConcurrency(selected, 3, async (ind): Promise<{ ind: string; res?: XuSectorScanResponse; error?: string }> => {
                    try { return { ind, res: await api.getXuSectorScan(ind, { top_n: 40 }) } }
                    catch (e) { return { ind, error: String((e as Error)?.message || e) } }
                })
                for (const item of results) {
                    if (item.error || item.res?.error) {
                        issues.push({ token: item.ind, reason: `板块加载失败：${item.error || item.res?.error}` })
                        continue
                    }
                    if (item.res?.asof) dates.add(item.res.asof)
                    for (const r of item.res?.rows || []) {
                        if (seen.has(r.code)) continue
                        seen.add(r.code)
                        candidates.push({
                            code: r.code, name: r.name, bottom_status: r.bottom_status,
                            top_status: r.top_status, position: r.position,
                        })
                    }
                }
            } else {
                const results = await mapWithConcurrency(selected, 3, async (ind): Promise<{ ind: string; res?: XuEmIndustryStocksResponse; error?: string }> => {
                    try { return { ind, res: await api.getXuEmIndustryStocks(ind, { top_n: 20 }) } }
                    catch (e) { return { ind, error: String((e as Error)?.message || e) } }
                })
                for (const item of results) {
                    if (item.error || item.res?.error) {
                        issues.push({ token: item.ind, reason: `板块加载失败：${item.error || item.res?.error}` })
                        continue
                    }
                    for (const h of [...(item.res?.leaders?.cap_list || []), ...(item.res?.leaders?.volume_list || [])]) {
                        if (seen.has(h.code) || !h.indicator) continue
                        seen.add(h.code)
                        if (h.indicator.asof) dates.add(h.indicator.asof)
                        candidates.push({
                            code: h.code, name: h.name, bottom_status: h.indicator.bottom_status,
                            top_status: h.indicator.top_status, position: h.indicator.position,
                        })
                    }
                }
            }
            if (refresh && issues.length) {
                throw new Error(`${issues[0].token}：${issues[0].reason}`)
            }
            const matched = candidates.filter(c => matchesStockFilter(c, filterDunhua, filterStructure, filterPosition))
            const rows = await fetchStockRows(matched.map(item => ({ ...item, token: item.code })), issues)
            if (refresh && matched.length && !rows.length) {
                throw new Error('暂未取得匹配股票的分析结果')
            }
            const sortedDates = [...dates].sort()
            const asof = sortedDates.length <= 2 ? sortedDates.join('、') : `${sortedDates[0]} ~ ${sortedDates[sortedDates.length - 1]}`
            const meta = {
                title: `${filterClass === 'sw' ? '申万一级' : '东财二级'} · ${selected.join('、')}`,
                scanned: candidates.length, matched: rows.length, asof: asof || undefined,
                note: filterClass === 'sw'
                    ? `候选池：${selected.length} 个申万一级行业，各自剔除 ST/科创/北交所及小市值/低价后按市值取前 40 只。`
                    : `候选池：${selected.length} 个东财二级行业，各取沪深主板市值前20 ∪ 成交量前20（动态）。`,
                conditions: describeStockFilter(filterDunhua, filterStructure, filterPosition),
            }
            return { rows, issues, meta }
        } }, false)
    }

    const resetStockFilter = () => {
        ++stockRequest.current
        stockRead.current = null
        stockReadPending.current = false
        setStockRefreshing(false)
        setStockRefreshError('')
        setStockUpdatedAt(null)
        setFilterIndustries([])
        setFilterDunhua([])
        setFilterStructure([])
        setFilterPosition([])
        setFilterMeta(null)
        setStockRows([])
        setStockIssues([])
        setStockExpanded(new Set())
    }

    const changeStockFavorite = async (item: StockFavorite, remove: boolean) => {
        if (favoriteListBusy.current) return
        favoriteListBusy.current = true
        invalidateFavoriteRead()
        setFavoritesLoading(true)
        setFavoritesError('')
        try {
            const result = remove
                ? await api.deleteXuStockFavorite(item.code)
                : await api.addXuStockFavorites([item])
            setStockFavorites(result.items)
        } catch (e) {
            setFavoritesError(`收藏保存失败：${String((e as Error)?.message || e)}`)
        } finally {
            favoriteListBusy.current = false
            setFavoritesLoading(false)
        }
        void loadFavoriteIndicators()
    }

    const renderFavoriteButton = (item: StockFavorite) => {
        const exists = stockFavorites.some(favorite => favorite.code === item.code)
        return (
            <button type="button"
                className={`p-1 rounded hover:bg-amber-500/10 ${exists ? 'text-amber-500' : 'text-slate-400 hover:text-amber-500'}`}
                aria-label={`${exists ? '取消收藏' : '收藏'}${item.name} ${item.code}`}
                aria-pressed={exists}
                title={exists ? '取消收藏' : '收藏到个股检查'}
                disabled={favoritesLoading || !!favoritesError}
                onClick={event => { event.stopPropagation(); void changeStockFavorite(item, exists) }}>
                <Star className={`w-4 h-4 ${exists ? 'fill-current' : ''}`} />
            </button>
        )
    }

    // ── 买点扫描 ──
    const runScan = async (force = false) => {
        setScanLoading(true); setError('')
        try {
            const inds = scanAll ? undefined : scanIndustries.join(',')
            const res = await api.getXuScan({ top_n: scanTopN, industries: inds, force })
            setScanResult(res)
            try { setScanCurves(await api.getXuCurves({ top_n: scanTopN, industries: inds })) } catch { /* ignore */ }
        } catch (e) { setError(`结构扫描失败：${String((e as Error)?.message || e)}`) }
        finally { setScanLoading(false) }
    }

    const sectorLiveMap = useMemo(() => new Map(
        (sectorLive?.rows || []).map(row => [row.industry, row.pct ?? null] as const),
    ), [sectorLive])

    // ── 板块概览排序 ──
    const sortedOverview = useMemo(() => {
        const rows = [...(overview?.rows || [])]
        const { key, desc } = overviewSort
        const numOr = (v: unknown): number => {
            const n = Number(v)
            return v === null || v === undefined || v === '' || Number.isNaN(n) ? -Infinity : n
        }
        const statusRank: Record<string, number> = { '100': 5, '70': 4, dunhua: 3, invalid: 2, idle: 1, none: 0 }
        const positionRank: Record<string, number> = { '满仓': 4, '6成': 3, '4成': 2, '空仓': 1 }
        const valueOf = (r: Record<string, unknown>): number | string => {
            switch (key) {
                case 'industry': return String(r.industry || '')
                case 'mktcap': return numOr(r.mktcap)
                case 'close': return numOr(r.close)
                case 'pct': return numOr(sectorLiveMap.get(String(r.industry)))
                case 'pct5': return numOr(r.pct5)
                case 'pct20': return numOr(r.pct20)
                case 'pct30': return numOr(r.pct30)
                case 'pct60': return numOr(r.pct60)
                case 'pct90': return numOr(r.pct90)
                case 'pct120': return numOr(r.pct120)
                case 'breadth': return numOr(r.breadth)
                case 'bottom_status': return statusRank[String(r.bottom_status || 'none')] ?? -1
                case 'top_status': return statusRank[String(r.top_status || 'none')] ?? -1
                case 'position': return positionRank[String(r.position || '')] ?? -1
                case 'trend_text': return String(r.trend_text || '')
                case 'td_text': return String(r.td_text || '')
                case 'advice': return String(r.advice || '')
                default: {
                    const v = r[key]
                    return v === null || v === undefined ? -Infinity : (typeof v === 'number' ? v : String(v))
                }
            }
        }
        rows.sort((a, b) => {
            const va = valueOf(a as Record<string, unknown>)
            const vb = valueOf(b as Record<string, unknown>)
            if (va === vb) return 0
            const cmp = typeof va === 'number' && typeof vb === 'number'
                ? va - vb
                : String(va).localeCompare(String(vb), 'zh-Hans-CN', { numeric: true })
            return desc ? -cmp : cmp
        })
        return rows
    }, [overview, overviewSort, sectorLiveMap])

    const sortOverview = (key: string) =>
        setOverviewSort(prev => ({ key, desc: prev.key === key ? !prev.desc : true }))

    const overviewDates = [...new Set(overview?.rows.flatMap(row => row.asof ? [row.asof] : []))].sort()
    const overviewAsOf = overviewDates.length > 1
        ? `${overviewDates[0]} ~ ${overviewDates[overviewDates.length - 1]}`
        : overviewDates[0] || '—'

    // ── 渲染 ──
    const renderMarket = () => (
        <div className="space-y-6">
            <div className="flex items-center justify-between">
                <div>
                    <h2 className="font-semibold text-slate-900 dark:text-slate-100">大盘看板</h2>
                    <p className="text-xs text-slate-500">指数与板块结构按已收盘日线计算 · 每分钟读取最新缓存</p>
                </div>
                <button className="btn-secondary text-xs flex items-center gap-1" disabled={marketLoading || overviewLoading}
                    onClick={() => { void loadMarket(true); void loadOverview(true); void loadSectorLive(true) }}>
                    <RefreshCw className={`w-3.5 h-3.5 ${marketLoading || overviewLoading ? 'animate-spin' : ''}`} /> 刷新
                </button>
            </div>
            {marketError && <div className="text-xs text-rose-500" role="alert">{marketError}{market && '（保留上次结果）'}</div>}
            {!!market?.report?.history?.length && <details className="card text-xs text-slate-500">
                <summary className="cursor-pointer font-medium">
                    历史日报核对 · {market.report.history.length} 项
                    <span className="ml-2 text-amber-600">
                        {market.report.history.filter(i => i.result === '不符').length} 项不符 · {market.report.history.filter(i => i.result === '未核验').length} 项未核验
                    </span>
                </summary>
                <p className="my-3">人工选取原文，逐日截断缓存重算。仓位、条件情景和实际结构分开比对，不计综合准确率。</p>
                <Table dense head={['日报 / 行', '核对项', '原文片段', '日报口径', '模型或解析', '结果']}>
                    {market.report.history.map(i => <tr key={`${i.date}:${i.metric}`}>
                        <td className="p-2 whitespace-nowrap" title={i.file}>{i.date} · {i.line ?? '—'}</td>
                        <td className="p-2">{i.metric}</td><td className="p-2">{i.quote || '—'}</td>
                        <td className="p-2">{i.expected}</td><td className="p-2">{i.actual}</td>
                        <td className={i.result === '不符' ? 'p-2 text-amber-600 font-medium' : 'p-2'}>{i.result}</td>
                    </tr>)}
                </Table>
            </details>}
            {market?.coordination?.asof && <div className="card text-xs text-slate-500 space-y-2">
                <strong>六大指数 · {market.coordination.asof} 同日 {market.coordination.available}/6</strong>
                <div className="grid gap-2 sm:grid-cols-2">
                    <span>底部结构：{market.coordination.bottom.join('、') || '未见'}</span>
                    <span>顶部结构：{market.coordination.top.join('、') || '未见'}</span>
                    <span>底部钝化加 9：{market.coordination.bottom_nine.join('、') || '未见'}</span>
                    <span>顶部钝化加 9：{market.coordination.top_nine.join('、') || '未见'}</span>
                </div>
                <p>以上证为基准；其余五项为深成指、创业板指、沪深300、上证50、中证500。仅统计可用状态，不按票数推算仓位。</p>
            </div>}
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
                                    <XuPeriodReview key={idx.asof} code={idx.code} asof={idx.asof} />
                                </>
                            )}
                        </div>
                    ))}
                    <div className="card space-y-2">
                        <div className="flex items-center gap-2 font-medium text-slate-900 dark:text-slate-100">
                            <FileText className="w-4 h-4 text-blue-500" /> 日报原文核对
                        </div>
                        {market?.report?.found ? (
                            <>
                                <div className="flex items-center gap-2">
                                    <span className="text-sm font-semibold">{market.report.position ? `原文仓位：${market.report.position}` : '当前仓位未确认'}</span>
                                    <span className="text-xs text-slate-400">{market.report.date}</span>
                                </div>
                                {market.report.position_line && <div className="text-[11px] text-slate-500 line-clamp-2">{market.report.position_line}</div>}
                                <div className="text-xs text-slate-500">仅比对同日明确日线表述，需复核上下文；不代入推演。</div>
                                {market.report.comparisons?.length ? market.report.comparisons.map((c, i) =>
                                    <p key={i} className={`text-xs ${c.result === '相符' ? 'text-emerald-600' : 'text-amber-600'}`}>
                                        第 {c.line} 行 · {c.text}：{c.result}
                                    </p>) : <p className="text-xs text-slate-400">无明确可比日线表述</p>}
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
                    <div>
                        <h3 className="font-medium text-slate-900 dark:text-slate-100">板块概览（东财二级行业 · 板块自身数据）</h3>
                        <div className="text-xs text-slate-400">
                            点击行业行查看精选股 · 行情快照日 {overview?.date || '—'} · 结构日 {overviewAsOf}
                            {' · '}实时涨幅：
                            {sectorLive?.updated
                                ? `${sectorLive.source || '实时行情'} ${sectorLive.updated}（每30秒刷新）`
                                : sectorLiveLoading ? '加载中…' : '—'}
                        </div>
                        {overviewError && <div className="text-xs text-rose-500" role="alert">{overviewError}{overview && '（保留上次结果）'}</div>}
                        {sectorLiveError && <div className="text-xs text-rose-500" role="alert">{sectorLiveError}</div>}
                    </div>
                    <div className="text-right">
                        <div className="text-xs text-slate-400">点击表头排序，再点切换升/降序</div>
                        {overview?.updated && <div className="text-xs text-slate-400">缓存更新 {overview.updated}</div>}
                    </div>
                </div>
                {overviewLoading && !overview ? <Spinner text="合成板块等权指数（首次较慢，约 1-3 分钟）..." /> : (
                    <Table dense sort={overviewSort} onSort={sortOverview} head={[
                        { label: '行业', key: 'industry' }, { label: '总市值(亿)', key: 'mktcap' }, { label: '收盘', key: 'close' },
                        { label: '实时涨幅%', key: 'pct' },
                        { label: '5日%', key: 'pct5' }, { label: '20日%', key: 'pct20' },
                        { label: '30日%', key: 'pct30' }, { label: '60日%', key: 'pct60' },
                        { label: '90日%', key: 'pct90' }, { label: '120日%', key: 'pct120' },
                        { label: '广度', key: 'breadth' }, { label: '底部', key: 'bottom_status' },
                        { label: '顶部', key: 'top_status' }, { label: '趋势', key: 'trend_text' },
                        { label: '仓位', key: 'position' }, { label: '九转', key: 'td_text' },
                        { label: '建议', key: 'advice' },
                    ]}>
                        {sortedOverview.length === 0 ? emptyRow() : sortedOverview.map(row => (
                            <tr key={row.industry} onClick={() => void openEmIndustry(row.industry)}
                                title={row.asof ? `结构日 ${row.asof}` : row.error}
                                className={`cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/40 ${emIndustry === row.industry ? 'bg-blue-50/60 dark:bg-blue-900/10' : ''}`}>
                                <td className="px-2 py-1.5 font-medium text-slate-700 dark:text-slate-200">
                                    <button type="button" className={`hover:text-blue-500 ${emIndustry === row.industry ? 'text-blue-500' : ''}`}>
                                        {row.industry}
                                    </button>
                                    {row.selected != null && <span className="ml-1 text-[11px] text-slate-400">{row.selected}</span>}
                                </td>
                                <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(row.mktcap, 0)}</td>
                                <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(row.close)}</td>
                                {(() => {
                                    const livePct = sectorLiveMap.get(row.industry)
                                    return (
                                        <td className={`px-2 py-1.5 ${(livePct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}
                                            title={livePct == null ? '实时涨幅暂不可用' : '成分股实时涨跌幅等权平均'}>
                                            {fmtPct(livePct)}
                                        </td>
                                    )
                                })()}
                                <td className={`px-2 py-1.5 ${(row.pct5 || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(row.pct5)}</td>
                                <td className={`px-2 py-1.5 ${(row.pct20 || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(row.pct20)}</td>
                                {[row.pct30, row.pct60, row.pct90, row.pct120].map((pct, i) => (
                                    <td key={i} className={`px-2 py-1.5 ${(pct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(pct)}</td>
                                ))}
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
                    <button className="hover:text-blue-500" onClick={() => sortOverview('mktcap')}>按总市值</button>
                    <button className="hover:text-blue-500" onClick={() => sortOverview('pct')}>按实时涨幅</button>
                    <button className="hover:text-blue-500" onClick={() => sortOverview('pct20')}>按 20 日涨幅</button>
                    <button className="hover:text-blue-500" onClick={() => sortOverview('pct5')}>按 5 日涨幅</button>
                    <button className="hover:text-blue-500" onClick={() => sortOverview('breadth')}>按广度</button>
                    <button className="hover:text-blue-500" onClick={() => sortOverview('industry')}>按行业名</button>
                </div>
            </div>

            {emIndustry && (
                <div ref={emPanelRef} className="card space-y-3 scroll-mt-4">
                    <div className="flex items-start justify-between gap-2">
                        <div>
                            <h3 className="font-medium text-slate-900 dark:text-slate-100">「{emIndustry}」行业市值前20 + 成交量前20（动态）</h3>
                            <div className="text-xs text-slate-400">
                                该行业沪深主板 {emStocks?.main_board_count ?? 0} 只 · 其中你的持仓 {emStocks?.holdings_count ?? 0} 只 · 数据日 {emStocks?.date || '—'} · 榜单按行业沪深主板排名，带「持仓」标记的为你的持仓 · 点击股票查看蜡烛图
                            </div>
                            {favoritesError && <div className="text-xs text-rose-500" role="alert">{favoritesError}</div>}
                            {emStocks?.leaders?.cap && (
                                <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                                    市值第一：
                                    <button type="button" className="font-medium text-amber-600 dark:text-amber-400 hover:underline"
                                        onClick={() => setCandleTarget(emStocks.leaders!.cap!)}>{emStocks.leaders.cap.name}</button>
                                    <span className="text-slate-400">（总市值 {fmt(emStocks.leaders.cap.mktcap)} 亿 · 沪深主板第1）</span>
                                    {emStocks.leaders.volume && (
                                        <>
                                            <span className="mx-2 text-slate-300">|</span>
                                            成交量第一：
                                            <button type="button" className="font-medium text-sky-600 dark:text-sky-400 hover:underline"
                                                onClick={() => setCandleTarget(emStocks.leaders!.volume!)}>{emStocks.leaders.volume.name}</button>
                                            <span className="text-slate-400">（成交量 {fmt(emStocks.leaders.volume.volume, 0)} 手 · 沪深主板第1）</span>
                                        </>
                                    )}
                                </div>
                            )}
                        </div>
                        <button className="btn-secondary text-xs" onClick={() => { setEmIndustry(''); setEmStocks(null); setEmPool(null) }}>收起</button>
                    </div>
                    {emStocksLoading ? <Spinner text="加载行业股票..." /> : (
                        <>
                            <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                                行业涨停 · 沪深主板持仓（{emStocks?.limit_up?.items.length ?? 0} 只）
                                {emStocks?.limit_up?.date ? ` · 统计日 ${emStocks.limit_up.date}` : ''}
                            </div>
                            <div className="text-[11px] text-slate-400">
                                最近一次涨停统计，交易日08:00–20:00每10分钟更新；结构指标按各自的指标日计算。
                            </div>
                            {emStocks?.limit_up?.error ? (
                                <div className="text-xs text-slate-400">{emStocks.limit_up.error}</div>
                            ) : (
                                <Table dense head={['代码', '名称', '统计价', '涨幅%', '连板', '首封', '封单(万)', '炸板次数', '指标日',
                                    '复权收盘', '底部', '顶部', '趋势', '模型基准', '九转', '路径', '观察', '5/20均量比', 'DIF', '纠错线', '30日%', '60日%', '120日%', '级别']}>
                                    {(!emStocks?.limit_up?.items.length) ? (
                                        <tr><td colSpan={24} className="px-2 py-4 text-center text-slate-400 text-xs">该统计日此行业暂无主板持仓涨停</td></tr>
                                    ) : emStocks.limit_up.items.map(h => (
                                        <tr key={h.code} className="cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/40"
                                            onClick={() => setCandleTarget({ code: h.code, name: h.name })}>
                                            <td className="px-2 py-1.5 font-mono text-slate-500">{h.code}</td>
                                            <td className="px-2 py-1.5 font-medium text-slate-700 dark:text-slate-200">
                                                <button type="button" className="hover:text-blue-500"
                                                    onClick={e => { e.stopPropagation(); setCandleTarget({ code: h.code, name: h.name }) }}>{h.name}</button>
                                                <LeaderTag rankCap={h.rank_cap} rankVol={h.rank_vol} />
                                            </td>
                                            <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(h.limit_up.price)}</td>
                                            <td className={`px-2 py-1.5 ${(h.limit_up.pct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(h.limit_up.pct)}</td>
                                            <td className="px-2 py-1.5 text-slate-500">{h.limit_up.limit_days || '—'}</td>
                                            <td className="px-2 py-1.5 text-slate-500">{h.limit_up.first_seal || '—'}</td>
                                            <td className="px-2 py-1.5 text-slate-500">{h.limit_up.seal_fund == null ? '—' : fmt(h.limit_up.seal_fund / 10000, 0)}</td>
                                            <td className="px-2 py-1.5 text-slate-500">{h.limit_up.break_times ?? '—'}</td>
                                            <td className="px-2 py-1.5 text-slate-500 whitespace-nowrap">{h.indicator?.asof || '—'}</td>
                                            <IndicatorCells ind={h.indicator} />
                                            <td className="px-2 py-1.5 text-slate-400 text-[11px] max-w-[120px] truncate" title={h.indicator?.level || ''}>{h.indicator?.level || '—'}</td>
                                        </tr>
                                    ))}
                                </Table>
                            )}
                            <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                                连续5个交易日成交量前10 · 沪深主板持仓（{emStocks?.volume_streak?.items.length ?? 0} 只）
                            </div>
                            <div className="text-[11px] text-slate-400">
                                按当前行业和持仓逐日排名，五天均进入前10；使用日K缓存，盘中不计当日。
                                {emStocks?.volume_streak?.dates.length
                                    ? ` 统计区间：${emStocks.volume_streak.dates[0]} 至 ${emStocks.volume_streak.dates[emStocks.volume_streak.dates.length - 1]}。`
                                    : ''}
                            </div>
                            {emStocks?.volume_streak?.error ? (
                                <div className="text-xs text-amber-600 dark:text-amber-400">{emStocks.volume_streak.error}</div>
                            ) : emStocks?.volume_streak && (
                                <>
                                    {emStocks.volume_streak.warning && (
                                        <div className="text-xs text-amber-600 dark:text-amber-400">
                                            {emStocks.volume_streak.warning}
                                            {emStocks.volume_streak.coverage.some(d => d.missing > 0) &&
                                                `（缺失：${emStocks.volume_streak.coverage.filter(d => d.missing > 0).map(d => `${d.date} ${d.missing}只`).join('、')}）`}
                                        </div>
                                    )}
                                    <Table dense head={['代码', '名称', ...emStocks.volume_streak.dates.map(d => `${d.slice(5)}排名`),
                                        '末日成交量(手)', '指标日', '复权收盘', '底部', '顶部', '趋势', '模型基准', '九转', '路径', '观察', '5/20均量比', 'DIF', '纠错线', '30日%', '60日%', '120日%', '级别']}>
                                        {emStocks.volume_streak.items.length === 0 ? (
                                            <tr><td colSpan={emStocks.volume_streak.dates.length + 19} className="px-2 py-4 text-center text-slate-400 text-xs">
                                                {emStocks.volume_streak.warning ? '暂无可确定符合条件的股票' : '该行业暂无连续5个交易日成交量前10的主板持仓'}
                                            </td></tr>
                                        ) : emStocks.volume_streak.items.map(h => (
                                            <tr key={h.code} className="cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/40"
                                                onClick={() => setCandleTarget({ code: h.code, name: h.name })}>
                                                <td className="px-2 py-1.5 font-mono text-slate-500">{h.code}</td>
                                                <td className="px-2 py-1.5 font-medium text-slate-700 dark:text-slate-200">
                                                    <button type="button" className="hover:text-blue-500"
                                                        onClick={e => { e.stopPropagation(); setCandleTarget({ code: h.code, name: h.name }) }}>{h.name}</button>
                                                    <LeaderTag rankCap={h.rank_cap} rankVol={h.rank_vol} />
                                                </td>
                                                {h.daily_volume_ranks.map(day => (
                                                    <td key={day.date} className="px-2 py-1.5 text-slate-600 dark:text-slate-300 whitespace-nowrap"
                                                        title={`${day.date} 成交量 ${fmt(day.volume, 0)} 手${day.rank !== day.rank_max ? '；缺失数据导致排名为区间' : ''}`}>
                                                        {day.rank === day.rank_max ? day.rank : `${day.rank}–${day.rank_max}`}
                                                    </td>
                                                ))}
                                                <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(h.daily_volume_ranks[h.daily_volume_ranks.length - 1]?.volume, 0)}</td>
                                                <td className="px-2 py-1.5 text-slate-500 whitespace-nowrap">{h.indicator?.asof || '—'}</td>
                                                <IndicatorCells ind={h.indicator} />
                                                <td className="px-2 py-1.5 text-slate-400 text-[11px] max-w-[120px] truncate" title={h.indicator?.level || ''}>{h.indicator?.level || '—'}</td>
                                            </tr>
                                        ))}
                                    </Table>
                                </>
                            )}
                            <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                                自选股池 · 前一交易日成交量前20（沪深主板）{emPool?.date ? `（${emPool.date}）` : ''}
                            </div>
                            {emPool?.error ? (
                                <div className="text-xs text-slate-400">{emPool.error}</div>
                            ) : (
                                <Table dense head={['排名', '代码', '名称', '成交量(手)', '成交额(万)', '总市值(亿)', '换手率%', '涨跌幅%']}>
                                    {(!emPool?.stocks?.length) ? (
                                        <tr><td colSpan={8} className="px-2 py-4 text-center text-slate-400 text-xs">暂无自选股池数据</td></tr>
                                    ) : emPool.stocks.map(p => (
                                        <tr key={p.code} className="cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/40"
                                            onClick={() => setCandleTarget({ code: p.code, name: p.name })}>
                                            <td className="px-2 py-1.5 text-slate-500">{p.rank_vol}</td>
                                            <td className="px-2 py-1.5 font-mono text-slate-500">{p.code}</td>
                                            <td className="px-2 py-1.5 font-medium text-slate-700 dark:text-slate-200">
                                                <button type="button" className="hover:text-blue-500"
                                                    onClick={e => { e.stopPropagation(); setCandleTarget({ code: p.code, name: p.name }) }}>{p.name}</button>
                                                <LeaderTag rankCap={p.rank_cap} rankVol={p.rank_vol} volText="昨日成交量第一" />
                                            </td>
                                            <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(p.volume, 0)}</td>
                                            <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(p.amount_wan, 0)}</td>
                                            <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(p.mktcap)}</td>
                                            <td className="px-2 py-1.5 text-slate-500">{fmt(p.turnover)}</td>
                                            <td className={`px-2 py-1.5 ${(p.pct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(p.pct)}</td>
                                        </tr>
                                    ))}
                                </Table>
                            )}
                            {emPool?.llm?.summary && (
                                <div className="text-[11px] text-slate-400">
                                    模型维护说明（{emPool.llm.model || '本地模型'} · {emPool.llm.updated || '—'}）：{emPool.llm.summary}
                                </div>
                            )}
                            <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                                沪深主板市值前20（{emStocks?.leaders?.cap_list?.length ?? 0} 只）
                            </div>
                            {(emStocks?.main_board_count ?? 0) > 0 && (emStocks?.leaders?.cap_list?.length ?? 0) < 20 && (
                                <div className="text-[11px] text-amber-600 dark:text-amber-400">
                                    该行业沪深主板仅有 {emStocks?.main_board_count} 只股票，已全部列出，无法凑满20只。
                                </div>
                            )}
                            <Table dense head={['收藏', '排名', '代码', '名称', '板块', '总市值(亿)', '成交量(手)', '换手率%', '涨跌幅%', '复权收盘', '底部', '顶部', '趋势', '模型基准', '九转', '路径', '观察', '5/20均量比', 'DIF', '纠错线', '30日%', '60日%', '120日%', '级别']}>
                                {(!emStocks?.leaders?.cap_list?.length) ? (
                                    <tr><td colSpan={24} className="px-2 py-4 text-center text-slate-400 text-xs">该行业暂无沪深主板持仓</td></tr>
                                ) : emStocks.leaders.cap_list.map(h => (
                                    <tr key={h.code} className="cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/40"
                                        onClick={() => setCandleTarget({ code: h.code, name: h.name })}>
                                        <td className="px-2 py-1.5">{renderFavoriteButton({ code: h.code, name: h.name })}</td>
                                        <td className="px-2 py-1.5 text-slate-500">{h.rank_cap}</td>
                                        <td className="px-2 py-1.5 font-mono text-slate-500">{h.code}</td>
                                        <td className="px-2 py-1.5 font-medium text-slate-700 dark:text-slate-200">
                                            <button type="button" className="hover:text-blue-500"
                                                onClick={e => { e.stopPropagation(); setCandleTarget({ code: h.code, name: h.name }) }}>{h.name}</button>
                                            <LeaderTag rankCap={h.rank_cap} rankVol={h.rank_vol} />
                                            {h.held && <span className="ml-1 px-1.5 py-0.5 rounded bg-blue-500/15 text-blue-600 dark:text-blue-400 text-[10px] font-medium">持仓</span>}
                                        </td>
                                        <td className="px-2 py-1.5 text-slate-500">{h.market || '—'}</td>
                                        <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(h.mktcap)}</td>
                                        <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(h.volume, 0)}</td>
                                        <td className="px-2 py-1.5 text-slate-500">{fmt(h.turnover)}</td>
                                        <td className={`px-2 py-1.5 ${(h.pct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(h.pct)}</td>
                                        <IndicatorCells ind={h.indicator} />
                                        <td className="px-2 py-1.5 text-slate-400 text-[11px] max-w-[120px] truncate" title={h.indicator?.level || ''}>{h.indicator?.level || '—'}</td>
                                    </tr>
                                ))}
                            </Table>
                            <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                                成交量前20 · 沪深主板动态（{emStocks?.leaders?.volume_list?.length ?? 0} 只）
                            </div>
                            {(emStocks?.main_board_count ?? 0) > 0 && (emStocks?.leaders?.volume_list?.length ?? 0) < 20 && (
                                <div className="text-[11px] text-amber-600 dark:text-amber-400">
                                    该行业沪深主板仅有 {emStocks?.main_board_count} 只股票，已全部列出，无法凑满20只。
                                </div>
                            )}
                            <Table dense head={['收藏', '排名', '代码', '名称', '板块', '成交量(手)', '成交额(万)', '总市值(亿)', '换手率%', '涨跌幅%', '复权收盘', '底部', '顶部', '趋势', '模型基准', '九转', '路径', '观察', '5/20均量比', 'DIF', '纠错线', '30日%', '60日%', '120日%', '级别']}>
                                {(!emStocks?.leaders?.volume_list?.length) ? (
                                    <tr><td colSpan={25} className="px-2 py-4 text-center text-slate-400 text-xs">该行业暂无沪深主板持仓</td></tr>
                                ) : emStocks.leaders.volume_list.map(h => (
                                    <tr key={h.code} className="cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/40"
                                        onClick={() => setCandleTarget({ code: h.code, name: h.name })}>
                                        <td className="px-2 py-1.5">{renderFavoriteButton({ code: h.code, name: h.name })}</td>
                                        <td className="px-2 py-1.5 text-slate-500">{h.rank_vol}</td>
                                        <td className="px-2 py-1.5 font-mono text-slate-500">{h.code}</td>
                                        <td className="px-2 py-1.5 font-medium text-slate-700 dark:text-slate-200">
                                            <button type="button" className="hover:text-blue-500"
                                                onClick={e => { e.stopPropagation(); setCandleTarget({ code: h.code, name: h.name }) }}>{h.name}</button>
                                            <LeaderTag rankCap={h.rank_cap} rankVol={h.rank_vol} />
                                            {h.held && <span className="ml-1 px-1.5 py-0.5 rounded bg-blue-500/15 text-blue-600 dark:text-blue-400 text-[10px] font-medium">持仓</span>}
                                        </td>
                                        <td className="px-2 py-1.5 text-slate-500">{h.market || '—'}</td>
                                        <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(h.volume, 0)}</td>
                                        <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(h.amount_wan, 0)}</td>
                                        <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(h.mktcap)}</td>
                                        <td className="px-2 py-1.5 text-slate-500">{fmt(h.turnover)}</td>
                                        <td className={`px-2 py-1.5 ${(h.pct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(h.pct)}</td>
                                        <IndicatorCells ind={h.indicator} />
                                        <td className="px-2 py-1.5 text-slate-400 text-[11px] max-w-[120px] truncate" title={h.indicator?.level || ''}>{h.indicator?.level || '—'}</td>
                                    </tr>
                                ))}
                            </Table>
                        </>
                    )}
                </div>
            )}
        </div>
    )

    const StructCard = ({ title, s, bare = false }: { title: string; s?: XuStockResponse['bottom']; bare?: boolean }) => {
        if (!s) return null
        return (
            <div className={bare ? 'space-y-2 text-xs min-w-0' : 'card space-y-2'}>
                <div className="flex items-center gap-2">
                    <span className="font-medium text-slate-900 dark:text-slate-100 text-sm">{title}</span>
                    <StatusBadge status={s.corrected ? (s.rev_corrected ? 'dunhua' : 'corrected') : s.status} />
                    {s.event && <span className="text-xs text-sky-600">本期{s.event}</span>}
                    {!s.corrected && s.age_bars && <span className="text-xs text-slate-500">转折后第 {s.age_bars} 根</span>}
                </div>
                <div className="text-xs text-slate-500 dark:text-slate-400">{s.label}</div>
                <div className="grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
                    <div className="text-slate-400">失效线(DIF)</div><div className="text-slate-600 dark:text-slate-300">{fmt(s.fail_line, 3)}</div>
                    <div className="text-slate-400">钝化起点</div><div>{s.dunhua_date || '—'}</div>
                    <div className="text-slate-400">纠错标准</div><div className="text-slate-600 dark:text-slate-300">{s.corrected ? '原结构已纠错' : s.status === '70' ? 'DIF 反向转折' : fmt(s.correction_line)}</div>
                    <div className="text-slate-400">级别</div><div className="text-slate-600 dark:text-slate-300">{s.level || '—'}</div>
                    <div className="text-slate-400">DIF 转折</div><div className="text-slate-600 dark:text-slate-300">{s.turned ? (s.turn_date || '是') : '否'}</div>
                    <div className="text-slate-400">金叉/死叉</div><div className="text-slate-600 dark:text-slate-300">{s.golden ? (s.golden_date || '是') : '否'}</div>
                    {s.corrected !== null && s.corrected !== undefined && (
                        <><div className="text-slate-400">是否纠错</div><div className={s.corrected ? 'text-amber-500' : 'text-slate-600 dark:text-slate-300'}>{s.corrected ? '已纠错' : '未纠错'}</div></>
                    )}
                </div>
                {s.ref && (
                    <div className="text-[11px] text-slate-400 border-t border-slate-100 dark:border-slate-800 pt-2">
                        {s.ref.distance === 2 ? '隔峰' : '邻峰'}：{s.ref.seg_start} ~ {s.ref.seg_end}
                        <p>收盘极值 {fmt(s.ref.ext_close)} · {s.ref.ext_date}</p>
                        <p>DIF 极值 {fmt(s.ref.ext_dif, 3)} · {s.ref.dif_date}</p>
                    </div>
                )}
                {s.floor && (
                    <div className="text-[11px] text-sky-500">
                        收盘参照：{fmt(s.floor.ext_close)} · {s.floor.ext_date}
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

    const groupedStockFavorites = useMemo(() => groupXuFavorites(stockFavorites), [stockFavorites])
    const groupedHoldings = useMemo(() => groupXuFavorites(holdings), [holdings])

    const copyFavoriteNames = async () => {
        const names = favoriteNamesText(groupedStockFavorites.flatMap(group => group.items))
        if (!names) return
        try {
            await copyTextToClipboard(names)
            setFavoriteCopyStatus('copied')
        } catch {
            setFavoriteCopyStatus('error')
        }
        window.setTimeout(() => setFavoriteCopyStatus('idle'), 2000)
    }

    const renderStock = () => {
        const stockRowCodes = new Set(stockRows.map(row => row.data.code))
        const favoriteDates = [...new Set(stockFavorites.flatMap(({ code }) => {
            const date = favoriteSnapshot?.items[code]?.asof
            return date ? [date] : []
        }))].sort()
        const favoriteQuoteTimes = stockFavorites.flatMap(({ code }) => {
            const time = favoriteSnapshot?.quotes?.[code]?.time
            return time ? [time] : []
        }).sort()
        return (
        <div className="grid grid-cols-1 xl:grid-cols-[360px_minmax(0,1fr)_260px] gap-4 items-start">
            <aside className="card space-y-3 xl:sticky xl:top-4" aria-label="收藏的个股">
                <div className="flex items-center justify-between gap-2">
                    <h3 className="font-medium text-slate-900 dark:text-slate-100">收藏的个股</h3>
                    <div className="flex items-center gap-2">
                        <span className="text-xs text-slate-400">{stockFavorites.length} 只</span>
                        <button type="button" className="text-xs text-blue-500 hover:underline disabled:text-slate-400"
                            disabled={favoriteReadLoading || favoritesLoading} onClick={() => void loadFavoriteIndicators(true)}>
                            {favoriteReadLoading ? '刷新中…' : '刷新收藏'}
                        </button>
                        <button type="button" className="text-xs text-blue-500 hover:underline disabled:text-slate-400 disabled:no-underline disabled:cursor-not-allowed"
                            title="复制全部收藏股票名称（每行一个）"
                            disabled={!stockFavorites.length || favoritesLoading}
                            onClick={() => void copyFavoriteNames()}>
                            {favoriteCopyStatus === 'copied' ? '已复制' : favoriteCopyStatus === 'error' ? '复制失败' : '复制名称'}
                        </button>
                    </div>
                </div>
                <div className="space-y-0.5 text-xs text-slate-500">
                    <p>底部、仓位、九转按已收盘日线计算。{favoriteDates.length > 0 && ` 指标日 ${favoriteDates.join(' / ')}`}</p>
                    <p>
                        {favoriteSnapshot?.updated ? `同步于 ${favoriteSnapshot.updated}` : '收藏报价每 15 秒读取'}
                        {favoriteQuoteTimes.length > 0 && ` · 涨跌幅 ${favoriteQuoteTimes.length}/${stockFavorites.length}`}
                    </p>
                    {favoriteQuoteTimes.length > 0 && <p>{favoriteSnapshot?.quote_source}最新报价 {favoriteQuoteTimes[favoriteQuoteTimes.length - 1]}</p>}
                    {!favoriteQuoteTimes.length && favoriteSnapshot?.quotes && stockFavorites.length > 0 && <p>当前暂无可用报价</p>}
                    {favoriteReadError && <p className="text-rose-500" role="alert">{favoriteReadError}{favoriteSnapshot && '（保留上次数据）'}</p>}
                </div>
                <p className="text-xs text-slate-400">点击股票重新分析 · 右键可加入我的持仓</p>
                {favoritesError && <div className="text-sm text-rose-500" role="alert">
                    {favoritesError} <button type="button" className="underline" onClick={() => void loadStockFavorites()}>重试</button>
                </div>}
                {favoritesLoading && stockFavorites.length === 0 ? (
                    <p className="text-sm text-slate-400">正在加载收藏...</p>
                ) : !favoritesError && stockFavorites.length === 0 ? (
                    <p className="text-sm text-slate-400">暂无收藏，搜索个股后点击「收藏」添加。</p>
                ) : (
                    <div className="max-h-64 md:max-h-[70vh] overflow-y-auto space-y-2">
                        {groupedStockFavorites.map(group => (
                            <section key={group.industry} aria-label={`${group.industry}行业收藏`}>
                                <div className="flex items-center justify-between gap-2 px-2 py-0.5 mb-0.5 rounded bg-slate-100/70 dark:bg-slate-800/70 text-[10px] font-medium text-slate-500 dark:text-slate-400">
                                    <span className="truncate" title={group.industry}>{group.industry}</span>
                                    <span className="shrink-0">{group.items.length} 只</span>
                                </div>
                                <ul className="space-y-0.5">
                                    {group.items.map(item => {
                                        const ind = favoriteSnapshot?.items[item.code]
                                        const quote = favoriteSnapshot?.quotes?.[item.code]
                                        return (
                                            <li key={item.code} className={`flex items-center gap-1 rounded-md ${stockRowCodes.has(item.code) ? 'bg-blue-500/10' : 'hover:bg-slate-100 dark:hover:bg-slate-800/60'}`}
                                                onContextMenu={e => { e.preventDefault(); e.stopPropagation(); setFavoriteMenu({ x: e.clientX, y: e.clientY, item }) }}>
                                                <button type="button" className="flex-1 min-w-0 px-2 py-1 text-left text-xs text-slate-700 dark:text-slate-200 hover:text-blue-500"
                                                    aria-current={stockRowCodes.has(item.code) ? 'true' : undefined}
                                                    onClick={() => openStock(item.code)}>
                                                    <span className="flex items-baseline gap-1.5">
                                                        <span className="truncate font-medium">{item.name}</span>
                                                        <span className="shrink-0 font-mono text-[10px] text-slate-400">{item.code}</span>
                                                    </span>
                                                </button>
                                                <span className={`shrink-0 px-0.5 text-[10px] tabular-nums ${quote ? quote.pct > 0 ? 'text-rose-500' : quote.pct < 0 ? 'text-emerald-500' : 'text-slate-500' : 'text-slate-400'}`}
                                                    title={quote ? `${favoriteSnapshot?.quote_source || '行情'} ${quote.time} · 价格 ${fmt(quote.price)} 元` : '暂无报价'}>
                                                    {fmtPct(quote?.pct)}
                                                </span>
                                                {ind ? (
                                                    <span className="flex shrink-0 items-center gap-1" title={ind.asof ? `指标日 ${ind.asof}` : '徐氏指标'}>
                                                        <StatusBadge status={ind.bottom_status} compact />
                                                        <PositionBadge position={ind.position} compact />
                                                        <span className="whitespace-nowrap text-[10px] text-violet-600 dark:text-violet-400" title={`九转 ${ind.td_text || '—'}`}>
                                                            九转 {ind.td_text && ind.td_text !== '—' ? ind.td_text : '—'}
                                                        </span>
                                                    </span>
                                                ) : favoriteSnapshot && <span className="shrink-0 text-[10px] text-slate-400">指标缺失</span>}
                                                <button type="button" className="p-1 text-slate-400 hover:text-rose-500"
                                                    aria-label={`取消收藏${item.name} ${item.code}`}
                                                    disabled={favoritesLoading || !!favoritesError}
                                                    onClick={() => void changeStockFavorite(item, true)}>
                                                    <X className="w-3 h-3" />
                                                </button>
                                            </li>
                                        )
                                    })}
                                </ul>
                            </section>
                        ))}
                    </div>
                )}
            </aside>

            <div className="min-w-0 space-y-6">
            <div className="card space-y-3">
                <form className="flex flex-wrap items-center gap-3" onSubmit={e => { e.preventDefault(); void runStockQuery() }}>
                    <div className="relative flex-1 min-w-[220px]">
                        <Search aria-hidden="true" className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
                        <input className="input pl-9 h-10 w-full" aria-label="股票名称或代码，可输入多个" autoComplete="off"
                            placeholder="输入一个或多个名称/代码，用空格、逗号、顿号或换行分隔（如 比亚迪 002594.SZ、贵州茅台）"
                            value={stockInput} disabled={stockLoading} onChange={e => {
                                setStockInput(e.target.value)
                                setError('')
                            }} />
                    </div>
                    <button type="submit" className="btn-primary h-10 px-5 flex items-center gap-1.5" disabled={stockLoading || !parseStockTokens(stockInput).length}>
                        {stockLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Search className="w-4 h-4" />} 查询分析
                    </button>
                    <button type="button" className="btn-secondary h-10 flex items-center gap-1.5"
                        disabled={stockLoading || stockRefreshing} onClick={() => refreshStockPage(true)}>
                        <RefreshCw className={`w-4 h-4 ${stockRefreshing ? 'animate-spin' : ''}`} /> 刷新数据
                    </button>
                </form>
                <div className="text-xs text-slate-400">支持多个股票名称和代码混排，空格、中英文逗号、分号、顿号、斜杠、竖线、加号、括号或换行均可分隔。分析采用已收盘前复权日线（上海时间 15:05 后纳入当日），行情图不复权。个股通道基准不决定组合总仓位。</div>
                <p className="text-xs text-slate-500">
                    收藏报价每 15 秒读取；个股查询和展开行情每分钟更新，板块筛选每 10 分钟重查。报价时间以行情源返回为准。
                    {stockUpdatedAt !== null && ` 结果读取于 ${new Date(stockUpdatedAt).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })}（北京时间）`}
                </p>
                {stockRefreshError && <p className="text-xs text-rose-500" role="alert">{stockRefreshError}{stockUpdatedAt !== null && '（保留上次结果）'}</p>}
            </div>

            <div className="card space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="font-medium text-slate-900 dark:text-slate-100">按板块与条件筛选</h3>
                    <span className="text-xs text-slate-400">可多选；同一组内为「或」，不同组之间同时满足；不选表示不限</span>
                </div>
                <div className="space-y-2 text-xs">
                    <div className="flex items-start gap-2">
                        <span className="w-16 shrink-0 pt-1 text-slate-400">板块分类</span>
                        <div className="flex flex-wrap gap-1.5">
                            <FilterChip active={filterClass === 'sw'} onClick={() => { setFilterClass('sw'); setFilterIndustries([]) }}>申万一级</FilterChip>
                            <FilterChip active={filterClass === 'em'} onClick={() => { setFilterClass('em'); setFilterIndustries([]) }}>东财二级</FilterChip>
                        </div>
                    </div>
                    <div className="flex items-start gap-2">
                        <span className="w-16 shrink-0 pt-1 text-slate-400">板块{filterIndustries.length ? `（${filterIndustries.length}）` : ''}</span>
                        <div className="flex max-h-32 min-w-0 flex-1 flex-wrap gap-1.5 overflow-y-auto">
                            {(filterClass === 'sw' ? industries : emIndustries).map(ind => (
                                <FilterChip key={ind} active={filterIndustries.includes(ind)}
                                    onClick={() => setFilterIndustries(prev => toggleFilterOption(prev, ind))}>{ind}</FilterChip>
                            ))}
                            {(filterClass === 'sw' ? industries : emIndustries).length === 0 && <span className="text-slate-400">行业列表加载中…</span>}
                        </div>
                    </div>
                    <div className="flex items-start gap-2">
                        <span className="w-16 shrink-0 pt-1 text-slate-400">钝化</span>
                        <div className="flex flex-wrap gap-1.5">
                            <FilterChip active={filterDunhua.includes('bottom')} onClick={() => setFilterDunhua(prev => toggleFilterOption(prev, 'bottom'))}>底部钝化</FilterChip>
                            <FilterChip active={filterDunhua.includes('top')} onClick={() => setFilterDunhua(prev => toggleFilterOption(prev, 'top'))}>顶部钝化</FilterChip>
                        </div>
                    </div>
                    <div className="flex items-start gap-2">
                        <span className="w-16 shrink-0 pt-1 text-slate-400">结构</span>
                        <div className="flex flex-wrap gap-1.5">
                            {([
                                ['bottom', '底部结构（70%/100%）'], ['top', '顶部结构（70%/100%）'],
                                ['bottom70', '底部结构70%'], ['bottom100', '底部结构100%'],
                                ['top70', '顶部结构70%'], ['top100', '顶部结构100%'],
                            ] as Array<[StructureFilter, string]>).map(([value, label]) => (
                                <FilterChip key={value} active={filterStructure.includes(value)}
                                    onClick={() => setFilterStructure(prev => toggleFilterOption(prev, value))}>{label}</FilterChip>
                            ))}
                        </div>
                    </div>
                    <div className="flex items-start gap-2">
                        <span className="w-16 shrink-0 pt-1 text-slate-400">模型仓位</span>
                        <div className="flex flex-wrap gap-1.5">
                            {(['满仓', '6成', '4成', '空仓'] as PositionFilter[]).map(value => (
                                <FilterChip key={value} active={filterPosition.includes(value)}
                                    onClick={() => setFilterPosition(prev => toggleFilterOption(prev, value))}>{value}</FilterChip>
                            ))}
                        </div>
                    </div>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                    <button type="button" className="btn-primary h-9 px-4 text-sm flex items-center gap-1.5"
                        disabled={stockLoading || !filterIndustries.length} onClick={() => void runStockFilter()}>
                        {stockLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Search className="w-4 h-4" />} 筛选
                    </button>
                    <button type="button" className="btn-secondary h-9 px-3 text-sm" disabled={stockLoading}
                        onClick={resetStockFilter}>重置</button>
                    <span className="text-xs text-slate-400">已选板块 {filterIndustries.length} 个；条件不选表示不限。东财二级仅列出行业总市值 ≥ 1200 亿的板块。结果在下方列表展示，双击行可展开详情。</span>
                </div>
            </div>

            {stockLoading && <Spinner text="查询分析中..." />}
            {filterMeta && !stockLoading && (
                <div className="card space-y-1 text-xs text-slate-500 dark:text-slate-400" role="status">
                    <div>
                        {filterMeta.title} · 候选 {filterMeta.scanned} 只 · 命中 {filterMeta.matched} 只
                        {filterMeta.asof ? ` · 数据日 ${filterMeta.asof}` : ''} · 条件：{filterMeta.conditions.join('，')}
                    </div>
                    <div className="text-[11px] text-slate-400">{filterMeta.note}</div>
                    {filterMeta.matched === 0 && <div className="text-amber-600 dark:text-amber-400">当前板块与条件下没有匹配的股票。</div>}
                </div>
            )}
            {stockIssues.length > 0 && (
                <div className="card space-y-2 text-xs" role="status">
                    <div className="font-medium text-amber-600 dark:text-amber-400">以下 {stockIssues.length} 项未能识别或分析</div>
                    <ul className="space-y-2">
                        {stockIssues.map(issue => (
                            <li key={issue.token} className="space-y-1">
                                <div className="flex flex-wrap items-baseline gap-2">
                                    <span className="font-medium text-slate-700 dark:text-slate-200">{issue.token}</span>
                                    {issue.reason === 'not_found' && <span className="text-slate-500">未找到匹配的股票，请检查名称或代码</span>}
                                    {issue.reason === 'ambiguous' && <span className="text-slate-500">匹配到多只，请选择：</span>}
                                    {issue.reason !== 'not_found' && issue.reason !== 'ambiguous' && <span className="text-amber-600 dark:text-amber-400">{issue.reason}</span>}
                                </div>
                                {issue.reason === 'ambiguous' && (
                                    <div className="flex flex-wrap gap-1.5 pl-1">
                                        {(issue.candidates || []).slice(0, 12).map(candidate => (
                                            <button key={candidate.symbol} type="button" className="btn-secondary text-xs h-7 px-2"
                                                onClick={() => chooseStockCandidate(issue.token, candidate.symbol)}>
                                                {candidate.name} <span className="font-mono text-slate-400">{stockCodeOf(candidate.symbol) || candidate.symbol}</span>
                                            </button>
                                        ))}
                                    </div>
                                )}
                            </li>
                        ))}
                    </ul>
                </div>
            )}
            {stockRows.length > 0 && (
                <div className="card space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                        <h3 className="font-medium text-slate-900 dark:text-slate-100">个股徐氏指标（{stockRows.length} 只）</h3>
                        <span className="text-xs text-slate-400">点击股票名称看蜡烛图 · 双击行或点「详情」展开结构、通道、均线与多周期复核</span>
                    </div>
                    <Table dense head={['股票', '收盘 / 指标日', '最新报价 / 时间', '底部', '顶部', '趋势', '模型仓位', '九转', 'DIF', '建议', '操作']}>
                        {stockRows.map(({ token, data }) => {
                            const expanded = stockExpanded.has(data.code)
                            const favorite = stockFavorites.some(item => item.code === data.code)
                            const quote = latestXuQuote(data.realtime, favoriteSnapshot?.quotes?.[data.code])
                            return (
                                <Fragment key={data.code}>
                                    <tr className="hover:bg-slate-50 dark:hover:bg-slate-800/40 align-top cursor-pointer"
                                        title="双击展开或收起详情"
                                        onDoubleClick={e => {
                                            if ((e.target as HTMLElement).closest('button, a, input, select, textarea')) return
                                            toggleStockExpanded(data.code)
                                        }}>
                                        <td className="px-2 py-1.5">
                                            <button type="button" className="text-left font-medium text-slate-800 dark:text-slate-100 hover:text-blue-500"
                                                title={`${data.name || data.code} · 点击查看蜡烛图`}
                                                onClick={() => setCandleTarget({ code: data.code, name: data.name || data.code })}>
                                                {data.name || data.code}
                                            </button>
                                            <span className="ml-1.5 font-mono text-xs text-slate-400">{data.code}</span>
                                            <div className="text-[11px] text-slate-400">{data.industry || token}</div>
                                        </td>
                                        <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300 whitespace-nowrap">
                                            {fmt(data.close)} <span className={(data.pct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}>{fmtPct(data.pct)}</span>
                                            <small className="block text-slate-400">{data.asof}</small>
                                        </td>
                                        <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300 whitespace-nowrap"
                                            title={quote ? `腾讯行情 ${quote.time}（北京时间）` : '暂无有效报价'}>
                                            {quote ? <>
                                                {fmt(quote.price)} <span className={quote.pct >= 0 ? 'text-rose-500' : 'text-emerald-500'}>{fmtPct(quote.pct)}</span>
                                                <small className="block text-slate-400">{quote.time.slice(5)}</small>
                                            </> : '—'}
                                        </td>
                                        <td className="px-2 py-1.5"><StatusBadge status={data.bottom_status} /></td>
                                        <td className="px-2 py-1.5"><StatusBadge status={data.top_status} /></td>
                                        <td className="px-2 py-1.5"><TrendBadge channel={data.channel} /></td>
                                        <td className="px-2 py-1.5"><PositionBadge position={data.position} /></td>
                                        <td className="px-2 py-1.5 text-slate-500 whitespace-nowrap">{data.td_text || '—'}</td>
                                        <td className="px-2 py-1.5 text-slate-500">{fmt(data.dif, 3)}</td>
                                        <td className="px-2 py-1.5 max-w-[260px]"><AdviceCell text={data.advice} detail={data.verdict} /></td>
                                        <td className="px-2 py-1.5 whitespace-nowrap">
                                            <button type="button" className="text-xs text-sky-600 dark:text-sky-400 hover:underline"
                                                aria-expanded={expanded} onClick={() => toggleStockExpanded(data.code)}>
                                                {expanded ? '收起' : '详情'}
                                            </button>
                                            <button type="button" className="ml-2 align-middle text-slate-400 hover:text-amber-500 disabled:opacity-50"
                                                title={favorite ? '取消收藏' : '收藏'}
                                                aria-label={favorite ? `取消收藏${data.name || data.code}` : `收藏${data.name || data.code}`}
                                                aria-pressed={favorite}
                                                disabled={favoritesLoading || !!favoritesError}
                                                onClick={() => void changeStockFavorite({ code: data.code, name: data.name || data.code }, favorite)}>
                                                <Star className="inline w-4 h-4" fill={favorite ? 'currentColor' : 'none'} />
                                            </button>
                                        </td>
                                    </tr>
                                    {expanded && (
                                        <tr className="bg-slate-50/80 dark:bg-slate-800/30">
                                            <td colSpan={11} className="px-3 py-3 space-y-3">
                                                <div className={`text-sm font-medium ${data.verdict?.startsWith('★') ? 'text-rose-500' : data.verdict?.startsWith('⚠') ? 'text-amber-600 dark:text-amber-400' : 'text-slate-600 dark:text-slate-300'}`}>
                                                    {data.verdict}
                                                </div>
                                                <div className="flex flex-wrap items-center gap-3 text-xs">
                                                    <span className="inline-flex items-center gap-1"><PathBadge path={data.structure_path} /><span className="text-slate-400">结构路径</span></span>
                                                    <span className="inline-flex items-center gap-1"><PathBadge path={data.trend_path} /><span className="text-slate-400">趋势路径</span></span>
                                                    <span className="inline-flex items-center gap-1"><span className="text-slate-400">当前路径</span><PathBadge path={data.active_path} /></span>
                                                    <span className="text-slate-400">指标日 {data.asof} · {data.bars} 根</span>
                                                </div>
                                                <div className="rounded-md bg-white/70 dark:bg-slate-900/40 px-3 py-2 text-sm text-slate-700 dark:text-slate-200">{data.advice}</div>
                                                <div className="space-y-1">
                                                    <div className="flex flex-wrap items-center justify-between gap-2">
                                                        <label htmlFor={`stock-note-${data.code}`} className="text-xs font-medium text-slate-600 dark:text-slate-300">个股记录</label>
                                                        <span className="text-[11px] text-slate-400" role="status">
                                                            {stockNoteStatus[data.code] === 'saving' ? '保存中…'
                                                                : stockNoteStatus[data.code] === 'error' ? '保存失败，修改后会重试'
                                                                    : stockNoteStatus[data.code] === 'saved' ? '已保存到项目'
                                                                        : stockNotes[data.code] ? '已自动保存' : '输入后自动保存到项目'}
                                                        </span>
                                                    </div>
                                                    <textarea id={`stock-note-${data.code}`} className="input w-full min-h-[76px] text-base font-bold text-rose-600 dark:text-rose-400 leading-6"
                                                        placeholder="记录这只股票的操作计划、观察点或风险，输入后自动保存到项目"
                                                        value={stockNotes[data.code] || ''}
                                                        onChange={e => updateStockNote(data.code, e.target.value)}
                                                        onBlur={e => flushStockNote(data.code, e.currentTarget.value)} />
                                                </div>
                                                <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                                                    <StructCard title="底部结构" s={data.bottom} bare />
                                                    <StructCard title="顶部结构" s={data.top} bare />
                                                    <div className="space-y-2 text-xs min-w-0">
                                                        <div className="flex items-center gap-2 font-medium text-slate-900 dark:text-slate-100 text-sm">多空通道 · EMA 25/90 近似</div>
                                                        <div className="flex items-center gap-2"><TrendBadge channel={data.channel} /><PositionBadge position={data.position} /></div>
                                                        <div className="text-slate-500">{data.trend_text}</div>
                                                        <div className="grid grid-cols-2 gap-x-3 gap-y-1">
                                                            <div className="text-slate-400">短线</div>
                                                            <div className="text-slate-600 dark:text-slate-300">
                                                                <span className={STATE_COLOR[data.channel?.short?.state || '']}>{data.channel?.short?.state}</span>
                                                                <span className="text-slate-400"> · 上轨 {fmt(data.channel?.short?.upper)} / 下轨 {fmt(data.channel?.short?.lower)}</span>
                                                            </div>
                                                            <div className="text-slate-400">长线</div>
                                                            <div className="text-slate-600 dark:text-slate-300">
                                                                <span className={STATE_COLOR[data.channel?.long?.state || '']}>{data.channel?.long?.state}</span>
                                                                <span className="text-slate-400"> · 上轨 {fmt(data.channel?.long?.upper)} / 下轨 {fmt(data.channel?.long?.lower)}</span>
                                                            </div>
                                                            <div className="text-slate-400">翻转于</div><div className="text-slate-600 dark:text-slate-300">{data.channel?.short?.since_date || '—'} / {data.channel?.long?.since_date || '—'}</div>
                                                            <div className="text-slate-400">DIF / DEA / 柱</div>
                                                            <div className="text-slate-600 dark:text-slate-300">{fmt(data.dif, 3)} / {fmt(data.dea, 3)} / <span className={data.bar_color === '红' ? 'text-rose-500' : 'text-emerald-500'}>{fmt(data.bar, 3)}</span></div>
                                                            <div className="text-slate-400">九转</div><div className="text-slate-600 dark:text-slate-300">{data.td_text}（底 {data.td_bottom} / 顶 {data.td_top}）</div>
                                                            <div className="text-slate-400">5/20均量比</div><div>{fmt(data.vol_ratio_5_20)}</div>
                                                            <div className="text-slate-400" title="当日总量 / 此前五日均量，按完整交易日折算，非盘中量比">收盘量比（前5日）</div><div>{fmt(data.volume_ratio)}</div>
                                                        </div>
                                                    </div>
                                                </div>
                                                <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                                                    <div className="space-y-1 text-xs min-w-0">
                                                        <div className="font-medium text-slate-900 dark:text-slate-100 text-sm">均线 / 多头排列</div>
                                                        <div className="grid grid-cols-3 gap-x-2 gap-y-1">
                                                            {Object.entries(data.ma || {}).map(([k, v]) => (
                                                                <span key={k} className="text-slate-500">{k.toUpperCase()} <span className="text-slate-700 dark:text-slate-200">{fmt(v)}</span></span>
                                                            ))}
                                                        </div>
                                                        <div className="text-slate-500">
                                                            {data.bull ? '多头排列' : '非多头排列'} · 价上MA20 {data.above20 ? '✓' : '✗'} · 价上MA60 {data.above60 ? '✓' : '✗'}
                                                        </div>
                                                    </div>
                                                    {data.rebound_box ? (
                                                        <div className="space-y-1 text-xs min-w-0">
                                                            <div className="font-medium text-slate-900 dark:text-slate-100 text-sm">反弹框 · 模型选段</div>
                                                            <p className="text-slate-500">{data.rebound_box.high_date} → {data.rebound_box.low_date}</p>
                                                            <div className="grid grid-cols-2 gap-x-2 gap-y-1 text-slate-600 dark:text-slate-300">
                                                                <span className="text-slate-400">高</span><span>{fmt(data.rebound_box.high)}</span>
                                                                <span className="text-slate-400">75%</span><span>{fmt(data.rebound_box.p75)}</span>
                                                                <span className="text-slate-400">50%</span><span>{fmt(data.rebound_box.p50)}</span>
                                                                <span className="text-slate-400">25%</span><span>{fmt(data.rebound_box.p25)}</span>
                                                                <span className="text-slate-400">低</span><span>{fmt(data.rebound_box.low)}</span>
                                                            </div>
                                                        </div>
                                                    ) : <div className="text-xs text-slate-400">反弹框：—</div>}
                                                    <div className="space-y-1 text-xs text-slate-500 min-w-0">
                                                        <div>最近低点：{data.last_low ? `${data.last_low.low}（${data.last_low.date}）` : '—'}</div>
                                                        <div>最近高点：{data.last_high ? `${data.last_high.high}（${data.last_high.date}）` : '—'}</div>
                                                        <div>DIF {fmt(data.dif, 3)} · 失效线 {fmt(data.fail_line, 3)} · 纠错线 {fmt(data.correction_line)}</div>
                                                    </div>
                                                </div>
                                                <div className="min-w-0 space-y-3">
                                                    <XuStockValuation code={data.code} refreshKey={stockDetailRefresh} />
                                                    <XuStockCandles code={data.code} refreshKey={stockDetailRefresh} />
                                                </div>
                                                <XuPeriodReview key={`${data.code}:${data.asof}`} code={data.code} asof={data.asof} />
                                            </td>
                                        </tr>
                                    )}
                                </Fragment>
                            )
                        })}
                    </Table>
                </div>
            )}
            </div>

            <aside className="card space-y-2 xl:sticky xl:top-4" aria-label="我的持仓">
                <div className="flex items-center justify-between gap-2">
                    <h3 className="font-medium text-slate-900 dark:text-slate-100">我的持仓</h3>
                    <span className="text-xs text-slate-400">{holdings.length} 只</span>
                </div>
                <p className="text-xs text-slate-400">独立列表，不同步原持仓清单；右键左侧收藏可添加，点击查看分析</p>
                {holdingsError && <div className="text-xs text-rose-500" role="alert">{holdingsError}</div>}
                {holdingsLoading && holdings.length === 0 ? (
                    <p className="text-sm text-slate-400">正在加载持仓...</p>
                ) : holdings.length === 0 ? (
                    <p className="text-sm text-slate-400">暂无持仓，右键左侧收藏添加。</p>
                ) : (
                    <div className="max-h-64 xl:max-h-[70vh] overflow-y-auto space-y-2">
                        {groupedHoldings.map(group => (
                            <section key={group.industry} aria-label={`${group.industry}行业持仓`}>
                                <div className="flex items-center justify-between gap-2 px-2 py-0.5 mb-0.5 rounded bg-slate-100/70 dark:bg-slate-800/70 text-[10px] font-medium text-slate-500 dark:text-slate-400">
                                    <span className="truncate" title={group.industry}>{group.industry}</span>
                                    <span className="shrink-0">{group.items.length} 只</span>
                                </div>
                                <ul className="space-y-0.5">
                                    {group.items.map(item => (
                                        <li key={item.code} className={`flex items-center rounded-md ${stockRowCodes.has(item.code) ? 'bg-blue-500/10' : 'hover:bg-slate-100 dark:hover:bg-slate-800/60'}`}>
                                            <button type="button" className="flex-1 min-w-0 px-2 py-1 text-left text-xs text-slate-700 dark:text-slate-200 hover:text-blue-500"
                                                aria-current={stockRowCodes.has(item.code) ? 'true' : undefined}
                                                onClick={() => openStock(item.code)}>
                                                <span className="flex items-baseline gap-1.5">
                                                    <span className="truncate font-medium">{item.name}</span>
                                                    <span className="shrink-0 font-mono text-[10px] text-slate-400">{item.code}</span>
                                                </span>
                                            </button>
                                            <button type="button" className="p-1 text-slate-400 hover:text-rose-500"
                                                aria-label={`从我的持仓移除${item.name} ${item.code}`}
                                                disabled={holdingsSaving}
                                                onClick={() => void removeHolding(item)}>
                                                <X className="w-3 h-3" />
                                            </button>
                                        </li>
                                    ))}
                                </ul>
                            </section>
                        ))}
                    </div>
                )}
            </aside>

            {favoriteMenu && (
                <div className="fixed inset-0 z-40" onClick={() => setFavoriteMenu(null)}
                    onContextMenu={e => { e.preventDefault(); setFavoriteMenu(null) }}>
                    <div className="fixed z-50 min-w-[160px] rounded-lg border border-slate-200 bg-white p-1 text-xs shadow-lg dark:border-slate-700 dark:bg-slate-900"
                        style={{ left: Math.min(favoriteMenu.x, window.innerWidth - 180), top: Math.min(favoriteMenu.y, window.innerHeight - 90) }}
                        onClick={e => e.stopPropagation()}>
                        <div className="px-2 py-1 text-[11px] text-slate-400">{favoriteMenu.item.name} {favoriteMenu.item.code}</div>
                        {holdings.some(holding => holding.code === favoriteMenu.item.code) ? (
                            <button type="button" className="w-full rounded px-2 py-1.5 text-left text-rose-500 hover:bg-slate-100 disabled:opacity-50 dark:hover:bg-slate-800"
                                disabled={holdingsSaving} onClick={() => void removeHolding(favoriteMenu.item)}>从我的持仓移除</button>
                        ) : (
                            <button type="button" className="w-full rounded px-2 py-1.5 text-left text-slate-700 hover:bg-slate-100 disabled:opacity-50 dark:text-slate-200 dark:hover:bg-slate-800"
                                disabled={holdingsSaving} onClick={() => void addHolding(favoriteMenu.item)}>添加到我的持仓</button>
                        )}
                    </div>
                </div>
            )}
        </div>
        )
    }

    const renderRotation = () => {
        const dates = rotation?.dates || []
        const inds = rotation?.industries || []
        const heatmapInds = [...inds].sort((a, b) => (b.mktcap || 0) - (a.mktcap || 0))
        return (
            <div className="space-y-6">
                <div className="flex items-center justify-between">
                    <div>
                        <h2 className="font-semibold text-slate-900 dark:text-slate-100">板块轮动</h2>
                        <div className="text-xs text-slate-400">东财二级行业 · 等权合成指数 · 可选择时间段查看板块每日涨跌与区间排行</div>
                    </div>
                    <button className="btn-secondary text-xs flex items-center gap-1" onClick={() => void loadRotation(true)}>
                        <RefreshCw className="w-3.5 h-3.5" /> 刷新
                    </button>
                </div>

                <div className="card space-y-3">
                    <div className="flex flex-wrap items-end gap-3">
                        <div>
                            <label className="block text-xs text-slate-400 mb-1">快速区间</label>
                            <select className="input h-9" value={rotationDays} onChange={e => { setRotationDays(Number(e.target.value)); setRotationStart(''); setRotationEnd('') }}>
                                <option value={20}>近 20 日</option>
                                <option value={40}>近 40 日</option>
                                <option value={60}>近 60 日</option>
                                <option value={120}>近 120 日</option>
                            </select>
                        </div>
                        <div>
                            <label className="block text-xs text-slate-400 mb-1">开始日期</label>
                            <input type="date" className="input h-9" value={rotationStart} onChange={e => setRotationStart(e.target.value)} />
                        </div>
                        <div>
                            <label className="block text-xs text-slate-400 mb-1">结束日期</label>
                            <input type="date" className="input h-9" value={rotationEnd} onChange={e => setRotationEnd(e.target.value)} />
                        </div>
                        <button className="btn-primary h-9 px-4 text-sm flex items-center gap-1.5" disabled={rotationLoading} onClick={() => void loadRotation(false)}>
                            {rotationLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4" />} 查询
                        </button>
                    </div>
                    {rotation?.start && (
                        <div className="text-xs text-slate-400">
                            区间 {rotation.start} ~ {rotation.end}（{rotation.days} 个交易日）· 行业 {rotation.count} 个 · 数据日 {rotation.date} · 更新 {rotation.updated}
                        </div>
                    )}
                </div>

                {rotationLoading && !rotation ? <Spinner text="计算板块轮动（首次约 30 秒）..." /> : rotation?.error ? (
                    <div className="card text-sm text-rose-500">{rotation.error}</div>
                ) : (
                    <>
                        <div className="card space-y-3">
                            <div className="flex items-center justify-between">
                                <h3 className="font-medium text-slate-900 dark:text-slate-100">每日涨跌热力图（%，红涨绿跌）</h3>
                                <span className="text-xs text-slate-400">按总市值从高到低 · 共 {inds.length} 个行业</span>
                            </div>
                            <div className="overflow-x-auto max-h-[520px] overflow-y-auto">
                                <table className="text-[10px] border-separate border-spacing-0">
                                    <thead>
                                        <tr>
                                            {dates.map(dt => (
                                                <th key={dt} className="px-0.5 py-1 font-normal text-slate-400 whitespace-nowrap" style={{ minWidth: 26 }}>{dt.slice(5)}</th>
                                            ))}
                                            <th className="sticky right-0 z-10 bg-white dark:bg-slate-900 px-2 py-1 text-right font-medium text-slate-500 border-l border-slate-200 dark:border-slate-700/60">行业</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {heatmapInds.map(it => (
                                            <tr key={it.industry}>
                                                {it.daily.map((v, i) => {
                                                    if (v === null || v === undefined) return <td key={i} className="px-0.5 py-0.5" />
                                                    const alpha = Math.min(0.85, Math.abs(v) / 5 * 0.8 + 0.08)
                                                    const bg = v >= 0 ? `rgba(244,63,94,${alpha})` : `rgba(16,185,129,${alpha})`
                                                    return (
                                                        <td key={i} title={`${it.industry} ${dates[i]} ${v.toFixed(2)}%`} style={{ background: bg }}
                                                            className="px-0.5 py-0.5 text-center text-[9px] text-slate-800 dark:text-slate-100">{v.toFixed(1)}</td>
                                                    )
                                                })}
                                                <td className="sticky right-0 z-10 bg-white dark:bg-slate-900 px-2 py-0.5 whitespace-nowrap text-right font-medium text-slate-600 dark:text-slate-300 border-l border-slate-200 dark:border-slate-700/60">{it.industry}</td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                        </div>

                        <div className="card space-y-3">
                            <h3 className="font-medium text-slate-900 dark:text-slate-100">区间排行（按区间涨幅）</h3>
                            <Table dense head={['排名', '行业', '区间涨幅%', '5日涨幅%', '期初排名', '期末排名', '排名变化', '成分股', '总市值(亿)']}>
                                {inds.map((it, idx) => (
                                    <tr key={it.industry} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                                        <td className="px-2 py-1.5 text-slate-500">{idx + 1}</td>
                                        <td className="px-2 py-1.5 font-medium text-slate-700 dark:text-slate-200">{it.industry}</td>
                                        <td className={`px-2 py-1.5 ${(it.period_return || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{fmtPct(it.period_return)}</td>
                                        <td className={`px-2 py-1.5 ${(it.return_5d || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>{it.return_5d == null ? '—' : fmtPct(it.return_5d)}</td>
                                        <td className="px-2 py-1.5 text-slate-500">{it.rank_start ?? '—'}</td>
                                        <td className="px-2 py-1.5 text-slate-500">{it.rank_end ?? '—'}</td>
                                        <td className="px-2 py-1.5">
                                            {it.rank_change == null ? '—' : (
                                                <span className={it.rank_change > 0 ? 'text-rose-500' : it.rank_change < 0 ? 'text-emerald-500' : 'text-slate-400'}>
                                                    {it.rank_change > 0 ? '▲' : it.rank_change < 0 ? '▼' : '—'} {Math.abs(it.rank_change)}
                                                </span>
                                            )}
                                        </td>
                                        <td className="px-2 py-1.5 text-slate-500">{it.members}</td>
                                        <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(it.mktcap, 0)}</td>
                                    </tr>
                                ))}
                            </Table>
                        </div>
                    </>
                )}
            </div>
        )
    }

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
                <div className="text-xs text-slate-400">各行业按当前市值取前 N 只，扫描前复权日线。第一梯队为未纠错的 70%／100% 底部结构，第二梯队为钝化。入选不等于当日买点。</div>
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
                            指标日 {scanResult.asof || '—'} · 同日 {scanResult.count} 只 · 排除异日 {scanResult.stale?.length ?? 0} 只
                        </span>
                        <label className="inline-flex items-center gap-1.5">
                            <input type="checkbox" checked={eventsOnly} onChange={e => setEventsOnly(e.target.checked)} />
                            梯队只看指标日新形成、确认或钝化加 9
                        </label>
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
                        <h3 className="font-medium text-rose-500 text-sm">第一梯队 · 100%/70%（{firstTier.length}，最多展示200只）</h3>
                        <Table dense head={['代码', '名称', '行业', '收盘', '涨跌%', '底部', '顶部', '趋势', '模型基准', '纠错线', '九转', '观察']}>
                            {firstTier.length === 0 ? emptyRow() : firstTier.slice(0, 200).map(r => (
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
                        <h3 className="font-medium text-violet-500 text-sm">第二梯队 · 底部钝化（{secondTier.length}，最多展示200只）</h3>
                        <Table dense head={['代码', '名称', '行业', '现价', '涨跌%', '级别', '纠错线', '失效线', '九转', '建议']}>
                            {secondTier.length === 0 ? emptyRow() : secondTier.slice(0, 200).map(r => (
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
                        课程规则复核 · 钝化是观察状态，DIF 转折为 70%，反向柱确认为 100%，不是成功率。通道及仓位为 EMA 25/90 模型近似，不是老师实盘。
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

            {market && !market.coordination && (
                <p role="alert" className="rounded-lg bg-amber-500/10 px-4 py-3 text-sm text-amber-700 dark:text-amber-400">
                    后端仍在使用旧版规则，可能出现趋势方向误报和结构漏报。请重启 API 后刷新，暂勿采信当前指标与仓位。
                </p>
            )}
            {tab === 'market' && renderMarket()}
            <div hidden={tab !== 'plan'}><XuPlanPanel onStock={openStock} /></div>
            {tab === 'rotation' && renderRotation()}
            {tab === 'stock' && renderStock()}
            {tab === 'scan' && renderScan()}
            {candleTarget && <XuStockCandleModal target={candleTarget} refreshKey={tab === 'stock' ? stockDetailRefresh : undefined}
                onClose={() => setCandleTarget(null)}
                onInspect={code => { setCandleTarget(null); openStock(code) }} />}
        </div>
    )
}
