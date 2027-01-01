import { useState } from 'react'
import { api } from '@/services/api'
import { StatusBadge } from './XuIndicators'

export default function XuPeriodReview({ code, asof }: { code: string; asof?: string }) {
    const [data, setData] = useState<Awaited<ReturnType<typeof api.getXuPeriods>>>()
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState('')
    async function load() {
        setError('')
        setBusy(true)
        try {
            const result = await api.getXuPeriods(code)
            if (result.asof !== asof) throw new Error('日线已更新，请刷新主页面再复核')
            setData(result)
        } catch (e) {
            setData(undefined)
            setError((e as Error).message)
        } finally {
            setBusy(false)
        }
    }
    return <div className="space-y-2 text-xs text-slate-500">
        <button type="button" disabled={busy} className="text-sky-600 dark:text-sky-400" onClick={load}>
            {busy ? '核对中…' : data ? '重新核对周期' : '复核日线 / 120 / 60 / 30 分钟'}
        </button>
        {error && <p role="alert">{error}</p>}
        {data && <>
            <p>{data.asof} 收盘 · 通道估计：{data.environment}。分钟及周线不复权，除权前后需另核；120 分钟按上午、下午合成。</p>
            {data.rows.map(row => <div key={row.period} className="border-t border-slate-200 dark:border-slate-700 pt-1.5">
                <div className="flex flex-wrap gap-2 items-center">
                    <strong>{row.period}</strong>{row.period === '周线' && row.asof}
                    {row.error ? <span className="text-amber-600">{row.error}</span> : <>
                        <span>底 <StatusBadge status={row.bottom} /></span><span>顶 <StatusBadge status={row.top} /></span>
                        <span>九转 {row.td}</span><span>DIF {row.dif}</span><span>{row.bars} 根</span>
                    </>}
                </div>
                {row.bottom_turn && <p>底部转折 {row.bottom_turn}</p>}
                {row.top_turn && <p>顶部转折 {row.top_turn}</p>}
            </div>)}
            <p>8.7 半周期核对：{data.checks.join('；') || '无可核对的方向或起始结构'}。不推导仓位。</p>
        </>}
    </div>
}
