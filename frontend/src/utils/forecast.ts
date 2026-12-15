import type { ForecastDashboard, ForecastRecord, HistoricalReplay } from '@/types/forecast'

export const MODEL_META: Record<string, { name: string; color: string; description: string }> = {
    kronos: { name: 'Kronos-base', color: '#3b82f6', description: '零样本 K 线预测' },
    chronos: { name: 'Chronos-2', color: '#0d9488', description: '零样本分位数预测' },
    lightgbm: { name: 'LightGBM', color: '#d99725', description: '独立多因子收益回归' },
    ensemble: { name: '模型融合', color: '#e05c5c', description: '统一期限 · 加权对数收益' },
    ridge: { name: 'Ridge', color: '#7b8ba5', description: '线性参照模型' },
    historical_mean: { name: '历史均值', color: '#a28772', description: '历史收益均值参照' },
    zero: { name: '零收益基线', color: '#64748b', description: '未来价格不变' },
}

export function modelName(model: string): string {
    return MODEL_META[model]?.name ?? model
}

export function number(value: number | null | undefined, digits = 2): string {
    return value == null || !Number.isFinite(value)
        ? '--'
        : value.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

export function percent(value: number | null | undefined, digits = 2): string {
    return value == null || !Number.isFinite(value) ? '--' : `${number(value * 100, digits)}%`
}

export function simpleReturn(logReturn: number): number {
    return Math.expm1(logReturn)
}

export function endpointPrice(record: ForecastRecord, level: string): number | null {
    const value = record.quantiles[level]
    return value == null ? null : record.anchor_close * Math.exp(value)
}

export interface ForecastChartPoint {
    date: string
    actual?: number | null
    kronos?: number
    chronos?: number
    lightgbm?: number
    ensemble?: number
}

export function predictionChart(data: ForecastDashboard): ForecastChartPoint[] {
    if (!data.latest) return []
    const points = new Map<string, ForecastChartPoint>()
    for (const bar of data.history.slice(-35)) {
        points.set(bar.date, { date: bar.date, actual: bar.close })
    }
    for (const date of data.latest.future_sessions) points.set(date, { date })
    for (const record of data.latest.records) {
        if (record.model === 'kronos' || record.model === 'chronos') {
            const anchor = points.get(record.origin)
            if (anchor) anchor[record.model] = record.anchor_close
            record.price_path?.forEach((price, i) => {
                const point = points.get(data.latest!.future_sessions[i])
                if (point) point[record.model as 'kronos' | 'chronos'] = price
            })
        } else if (record.model === 'lightgbm' || record.model === 'ensemble') {
            const point = points.get(record.target_date)
            if (point) point[record.model] = record.predicted_price
        }
    }
    return [...points.values()].sort((a, b) => a.date.localeCompare(b.date))
}

export function returnChart(records: ForecastRecord[], model: string) {
    return records.filter(record => record.model === model).map(record => ({
        date: record.origin,
        actual: record.actual_return == null ? null : record.actual_return * 100,
        predicted: record.predicted_return * 100,
    }))
}

export function replayChart(data: HistoricalReplay, historyDays = 20) {
    const points = new Map<string, Record<string, string | number | null>>()
    for (const bar of data.history.slice(-(historyDays + 1))) {
        points.set(bar.date, { date: bar.date, history: bar.close })
    }
    points.set(data.origin, { ...points.get(data.origin), date: data.origin, actual: data.anchor_close })
    for (const bar of data.future) points.set(bar.date, { date: bar.date, actual: bar.close })
    for (const record of data.records) {
        if (record.price_path?.length) {
            points.get(data.origin)![record.model] = record.anchor_close
            record.price_path.forEach((price, i) => {
                const date = data.future[i]?.date
                const point = date ? points.get(date) : undefined
                if (point) point[record.model] = price
            })
        } else {
            const point = points.get(data.target_date)
            if (point) point[record.model] = record.predicted_price
        }
    }
    return [...points.values()].sort((a, b) => String(a.date).localeCompare(String(b.date)))
}
