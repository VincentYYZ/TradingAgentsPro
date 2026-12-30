import { useEffect, useMemo, useRef, useState } from 'react'
import {
    BusinessDay,
    CandlestickData,
    CandlestickSeries,
    ColorType,
    HistogramData,
    HistogramSeries,
    createChart,
} from 'lightweight-charts'
import { Loader2, X } from 'lucide-react'
import { api } from '@/services/api'
import type { LimitUpKlineCandle } from '@/types'

export interface LimitUpKlineTarget {
    code: string
    name: string
    industry?: string
    board?: string
    pct?: number
    limit_days?: number
}

function toBusinessDay(value: string): BusinessDay | null {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value)
    if (!m) return null
    const year = Number(m[1])
    const month = Number(m[2])
    const day = Number(m[3])
    if (!Number.isFinite(year) || !Number.isFinite(month) || !Number.isFinite(day)) return null
    return { year, month, day }
}

export default function LimitUpKlineModal({ target, onClose }: { target: LimitUpKlineTarget | null; onClose: () => void }) {
    const [candles, setCandles] = useState<LimitUpKlineCandle[]>([])
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState('')
    const containerRef = useRef<HTMLDivElement | null>(null)
    const [isDark, setIsDark] = useState(document.documentElement.classList.contains('dark'))

    useEffect(() => {
        const obs = new MutationObserver(() => setIsDark(document.documentElement.classList.contains('dark')))
        obs.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
        return () => obs.disconnect()
    }, [])

    useEffect(() => {
        if (!target) return
        let cancelled = false
        setLoading(true); setError(''); setCandles([])
        api.getLimitUpKline(target.code, 30).then(res => {
            if (cancelled) return
            setCandles(res.candles || [])
            if (!res.candles?.length) setError('暂无K线数据')
        }).catch(e => {
            if (cancelled) return
            setError(String((e as Error)?.message || e))
        }).finally(() => {
            if (!cancelled) setLoading(false)
        })
        return () => { cancelled = true }
    }, [target])

    useEffect(() => {
        if (!target || !containerRef.current) return
        const container = containerRef.current
        const textColor = isDark ? '#94a3b8' : '#475569'
        const gridColor = isDark ? 'rgba(51, 65, 85, 0.6)' : 'rgba(203, 213, 225, 0.6)'
        const chart = createChart(container, {
            width: container.clientWidth,
            height: 380,
            layout: {
                background: { type: ColorType.Solid, color: 'transparent' },
                textColor,
            },
            grid: { vertLines: { color: gridColor }, horzLines: { color: gridColor } },
            rightPriceScale: { borderColor: isDark ? '#334155' : '#cbd5e1' },
            timeScale: { borderColor: isDark ? '#334155' : '#cbd5e1', rightOffset: 4 },
            crosshair: { vertLine: { color: 'rgba(59, 130, 246, 0.35)' }, horzLine: { color: 'rgba(59, 130, 246, 0.35)' } },
        })
        const series = chart.addSeries(CandlestickSeries, {
            upColor: '#ef4444',
            downColor: '#22c55e',
            wickUpColor: '#ef4444',
            wickDownColor: '#22c55e',
            borderVisible: false,
        })
        const volSeries = chart.addSeries(HistogramSeries, {
            priceFormat: { type: 'volume' },
            priceScaleId: '',
            lastValueVisible: false,
            priceLineVisible: false,
        })
        chart.priceScale('').applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } })

        const cData: CandlestickData[] = []
        const vData: HistogramData[] = []
        for (const c of candles) {
            const time = toBusinessDay((c.date || '').slice(0, 10))
            if (!time) continue
            const open = Number(c.open), high = Number(c.high), low = Number(c.low), close = Number(c.close)
            if (![open, high, low, close].every(Number.isFinite)) continue
            cData.push({ time, open, high, low, close })
            vData.push({ time, value: Number(c.volume) || 0, color: close >= open ? 'rgba(239,68,68,0.45)' : 'rgba(34,197,94,0.45)' })
        }
        series.setData(cData)
        volSeries.setData(vData)
        chart.timeScale().fitContent()

        const onResize = () => {
            if (containerRef.current) {
                chart.applyOptions({ width: containerRef.current.clientWidth, height: 380 })
            }
        }
        window.addEventListener('resize', onResize)
        return () => {
            window.removeEventListener('resize', onResize)
            chart.remove()
        }
    }, [candles, target, isDark])

    const summary = useMemo(() => {
        if (!candles.length) return null
        const first = candles[0], last = candles[candles.length - 1]
        const high = Math.max(...candles.map(c => c.high))
        const low = Math.min(...candles.map(c => c.low))
        const pct = first.close ? ((last.close / first.close - 1) * 100) : 0
        return { first, last, high, low, pct }
    }, [candles])

    if (!target) return null

    return (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4" onClick={onClose}>
            <div className="card w-full max-w-4xl space-y-3 max-h-[92vh] overflow-y-auto" onClick={e => e.stopPropagation()}>
                <div className="flex items-start justify-between gap-3">
                    <div>
                        <div className="flex items-center gap-2">
                            <h3 className="font-semibold text-slate-900 dark:text-slate-100">{target.name}</h3>
                            <span className="font-mono text-xs text-slate-400">{target.code}</span>
                            {target.board && <span className="text-xs px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-500">{target.board}</span>}
                            {target.limit_days != null && target.limit_days > 0 && (
                                <span className="text-xs px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-500">{target.limit_days}板</span>
                            )}
                        </div>
                        <div className="text-xs text-slate-400 mt-0.5">
                            最近 30 个交易日日线蜡烛图{target.industry ? ` · ${target.industry}` : ''}
                        </div>
                    </div>
                    <button className="btn-secondary h-8 px-2 flex items-center gap-1 text-xs" onClick={onClose}>
                        <X className="w-3.5 h-3.5" /> 关闭
                    </button>
                </div>

                {loading ? (
                    <div className="h-[380px] flex items-center justify-center text-slate-400 text-sm gap-2">
                        <Loader2 className="w-4 h-4 animate-spin" /> 加载K线...
                    </div>
                ) : error ? (
                    <div className="h-[380px] flex items-center justify-center text-rose-500 text-sm">{error}</div>
                ) : (
                    <>
                        <div ref={containerRef} className="w-full h-[380px]" />
                        {summary && (
                            <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500 dark:text-slate-400">
                                <span>最新 <span className="text-slate-700 dark:text-slate-200 font-medium">{summary.last.close.toFixed(2)}</span></span>
                                <span>当日涨跌 <span className={summary.last.close >= summary.last.open ? 'text-rose-500' : 'text-emerald-500'}>
                                    {((summary.last.close / summary.last.open - 1) * 100).toFixed(2)}%
                                </span></span>
                                <span>区间涨跌 <span className={summary.pct >= 0 ? 'text-rose-500' : 'text-emerald-500'}>
                                    {summary.pct >= 0 ? '+' : ''}{summary.pct.toFixed(2)}%
                                </span></span>
                                <span>区间最高 <span className="text-slate-700 dark:text-slate-200">{summary.high.toFixed(2)}</span></span>
                                <span>区间最低 <span className="text-slate-700 dark:text-slate-200">{summary.low.toFixed(2)}</span></span>
                                <span>区间 <span className="text-slate-500">{summary.first.date} ~ {summary.last.date}</span></span>
                            </div>
                        )}
                    </>
                )}
            </div>
        </div>
    )
}
