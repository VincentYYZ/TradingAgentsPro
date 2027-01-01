import type { PlanRequest, XuPlan } from '@/types/xuPlan'
import type { XuStockFavoritesSnapshot, XuStockFundamentals } from '@/types'
import type { XuScreenComplete, XuScreenPlan, XuScreenResponse } from '@/types/xuPortfolioScreen'
import type { AnalysisRequest, AnalysisResponse, Announcement, AuthUser, AuthVerifyResponse, JobStatus, AnalysisReport, KlineResponse, LatestAnnouncementResponse, PortfolioImportState, PortfolioOverviewResponse, PortfolioPositionInput, Report, ReportDetail, ReportListResponse, RuntimeConfig, RuntimeConfigUpdate, RuntimeConfigUpdateResponse, RuntimeWarmupRequest, RuntimeWarmupResponse, WatchlistItem, WatchlistBatchResponse, ScheduledAnalysis, ScheduledBatchTriggerResponse, StockSearchResult, TrackingBoardResponse, UserToken, UserTokenCreateRequest, WecomWarmupRequest, WecomWarmupResponse, FeedbackItem, FeedbackListResponse, FeedbackUnreadResponse, XuMarketResponse, XuSectorCatalog, XuSectorScanResponse, XuSectorCurveResponse, XuStockResponse, XuScanResponse, XuSectorsOverviewResponse, XuSectorsLiveResponse, XuEmIndustryStocksResponse, XuVolumePoolIndustryResponse, XuSectorRotationResponse, XuCurvesResponse, XuPortfolioResponse, XuDigestResponse, XuDigestStatsResponse, LimitUpOverviewResponse, LimitUpIndicatorsResponse, LimitUpRangeResponse, LimitUpKlineResponse, MacroOverseasResponse, MacroCnMarketResponse, MacroFuturesResponse, MacroFundsResponse, MacroOptionsResponse, MacroRatesResponse, MacroMonthlyResponse, MacroFlowsResponse, MacroHoldersResponse, MacroValuationResponse } from '@/types'

import type { ForecastDashboard, ForecastExperiment, HistoricalReplay } from '@/types/forecast'

export function getBaseUrl(): string {
    const envUrl = (import.meta.env.VITE_API_URL as string) || ''
    if (envUrl) return envUrl.replace(/\/$/, '')
    if (typeof window !== 'undefined' && window.location?.origin) {
        return window.location.origin.replace(/\/$/, '')
    }
    return 'http://localhost:8000'
}


function getAuthToken(): string | null {
    try {
        return localStorage.getItem('ta-access-token')
    } catch {
        return null
    }
}

class ApiService {
    private async request<T>(endpoint: string, options?: RequestInit): Promise<T> {
        const url = `${getBaseUrl()}${endpoint}`
        const token = getAuthToken()
        const response = await fetch(url, {
            ...options,
            headers: {
                'Content-Type': 'application/json',
                ...(token ? { Authorization: `Bearer ${token}` } : {}),
                ...options?.headers,
            },
        })

        if (!response.ok) {
            const contentType = response.headers.get('content-type') || ''
            if (contentType.includes('application/json')) {
                const data = await response.json().catch(() => null)
                const detail = data?.detail || data?.message
                throw new Error(detail || `HTTP error! status: ${response.status}`)
            }
            const error = await response.text()
            throw new Error(error || `HTTP error! status: ${response.status}`)
        }

        if (response.status === 204 || response.status === 205) {
            return undefined as T
        }

        const contentType = response.headers.get('content-type') || ''
        if (!contentType.includes('application/json')) {
            const text = await response.text()
            return (text ? (text as T) : undefined) as T
        }

        const raw = await response.text()
        if (!raw) {
            return undefined as T
        }

        return JSON.parse(raw) as T
    }

    async startAnalysis(request: AnalysisRequest): Promise<AnalysisResponse> {
        return this.request<AnalysisResponse>('/v1/analyze', {
            method: 'POST',
            body: JSON.stringify(request),
        })
    }

    async getJobStatus(jobId: string): Promise<JobStatus> {
        return this.request<JobStatus>(`/v1/jobs/${jobId}`)
    }

    async getJobResult(jobId: string): Promise<{ job_id: string; status: string; decision: string; result: AnalysisReport }> {
        return this.request(`/v1/jobs/${jobId}/result`)
    }

    async getKline(symbol: string, startDate?: string, endDate?: string): Promise<KlineResponse> {
        const params = new URLSearchParams({ symbol })
        if (startDate) params.append('start_date', startDate)
        if (endDate) params.append('end_date', endDate)
        return this.request<KlineResponse>(`/v1/market/kline?${params}`)
    }

    async chatCompletion(
        messages: Array<{ role: string; content: string }>,
        stream = true,
        selectedAnalysts?: string[],
    ) {
        const response = await fetch(`${getBaseUrl()}/v1/chat/completions`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                ...(getAuthToken() ? { Authorization: `Bearer ${getAuthToken()}` } : {}),
            },
            body: JSON.stringify({
                messages,
                stream,
                selected_analysts: selectedAnalysts,
            }),
        })

        if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`)
        }

        return response
    }

    // Report API Methods
    async getReports(symbol?: string, skip = 0, limit = 100): Promise<ReportListResponse> {
        const params = new URLSearchParams()
        if (symbol) params.append('symbol', symbol)
        params.append('skip', skip.toString())
        params.append('limit', limit.toString())
        return this.request<ReportListResponse>(`/v1/reports?${params}`)
    }

    async getLatestReportsBySymbols(symbols: string[]): Promise<{ reports: Report[] }> {
        return this.request<{ reports: Report[] }>('/v1/reports/latest-by-symbols', {
            method: 'POST',
            body: JSON.stringify({ symbols }),
        })
    }

    async getReport(reportId: string): Promise<ReportDetail> {
        return this.request<ReportDetail>(`/v1/reports/${reportId}`)
    }

    async getLatestAnnouncement(): Promise<Announcement | null> {
        const data = await this.request<LatestAnnouncementResponse>('/v1/announcements/latest')
        return data.announcement
    }

    async deleteReport(reportId: string): Promise<{ message: string }> {
        return this.request<{ message: string }>(`/v1/reports/${reportId}`, {
            method: 'DELETE',
        })
    }


    async createReport(report: {
        symbol: string
        trade_date: string
        decision?: string
        result_data?: AnalysisReport
    }): Promise<Report> {
        return this.request<Report>('/v1/reports', {
            method: 'POST',
            body: JSON.stringify(report),
        })
    }

    // Watchlist
    async getWatchlist(): Promise<{ items: WatchlistItem[] }> {
        return this.request<{ items: WatchlistItem[] }>('/v1/watchlist')
    }
    async addToWatchlist(input: string): Promise<WatchlistBatchResponse> {
        return this.request<WatchlistBatchResponse>('/v1/watchlist', {
            method: 'POST',
            body: JSON.stringify({ text: input }),
        })
    }
    async removeFromWatchlist(id: string): Promise<void> {
        await this.request('/v1/watchlist/' + id, { method: 'DELETE' })
    }

    // Scheduled Analysis
    async getScheduled(): Promise<{ items: ScheduledAnalysis[] }> {
        return this.request<{ items: ScheduledAnalysis[] }>('/v1/scheduled')
    }
    async getPortfolioOverview(): Promise<PortfolioOverviewResponse> {
        return this.request<PortfolioOverviewResponse>('/v1/portfolio/overview')
    }
    async createScheduled(symbol: string, horizon?: string, trigger_time?: string): Promise<ScheduledAnalysis> {
        return this.request<ScheduledAnalysis>('/v1/scheduled', {
            method: 'POST',
            body: JSON.stringify({ symbol, horizon, trigger_time }),
        })
    }
    async updateScheduled(id: string, data: { is_active?: boolean; horizon?: string; trigger_time?: string }): Promise<ScheduledAnalysis> {
        return this.request<ScheduledAnalysis>('/v1/scheduled/' + id, {
            method: 'PATCH',
            body: JSON.stringify(data),
        })
    }
    async updateScheduledBatch(
        item_ids: string[],
        data: { is_active?: boolean; horizon?: string; trigger_time?: string }
    ): Promise<{ items: ScheduledAnalysis[] }> {
        return this.request<{ items: ScheduledAnalysis[] }>('/v1/scheduled/batch', {
            method: 'PATCH',
            body: JSON.stringify({ item_ids, ...data }),
        })
    }
    async deleteScheduled(id: string): Promise<void> {
        await this.request('/v1/scheduled/' + id, { method: 'DELETE' })
    }
    async deleteScheduledBatch(item_ids: string[]): Promise<{ deleted_ids: string[]; missing_ids: string[] }> {
        return this.request<{ deleted_ids: string[]; missing_ids: string[] }>('/v1/scheduled/batch/delete', {
            method: 'POST',
            body: JSON.stringify({ item_ids }),
        })
    }
    async triggerScheduledTest(id: string): Promise<AnalysisResponse> {
        return this.request<AnalysisResponse>(`/v1/scheduled/${id}/trigger`, {
            method: 'POST',
        })
    }
    async triggerScheduledBatch(item_ids: string[]): Promise<ScheduledBatchTriggerResponse> {
        return this.request<ScheduledBatchTriggerResponse>('/v1/scheduled/batch/trigger', {
            method: 'POST',
            body: JSON.stringify({ item_ids }),
        })
    }

    async getPortfolioImportState(): Promise<PortfolioImportState> {
        return this.request<PortfolioImportState>('/v1/portfolio/imports')
    }

    async syncPortfolioImport(data: {
        positions: PortfolioPositionInput[]
        source?: string
        auto_apply_scheduled: boolean
    }): Promise<PortfolioImportState> {
        return this.request<PortfolioImportState>('/v1/portfolio/imports', {
            method: 'POST',
            body: JSON.stringify(data),
        })
    }

    async clearPortfolioImport(): Promise<void> {
        await this.request('/v1/portfolio/imports', { method: 'DELETE' })
    }

    async parsePositionImage(file: File): Promise<{ positions: PortfolioPositionInput[] }> {
        const formData = new FormData()
        formData.append('file', file)
        const url = `${getBaseUrl()}/v1/portfolio/parse-image`
        const token = getAuthToken()
        const response = await fetch(url, {
            method: 'POST',
            headers: {
                ...(token ? { Authorization: `Bearer ${token}` } : {}),
            },
            body: formData,
        })
        if (!response.ok) {
            const error = await response.json().catch(() => ({ detail: response.statusText }))
            throw new Error(error.detail || '图片解析失败')
        }
        return response.json()
    }

    async getDashboardTrackingBoard(): Promise<TrackingBoardResponse> {
        return this.request<TrackingBoardResponse>('/v1/dashboard/tracking-board')
    }

    // Stock Search
    async searchStocks(q: string): Promise<{ results: StockSearchResult[] }> {
        return this.request<{ results: StockSearchResult[] }>(`/v1/market/stock-search?q=${encodeURIComponent(q)}`)
    }

    async getConfig(): Promise<RuntimeConfig> {
        return this.request<RuntimeConfig>('/v1/config')
    }

    async updateConfig(updates: RuntimeConfigUpdate): Promise<RuntimeConfigUpdateResponse> {
        return this.request<RuntimeConfigUpdateResponse>('/v1/config', {
            method: 'PATCH',
            body: JSON.stringify(updates),
        })
    }

    async warmupConfig(request: RuntimeWarmupRequest): Promise<RuntimeWarmupResponse> {
        return this.request<RuntimeWarmupResponse>('/v1/config/warmup', {
            method: 'POST',
            body: JSON.stringify(request),
        })
    }

    async warmupWecom(request: WecomWarmupRequest): Promise<WecomWarmupResponse> {
        return this.request<WecomWarmupResponse>('/v1/config/wecom/warmup', {
            method: 'POST',
            body: JSON.stringify(request),
        })
    }

    async requestLoginCode(email: string): Promise<{ message: string; dev_code?: string }> {
        return this.request('/v1/auth/request-code', {
            method: 'POST',
            body: JSON.stringify({ email }),
        })
    }

    async verifyLoginCode(email: string, code: string): Promise<AuthVerifyResponse> {
        return this.request('/v1/auth/verify-code', {
            method: 'POST',
            body: JSON.stringify({ email, code }),
        })
    }

    async getMe(): Promise<AuthUser> {
        return this.request('/v1/auth/me')
    }

    // Token Management
    async getTokens(): Promise<UserToken[]> {
        return this.request<UserToken[]>('/v1/tokens')
    }

    async createToken(request: UserTokenCreateRequest): Promise<UserToken> {
        return this.request<UserToken>('/v1/tokens', {
            method: 'POST',
            body: JSON.stringify(request),
        })
    }

    async deleteToken(tokenId: string): Promise<{ message: string }> {
        return this.request<{ message: string }>(`/v1/tokens/${tokenId}`, {
            method: 'DELETE',
        })
    }

    // Feedback
    async createFeedback(subject: string, content: string): Promise<FeedbackItem> {
        return this.request<FeedbackItem>('/v1/feedbacks', {
            method: 'POST',
            body: JSON.stringify({ subject, content }),
        })
    }

    async listFeedbacks(page = 1, pageSize = 20): Promise<FeedbackListResponse> {
        return this.request<FeedbackListResponse>(`/v1/feedbacks?page=${page}&page_size=${pageSize}`)
    }

    async getFeedback(id: string): Promise<FeedbackItem> {
        return this.request<FeedbackItem>(`/v1/feedbacks/${id}`)
    }

    async getFeedbackUnreadCount(): Promise<FeedbackUnreadResponse> {
        return this.request<FeedbackUnreadResponse>('/v1/feedbacks/unread-count')
    }

    async markFeedbackRead(id: string): Promise<void> {
        return this.request<void>(`/v1/feedbacks/${id}/read`, { method: 'POST' })
    }

    // ── 徐老师选股（xu-agent 移植版）──
    async getXuMarket(force = false): Promise<XuMarketResponse> {
        return this.request<XuMarketResponse>(`/v1/xu/market${force ? '?force=true' : ''}`)
    }

    async getXuSectors(): Promise<XuSectorCatalog> {
        return this.request<XuSectorCatalog>('/v1/xu/sectors')
    }

    async getXuSectorScan(industry: string, params: { top_n?: number; asof?: string; fwd_days?: number; simulate?: boolean; force?: boolean } = {}): Promise<XuSectorScanResponse> {
        const q = new URLSearchParams()
        if (params.top_n) q.append('top_n', String(params.top_n))
        if (params.asof) q.append('asof', params.asof)
        if (params.fwd_days) q.append('fwd_days', String(params.fwd_days))
        if (params.simulate) q.append('simulate', 'true')
        if (params.force) q.append('force', 'true')
        return this.request<XuSectorScanResponse>(`/v1/xu/sector/${encodeURIComponent(industry)}?${q}`)
    }

    async getXuSectorCurve(industry: string, params: { top_n?: number; asof?: string; force?: boolean } = {}): Promise<XuSectorCurveResponse> {
        const q = new URLSearchParams()
        if (params.top_n) q.append('top_n', String(params.top_n))
        if (params.asof) q.append('asof', params.asof)
        if (params.force) q.append('force', 'true')
        return this.request<XuSectorCurveResponse>(`/v1/xu/sector-curve/${encodeURIComponent(industry)}?${q}`)
    }

    async getXuStock(code: string, force = false): Promise<XuStockResponse> {
        return this.request<XuStockResponse>(`/v1/xu/stock/${encodeURIComponent(code)}${force ? '?force=true' : ''}`)
    }

    async screenXuPortfolio(prompt: string, tokens: string[]): Promise<XuScreenResponse> {
        return this.request('/v1/xu/portfolio/screen', { method: 'POST', body: JSON.stringify({ prompt, tokens }) })
    }

    async runXuPortfolioScreen(plan: XuScreenPlan, tokens: string[]): Promise<XuScreenComplete> {
        return this.request('/v1/xu/portfolio/screen/run', { method: 'POST', body: JSON.stringify({ plan, tokens }) })
    }

    async getXuPeriods(code: string) {
        return this.request<{
            asof: string; environment: string; checks: string[]
            rows: { period: string; asof?: string; bars?: number; bottom?: string; top?: string
                bottom_turn?: string; top_turn?: string; td?: string; dif?: number; error?: string }[]
        }>(`/v1/xu/periods/${encodeURIComponent(code)}`)
    }

    async getXuStockQuote(code: string): Promise<{ code: string; name?: string; price?: number; pct?: number; mktcap?: number | null; float_mktcap?: number | null; pe_dynamic?: number | null; pe_ttm?: number | null; pb?: number | null; time?: string; source?: string; error?: string }> {
        return this.request(`/v1/xu/stock/${encodeURIComponent(code)}/quote`)
    }

    async getXuStockFundamentals(code: string, force = false): Promise<XuStockFundamentals> {
        return this.request(`/v1/xu/stock/${encodeURIComponent(code)}/fundamentals${force ? '?force=true' : ''}`)
    }

    async getXuStockCandles(code: string, period: string): Promise<{ code: string; period: string; adjust: string; candles: Array<{ date: string; open: number; high: number; low: number; close: number; volume: number }> }> {
        return this.request(`/v1/xu/stock/${encodeURIComponent(code)}/candles?period=${encodeURIComponent(period)}`)
    }

    async getXuStockFavorites(): Promise<{ items: Array<{ code: string; name: string; industry?: string }> }> {
        return this.request('/v1/xu/stock-favorites')
    }

    async addXuStockFavorites(items: Array<{ code: string; name: string }>): Promise<{ items: Array<{ code: string; name: string; industry?: string }> }> {
        return this.request('/v1/xu/stock-favorites', { method: 'POST', body: JSON.stringify({ items }) })
    }

    async deleteXuStockFavorite(code: string): Promise<{ items: Array<{ code: string; name: string; industry?: string }> }> {
        return this.request(`/v1/xu/stock-favorites/${encodeURIComponent(code)}`, { method: 'DELETE' })
    }

    async getXuStockFavoriteIndicators(force = false): Promise<XuStockFavoritesSnapshot> {
        return this.request(`/v1/xu/stock-favorites/indicators${force ? '?force=true' : ''}`, { cache: 'no-store' })
    }

    async getXuStockNotes(): Promise<{ notes: Record<string, string> }> {
        return this.request('/v1/xu/stock-notes')
    }

    async saveXuStockNote(code: string, text: string): Promise<{ code: string; text: string; updated?: string }> {
        return this.request(`/v1/xu/stock-notes/${encodeURIComponent(code)}`, {
            method: 'PUT',
            body: JSON.stringify({ text }),
        })
    }

    async getXuScan(params: { top_n?: number; industries?: string; force?: boolean } = {}): Promise<XuScanResponse> {
        const q = new URLSearchParams()
        if (params.top_n) q.append('top_n', String(params.top_n))
        if (params.industries) q.append('industries', params.industries)
        if (params.force) q.append('force', 'true')
        return this.request<XuScanResponse>(`/v1/xu/scan?${q}`)
    }

    async getXuSectorsOverview(params: { top_n?: number; force?: boolean } = {}): Promise<XuSectorsOverviewResponse> {
        const q = new URLSearchParams()
        if (params.top_n) q.append('top_n', String(params.top_n))
        if (params.force) q.append('force', 'true')
        return this.request<XuSectorsOverviewResponse>(`/v1/xu/sectors-overview?${q}`)
    }

    async getXuEmSectorsOverview(params: { top_n?: number; force?: boolean } = {}): Promise<XuSectorsOverviewResponse> {
        const q = new URLSearchParams()
        if (params.top_n) q.append('top_n', String(params.top_n))
        if (params.force) q.append('force', 'true')
        return this.request<XuSectorsOverviewResponse>(`/v1/xu/em-sectors-overview?${q}`)
    }

    async getXuEmSectorsLive(params: { top_n?: number; force?: boolean } = {}): Promise<XuSectorsLiveResponse> {
        const q = new URLSearchParams()
        if (params.top_n) q.append('top_n', String(params.top_n))
        if (params.force) q.append('force', 'true')
        return this.request<XuSectorsLiveResponse>(`/v1/xu/em-sectors-live?${q}`)
    }

    async getXuEmIndustryStocks(industry: string, params: { top_n?: number } = {}): Promise<XuEmIndustryStocksResponse> {
        const q = new URLSearchParams()
        if (params.top_n) q.append('top_n', String(params.top_n))
        return this.request<XuEmIndustryStocksResponse>(`/v1/xu/em-industry/${encodeURIComponent(industry)}/stocks?${q}`)
    }

    async getXuEmIndustries(top_n = 20): Promise<{ count: number; date?: string; industries: Array<{ industry: string; members: number; selected: number; mktcap?: number }> }> {
        return this.request(`/v1/xu/em-industries?top_n=${top_n}`)
    }

    async getXuVolumePoolIndustry(industry: string): Promise<XuVolumePoolIndustryResponse> {
        return this.request<XuVolumePoolIndustryResponse>(`/v1/xu/volume-pool/${encodeURIComponent(industry)}`)
    }

    async getXuSectorRotation(params: { days?: number; start?: string; end?: string; force?: boolean } = {}): Promise<XuSectorRotationResponse> {
        const q = new URLSearchParams()
        if (params.days) q.append('days', String(params.days))
        if (params.start) q.append('start', params.start)
        if (params.end) q.append('end', params.end)
        if (params.force) q.append('force', 'true')
        return this.request<XuSectorRotationResponse>(`/v1/xu/sector-rotation?${q}`)
    }

    async getXuCurves(params: { top_n?: number; industries?: string; force?: boolean } = {}): Promise<XuCurvesResponse> {
        const q = new URLSearchParams()
        if (params.top_n) q.append('top_n', String(params.top_n))
        if (params.industries) q.append('industries', params.industries)
        if (params.force) q.append('force', 'true')
        return this.request<XuCurvesResponse>(`/v1/xu/curves?${q}`)
    }

    async getXuPlan(params: PlanRequest): Promise<XuPlan> {
        return this.request('/v1/xu/plan', { method: 'POST', body: JSON.stringify(params) })
    }

    async getXuPortfolio(params: { tokens: string[]; asof?: string; fwd_days?: number; simulate?: boolean; force?: boolean }): Promise<XuPortfolioResponse> {
        const q = new URLSearchParams()
        if (params.asof) q.append('asof', params.asof)
        if (params.fwd_days) q.append('fwd_days', String(params.fwd_days))
        if (params.simulate) q.append('simulate', 'true')
        if (params.force) q.append('force', 'true')
        return this.request<XuPortfolioResponse>(`/v1/xu/portfolio?${q}`, {
            method: 'POST',
            body: JSON.stringify({ tokens: params.tokens }),
        })
    }

    async getXuSavedPortfolio(): Promise<{ tokens: string[] }> {
        return this.request<{ tokens: string[] }>('/v1/xu/portfolio/saved')
    }

    async getXuInspectionHoldings(): Promise<{ items: Array<{ code: string; name: string; industry?: string }>; count: number }> {
        return this.request('/v1/xu/inspection-holdings')
    }

    async addXuInspectionHoldings(items: Array<{ code: string; name: string }>): Promise<{ items: Array<{ code: string; name: string; industry?: string }>; count: number }> {
        return this.request('/v1/xu/inspection-holdings', { method: 'POST', body: JSON.stringify({ items }) })
    }

    async removeXuInspectionHolding(code: string): Promise<{ items: Array<{ code: string; name: string; industry?: string }>; count: number }> {
        return this.request(`/v1/xu/inspection-holdings/${encodeURIComponent(code)}`, { method: 'DELETE' })
    }

    async saveXuPortfolio(tokens: string[], merge = true): Promise<{ tokens: string[] }> {
        return this.request<{ tokens: string[] }>('/v1/xu/portfolio/saved', {
            method: 'POST',
            body: JSON.stringify({ tokens, merge }),
        })
    }

    async runXuDigest(asof?: string): Promise<XuDigestResponse> {
        const q = asof ? `?asof=${encodeURIComponent(asof)}` : ''
        return this.request<XuDigestResponse>(`/v1/xu/digest${q}`, { method: 'POST' })
    }

    async getXuDigestStats(): Promise<XuDigestStatsResponse> {
        return this.request<XuDigestStatsResponse>('/v1/xu/digest-stats')
    }

    // ── 宏观数据看板（/v1/macro/*）──
    async getMacroOverseas(force = false): Promise<MacroOverseasResponse> {
        return this.request<MacroOverseasResponse>(`/v1/macro/overseas${force ? '?force=true' : ''}`)
    }

    async getMacroCnMarket(force = false): Promise<MacroCnMarketResponse> {
        return this.request<MacroCnMarketResponse>(`/v1/macro/cn-market${force ? '?force=true' : ''}`)
    }

    async getMacroFutures(force = false): Promise<MacroFuturesResponse> {
        return this.request<MacroFuturesResponse>(`/v1/macro/futures${force ? '?force=true' : ''}`)
    }

    async getMacroFunds(force = false): Promise<MacroFundsResponse> {
        return this.request<MacroFundsResponse>(`/v1/macro/funds${force ? '?force=true' : ''}`)
    }

    async getMacroOptions(force = false): Promise<MacroOptionsResponse> {
        return this.request<MacroOptionsResponse>(`/v1/macro/options${force ? '?force=true' : ''}`)
    }

    async getMacroRates(force = false): Promise<MacroRatesResponse> {
        return this.request<MacroRatesResponse>(`/v1/macro/rates${force ? '?force=true' : ''}`)
    }

    async getMacroMonthly(force = false): Promise<MacroMonthlyResponse> {
        return this.request<MacroMonthlyResponse>(`/v1/macro/macro-monthly${force ? '?force=true' : ''}`)
    }

    async getMacroFlows(force = false): Promise<MacroFlowsResponse> {
        return this.request<MacroFlowsResponse>(`/v1/macro/flows${force ? '?force=true' : ''}`)
    }

    async getMacroHolders(full = false, force = false): Promise<MacroHoldersResponse> {
        const q = new URLSearchParams()
        if (full) q.append('full', 'true')
        if (force) q.append('force', 'true')
        const qs = q.toString()
        return this.request<MacroHoldersResponse>(`/v1/macro/holders${qs ? `?${qs}` : ''}`)
    }

    async getForecastExperiments(signal?: AbortSignal): Promise<{ experiments: ForecastExperiment[]; warnings: string[] }> {
        return this.request('/v1/forecasting/experiments', { signal })
    }

    async getForecastReplay(params: { experiment: string; symbol: string; origin?: string }, signal?: AbortSignal): Promise<HistoricalReplay> {
        const query = new URLSearchParams({ experiment: params.experiment, symbol: params.symbol })
        if (params.origin) query.set('origin', params.origin)
        return this.request(`/v1/forecasting/replay?${query}`, { signal })
    }

    async getForecastDashboard(params: { experiment?: string; symbol?: string; split?: string }, signal?: AbortSignal): Promise<ForecastDashboard> {
        const query = new URLSearchParams()
        if (params.experiment) query.set('experiment', params.experiment)
        if (params.symbol) query.set('symbol', params.symbol)
        if (params.split) query.set('split', params.split)
        return this.request(`/v1/forecasting/dashboard?${query}`, { signal })
    }

    async getMacroValuation(force = false): Promise<MacroValuationResponse> {
        return this.request<MacroValuationResponse>(`/v1/macro/valuation${force ? '?force=true' : ''}`)
    }

    // ── 每日涨停统计 ──
    async getLimitUpOverview(date?: string): Promise<LimitUpOverviewResponse> {
        const q = date ? `?date=${encodeURIComponent(date)}` : ''
        return this.request<LimitUpOverviewResponse>(`/v1/limit-up/overview${q}`)
    }

    async getLimitUpIndicators(date: string): Promise<LimitUpIndicatorsResponse> {
        return this.request<LimitUpIndicatorsResponse>(`/v1/limit-up/indicators?date=${encodeURIComponent(date)}`)
    }

    async getLimitUpRange(start?: string, end?: string): Promise<LimitUpRangeResponse> {
        const q = new URLSearchParams()
        if (start) q.set('start', start)
        if (end) q.set('end', end)
        return this.request<LimitUpRangeResponse>(`/v1/limit-up/range?${q}`)
    }

    async refreshLimitUp(date?: string): Promise<{ date: string; updated: string }> {
        const q = date ? `?date=${encodeURIComponent(date)}` : ''
        return this.request<{ date: string; updated: string }>(`/v1/limit-up/refresh${q}`, { method: 'POST' })
    }

    async getLimitUpKline(code: string, days = 30): Promise<LimitUpKlineResponse> {
        return this.request<LimitUpKlineResponse>(`/v1/limit-up/kline/${encodeURIComponent(code)}?days=${days}`)
    }
}

export const api = new ApiService()
