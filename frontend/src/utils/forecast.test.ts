import { describe, expect, it } from 'vitest'
import type { ForecastDashboard, ForecastRecord, HistoricalReplay } from '@/types/forecast'
import { endpointPrice, number, percent, predictionChart, replayChart, returnChart, simpleReturn } from './forecast'

const row = {
    model: 'chronos', symbol: 'sh603019', origin: '2025-01-03', target_date: '2025-01-10',
    anchor_close: 100, predicted_return: Math.log(1.1), predicted_price: 110,
    price_path: [102, 104, 106, 108, 110], quantiles: { '0.1': Math.log(.9), '0.9': Math.log(1.2) },
} as ForecastRecord

describe('forecast display semantics', () => {
    it('distinguishes log return, simple return and quantile price', () => {
        expect(simpleReturn(Math.log(1.1))).toBeCloseTo(.1)
        expect(endpointPrice(row, '0.1')).toBeCloseTo(90)
        expect(endpointPrice(row, '0.5')).toBeNull()
    })
    it('does not display null metrics as zero', () => {
        expect(percent(null)).toBe('--')
        expect(number(undefined)).toBe('--')
        expect(number(0)).toBe('0.00')
    })
    it('does not invent daily LightGBM or ensemble paths', () => {
        const data = {
            history: [{ date: '2025-01-02', close: null }, { date: row.origin, close: 100 }],
            latest: {
                origin: row.origin, target_date: row.target_date,
                future_sessions: ['2025-01-06', '2025-01-07', '2025-01-08', '2025-01-09', '2025-01-10'],
                records: [row, { ...row, model: 'lightgbm' }, { ...row, model: 'ensemble' }],
            },
        } as ForecastDashboard
        const points = predictionChart(data)
        expect(points.find(point => point.date === '2025-01-02')?.actual).toBeNull()
        expect(points.find(point => point.date === '2025-01-06')?.chronos).toBe(102)
        expect(points.find(point => point.date === '2025-01-06')?.lightgbm).toBeUndefined()
        expect(points.find(point => point.date === row.target_date)?.ensemble).toBe(110)
        expect(points.find(point => point.date === row.origin)?.ensemble).toBeUndefined()
    })
    it('compares returns rather than treating them as portfolio equity', () => {
        const points = returnChart([{ ...row, actual_return: .03 }], 'chronos')
        expect(points[0].actual).toBe(3)
        expect(points[0].predicted).toBeCloseTo(row.predicted_return * 100)
    })
    it('aligns realized future prices and keeps endpoint-only models as dots', () => {
        const replay = {
            origin: row.origin, target_date: row.target_date, anchor_close: 100,
            history: [{ date: '2025-01-02', close: 99 }, { date: row.origin, close: 100 }],
            future: ['2025-01-06', '2025-01-07', '2025-01-08', '2025-01-09', '2025-01-10'].map((date, i) => ({ date, close: i === 1 ? null : 101 + i })),
            records: [row, { ...row, model: 'lightgbm', price_path: [] }],
        } as HistoricalReplay
        const points = replayChart(replay, 0)
        expect(points).toHaveLength(6)
        expect(points[0].date).toBe(row.origin)
        expect(points[0].actual).toBe(100)
        expect(points[1].actual).toBe(101)
        expect(points[1].chronos).toBe(102)
        expect(points[2].actual).toBeNull()
        expect(points[2].chronos).toBe(104)
        expect(points[1].lightgbm).toBeUndefined()
        expect(points[5].lightgbm).toBe(110)
        expect(replayChart(replay, 20)[0].date).toBe('2025-01-02')
    })
})
