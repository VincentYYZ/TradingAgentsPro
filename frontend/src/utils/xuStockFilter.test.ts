import { describe, expect, it } from 'vitest'

import { describeStockFilter, matchesStockFilter, toggleFilterOption } from '@/utils/xuStockFilter'

describe('matchesStockFilter', () => {
    const bottomDunhua = { bottom_status: 'dunhua', top_status: 'idle', position: '空仓' }
    const bottomStructure = { bottom_status: '100', top_status: 'idle', position: '满仓' }
    const topStructure70 = { bottom_status: 'none', top_status: '70', position: '6成' }

    it('matches any condition when filters are empty', () => {
        expect(matchesStockFilter(bottomDunhua, [], [], [])).toBe(true)
    })

    it('filters by bottom or top dunhua with OR inside the group', () => {
        expect(matchesStockFilter(bottomDunhua, ['bottom'], [], [])).toBe(true)
        expect(matchesStockFilter(bottomDunhua, ['top'], [], [])).toBe(false)
        expect(matchesStockFilter(bottomDunhua, ['bottom', 'top'], [], [])).toBe(true)
        expect(matchesStockFilter({ top_status: 'dunhua' }, ['bottom', 'top'], [], [])).toBe(true)
    })

    it('filters by structure side and stage with OR inside the group', () => {
        expect(matchesStockFilter(bottomStructure, [], ['bottom'], [])).toBe(true)
        expect(matchesStockFilter(bottomStructure, [], ['top'], [])).toBe(false)
        expect(matchesStockFilter(bottomStructure, [], ['bottom100'], [])).toBe(true)
        expect(matchesStockFilter(bottomStructure, [], ['bottom70'], [])).toBe(false)
        expect(matchesStockFilter(bottomStructure, [], ['bottom70', 'bottom100'], [])).toBe(true)
        expect(matchesStockFilter(topStructure70, [], ['top'], [])).toBe(true)
        expect(matchesStockFilter(topStructure70, [], ['top70'], [])).toBe(true)
        expect(matchesStockFilter({ top_status: '100' }, [], ['top70'], [])).toBe(false)
        expect(matchesStockFilter({ bottom_status: 'idle' }, [], ['bottom'], [])).toBe(false)
    })

    it('filters by model position with multi-select', () => {
        expect(matchesStockFilter(bottomStructure, [], [], ['满仓'])).toBe(true)
        expect(matchesStockFilter(bottomStructure, [], [], ['空仓'])).toBe(false)
        expect(matchesStockFilter(bottomStructure, [], [], ['4成', '满仓'])).toBe(true)
        expect(matchesStockFilter({ position: undefined }, [], [], ['空仓'])).toBe(false)
    })

    it('combines all condition groups with AND', () => {
        expect(matchesStockFilter(bottomDunhua, ['bottom'], [], ['空仓'])).toBe(true)
        expect(matchesStockFilter(bottomDunhua, ['bottom'], ['bottom'], ['空仓'])).toBe(false)
        expect(matchesStockFilter(bottomStructure, [], ['bottom'], ['空仓'])).toBe(false)
    })
})

describe('describeStockFilter', () => {
    it('lists selected conditions or 不限', () => {
        expect(describeStockFilter([], [], [])).toEqual(['不限'])
        expect(describeStockFilter(['bottom'], ['bottom100'], ['4成'])).toEqual(['底部钝化', '底部结构100%', '模型仓位 4成'])
        expect(describeStockFilter(['top'], ['top', 'bottom100'], ['满仓', '6成'])).toEqual([
            '顶部钝化', '顶部结构（70%/100%） 或 底部结构100%', '模型仓位 满仓 或 6成',
        ])
    })
})

describe('toggleFilterOption', () => {
    it('adds and removes options while preserving order', () => {
        expect(toggleFilterOption([], '汽车')).toEqual(['汽车'])
        expect(toggleFilterOption(['汽车'], '商用车')).toEqual(['汽车', '商用车'])
        expect(toggleFilterOption(['汽车', '商用车'], '汽车')).toEqual(['商用车'])
    })
})
