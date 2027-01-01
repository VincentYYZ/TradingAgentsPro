type StockQuote = { price: number; pct: number; time: string }

function normalizeQuote(quote?: StockQuote): StockQuote | undefined {
    if (!quote || !Number.isFinite(quote.price) || quote.price <= 0 || !Number.isFinite(quote.pct)) return
    const packed = /^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})$/.exec(quote.time)
    if (packed) {
        const [, year, month, day, hour, minute, second] = packed
        return { ...quote, time: `${year}-${month}-${day} ${hour}:${minute}:${second}` }
    }
    if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(quote.time)) return quote
}

export function latestXuQuote(query?: StockQuote, favorite?: StockQuote): StockQuote | undefined {
    const queried = normalizeQuote(query)
    const saved = normalizeQuote(favorite)
    return !queried || (saved && saved.time > queried.time) ? saved : queried
}
