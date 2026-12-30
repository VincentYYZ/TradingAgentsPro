export interface PlanPosition {
    code: string
    weight: number
    cost: number
    entry?: string | null
}

export interface PlanRequest {
    positions: PlanPosition[]
    cash_only: boolean
    days: number
    sector_count: number
    per_sector: number
    ceiling: number
    report_pct: number | null
    stock_cap: number
    sector_cap: number
}

interface PlanStock {
    code: string
    name: string
    industry: string
}

export interface XuPlan {
    asof: string
    start: string
    strong: boolean
    market: {
        close: number; trend: string; baseline: number; report_pct: number | null
        bottom: string; top: string
    }
    budget: {
        held: number | null; cap: number; pause: string | null; budget: number
        added: number; excess: number; blocked: number
    }
    warning: string | null
    sectors: { industry: string; change: number; count: number }[]
    skipped: string[]
    stocks: (PlanStock & {
        change: number; close: number; reasons: string[]; veto: string | null
        signal: boolean; status: string; add: number
    })[]
    holdings: (PlanPosition & PlanStock & {
        close?: number; gain?: number; market_gain?: number | null; stop?: number
        exit: boolean; locked: boolean; notes: string[]; target: number
    })[]
}
