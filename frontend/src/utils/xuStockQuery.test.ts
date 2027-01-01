import { describe, expect, it } from 'vitest'

import {
    mapWithConcurrency, matchStockCandidates, parseStockTokens, replaceStockToken, stockCodeOf,
} from '@/utils/xuStockQuery'

describe('parseStockTokens', () => {
    it('splits names and codes on mixed separators', () => {
        const text = '比亚迪, 贵州茅台；002594.SZ、600519\n宁德时代 / 300750 | 招商银行 + sh600036（平安银行）'
        expect(parseStockTokens(text)).toEqual([
            '比亚迪', '贵州茅台', '002594.SZ', '600519', '宁德时代', '300750', '招商银行', 'sh600036', '平安银行',
        ])
    })

    it('supports tabs, full-width punctuation and deduplicates', () => {
        expect(parseStockTokens('比亚迪\t002594，比亚迪　６００５１９；600519。')).toEqual([
            '比亚迪', '002594', '600519',
        ])
    })

    it('returns empty list for blank input', () => {
        expect(parseStockTokens('  ,，;；\n ')).toEqual([])
    })
})

describe('stockCodeOf', () => {
    it('recognizes plain, suffixed, prefixed and full-width codes', () => {
        expect(stockCodeOf('002594')).toBe('002594')
        expect(stockCodeOf('002594.SZ')).toBe('002594')
        expect(stockCodeOf('sh600519')).toBe('600519')
        expect(stockCodeOf('SZ:000001')).toBe('000001')
        expect(stockCodeOf('６００７２１')).toBe('600721')
        expect(stockCodeOf('比亚迪')).toBeNull()
        expect(stockCodeOf('12345')).toBeNull()
    })
})

describe('matchStockCandidates', () => {
    const results = [
        { symbol: '600658.SH', name: '电子城' },
        { symbol: '600036.SH', name: '招商银行' },
        { symbol: '600036.SH', name: '招商银行A' },
    ]

    it('prefers an exact name match', () => {
        expect(matchStockCandidates('招商银行', results)).toEqual({ code: '600036', candidates: [] })
    })

    it('takes a single search result as the match', () => {
        expect(matchStockCandidates('电子城', [results[0]])).toEqual({ code: '600658', candidates: [] })
    })

    it('returns candidates when the name is ambiguous or unmatched', () => {
        expect(matchStockCandidates('招商', results).candidates).toHaveLength(3)
        expect(matchStockCandidates('不存在', []).candidates).toEqual([])
    })

    it('accepts a code token directly', () => {
        expect(matchStockCandidates('002594.SZ', results)).toEqual({ code: '002594', candidates: [] })
    })
})

describe('replaceStockToken', () => {
    it('replaces only the chosen token and keeps the rest', () => {
        expect(replaceStockToken('比亚迪，招商，600519', '招商', '600036')).toBe('比亚迪 600036 600519')
    })
})

describe('mapWithConcurrency', () => {
    it('keeps order and respects the concurrency limit', async () => {
        let active = 0
        let peak = 0
        const result = await mapWithConcurrency([1, 2, 3, 4, 5], 2, async item => {
            active += 1
            peak = Math.max(peak, active)
            await new Promise(resolve => setTimeout(resolve, 5))
            active -= 1
            return item * 2
        })
        expect(result).toEqual([2, 4, 6, 8, 10])
        expect(peak).toBeLessThanOrEqual(2)
    })
})
