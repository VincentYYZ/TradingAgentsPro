export interface XuFavoriteGroup<T extends { industry?: string }> {
    industry: string
    items: T[]
}

export function groupXuFavorites<T extends { industry?: string }>(items: T[]): XuFavoriteGroup<T>[] {
    const groups = new Map<string, T[]>()
    for (const item of items) {
        const industry = item.industry?.trim() || '未分类'
        const bucket = groups.get(industry)
        if (bucket) bucket.push(item)
        else groups.set(industry, [item])
    }
    return [...groups.entries()]
        .map(([industry, groupItems]) => ({ industry, items: groupItems }))
        .sort((a, b) => {
            if (a.industry === '未分类') return 1
            if (b.industry === '未分类') return -1
            return b.items.length - a.items.length || a.industry.localeCompare(b.industry, 'zh-Hans-CN')
        })
}


export function favoriteNamesText<T extends { name: string }>(items: T[]): string {
    return items.map(item => item.name.trim()).filter(Boolean).join('\n')
}
