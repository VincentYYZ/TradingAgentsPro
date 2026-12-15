import { describe, expect, it } from 'vitest'

import { sortXuPortfolio, toggleXuSort } from '@/utils/xuPortfolioSort'
import type { XuPortfolioItem } from '@/types'

const item = (over: Partial<XuPortfolioItem>): XuPortfolioItem => ({ code: '000001', ...over })

describe('sortXuPortfolio', () => {
    it('keeps the original order for an unknown or empty sort key', () => {
        const items = [item({ code: '600519' }), item({ code: '000001' })]
        expect(sortXuPortfolio(items, { key: '', desc: true }).map(i => i.code)).toEqual(['600519', '000001'])
        expect(sortXuPortfolio(items, { key: 'nope', desc: true }).map(i => i.code)).toEqual(['600519', '000001'])
    })

    it('sorts numeric columns descending first and ascending on toggle', () => {
        const items = [item({ code: 'A', pct: -1.2 }), item({ code: 'B', pct: 3.4 }), item({ code: 'C', pct: 0.5 })]
        expect(sortXuPortfolio(items, { key: 'pct', desc: true }).map(i => i.code)).toEqual(['B', 'C', 'A'])
        expect(sortXuPortfolio(items, { key: 'pct', desc: false }).map(i => i.code)).toEqual(['A', 'C', 'B'])
    })

    it('sorts bottom/top status by strength (100% > 70% > 钝化 > 失效 > 未触发)', () => {
        const items = [
            item({ code: 'A', bottom_status: 'idle' }),
            item({ code: 'B', bottom_status: '100' }),
            item({ code: 'C', bottom_status: 'dunhua' }),
            item({ code: 'D', bottom_status: '70' }),
            item({ code: 'E', bottom_status: 'invalid' }),
        ]
        expect(sortXuPortfolio(items, { key: 'bottom_status', desc: true }).map(i => i.code))
            .toEqual(['B', 'D', 'C', 'E', 'A'])
    })

    it('sorts position by weight (满仓 > 6成 > 4成 > 空仓)', () => {
        const items = [
            item({ code: 'A', position: '空仓' }),
            item({ code: 'B', position: '4成' }),
            item({ code: 'C', position: '满仓' }),
            item({ code: 'D', position: '6成' }),
        ]
        expect(sortXuPortfolio(items, { key: 'position', desc: true }).map(i => i.code)).toEqual(['C', 'D', 'B', 'A'])
    })

    it('parses the leading percent of 回测/模拟 cells', () => {
        const items = [
            item({ code: 'A', fwd_text: '-2.00%｜钝化' }),
            item({ code: 'B', fwd_text: '+1.50%｜100%' }),
            item({ code: 'C', fwd_text: '—' }),
        ]
        expect(sortXuPortfolio(items, { key: 'fwd_text', desc: true }).map(i => i.code)).toEqual(['B', 'A', 'C'])
    })

    it('puts missing numeric values last when descending', () => {
        const items = [item({ code: 'A', dif: null }), item({ code: 'B', dif: -0.1 }), item({ code: 'C', dif: 0.2 })]
        expect(sortXuPortfolio(items, { key: 'dif', desc: true }).map(i => i.code)).toEqual(['C', 'B', 'A'])
    })
})

describe('toggleXuSort', () => {
    it('defaults to descending for a new key and flips direction for the same key', () => {
        expect(toggleXuSort({ key: '', desc: true }, 'pct')).toEqual({ key: 'pct', desc: true })
        expect(toggleXuSort({ key: 'pct', desc: true }, 'pct')).toEqual({ key: 'pct', desc: false })
        expect(toggleXuSort({ key: 'pct', desc: false }, 'code')).toEqual({ key: 'code', desc: true })
    })
})
