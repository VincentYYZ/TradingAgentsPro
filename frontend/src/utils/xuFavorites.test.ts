import { describe, expect, it } from 'vitest'

import { favoriteNamesText, groupXuFavorites } from '@/utils/xuFavorites'

describe('groupXuFavorites', () => {
    it('groups by industry, preserves order inside each group and sorts groups by count', () => {
        const items = [
            { code: '600570', name: '恒生电子', industry: '软件开发' },
            { code: '002594', name: '比亚迪', industry: '乘用车' },
            { code: '600588', name: '用友网络', industry: '软件开发' },
        ]
        expect(groupXuFavorites(items)).toEqual([
            { industry: '软件开发', items: [items[0], items[2]] },
            { industry: '乘用车', items: [items[1]] },
        ])
    })

    it('puts missing or blank industry into 未分类 at the end', () => {
        const items = [
            { code: '000001', name: '无分类' },
            { code: '000002', name: '空分类', industry: '  ' },
            { code: '600519', name: '贵州茅台', industry: '白酒Ⅱ' },
        ]
        const groups = groupXuFavorites(items)
        expect(groups.map(g => g.industry)).toEqual(['白酒Ⅱ', '未分类'])
        expect(groups[1].items.map(i => i.code)).toEqual(['000001', '000002'])
    })
})


describe('favoriteNamesText', () => {
    it('returns one trimmed stock name per line', () => {
        expect(favoriteNamesText([
            { name: ' 比亚迪 ' }, { name: '恒生电子' }, { name: '   ' },
        ])).toBe('比亚迪\n恒生电子')
    })
})
