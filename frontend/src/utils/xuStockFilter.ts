export type DunhuaFilter = 'bottom' | 'top'
export type StructureFilter = 'bottom' | 'top' | 'bottom70' | 'bottom100' | 'top70' | 'top100'
export type PositionFilter = '满仓' | '6成' | '4成' | '空仓'

export interface StockFilterCandidate {
    bottom_status?: string | null
    top_status?: string | null
    position?: string | null
}

function matchesDunhua(candidate: StockFilterCandidate, filters: DunhuaFilter[]): boolean {
    if (!filters.length) return true
    return filters.some(filter => (filter === 'bottom' ? candidate.bottom_status : candidate.top_status) === 'dunhua')
}

function structureMatches(candidate: StockFilterCandidate, filter: StructureFilter): boolean {
    if (filter === 'bottom') return candidate.bottom_status === '70' || candidate.bottom_status === '100'
    if (filter === 'top') return candidate.top_status === '70' || candidate.top_status === '100'
    if (filter === 'bottom70') return candidate.bottom_status === '70'
    if (filter === 'bottom100') return candidate.bottom_status === '100'
    if (filter === 'top70') return candidate.top_status === '70'
    return candidate.top_status === '100'
}

function matchesStructure(candidate: StockFilterCandidate, filters: StructureFilter[]): boolean {
    return !filters.length || filters.some(filter => structureMatches(candidate, filter))
}

function matchesPosition(candidate: StockFilterCandidate, filters: PositionFilter[]): boolean {
    return !filters.length || (!!candidate.position && filters.includes(candidate.position as PositionFilter))
}

export function matchesStockFilter(
    candidate: StockFilterCandidate,
    dunhua: DunhuaFilter[],
    structure: StructureFilter[],
    position: PositionFilter[],
): boolean {
    return matchesDunhua(candidate, dunhua)
        && matchesStructure(candidate, structure)
        && matchesPosition(candidate, position)
}

const DUNHUA_LABELS: Record<DunhuaFilter, string> = {
    bottom: '底部钝化',
    top: '顶部钝化',
}

const STRUCTURE_LABELS: Record<StructureFilter, string> = {
    bottom: '底部结构（70%/100%）',
    top: '顶部结构（70%/100%）',
    bottom70: '底部结构70%',
    bottom100: '底部结构100%',
    top70: '顶部结构70%',
    top100: '顶部结构100%',
}

export function describeStockFilter(
    dunhua: DunhuaFilter[],
    structure: StructureFilter[],
    position: PositionFilter[],
): string[] {
    const parts: string[] = []
    if (dunhua.length) parts.push(dunhua.map(item => DUNHUA_LABELS[item]).join(' 或 '))
    if (structure.length) parts.push(structure.map(item => STRUCTURE_LABELS[item]).join(' 或 '))
    if (position.length) parts.push(`模型仓位 ${position.join(' 或 ')}`)
    return parts.length ? parts : ['不限']
}

export function toggleFilterOption<T>(list: T[], value: T): T[] {
    return list.includes(value) ? list.filter(item => item !== value) : [...list, value]
}
