import type { XuStockIndicator } from '@/types'

const STATUS_STYLE: Record<string, { text: string; cls: string }> = {
    '100': { text: '100%', cls: 'bg-rose-500/15 text-rose-500 dark:text-rose-400' },
    '70': { text: '70%', cls: 'bg-amber-500/15 text-amber-600 dark:text-amber-400' },
    dunhua: { text: '钝化', cls: 'bg-violet-500/15 text-violet-500 dark:text-violet-400' },
    invalid: { text: '失效', cls: 'bg-slate-500/15 text-slate-500' },
    corrected: { text: '已纠错', cls: 'bg-slate-500/15 text-slate-500' },
    idle: { text: '未触发', cls: 'bg-sky-500/15 text-sky-600 dark:text-sky-400' },
    none: { text: '—', cls: 'bg-slate-500/10 text-slate-400' },
}

export function StatusBadge({ status }: { status?: string }) {
    const s = STATUS_STYLE[status || 'none'] || STATUS_STYLE.none
    return <span className={`inline-flex px-2 py-0.5 rounded-md text-xs font-medium ${s.cls}`}>{s.text}</span>
}

export function PathBadge({ path }: { path?: string }) {
    if (!path) return <span className="text-slate-400">—</span>
    const cls = path.startsWith('结构✅') ? 'text-rose-500' : path.startsWith('趋势✅') ? 'text-rose-400'
        : path.includes('纠错') ? 'text-amber-500' : 'text-slate-400'
    return <span className={`text-xs font-medium ${cls}`}>{path}</span>
}

export function PositionBadge({ position }: { position?: string }) {
    if (!position) return <span className="text-slate-400">—</span>
    const cls = position === '满仓' ? 'bg-rose-500/15 text-rose-500'
        : position === '6成' ? 'bg-amber-500/15 text-amber-600 dark:text-amber-400'
            : position === '4成' ? 'bg-sky-500/15 text-sky-600 dark:text-sky-400'
                : 'bg-slate-500/15 text-slate-500'
    return <span className={`inline-flex px-1.5 py-0.5 rounded text-xs ${cls}`}>{position}</span>
}

export function AdviceCell({ text, detail }: { text?: string; detail?: string }) {
    if (!text) return <span className="text-slate-400">—</span>
    const cls = text.startsWith('★') ? 'text-rose-500' : text.startsWith('⚠') ? 'text-amber-600 dark:text-amber-400' : 'text-slate-500 dark:text-slate-400'
    return <span className={`text-xs ${cls}`} title={detail || text}>{text}</span>
}

function fmt(v: number | null | undefined, digits = 2): string {
    return v == null || !Number.isFinite(v) ? '—' : v.toFixed(digits)
}

export function IndicatorCells({ ind, loading = false }: { ind?: XuStockIndicator | null; loading?: boolean }) {
    if (!ind) {
        return <>{Array.from({ length: 11 }).map((_, i) => <td key={i} className="px-2 py-1.5 text-slate-400">{loading ? '…' : '—'}</td>)}</>
    }
    return (
        <>
            <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{fmt(ind.close)}</td>
            <td className="px-2 py-1.5"><StatusBadge status={ind.bottom_status} /></td>
            <td className="px-2 py-1.5"><StatusBadge status={ind.top_status} /></td>
            <td className="px-2 py-1.5 text-[11px] text-slate-500 whitespace-nowrap">{ind.trend_state || '—'}</td>
            <td className="px-2 py-1.5"><PositionBadge position={ind.position} /></td>
            <td className="px-2 py-1.5 text-slate-500">{ind.td_text || '—'}</td>
            <td className="px-2 py-1.5"><PathBadge path={ind.active_path} /></td>
            <td className="px-2 py-1.5"><AdviceCell text={ind.advice} detail={ind.verdict} /></td>
            <td className="px-2 py-1.5 text-slate-500">{fmt(ind.vol_ratio_5_20)}</td>
            <td className="px-2 py-1.5 text-slate-500">{fmt(ind.dif, 3)}</td>
            <td className="px-2 py-1.5 text-slate-500">{fmt(ind.correction_line)}</td>
        </>
    )
}
