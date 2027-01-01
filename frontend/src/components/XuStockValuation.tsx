import { useEffect, useRef, useState } from 'react'
import { api } from '@/services/api'

type StockQuote = Awaited<ReturnType<typeof api.getXuStockQuote>>
type StockFundamentals = Awaited<ReturnType<typeof api.getXuStockFundamentals>>

function fmtNumber(value: number | null | undefined, digits = 2): string {
    return value == null || !Number.isFinite(value) ? '—' : value.toFixed(digits)
}

function fmtPercent(value: number | null | undefined): string {
    return value == null || !Number.isFinite(value) ? '—' : `${value.toFixed(2)}%`
}

function fmtSignedPercent(value: number | null | undefined): string {
    if (value == null || !Number.isFinite(value)) return '—'
    return `${value >= 0 ? '+' : ''}${value.toFixed(2)}%`
}

function fmtYi(value: number | null | undefined): string {
    return value == null || !Number.isFinite(value) ? '—' : `${value.toFixed(2)} 亿`
}

function fmtPe(value: number | null | undefined): string {
    if (value == null || !Number.isFinite(value) || value === 0) return '—'
    return value < 0 ? '亏损' : value.toFixed(2)
}

function fmtQuoteTime(raw?: string): string {
    if (!raw || raw.length < 12) return raw || ''
    return `${raw.slice(0, 4)}-${raw.slice(4, 6)}-${raw.slice(6, 8)} ${raw.slice(8, 10)}:${raw.slice(10, 12)}`
}

function Metric({ label, value, hint }: { label: string; value: string; hint?: string }) {
    return (
        <div className="rounded bg-slate-50 px-2 py-1.5 dark:bg-slate-800/50" title={hint}>
            <div className="text-[11px] text-slate-400">{label}</div>
            <div className="text-sm font-semibold text-slate-800 dark:text-slate-100">{value}</div>
        </div>
    )
}

function FundamentalsPanel({ fund, error }: { fund: StockFundamentals | null; error: string }) {
    if (error) return <p className="text-amber-600 dark:text-amber-400">基本面暂不可用：{error}</p>
    if (!fund) return <p className="text-slate-400">基本面信息加载中…</p>
    const balance = fund.balance || {}
    const cf = fund.cash_flow || {}
    const dividendText = fund.dividends?.latest_cash_per_10 != null
        ? `10派${fmtNumber(fund.dividends.latest_cash_per_10)}元（${fund.dividends.latest_date || '—'} ${fund.dividends.latest_progress || ''}）`
        : '—'
    const repurchaseText = fund.repurchase?.count
        ? `完成 ${fund.repurchase.count} 次，累计 ${fmtYi(fund.repurchase.completed_amount)}（最近 ${fund.repurchase.latest_date || '—'}）`
        : '无记录'
    return (
        <>
            <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
                <Metric label="毛利率" value={fmtPercent(fund.gross_margin)} hint="毛利率 = 毛利 / 营业收入（报告期累计）" />
                <Metric label="净利率" value={fmtPercent(fund.net_margin)} hint="净利率 = 净利润 / 营业收入（报告期累计）" />
                <Metric label="ROE" value={fmtPercent(fund.roe)} hint="净资产收益率（报告期累计，未年化）" />
                <Metric label="经营现金流/净利润" value={fmtNumber(fund.ocf_to_profit)} hint="经营活动现金流净额 ÷ 归母净利润" />
            </div>
            <div className="grid grid-cols-1 gap-2 text-slate-600 dark:text-slate-300 md:grid-cols-2">
                <div className="rounded bg-slate-50 px-2 py-1.5 leading-5 dark:bg-slate-800/50">
                    <div className="mb-0.5 text-slate-400">应收账款与合同负债</div>
                    <div>
                        应收账款 <strong className="text-slate-800 dark:text-slate-100">{fmtYi(balance.accounts_receivable)}</strong>
                        {balance.accounts_receivable_yoy != null && <span className="ml-1 text-slate-400">同比 {fmtSignedPercent(balance.accounts_receivable_yoy)}</span>}
                        <span className="mx-1.5 text-slate-300">|</span>
                        合同负债 <strong className="text-slate-800 dark:text-slate-100">{fmtYi(balance.contract_liabilities)}</strong>
                        {balance.contract_liabilities_yoy != null && <span className="ml-1 text-slate-400">同比 {fmtSignedPercent(balance.contract_liabilities_yoy)}</span>}
                    </div>
                </div>
                <div className="rounded bg-slate-50 px-2 py-1.5 leading-5 dark:bg-slate-800/50">
                    <div className="mb-0.5 text-slate-400">现金流与再融资</div>
                    <div>经营现金流净额 <strong className="text-slate-800 dark:text-slate-100">{fmtYi(cf.ocf)}</strong> · 资本开支 {fmtYi(cf.capex)} · 自由现金流 {fmtYi(cf.free_cash_flow)}</div>
                    <div>筹资现金流净额 {fmtYi(cf.financing_cf)} · 吸收投资 {fmtYi(cf.equity_raised)} · 取得借款 {fmtYi(cf.borrowings)}</div>
                </div>
                <div className="rounded bg-slate-50 px-2 py-1.5 leading-5 dark:bg-slate-800/50">
                    <div className="mb-0.5 text-slate-400">股东回报</div>
                    <div>分红/付息支付现金 {fmtYi(cf.dividend_interest_paid)}</div>
                    <div>最近分红：{dividendText}</div>
                    <div title="数据源未区分回购注销或股权激励用途">回购：{repurchaseText}</div>
                </div>
                <div className="rounded bg-slate-50 px-2 py-1.5 leading-5 dark:bg-slate-800/50">
                    <div className="mb-0.5 text-slate-400">规模与报告期</div>
                    <div>营业总收入 {fmtYi(fund.revenue)} · 归母净利润 {fmtYi(fund.net_profit)}</div>
                    <div>现金流报告期 {cf.report_date || '—'} · 资产负债报告期 {balance.report_date || '—'}</div>
                </div>
            </div>
            {fund.notes?.length ? <p className="text-[11px] leading-4 text-slate-400">{fund.notes.join(' ')}</p> : null}
        </>
    )
}

export default function XuStockValuation({ code, refreshKey = 0 }: { code: string; refreshKey?: number }) {
    const [quote, setQuote] = useState<StockQuote | null>(null)
    const [quoteError, setQuoteError] = useState('')
    const [fund, setFund] = useState<StockFundamentals | null>(null)
    const [fundError, setFundError] = useState('')
    const quoteCode = useRef<string>()

    useEffect(() => {
        let cancelled = false
        if (quoteCode.current !== code) {
            quoteCode.current = code
            setQuote(null)
            setQuoteError('')
        }
        api.getXuStockQuote(code).then(result => {
            if (cancelled) return
            if (result.error) setQuoteError(result.error)
            else {
                setQuote(result)
                setQuoteError('')
            }
        }).catch((e: unknown) => {
            if (!cancelled) setQuoteError(String((e as Error)?.message || e))
        })
        return () => { cancelled = true }
    }, [code, refreshKey])

    useEffect(() => {
        let cancelled = false
        setFund(null)
        setFundError('')
        api.getXuStockFundamentals(code).then(result => {
            if (cancelled) return
            if (result.error) setFundError(result.error)
            else setFund(result)
        }).catch((e: unknown) => {
            if (!cancelled) setFundError(String((e as Error)?.message || e))
        })
        return () => { cancelled = true }
    }, [code])

    return (
        <>
            <div className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-1 rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-600 dark:bg-slate-800/60 dark:text-slate-300" aria-label="估值信息">
                {quoteError && !quote ? (
                    <span className="text-amber-600 dark:text-amber-400">估值信息暂不可用：{quoteError}</span>
                ) : quote ? (
                    <>
                        <span>总市值 <strong className="text-slate-800 dark:text-slate-100">{fmtNumber(quote.mktcap)}</strong> 亿</span>
                        <span>流通市值 {fmtNumber(quote.float_mktcap)} 亿</span>
                        <span title="动态市盈率（腾讯行情字段52）">PE(动) <strong className="text-slate-800 dark:text-slate-100">{fmtPe(quote.pe_dynamic)}</strong></span>
                        <span title="市净率（腾讯行情字段46）">PB <strong className="text-slate-800 dark:text-slate-100">{fmtNumber(quote.pb)}</strong></span>
                        {quote.price != null && (
                            <span>行情 {fmtNumber(quote.price)} <span className={(quote.pct || 0) >= 0 ? 'text-rose-500' : 'text-emerald-500'}>{quote.pct == null ? '' : `${quote.pct >= 0 ? '+' : ''}${quote.pct.toFixed(2)}%`}</span></span>
                        )}
                        {quote.time && <span className="text-slate-400">{fmtQuoteTime(quote.time)} · {quote.source || '腾讯行情'}</span>}
                        {quoteError && <span className="text-amber-600 dark:text-amber-400">估值更新失败，保留上次报价：{quoteError}</span>}
                    </>
                ) : (
                    <span className="text-slate-400">估值信息加载中…</span>
                )}
            </div>
            <div className="mb-4 space-y-2 rounded-lg border border-slate-200 p-3 text-xs dark:border-slate-700" aria-label="基本面信息">
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-medium text-slate-900 dark:text-slate-100">基本面摘要</h3>
                    <span className="text-[11px] text-slate-400">
                        {fund ? `报告期 ${fund.report_date || '—'}（累计）${fund.updated ? ` · 更新 ${fund.updated}` : ''}` : '加载中…'}
                    </span>
                </div>
                <FundamentalsPanel fund={fund} error={fundError} />
            </div>
        </>
    )
}
