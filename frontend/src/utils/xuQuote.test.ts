import { describe, expect, it } from 'vitest'
import { latestXuQuote } from './xuQuote'

describe('latestXuQuote', () => {
    const query = { price: 22.75, pct: 6.81, time: '20261231144054' }

    it('uses the latest feed timestamp across cached query and favorite quotes', () => {
        const favorite = { price: 22.71, pct: 6.62, time: '2026-12-31 14:41:06' }
        expect(latestXuQuote(query, favorite)).toEqual(favorite)
        expect(latestXuQuote(query, { ...favorite, time: '2026-12-31 14:40:53' }))
            .toEqual({ ...query, time: '2026-12-31 14:40:54' })
    })

    it('does not show a quote without a provider timestamp or a valid price', () => {
        expect(latestXuQuote({ ...query, time: '' })).toBeUndefined()
        expect(latestXuQuote({ ...query, price: 0 })).toBeUndefined()
        expect(latestXuQuote({ ...query, pct: 0 })?.pct).toBe(0)
    })
})
