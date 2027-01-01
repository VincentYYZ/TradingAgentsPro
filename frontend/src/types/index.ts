// Agent Types
export type AgentStatus = 'pending' | 'in_progress' | 'completed' | 'error' | 'skipped'

export interface Agent {
    id: string
    name: string
    team: string
    status: AgentStatus
    description?: string
    startedAt?: number
    finishedAt?: number
}

export interface AgentTeam {
    name: string
    agents: Agent[]
}

// Analysis Types
export interface InstrumentContext {
    symbol: string
    security_name: string
    market_country: string
    exchange: string
    currency: string
    asset_type: string
}

export interface MarketContext {
    trade_date: string
    timezone: string
    market_country: string
    exchange: string
    market_session: string
    market_is_open: boolean
    analysis_mode: string
    data_as_of: string
    session_note: string
}

export interface UserContext {
    objective?: string
    risk_profile?: string
    investment_horizon?: string
    cash_available?: number
    current_position?: number
    current_position_pct?: number
    average_cost?: number
    max_loss_pct?: number
    constraints?: string[]
    user_notes?: string
}

export interface WorkflowContext {
    context_version: string
    request_source: string
    selected_analysts: string[]
}

export interface GameTheorySignals {
    board?: string
    players?: string[]
    player_states?: Record<string, string>
    likely_actions?: Record<string, string[]>
    dominant_strategy?: string
    fragile_equilibrium?: string
    counter_consensus_signal?: string
    confidence?: number
}

export interface RiskFeedbackState {
    retry_count: number
    max_retries: number
    revision_required: boolean
    latest_risk_verdict: string
    hard_constraints: string[]
    soft_constraints: string[]
    execution_preconditions: string[]
    de_risk_triggers: string[]
    revision_reason: string
}

export interface AnalysisRequest {
    symbol: string
    trade_date: string
    selected_analysts: string[]
    objective?: string
    risk_profile?: string
    investment_horizon?: string
    cash_available?: number
    current_position?: number
    current_position_pct?: number
    average_cost?: number
    max_loss_pct?: number
    constraints?: string[]
    user_notes?: string
    config_overrides?: Record<string, unknown>
    dry_run?: boolean
}

export interface AnalysisResponse {
    job_id: string
    status: 'pending' | 'running' | 'completed' | 'failed'
    created_at: string
}

export interface JobStatus {
    job_id: string
    status: 'pending' | 'running' | 'completed' | 'failed'
    created_at: string
    started_at?: string
    finished_at?: string
    symbol: string
    trade_date: string
    error?: string
    overtime?: boolean
    overtime_at?: string | null
    waiting_ahead_count?: number | null
    scheduled_running_count?: number | null
    scheduled_concurrency_limit?: number | null
}

// SSE Event Types
export type SSEEventType =
    | 'job.created'
    | 'job.running'
    | 'job.overtime'
    | 'job.completed'
    | 'job.failed'
    | 'agent.status'
    | 'agent.message'
    | 'agent.tool_call'
    | 'agent.report'
    | 'agent.report.chunk'
    | 'agent.snapshot'
    | 'agent.milestone'
    | 'agent.writing'
    | 'agent.activity'
    | 'agent.activity_complete'
    | 'agent.token'
    | 'agent.debate'
    | 'agent.debate.token'

export interface SSEEvent {
    event: SSEEventType
    data: Record<string, unknown>
    timestamp: string
}

export interface AgentStatusEvent {
    agent: string
    status: AgentStatus
    previous_status?: AgentStatus
}

export interface AgentMessageEvent {
    agent: string | null
    message_type: string | null
    content: string
}

export interface AgentToolCallEvent {
    agent: string | null
    tool_call: {
        name: string
        args: Record<string, unknown>
    }
}

export interface AgentReportEvent {
    section: string
    content: string
}

export interface ReportChunkEvent {
    section: string
    chunk: string
    index: number
    is_complete: boolean
}

export interface AgentMilestoneEvent {
    stage: string
    title: string
    summary: string
    timestamp: string
}

export interface AgentToolCallDisplayEvent {
    agent: string
    tool: string
    description: string
}

export interface AgentWritingEvent {
    agent: string
    report: string
    report_name: string
    status: 'writing' | 'completed'
}

export interface AgentTokenEvent {
    agent: string
    report: string
    token: string
    horizon?: string
}

export interface AgentActivityEvent {
    agent: string
    type: 'data_fetch' | 'data_analysis' | 'writing' | 'thinking'
    details: string
    tools?: string[]
    is_update?: boolean
}

export interface AgentActivityCompleteEvent {
    agent: string
    type: string
}

export interface AgentSnapshotEvent {
    agents: Array<{
        team: string
        agent: string
        status: AgentStatus
    }>
}

// Streaming Report State
export interface StreamingSectionState {
    buffer: string
    displayed: string
    isTyping: boolean
    isComplete: boolean
}

export interface MilestoneMessage {
    id: string
    stage: string
    title: string
    summary: string
    timestamp: string
}

// Report Types
export interface AnalysisReport {
    symbol: string
    trade_date: string
    decision?: string
    direction?: string
    instrument_context?: InstrumentContext
    market_context?: MarketContext
    user_context?: UserContext
    workflow_context?: WorkflowContext
    market_report?: string
    sentiment_report?: string
    news_report?: string
    fundamentals_report?: string
    macro_report?: string
    smart_money_report?: string
    volume_price_report?: string
    game_theory_report?: string
    game_theory_signals?: GameTheorySignals
    investment_plan?: string
    trader_investment_plan?: string
    risk_feedback_state?: RiskFeedbackState
    final_trade_decision?: string
}

// UI Types
export interface LogEntry {
    id: string
    timestamp: string
    type: 'system' | 'agent' | 'tool' | 'data' | 'error'
    content: string
    agent?: string
}

export interface StockInfo {
    symbol: string
    name: string
    price: number
    change: number
    changePercent: number
}

export interface KlineCandle {
    date: string
    open: number
    high: number
    low: number
    close: number
    volume?: number | null
    amount?: number | null
    change?: number | null
    change_percent?: number | null
    turnover_rate?: number | null
}

export interface KlineResponse {
    symbol: string
    start_date: string
    end_date: string
    candles: KlineCandle[]
}

// Structured extraction types
export interface RiskItem {
    name: string
    level: 'high' | 'medium' | 'low'
    description?: string
}

export interface KeyMetric {
    name: string
    value: string
    status: 'good' | 'neutral' | 'bad'
}

// Report Types (from database)
export interface Report {
    id: string
    user_id?: string
    symbol: string
    name?: string
    trade_date: string
    status: 'pending' | 'running' | 'completed' | 'failed'
    error?: string
    decision?: string
    direction?: string
    confidence?: number
    target_price?: number
    stop_loss_price?: number
    risk_items?: RiskItem[]
    key_metrics?: KeyMetric[]
    created_at?: string
    updated_at?: string
    waiting_ahead_count?: number | null
    scheduled_running_count?: number | null
    scheduled_concurrency_limit?: number | null
}

export interface ReportDetail extends Report {
    market_report?: string
    sentiment_report?: string
    news_report?: string
    fundamentals_report?: string
    macro_report?: string
    smart_money_report?: string
    volume_price_report?: string
    game_theory_report?: string
    investment_plan?: string
    trader_investment_plan?: string
    final_trade_decision?: string
    result_data?: AnalysisReport
}

export interface ReportListResponse {
    total: number
    reports: Report[]
}

export interface AnnouncementItem {
    title: string
    detail: string
}

export interface Announcement {
    id: string
    tag?: string
    title: string
    summary?: string
    published_at: string
    items: AnnouncementItem[]
    cta_label?: string
    cta_path?: string
}

export interface LatestAnnouncementResponse {
    announcement: Announcement | null
}

// Watchlist & Scheduled Analysis
export interface WatchlistItem {
    id: string
    symbol: string
    name: string
    sort_order: number
    created_at: string
    has_scheduled: boolean
}

export interface WatchlistBatchResult {
    input: string
    symbol?: string
    name?: string
    status: 'added' | 'duplicate' | 'invalid' | 'failed'
    message: string
    item?: WatchlistItem
}

export interface WatchlistBatchResponse {
    message: string
    summary: {
        total: number
        added: number
        duplicate: number
        failed: number
    }
    results: WatchlistBatchResult[]
}

export interface ScheduledAnalysis {
    id: string
    symbol: string
    name: string
    horizon: string
    trigger_time: string
    is_active: boolean
    last_run_date: string | null
    last_run_status: string | null
    last_report_id: string | null
    consecutive_failures: number
    created_at: string
    has_imported_context?: boolean
    imported_current_position?: number | null
    imported_average_cost?: number | null
    imported_trade_points_count?: number
}

export interface ScheduledBatchUpdateResponse {
    items: ScheduledAnalysis[]
}

export interface ScheduledBatchDeleteResponse {
    deleted_ids: string[]
    missing_ids: string[]
}

export interface ScheduledBatchTriggerJob {
    item_id: string
    job_id: string
    symbol: string
    name: string
    status: 'pending' | 'running' | 'completed' | 'failed'
    created_at: string
    current_position?: number | null
    average_cost?: number | null
}

export interface ScheduledBatchTriggerResponse {
    summary: {
        total: number
        with_position_context: number
    }
    jobs: ScheduledBatchTriggerJob[]
}

export interface StockSearchResult {
    symbol: string
    name: string
}

export interface ImportedPortfolioPosition {
    symbol: string
    name: string
    current_position?: number | null
    available_position?: number | null
    average_cost?: number | null
    market_value?: number | null
    current_position_pct?: number | null
    trade_points_count: number
    latest_trade_at?: string | null
    latest_trade_action?: string | null
    last_imported_at?: string | null
    recent_trade_points?: Array<Record<string, unknown>>
}

export interface ImportedScheduledSyncSummary {
    created: string[]
    existing: string[]
    skipped_limit: string[]
}

export interface PortfolioImportState {
    auto_apply_scheduled: boolean
    last_synced_at?: string | null
    last_error?: string | null
    summary: {
        positions: number
    }
    scheduled_sync?: ImportedScheduledSyncSummary
    positions: ImportedPortfolioPosition[]
}

export interface PortfolioPositionInput {
    symbol: string
    name?: string
    current_position?: number | null
    available_position?: number | null
    average_cost?: number | null
    market_value?: number | null
    current_position_pct?: number | null
}

export interface PortfolioOverviewResponse {
    watchlist: WatchlistItem[]
    scheduled: ScheduledAnalysis[]
    latest_reports: Report[]
    portfolio_import: PortfolioImportState | null
}

export interface TrackingBoardAnalysis {
    report_id: string
    trade_date: string
    is_previous_trade_day: boolean
    decision?: string | null
    direction?: string | null
    high_price?: number | null
    low_price?: number | null
    trader_advice_summary?: string | null
    trader_investment_plan?: string | null
    final_trade_decision?: string | null
}

export interface TrackingBoardItem {
    symbol: string
    name: string
    current_position?: number | null
    available_position?: number | null
    average_cost?: number | null
    market_value?: number | null
    current_position_pct?: number | null
    live_market_value?: number | null
    floating_pnl?: number | null
    floating_pnl_pct?: number | null
    live_price?: number | null
    day_open?: number | null
    price_change?: number | null
    price_change_pct?: number | null
    day_high?: number | null
    day_low?: number | null
    previous_close?: number | null
    volume?: number | null
    amount?: number | null
    quote_time?: string | null
    quote_source?: string | null
    last_imported_at?: string | null
    analysis?: TrackingBoardAnalysis | null
}

export interface TrackingBoardResponse {
    previous_trade_date: string
    refresh_interval_seconds: number
    items: TrackingBoardItem[]
}

// Runtime config
export interface RuntimeConfig {
    llm_provider: string
    deep_think_llm: string
    quick_think_llm: string
    backend_url: string
    max_debate_rounds: number
    max_risk_discuss_rounds: number
    has_api_key?: boolean
    has_wecom_webhook?: boolean
    wecom_webhook_display?: string | null
    server_fallback_enabled?: boolean
    email_report_enabled?: boolean
    wecom_report_enabled?: boolean
    default_analysts?: string[]
}

export interface RuntimeConfigUpdateResponse {
    message: string
    applied: RuntimeConfigUpdate
    has_api_key: boolean
    current: RuntimeConfig
    warmup?: RuntimeConfigWarmup
}

export interface RuntimeConfigUpdate {
    llm_provider?: string
    deep_think_llm?: string
    quick_think_llm?: string
    backend_url?: string
    max_debate_rounds?: number
    max_risk_discuss_rounds?: number
    api_key?: string
    wecom_webhook_url?: string
    clear_api_key?: boolean
    clear_wecom_webhook?: boolean
    email_report_enabled?: boolean
    wecom_report_enabled?: boolean
    default_analysts?: string[]
    warmup?: boolean
    force_warmup?: boolean
}

export interface RuntimeWarmupRequest extends RuntimeConfigUpdate {
    prompt?: string
}

export interface RuntimeConfigWarmup {
    requested: boolean
    triggered: boolean
    status: 'scheduled' | 'skipped' | 'disabled'
    message: string
    models?: string[]
}

export interface RuntimeWarmupResult {
    model: string
    targets: string[]
    content?: string | null
    error?: string | null
}

export interface RuntimeWarmupResponse {
    prompt: string
    results: RuntimeWarmupResult[]
}

export interface WecomWarmupRequest {
    wecom_webhook_url?: string
    content?: string
}

export interface WecomWarmupResponse {
    sent: boolean
    message: string
    webhook_display?: string | null
}

export interface AuthUser {
    id: string
    email: string
    created_at?: string
    last_login_at?: string
}

export interface AuthVerifyResponse {
    access_token: string
    token_type: string
    user: AuthUser
}

export interface UserToken {
    id: string
    name: string
    token?: string
    token_hint?: string
    last_used_at?: string
    created_at: string
}

export interface UserTokenCreateRequest {
    name: string
}

// Feedback types
export interface FeedbackItem {
    id: string
    user_email: string
    subject: string
    content: string
    admin_reply?: string | null
    replied_at?: string | null
    is_read: boolean
    created_at?: string
    updated_at?: string
}

export interface FeedbackListResponse {
    total: number
    feedbacks: FeedbackItem[]
}

export interface FeedbackUnreadResponse {
    unread_count: number
}

// Debate message (for battle view)
export interface DebateMessage {
    debate: 'research' | 'risk'
    agent: string
    round: number        // -1 = verdict
    content: string
    isVerdict?: boolean
    horizon?: string
}

// ──────────────────────────── 徐老师选股（xu-agent 移植版）────────────────────────────
export interface XuChannelSide {
    upper: number
    lower: number
    state: '红' | '绿' | '粉' | '蓝' | '未知'
    since?: number | null
    since_date?: string | null
    flip_to?: string
    flip_gap?: number
}

export interface XuChannel {
    close: number
    short: XuChannelSide
    long: XuChannelSide
    short_span?: number
    long_span?: number
    position: '满仓' | '6成' | '4成' | '空仓' | '无法确认'
    position_pct?: number | null
    note?: string
}

export interface XuRefSegment {
    idx: number
    seg_start?: string
    seg_end?: string
    ext: number
    ext_close: number
    ext_dif: number
    ext_date?: string
    dif_date?: string
    distance?: number
    price_new?: boolean
    dif_ok?: boolean
}

export interface XuStruct {
    event?: string | null
    dunhua_date?: string
    rev_corrected?: boolean
    age_bars?: number | null
    status: 'none' | 'idle' | 'dunhua' | '70' | '100' | 'invalid'
    label: string
    ref?: XuRefSegment | null
    refs?: XuRefSegment[]
    floor?: XuRefSegment | null
    cur_ext?: { idx: number; ext: number; ext_close: number; ext_dif: number; date?: string } | null
    fail_line?: number | null
    fail_line2?: number | null
    buffer?: number
    turned?: boolean
    turn_date?: string | null
    golden?: boolean
    golden_date?: string | null
    correction_line?: number | null
    end_idx?: number
    level?: string
    span_days?: number
    deeper_refs?: Array<{ date: string; ext: number; ext_close: number; dif: number }>
    corrected?: boolean | null
}

export interface XuMarketIndex {
    code: string
    name: string
    asof?: string
    close?: number
    pct?: number | null
    dif?: number
    dea?: number
    bar?: number
    bottom_status?: string
    bottom_label?: string
    top_status?: string
    level?: string
    fail_line?: number | null
    correction_line?: number | null
    td_text?: string
    trend_text?: string
    trend_state?: string
    channel?: XuChannel
    position?: string
    advice?: string
    verdict?: string
    error?: string
}

export interface XuReport {
    history?: { date: string; line?: number; file?: string; quote?: string; metric: string
        expected: string; actual: string; result: string }[]
    comparisons?: { line: number; text: string; result: string }[]
    found: boolean
    date?: string
    name?: string
    position?: string | null
    position_line?: string | null
    key_lines?: string[]
    error?: string
    dir?: string
}

export interface XuMarketResponse {
    coordination?: { asof?: string; available: number; bottom: string[]; top: string[]; bottom_nine: string[]; top_nine: string[] }
    indices: XuMarketIndex[]
    report: XuReport
    updated: string
}

export interface XuSectorCatalog {
    industries: string[]
    count: number
    cache: { updated?: string | null; count: number }
    cache_dir: string
}

export interface XuSimulationTrade {
    date: string
    signal_date: string
    action: string
    reason: string
    price: number
    pos_before: number
    pos_after: number
}

export interface XuSimulation {
    bars: number
    start_date: string
    end_date: string
    start_pos: number
    pos: number
    sys_pct: number
    trend_pct: number
    bh_pct: number
    sys_drawdown: number
    trend_drawdown: number
    bh_drawdown: number
    sys_turnover: number
    trend_turnover: number
    ops: XuSimulationTrade[]
    trend_ops: XuSimulationTrade[]
}

export interface XuSectorRow {
    bottom_event?: string | null
    bottom_turn?: string | null
    bottom_nine?: boolean
    trend_event?: string
    code: string
    name: string
    close?: number
    pct?: number | null
    asof?: string
    mktcap?: number
    bottom_status?: string
    bottom_label?: string
    top_status?: string
    structure_path?: string
    trend_path?: string
    active_path?: string
    level?: string
    fail_line?: number | null
    correction_line?: number | null
    td_text?: string
    trend_state?: string
    trend_text?: string
    position?: string
    short_state?: string
    long_state?: string
    advice?: string
    verdict?: string
    dif?: number
    bar_color?: string
    vol_ratio?: number | null
    above20?: boolean
    above60?: boolean
    fwd_text?: string
    fwd_detail?: string
    sim?: XuSimulation | null
    sim_text?: string
    sim_detail?: string
}

export interface XuSectorScanResponse {
    industry: string
    error?: string
    top_n: number
    asof?: string | null
    fwd_days?: number
    simulate?: boolean
    count: number
    members?: number
    rows: XuSectorRow[]
    stats: Record<string, number>
    first_tier: XuSectorRow[]
    second_tier: XuSectorRow[]
    updated?: string
    detail?: string
}

export interface XuSectorCurveResponse {
    industry: string
    members?: number
    breadth?: number | null
    pct5?: number | null
    pct20?: number | null
    asof?: string
    close?: number
    verdict?: string
    bottom_status?: string
    bottom_label?: string
    top_status?: string
    position?: string
    trend_text?: string
    td_text?: string
    advice?: string
    level?: string
    fail_line?: number | null
    correction_line?: number | null
    ref?: XuRefSegment | null
    floor?: XuRefSegment | null
    curve: Array<{ date: string; close: number | null; ma20: number | null; ma60: number | null }>
    error?: string
    detail?: string
}

export interface XuStockResponse {
    volume_ratio?: number | null
    bars?: number
    code: string
    name?: string
    asof?: string
    close?: number
    pct?: number | null
    dif?: number
    dea?: number
    bar?: number
    bar_color?: string
    dif_sig2?: number | null
    ma?: Record<string, number | null>
    bull?: boolean
    above20?: boolean
    above60?: boolean
    vol_ratio_5_20?: number | null
    bottom?: XuStruct
    top?: XuStruct
    bottom_status?: string
    bottom_label?: string
    top_status?: string
    level?: string
    fail_line?: number | null
    fail_line2?: number | null
    correction_line?: number | null
    td_bottom?: number
    td_top?: number
    td_text?: string
    last_low?: { date: string; low: number } | null
    last_high?: { date: string; high: number } | null
    rebound_box?: { high: number; low: number; high_date: string; low_date: string; p25: number; p50: number; p75: number } | null
    channel?: XuChannel
    trend_state?: string
    trend_text?: string
    short_state?: string
    long_state?: string
    position?: string
    structure_path?: string
    trend_path?: string
    active_path?: string
    advice?: string
    verdict?: string
    industry?: string | null
    realtime?: { price: number; pct: number; name: string; time: string }
    index?: Array<{ date: string; close: number }>
    fwd_text?: string
    fwd_detail?: string
    sim?: XuSimulation | null
    sim_text?: string
    sim_detail?: string
    error?: string
}

export interface XuScanRow extends XuSectorRow {
    industry?: string
}

export interface XuScanResponse {
    asof?: string
    stale?: string[]
    industries: string[]
    top_n: number
    count: number
    rows: XuScanRow[]
    stats: Record<string, number>
    summary: Array<{ industry: string; total: number; s100: number; s70: number; dunhua: number; lead: string }>
    first_tier: XuScanRow[]
    second_tier: XuScanRow[]
    updated?: string
}

export interface XuStockFavoritesSnapshot {
    favorites?: Array<{ code: string; name: string; industry?: string }>
    items: Record<string, { asof?: string; bottom_status?: string; position?: string; td_text?: string }>
    quotes?: Record<string, { price: number; pct: number; time: string }>
    quote_source?: string
    updated?: string
}

export interface XuSectorsOverviewResponse {
    count: number
    top_n?: number
    updated?: string
    date?: string
    rows: Array<{
        industry: string
        close?: number
        pct5?: number | null
        pct20?: number | null
        pct30?: number | null
        pct60?: number | null
        pct90?: number | null
        pct120?: number | null
        breadth?: number | null
        members?: number
        selected?: number
        mktcap?: number
        bottom_status?: string
        bottom_label?: string
        top_status?: string
        position?: string
        trend_text?: string
        td_text?: string
        advice?: string
        verdict?: string
        asof?: string
        error?: string
    }>
}

export interface XuSectorsLiveResponse {
    date?: string
    updated?: string
    source?: string
    rows: Array<{ industry: string; pct?: number | null; count?: number }>
    error?: string
}

export interface XuEmIndustryStock {
    code: string
    name: string
    mktcap: number
    volume: number
    amount_wan: number
    turnover: number
    price: number
    pct: number
    rank_cap: number
    rank_vol: number
    reason: string
    held?: boolean
}

export interface XuStockIndicator {
    asof?: string
    close?: number
    pct?: number
    pct30?: number | null
    pct60?: number | null
    pct120?: number | null
    dif?: number
    dea?: number
    bar?: number
    bar_color?: string
    vol_ratio_5_20?: number
    above20?: boolean
    above60?: boolean
    bull?: boolean
    bottom_status?: string
    bottom_label?: string
    top_status?: string
    level?: string | null
    fail_line?: number | null
    correction_line?: number | null
    td_text?: string
    trend_state?: string
    trend_text?: string
    position?: string
    short_state?: string
    long_state?: string
    structure_path?: string
    trend_path?: string
    active_path?: string
    advice?: string
    verdict?: string
}

export interface XuEmIndustryHolding {
    code: string
    name: string
    market: string
    in_screen: boolean
    held?: boolean
    mktcap?: number
    volume?: number
    amount_wan?: number
    turnover?: number
    price?: number
    pct?: number
    rank_cap?: number
    rank_vol?: number
    reason?: string
    indicator?: XuStockIndicator | null
}

export interface XuLimitUpHolding extends XuEmIndustryHolding {
    limit_up: {
        price?: number | null
        pct?: number | null
        limit_days?: number | null
        first_seal?: string | null
        last_seal?: string | null
        seal_fund?: number | null
        break_times?: number | null
    }
}

export interface XuVolumeStreakHolding extends XuEmIndustryHolding {
    daily_volume_ranks: { date: string; volume: number; rank: number; rank_max: number }[]
}

export interface XuEmIndustryStocksResponse {
    industry: string
    members?: number
    count?: number
    stocks: XuEmIndustryStock[]
    holdings?: XuEmIndustryHolding[]
    holdings_count?: number
    main_board_count?: number
    limit_up?: {
        date?: string | null
        updated?: string | null
        items: XuLimitUpHolding[]
        error?: string
    }
    volume_streak?: {
        dates: string[]
        items: XuVolumeStreakHolding[]
        coverage: { date: string; available: number; missing: number }[]
        warning?: string
        error?: string
    }
    leaders?: {
        cap?: XuEmIndustryStock | null
        volume?: XuEmIndustryStock | null
        cap_list?: XuEmIndustryHolding[]
        volume_list?: XuEmIndustryHolding[]
    }
    date?: string
    updated?: string
    error?: string
}

export interface XuVolumePoolStock {
    code: string
    name: string
    market: string
    volume: number
    rank_vol: number
    rank_cap: number
    mktcap: number
    amount_wan: number
    turnover: number
    price: number
    pct: number
}

export interface XuVolumePoolIndustryResponse {
    industry: string
    date?: string
    updated?: string
    members?: number
    count?: number
    stocks: XuVolumePoolStock[]
    llm?: { ok?: boolean; model?: string; summary?: string; updated?: string; error?: string }
    error?: string
}

export interface XuRotationIndustry {
    industry: string
    members: number
    mktcap: number
    period_return: number
    return_5d?: number | null
    rank_start?: number | null
    rank_end?: number | null
    rank_change?: number | null
    cum: Array<number | null>
    daily: Array<number | null>
    rank_cum: Array<number | null>
    rank_5d: Array<number | null>
}

export interface XuSectorRotationResponse {
    date?: string
    updated?: string
    start?: string
    end?: string
    days?: number
    count?: number
    dates: string[]
    industries: XuRotationIndustry[]
    error?: string
}

export interface XuCurvesResponse {
    curves: Array<{
        industry: string
        points: Array<{ date: string; value: number }>
        pct20?: number | null
        bottom_status?: string
    }>
    count: number
    top_n: number
}

export interface XuStockFundamentals {
    code: string
    report_date?: string | null
    gross_margin?: number | null
    net_margin?: number | null
    roe?: number | null
    ocf_to_profit?: number | null
    revenue?: number | null
    net_profit?: number | null
    balance?: {
        report_date?: string
        accounts_receivable?: number | null
        accounts_receivable_yoy?: number | null
        contract_liabilities?: number | null
        contract_liabilities_yoy?: number | null
    }
    cash_flow?: {
        report_date?: string
        ocf?: number | null
        capex?: number | null
        free_cash_flow?: number | null
        financing_cf?: number | null
        equity_raised?: number | null
        borrowings?: number | null
        dividend_interest_paid?: number | null
    }
    dividends?: { latest_date?: string | null; latest_cash_per_10?: number | null; latest_progress?: string | null }
    repurchase?: { count?: number; completed_amount?: number; latest_date?: string | null; latest_progress?: string | null }
    notes?: string[]
    updated?: string
    error?: string
}

export interface XuPortfolioItem extends XuStockResponse {
    industry?: string | null
    fwd_text?: string
    fwd_detail?: string
    sim_text?: string
    sim_detail?: string
}

export interface XuPortfolioResponse {
    count: number
    unresolved: string[]
    items: XuPortfolioItem[]
    asof?: string | null
    fwd_days?: number
    simulate?: boolean
    updated?: string
}

export interface XuDigestResponse {
    date: string
    scanned: number
    trend: number
    dunhua: number
    struct: number
    report_id?: string | null
    decision?: string
    detail?: string
}

export interface XuDigestStatsResponse {
    dates: string[]
    industries: string[]
    stats: Record<string, Record<string, { total: number; dunhua: number; trend: number; struct: number }>>
}

// ── 宏观数据看板（/v1/macro/*）────────────────────────────────
export interface MacroSparkPoint {
    d: string
    v: number
}

export interface MacroOverseasItem {
    key: string
    name: string
    symbol: string
    unit?: string
    value: number | null
    prev?: number | null
    pct?: number | null
    date?: string | null
    spark?: MacroSparkPoint[]
    note?: string
    stale?: boolean
    extra?: { implied_rate?: number | null }
}

export interface MacroOverseasResponse {
    updated: string
    items: MacroOverseasItem[]
    errors?: string[]
}

export interface MacroIndexQuote {
    code: string
    name: string
    price: number | null
    pct: number | null
    amount: number | null
}

export interface MacroBreadth {
    date: string
    up: number
    down: number
    flat: number
    total: number
    limit_up: number | null
    limit_up_lianban: number | null
    limit_down: number | null
}

export interface MacroCnMarketResponse {
    updated: string
    indices: MacroIndexQuote[]
    turnover: { sh: number | null; sz: number | null; total: number | null }
    breadth: MacroBreadth | null
    breadth_error?: string | null
    trend?: { code: string; name: string; points: MacroSparkPoint[] } | null
}

export interface MacroSeat {
    name: string
    long: number
    long_chg: number
    short: number
    short_chg: number
}

export interface MacroFutureVariety {
    code: string
    name: string
    contract: string
    long: number
    short: number
    net_short: number
    long_chg: number
    short_chg: number
    net_short_chg: number
    seats: MacroSeat[]
}

export interface MacroBasisItem {
    code: string
    name: string
    date: string
    futures: number
    spot: number
    basis: number
    basis_rate: number
}

export interface MacroFuturesResponse {
    updated: string
    positions: { date: string; varieties: MacroFutureVariety[] } | null
    positions_error?: string
    basis: { updated: string; items: MacroBasisItem[]; history: Record<string, MacroSparkPoint[]> } | null
    basis_error?: string
}

export interface MacroMarginData {
    date: string
    sse_balance: number | null
    sse_buy: number | null
    szse: { date: string; balance: number | null; total: number | null } | null
    total_balance: number | null
    history: { d: string; balance: number; buy: number }[]
}

export interface MacroEtfItem {
    code: string
    name: string
    price: number | null
    pct: number | null
    shares: number | null
    chg: number | null
    chg_days: number | null
    chg5: number | null
    chg20: number | null
    amount: number | null
    discount: number | null
}

export interface MacroNorthboundItem {
    board: string
    dir: string
    net_buy: number | null
    up: number | null
    down: number | null
    flat: number | null
    index: string
    index_pct: number | null
}

export interface MacroFundsResponse {
    updated: string
    margin: MacroMarginData | null
    margin_error?: string
    etf: { date: string; updated: string; items: MacroEtfItem[]; history_days: number } | null
    etf_error?: string
    northbound: { updated: string; summary: MacroNorthboundItem[] | null; hist: MacroSparkPoint[] | null; note?: string } | null
    northbound_error?: string
}

export interface MacroIvItem {
    key: string
    name: string
    value: number | null
    prev: number | null
    pct: number | null
    date: string | null
    spark: MacroSparkPoint[]
}

export interface MacroPcrItem {
    name: string
    call_vol: number | null
    put_vol: number | null
    vol_pcr: number | null
    call_oi: number | null
    put_oi: number | null
    oi_pcr: number | null
}

export interface MacroOptionsResponse {
    updated: string
    iv: { updated: string; items: MacroIvItem[]; errors?: string[] } | null
    iv_error?: string
    pcr: { updated: string; items: MacroPcrItem[]; errors?: string[] } | null
    pcr_error?: string
}

export interface MacroRateItem {
    key: string
    name: string
    value: number | null
    prev: number | null
    chg: number | null
}

export interface MacroRatesResponse {
    updated: string
    date: string
    items: MacroRateItem[]
    history: { d: string; fr007: number | null; fdr007: number | null }[]
    note?: string | null
}

export interface MacroMonthlyResponse {
    updated: string
    shrzgm: { month: string; value: number | null }[] | null
    shrzgm_error?: string
    money: { months: string[]; m1: (number | null)[]; m2: (number | null)[] } | null
    money_error?: string
}

export interface MacroFlowItem {
    name: string
    pct: number | null
    net: number | null
    inflow: number | null
    outflow: number | null
    count: number | null
    leader: string
    leader_pct: number | null
}

export interface MacroFlowsResponse {
    updated: string
    items: MacroFlowItem[]
}

export interface MacroRepurchaseRow {
    code: string
    name: string
    amount: number | null
    progress: string
    date: string | null
}

export interface MacroGgcgRow {
    code: string
    name: string
    holder: string
    dir: string
    shares: number | null
    ratio: number | null
    date: string | null
}

export interface MacroHoldersResponse {
    updated: string
    repurchase: { count: number; amount: number; rows: MacroRepurchaseRow[] } | null
    repurchase_error?: string
    ggcg: { count: number; increase: number; decrease: number; rows: MacroGgcgRow[] } | null
    ggcg_error?: string
    ggcg_hint?: string
}

export interface MacroValuationItem {
    code: string
    name: string
    date: string | null
    pe1: number | null
    pe2: number | null
    dy1: number | null
    dy2: number | null
}

export interface MacroValuationResponse {
    updated: string
    items: MacroValuationItem[]
    errors?: string[]
    hist?: MacroSparkPoint[] | null
}


// ── 每日涨停统计 ──────────────────────────────────────────────
export interface LimitUpStock {
    code: string
    name: string
    board: string
    tradable: boolean
    price: number
    pct: number
    amount?: number
    float_cap?: number
    turnover: number
    limit_days?: number
    first_seal?: string
    last_seal?: string
    seal_fund?: number
    break_times?: number
    industry: string
    zt_stat?: string
    limit_price?: number
    amplitude?: number
    speed?: number
    pe?: number | string | null
    board_amount?: number | null
    dt_days?: number
    open_times?: number
    y_first_seal?: string
    y_limit_days?: number
}

export interface LimitUpHistoryItem {
    date: string
    updated?: string
    zt_count: number
    zt_tradable_count: number
    zb_count: number
    dt_count: number
    break_rate: number
    max_height: number
    promotion_rate: number
    yzt_avg_pct: number
}

export interface LimitUpStats {
    zt_count: number
    zt_tradable_count: number
    zb_count: number
    dt_count: number
    break_rate: number
    max_height: number
    ladder: Record<string, number>
    ladder_detail: Record<string, string[]>
    yzt_count: number
    promoted_count: number
    promotion_rate: number
    yzt_avg_pct: number
    yzt_up_count: number
    industry_dist: Array<{ industry: string; count: number; seal_fund: number; stocks: string[] }>
}

export interface LimitUpOverviewResponse {
    date: string
    updated: string
    source?: string
    stats: LimitUpStats
    zt_pool: LimitUpStock[]
    zb_pool: LimitUpStock[]
    dt_pool: LimitUpStock[]
    yzt_pool: LimitUpStock[]
    history: LimitUpHistoryItem[]
    dates: string[]
    error?: string
}

export interface LimitUpIndicatorsResponse {
    date: string
    updated: string
    items: Record<string, XuStockIndicator | null>
    missing: string[]
}

export interface LimitUpIndustrySummary {
    industry: string
    count: number
    stocks: string[]
}

export interface LimitUpRangeDay {
    date: string
    updated?: string
    zt_count: number
    dt_count: number
    zt_pool: LimitUpStock[]
    dt_pool: LimitUpStock[]
    zt_industries: LimitUpIndustrySummary[]
    dt_industries: LimitUpIndustrySummary[]
    max_height?: number
}

export interface LimitUpRangeResponse {
    start: string
    end: string
    days: LimitUpRangeDay[]
    dates: string[]
    count: number
    error?: string
}


export interface LimitUpKlineCandle {
    date: string
    open: number
    high: number
    low: number
    close: number
    volume: number
}

export interface LimitUpKlineResponse {
    code: string
    days: number
    candles: LimitUpKlineCandle[]
}
