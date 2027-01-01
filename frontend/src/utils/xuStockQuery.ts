import type { StockSearchResult } from '@/types'

// 空格、换行、中英文逗号/分号、顿号、斜杠、竖线、加号、括号等都可作为分隔符
const STOCK_SEPARATORS = /[\s,，、;；/\\|｜+＆&。()（）[\]【】]+/
const STOCK_CODE = /^(?:(?:SH|SZ|BJ)[.:]?)?(\d{6})(?:[.]?(?:SH|SZ|BJ))?$/i

export function normalizeWidth(text: string): string {
    return text
        .replace(/[\uFF01-\uFF5E]/g, ch => String.fromCharCode(ch.charCodeAt(0) - 0xFEE0))
        .replace(/\u3000/g, ' ')
}

export function parseStockTokens(text: string): string[] {
    const tokens: string[] = []
    const seen = new Set<string>()
    for (const raw of normalizeWidth(text).split(STOCK_SEPARATORS)) {
        const token = raw.trim()
        if (!token) continue
        const key = token.toUpperCase()
        if (seen.has(key)) continue
        seen.add(key)
        tokens.push(token)
    }
    return tokens
}

export function stockCodeOf(token: string): string | null {
    const match = STOCK_CODE.exec(normalizeWidth(token).trim())
    return match ? match[1] : null
}

export function matchStockCandidates(
    token: string,
    results: StockSearchResult[],
): { code?: string; candidates: StockSearchResult[] } {
    const code = stockCodeOf(token)
    if (code) return { code, candidates: [] }
    const upper = normalizeWidth(token).trim().toUpperCase()
    const exact = results.filter(result => result.name.trim().toUpperCase() === upper)
    if (exact.length === 1) return { code: stockCodeOf(exact[0].symbol) || exact[0].symbol, candidates: [] }
    if (results.length === 1) return { code: stockCodeOf(results[0].symbol) || results[0].symbol, candidates: [] }
    return { candidates: exact.length > 1 ? exact : results }
}

export function replaceStockToken(text: string, token: string, replacement: string): string {
    const target = normalizeWidth(token).trim().toUpperCase()
    return parseStockTokens(text)
        .map(item => (item.toUpperCase() === target ? replacement : item))
        .join(' ')
}

export async function mapWithConcurrency<T, R>(
    items: T[],
    limit: number,
    worker: (item: T) => Promise<R>,
): Promise<R[]> {
    const results = new Array<R>(items.length)
    let cursor = 0
    const runners = Array.from({ length: Math.min(Math.max(1, limit), items.length) }, async () => {
        while (cursor < items.length) {
            const index = cursor++
            results[index] = await worker(items[index])
        }
    })
    await Promise.all(runners)
    return results
}
