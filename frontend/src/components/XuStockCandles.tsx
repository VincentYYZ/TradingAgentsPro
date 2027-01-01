import { useEffect, useRef, useState } from 'react'
import {
    CandlestickSeries, ColorType, HistogramSeries, createChart,
} from 'lightweight-charts'
import type { BusinessDay, CandlestickData, HistogramData, LogicalRange, Time, UTCTimestamp } from 'lightweight-charts'
import { Loader2 } from 'lucide-react'
import { api } from '@/services/api'

type Candle = { date: string; open: number; high: number; low: number; close: number; volume: number }
type Period = 'm1' | 'm5' | 'm15' | 'm30' | 'm60' | 'day' | 'week' | 'month'

const PERIODS: Array<{ value: Period; label: string }> = [
    { value: 'm1', label: '1分' }, { value: 'm5', label: '5分' },
    { value: 'm15', label: '15分' }, { value: 'm30', label: '30分' },
    { value: 'm60', label: '60分' }, { value: 'day', label: '日线' },
    { value: 'week', label: '周线' }, { value: 'month', label: '月线' },
]

function chartTime(date: string, intraday: boolean): Time | null {
    const match = /^(\d{4})-(\d{2})-(\d{2})(?: (\d{2}):(\d{2}))?$/.exec(date)
    if (!match || (intraday && !match[4])) return null
    const [, year, month, day, hour, minute] = match
    if (intraday) {
        // Lightweight Charts formats timestamps in UTC; encode Shanghai wall time as UTC for its axis.
        return (Date.UTC(+year, +month - 1, +day, +hour, +minute) / 1000) as UTCTimestamp
    }
    return { year: +year, month: +month, day: +day } as BusinessDay
}

export default function XuStockCandles({ code, refreshKey = 0 }: { code: string; refreshKey?: number }) {
    const [period, setPeriod] = useState<Period>('day')
    const [candles, setCandles] = useState<Candle[]>([])
    const [hovered, setHovered] = useState<Candle | null>(null)
    const [loading, setLoading] = useState(true)
    const [error, setError] = useState('')
    const [isDark, setIsDark] = useState(() => document.documentElement.classList.contains('dark'))
    const containerRef = useRef<HTMLDivElement | null>(null)
    const loadedFor = useRef<string>()
    const visibleRange = useRef<{ key: string; range: LogicalRange }>()
    const chartKey = `${code}:${period}`

    useEffect(() => {
        const observer = new MutationObserver(() => setIsDark(document.documentElement.classList.contains('dark')))
        observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
        return () => observer.disconnect()
    }, [])

    useEffect(() => {
        let cancelled = false
        if (loadedFor.current !== chartKey) {
            loadedFor.current = undefined
            setLoading(true); setError(''); setCandles([]); setHovered(null)
        }
        api.getXuStockCandles(code, period).then(result => {
            if (cancelled) return
            if (!result.candles.length) {
                setError('暂无该周期的K线数据')
                return
            }
            loadedFor.current = chartKey
            setError('')
            setHovered(null)
            setCandles(result.candles)
        }).catch(e => {
            if (!cancelled) setError(String((e as Error)?.message || e))
        }).finally(() => {
            if (!cancelled) setLoading(false)
        })
        return () => { cancelled = true }
    }, [code, period, chartKey, refreshKey])

    useEffect(() => {
        const container = containerRef.current
        if (!container) return
        const intraday = period.startsWith('m') && period !== 'month'
        const chart = createChart(container, {
            width: container.clientWidth,
            height: 360,
            layout: { background: { type: ColorType.Solid, color: 'transparent' }, textColor: isDark ? '#94a3b8' : '#475569' },
            grid: {
                vertLines: { color: isDark ? 'rgba(51,65,85,0.6)' : 'rgba(203,213,225,0.5)' },
                horzLines: { color: isDark ? 'rgba(51,65,85,0.6)' : 'rgba(203,213,225,0.5)' },
            },
            rightPriceScale: { borderColor: isDark ? '#334155' : '#cbd5e1', scaleMargins: { top: 0.08, bottom: 0.24 } },
            timeScale: { borderColor: isDark ? '#334155' : '#cbd5e1', timeVisible: intraday, rightOffset: 4 },
        })
        const prices = chart.addSeries(CandlestickSeries, {
            upColor: '#ef4444', downColor: '#22c55e', wickUpColor: '#ef4444', wickDownColor: '#22c55e', borderVisible: false,
        })
        const volumes = chart.addSeries(HistogramSeries, {
            priceFormat: { type: 'volume' }, priceScaleId: '', lastValueVisible: false, priceLineVisible: false,
        })
        chart.priceScale('').applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } })
        const priceData: CandlestickData[] = []
        const volumeData: HistogramData[] = []
        const byTime = new Map<string, Candle>()
        for (const candle of candles) {
            const time = chartTime(candle.date, intraday)
            if (time == null) continue
            priceData.push({ time, open: candle.open, high: candle.high, low: candle.low, close: candle.close })
            volumeData.push({ time, value: candle.volume, color: candle.close >= candle.open ? 'rgba(239,68,68,0.45)' : 'rgba(34,197,94,0.45)' })
            byTime.set(JSON.stringify(time), candle)
        }
        prices.setData(priceData)
        volumes.setData(volumeData)
        if (priceData.length) {
            if (visibleRange.current?.key === chartKey) chart.timeScale().setVisibleLogicalRange(visibleRange.current.range)
            else chart.timeScale().fitContent()
        }
        chart.subscribeCrosshairMove(param => setHovered(param.time == null ? null : byTime.get(JSON.stringify(param.time)) || null))
        const resizeObserver = new ResizeObserver(() => chart.applyOptions({ width: container.clientWidth }))
        resizeObserver.observe(container)
        return () => {
            const range = chart.timeScale().getVisibleLogicalRange()
            if (priceData.length && range) visibleRange.current = { key: chartKey, range }
            resizeObserver.disconnect()
            chart.remove()
        }
    }, [candles, isDark, period, chartKey])

    const selected = hovered || candles[candles.length - 1]
    return (
        <div className="card space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="font-medium text-slate-900 dark:text-slate-100 text-sm">个股蜡烛图</h3>
                <div className="flex flex-wrap gap-1" aria-label="K线周期">
                    {PERIODS.map(item => (
                        <button key={item.value} type="button" aria-pressed={period === item.value}
                            className={`px-2 py-1 rounded text-xs ${period === item.value ? 'bg-blue-500 text-white' : 'text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800'}`}
                            onClick={() => setPeriod(item.value)}>{item.label}</button>
                    ))}
                </div>
            </div>
            <div className="min-h-5 flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-500">
                {selected && <>
                    <span>{selected.date}</span><span>开 {selected.open.toFixed(2)}</span>
                    <span>高 {selected.high.toFixed(2)}</span><span>低 {selected.low.toFixed(2)}</span>
                    <span>收 {selected.close.toFixed(2)}</span><span>量 {selected.volume.toLocaleString()} 手</span>
                </>}
            </div>
            <div className="relative">
                <div ref={containerRef} className="w-full h-[360px]" />
                {(loading || (error && !candles.length)) && <div className="absolute inset-0 flex items-center justify-center gap-2 bg-white/80 dark:bg-slate-900/80 text-sm text-slate-500" role="status">
                    {loading ? <><Loader2 className="w-4 h-4 animate-spin" />加载K线...</> : <span className="text-rose-500">{error}</span>}
                </div>}
            </div>
            {error && candles.length > 0 && <p className="text-xs text-amber-600" role="status">K线更新失败，保留上次数据：{error}</p>}
            <p className="text-xs text-slate-400">腾讯不复权 · 红涨绿跌 · 分钟线时间为北京时间 · 结构指标仍按日线计算</p>
        </div>
    )
}
