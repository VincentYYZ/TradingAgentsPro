import type { XuPortfolioItem } from '@/types'

export interface XuSortState {
    key: string
    desc: boolean
}

// 仓位/结构状态按“强弱”排序，而非字面量
const POSITION_RANK: Record<string, number> = { '满仓': 4, '6成': 3, '4成': 2, '空仓': 1 }
const STATUS_RANK: Record<string, number> = { '100': 5, '70': 4, dunhua: 3, invalid: 2, idle: 1, none: 0 }

const numOr = (v: unknown): number => {
    const n = Number(v)
    return v === null || v === undefined || v === '' || Number.isNaN(n) ? -Infinity : n
}
const strOr = (v: unknown): string => (v === null || v === undefined ? '' : String(v))
// "回测N日"/"模拟"列文案形如 "+1.23%｜100%"，取百分数参与排序
const pctOr = (v: unknown): number => {
    const m = /^([+-]?\d+(?:\.\d+)?)%/.exec(strOr(v))
    return m ? Number(m[1]) : -Infinity
}

export const XU_PORTFOLIO_SORT_VALUE: Record<string, (it: XuPortfolioItem) => number | string> = {
    code: it => it.code,
    name: it => strOr(it.name),
    industry: it => strOr(it.industry),
    close: it => numOr(it.close),
    pct: it => numOr(it.pct),
    verdict: it => strOr(it.verdict),
    advice: it => strOr(it.advice),
    active_path: it => strOr(it.active_path),
    trend_state: it => strOr(it.trend_state),
    position: it => POSITION_RANK[it.position || ''] ?? -Infinity,
    bottom_status: it => STATUS_RANK[it.bottom_status || ''] ?? -Infinity,
    top_status: it => STATUS_RANK[it.top_status || ''] ?? -Infinity,
    dif: it => numOr(it.dif),
    fail_line: it => numOr(it.fail_line),
    correction_line: it => numOr(it.correction_line),
    td_text: it => strOr(it.td_text),
    vol_ratio_5_20: it => numOr(it.vol_ratio_5_20),
    level: it => strOr(it.level),
    fwd_text: it => pctOr(it.fwd_text),
    sim_text: it => pctOr(it.sim_text),
}

export function sortXuPortfolio<T extends XuPortfolioItem>(items: T[], sort: XuSortState): T[] {
    const rows = [...items]
    const get = XU_PORTFOLIO_SORT_VALUE[sort.key]
    if (!get) return rows
    rows.sort((a, b) => {
        const va = get(a)
        const vb = get(b)
        if (va === vb) return 0
        const cmp = typeof va === 'number' && typeof vb === 'number'
            ? va - vb
            : String(va).localeCompare(String(vb), 'zh-Hans-CN', { numeric: true })
        return sort.desc ? -cmp : cmp
    })
    return rows
}

export function toggleXuSort(prev: XuSortState, key: string): XuSortState {
    return { key, desc: prev.key === key ? !prev.desc : true }
}
