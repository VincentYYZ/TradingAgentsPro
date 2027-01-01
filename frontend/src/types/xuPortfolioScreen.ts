export interface XuScreenPlan {
    industry: string | null
    industry_source: 'sw' | 'em' | null
    start: string | null
    end: string | null
    sessions: number | null
    structure: 'formed' | 'active' | null
    side: 'bottom' | 'top' | 'any'
    decline_pct: number | null
    decline_op: 'gt' | 'ge'
}

export interface XuScreenRow {
    code: string
    name: string
    industry: string | null
    asof: string
    interval_pct: number | null
    close: number
    pct: number | null
    dif: number
    bottom_status: string
    top_status: string
    td_text: string
    trend_state: string
    evidence: { side: 'bottom' | 'top'; date: string | null; status: string }[]
    partial_history: boolean
}

export interface XuScreenComplete {
    status: 'complete'
    plan: XuScreenPlan
    start: string
    end: string
    latest_cached: string
    holdings_count: number
    rows: XuScreenRow[]
    skipped: { code?: string; name: string; reason: string }[]
}

export type XuScreenResponse = XuScreenComplete | { status: 'review'; plan: XuScreenPlan }
