export interface ForecastMetrics {
    n: number
    rmse_log_return: number
    mae_log_return: number
    direction_accuracy: number | null
    direction_coverage: number
    ic: number | null
    rank_ic: number | null
    ic_dates: number
    interval_coverage_80: number | null
    interval_width_log_return: number | null
    quantile_pinball_loss: number | null
}

export interface ForecastRecord {
    symbol: string
    origin: string
    target_date: string
    horizon: number
    model: string
    model_version: string
    train_cutoff: string | null
    anchor_close: number
    predicted_return: number
    predicted_price: number
    price_path?: number[]
    quantiles: Record<string, number>
    ohlcv_path?: Array<{
        date: string
        open: number
        high: number
        low: number
        close: number
        volume: number
        amount: number
        is_valid_ohlcv: boolean
        issues: string[]
    }>
    warnings: string[]
    up_probability: number | null
    actual_return?: number
    split?: string
}

export interface ForecastExperiment {
    id: string
    created_at: string
    kind: 'backtest' | 'prediction'
    models: string[]
    symbols: string[]
    context: number
    horizon: number
}

export interface ForecastSymbol {
    symbol: string
    name: string
    observed_bars: number
    first: string
    last: string
}

export interface ForecastSummary {
    created_at: string
    config: {
        models: string[]
        symbols: string[]
        refit_every: number
        min_train: number
        cost_bps_per_side: number
    }
    dataset: {
        context: number
        horizon: number
        feature_count: number
        feature_rows: number
        labeled_rows: number
        symbols: Record<string, Omit<ForecastSymbol, 'symbol' | 'name'>>
    }
    audit: {
        bars: { path: string; sha256: string; bytes: number }
        calendar: { path: string; sha256: string; bytes: number }
        factors?: { path: string; sha256: string; bytes: number }
        as_of: string
        adjustment: string
        input_volume_unit: string
        amount_unit: string
    }
    packages: Record<string, string | null>
    device: string
    weights: Record<string, number>
    weight_mode: string
    predictions_with_quality_warnings?: Record<string, number>
    metrics: Record<string, Record<string, ForecastMetrics>>
    execution_scenario: Record<string, {
        trades: number
        net_total_return: number
        max_drawdown: number
    }>
    validation_start: string
    test_start: string
    limitations: string[]
}

export interface ForecastDashboard {
    experiment: ForecastExperiment
    summary: ForecastSummary
    symbols: ForecastSymbol[]
    selected_symbol: string
    split: 'validation' | 'test'
    latest: {
        experiment_id: string
        origin: string
        target_date: string
        future_sessions: string[]
        records: ForecastRecord[]
    } | null
    history: Array<{
        date: string
        close: number | null
        open: number | null
        high: number | null
        low: number | null
        volume: number | null
        amount: number | null
    }>
    backtest: {
        records: ForecastRecord[]
        origin_count: number
        first_origin: string | null
        last_origin: string | null
    }
    feature_names: string[]
    warnings: string[]
    mode: 'read_only_artifacts'
}

export interface ReplayMetric {
    model: string
    predicted_price: number
    actual_price: number | null
    predicted_return: number
    actual_return: number | null
    price_error: number | null
    absolute_percentage_error: number | null
    path_points: number
    path_rmse: number | null
    path_mae: number | null
}

export interface HistoricalReplay {
    experiment_id: string
    symbol: string
    nodes: Array<{ origin: string; target_date: string; split: string }>
    origin: string
    target_date: string
    split: string
    horizon: number
    context: number
    anchor_close: number
    records: ForecastRecord[]
    history: ForecastDashboard['history']
    future: ForecastDashboard['history']
    observed_future: number
    metrics: ReplayMetric[]
    mode: 'saved_historical_replay'
}
