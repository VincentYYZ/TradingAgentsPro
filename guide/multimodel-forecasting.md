# Multi-Model A-Share Forecasting Baseline

This is an optional research module. It does not replace the existing factor
dashboard, modify its database, start a server, place orders or fine-tune any
foundation model.

## Scope

- Daily bars, 256 exchange-session context, five-session log-return target:
  `log(close[t+5] / close[t])`.
- Kronos-base and its official tokenizer: zero-shot OHLCV/amount paths.
- Chronos-2: univariate zero-shot close forecasts and 10/50/90% endpoint
  log-return quantiles. No unknown future covariates are supplied.
- LightGBM: independently trained supervised return regression. Features do not
  include foundation-model outputs.
- Fixed-weight log-return ensemble, either equal weights or inverse validation
  MSE. Zero return, pooled historical mean and Ridge are comparison baselines.
- Chronological rolling validation and prequential test evaluation.
- EXAONE Finance, stacking, probability calibration and dashboard integration are
  deliberately deferred.

`model/EXAONE-4.0-1.2B` is a generic LLM, **not** the requested financial
forecaster. It is never used as a substitute. The expected financial checkpoint
is `LG-AI-Research/EXAONE-Forecast-for-Finance-1.0`; its official implementation
and license must be checked before integrating it. No financial EXAONE model is
downloaded by this baseline.

## Environment

Use a separate environment so forecasting dependencies cannot break the live API:

```bash
uv venv --python 3.11 .venv-forecast
uv pip install --python .venv-forecast/bin/python torch==2.6.0 \
  --index-url https://download.pytorch.org/whl/cu124
uv pip install --python .venv-forecast/bin/python -r requirements-forecast.lock
git clone --depth 1 https://github.com/shiyu-coder/Kronos.git model/Kronos-runtime

.venv-forecast/bin/python -m tradingagents.forecasting status \
  --kronos-source model/Kronos-runtime
```

The install/clone commands access the network; do not repeat them over an existing
environment or checkout without reviewing local changes. Inference loads only
local checkpoints and disables Hugging Face network access. Kronos source is
local Python code: review and pin its revision before using another checkout.
The adapter handles upstream's absolute `model.module` import without confusing
the source package with the local weights directory.

`requirements-forecast.lock` pins the resolved runtime; `requirements-forecast.txt`
is its input specification. The installed CUDA build is separately recorded in
`model/baseline-environment.freeze.txt`. Local weights are verified against the
public Hugging Face LFS SHA256 values in `model/baseline-checksums.json`.

Model files remain in:

```text
model/Kronos-base/
model/Kronos-Tokenizer-base/
model/chronos-2/
model/Kronos-runtime/             # official code, not model weights
```

## Data Snapshot

The collector is a separate, explicitly networked command:

```bash
.venv-forecast/bin/python -m tradingagents.forecasting.collect \
  --start 2020-11-01 --end 2026-11-06 --calendar-end 2026-11-20 \
  --output data_cache_forecasting/20261109_baseline
```

Default stocks: `sh603019`, `sh688041`, `sh688256`. Default index factors:
`sh000300`, `sh000688`. Baostock supplies adjusted OHLCV, actual turnover amount
and turnover rate. Tencent supplies index-only close data if Baostock lacks
STAR 50. The collector does not invent turnover amount as `close * volume`.

Each new, immutable directory contains:

- `bars.csv`: `date,symbol,open,high,low,close,volume,amount,turnover`.
- `calendar.csv`: actual exchange sessions, including forecast dates.
- `factors.csv`: adjusted close panel for related stocks and indices.
- `history.sqlite`: separate research database, with `(symbol,date)` bar primary
  key, date index, sessions, factor closes and metadata.
- `raw/`, `provider_calendar.csv`, `manifest.json`: raw responses, calendar,
  source methods, units, adjustment flags, collection time and CSV SHA256 hashes.

Prices are consistently `qfq`; volume is shares, amount is CNY, turnover is
percentage points. Missing/suspended sessions are gaps, never forward-filled.
Listing history is not fabricated: a newer IPO can have less than five years.
Other datasets must explicitly declare `--adjustment qfq|hfq` and
`--volume-unit shares|lots`. Do not label unadjusted data as adjusted.

Check any local CSV snapshot without model dependencies or network access:

```bash
.venv/bin/python -m tradingagents.forecasting inspect \
  --bars data_cache_forecasting/20261109_baseline/bars.csv \
  --calendar data_cache_forecasting/20261109_baseline/calendar.csv \
  --factors data_cache_forecasting/20261109_baseline/factors.csv \
  --adjustment qfq --volume-unit shares
```

The old close-only factor cache cannot supply Kronos bars. The old unadjusted
OHLCV cache cannot silently be combined with adjusted closes or synthetic amounts.

## Backtest

Run from the project root. Choose new output directories for every experiment:

```bash
.venv-forecast/bin/python -m tradingagents.forecasting backtest \
  --bars data_cache_forecasting/20261109_baseline/bars.csv \
  --calendar data_cache_forecasting/20261109_baseline/calendar.csv \
  --factors data_cache_forecasting/20261109_baseline/factors.csv \
  --adjustment qfq --volume-unit shares \
  --symbols sh603019 sh688041 sh688256 \
  --kronos-source model/Kronos-runtime --device cuda:0 \
  --validation-start 2026-08-03 --test-start 2026-10-08 \
  --output reports/forecasting/three_model_v1
```

`--weight-mode inverse_mse` selects weights using validation predictions only;
the default is equal weights. `--weights '{"kronos":1,"chronos":1,"lightgbm":1}'`
supplies externally frozen weights. Missing members are errors, not silent
renormalization to whatever models happened to run.

At each refit, training labels must end **strictly before** the refit origin.
Validation labels that touch/cross the test boundary are removed. Features,
imputation and Ridge scaling use past data only. The first available context is
256 real sessions, not 256 nonmissing bars spanning an unknown interval.

Supervised models refit every 20 prediction-origin dates by default, pooling the
selected stocks. Previously observed test labels may enter later causal refits;
weights and hyperparameters never change based on test scores. This is a
prequential protocol, not a single static model frozen before the entire test.

Outputs:

- `predictions.jsonl/csv`: symbol, origin, target session, horizon, model/checkpoint
  version, supervised label cutoff, anchor, log return, price, paths, quantiles and
  quality warnings.
- `features.csv`, `labels.csv`: feature/target audit tables.
- `summary.json`, `summary.md`: config, input hashes, packages, weights,
  validation/test metrics and limitations.
- `execution_scenario.csv`: nonoverlapping long/cash trades per symbol, entering
  at the next session's open and exiting at the target session's close, with
  10 bps per-side costs by default.

The execution scenario is not a production backtester: it omits limits, liquidity,
slippage, taxes and delistings. Adjusted-price units need corporate-action
accounting before being treated as executable raw-price P&L. No same-close
execution is assumed.

## Latest Prediction

Use a refreshed immutable data snapshot and a calendar that includes the next five
actual sessions. The command never guesses holiday dates:

```bash
.venv-forecast/bin/python -m tradingagents.forecasting predict \
  --bars data_cache_forecasting/20261109_baseline/bars.csv \
  --calendar data_cache_forecasting/20261109_baseline/calendar.csv \
  --factors data_cache_forecasting/20261109_baseline/factors.csv \
  --adjustment qfq --volume-unit shares \
  --symbols sh603019 sh688041 sh688256 \
  --kronos-source model/Kronos-runtime --device cuda:0 \
  --output reports/forecasting/latest_v1
```

Predictions are issued after the completed session. The default excludes today's
bar before 15:10 Asia/Shanghai. All selected stocks must share an origin; stale
symbols and incomplete context are errors.

## Interpretation And Next Phases

RMSE/MAE use decimal log returns. IC/RankIC are **cross-sectional per origin**,
not time-series price correlations; fewer than three stocks or constant
predictions produce null IC. Three stocks are sufficient to exercise the metric,
not to establish reliable ranking ability.

Chronos intervals are endpoint price quantiles transformed monotonically into
endpoint log-return quantiles. They are not maximum-drawdown bands. Averaging
point predictions does not produce calibrated ensemble quantiles or an up
probability; those fields are intentionally absent/null.

Foundation-model training-data cutoffs are not verified. Historical zero-shot
scores cannot prove that the underlying market data were unseen in pretraining.
A current adjusted snapshot also is not a point-in-time corporate-action
database. Stock selection introduces survivorship/selection bias. Existing
historical dates have already been examined in this project: reserve **new
future data** for a genuinely untouched evaluation.

After the baseline: expand the universe; add a point-in-time adjustment store;
generate strictly out-of-fold foundation-model features for stacking; verify and
compare EXAONE Finance; calibrate probabilities on validation-only data; finally
expose stored results through FastAPI and the existing dashboard.

## Verified Local Run (2026-11-09)

The baseline is installed in `.venv-forecast` (Python 3.11, PyTorch 2.6.0+cu124,
Chronos 2.3.2, LightGBM 4.7.0). The API's original `.venv` is unchanged.
Official Kronos source revision: `67b630e67f6a18c9e9be918d9b4337c960db1e9a`.

Snapshot: `data_cache_forecasting/20261109_baseline/`, 3,923 observed stock bars
and 35 causal features. Individual stock history starts no earlier than listing.
SQLite integrity check passes. All three pretrained weight SHA256 values match
their public Hugging Face LFS identifiers.

Real inference on GPU 0 produced 21 prediction records (three stocks, three
models, three reference baselines and the ensemble) for origin 2026-11-06 and
target session 2026-11-13:
`reports/forecasting/latest_20261106_v2/`.

The equal-weight rolling run is in
`reports/forecasting/three_model_20261109_v2/`: 1,134 records, 111 validation
stock/origin pairs and 51 test pairs per model. Validation origins cover
2026-08-03 through 2026-09-22 after endpoint purging; test origins cover
2026-10-08 through 2026-10-30.

| Model | Test Log-Return RMSE |
| --- | ---: |
| Zero return | 0.077849 |
| Ridge | 0.081207 |
| LightGBM | 0.082432 |
| Chronos-2 | 0.084029 |
| Three-model equal ensemble | 0.104604 |
| Kronos-base | 0.181545 |

These rounded numbers are preliminary diagnostics, not evidence of alpha.
The ensemble does **not** beat the zero-return baseline in this small test.
Do not retune repeatedly against this same test period. The latest predictions
are research outputs, not trading recommendations.

The run also identified three inconsistent raw Kronos candles out of 810
generated bars (for example, a predicted low above the predicted open). Version
2 preserves these values and adds per-candle `is_valid_ohlcv` / `issues` and
per-forecast `warnings`. It does not silently clamp or repair them. Endpoint
return comparisons use predicted closes; generated OHLCV is not an executable
price path.

## Historical Node Replay

Open `/forecast` and select the historical replay tab. Select an experiment,
stock and saved forecast origin using the calendar or saved-node selector;
the previous/next buttons navigate recorded origins. A date without a saved
prediction produces an explicit empty-state error, not a forecast fitted today.

The chart overlays the saved forecast with realized closes for exactly the
next five exchange sessions. Kronos and Chronos have daily paths; LightGBM,
fusion and other endpoint-only models remain dots at the target session.
The range selector can also show the preceding 20 or 59 exchange sessions.
Missing or suspended observations remain gaps, including missing targets.

The table reports terminal price error, absolute percentage error, and daily
price-path RMSE/MAE where a daily path exists. Daily errors exclude the common
anchor and missing realized prices. These are price diagnostics, not an equity
curve or an executable trading backtest. Node switching does not retrain models
or change the recorded ensemble weights.

Authenticated read-only endpoint:
`GET /v1/forecasting/replay?experiment=three_model_20261109_v2&symbol=sh603019&origin=2026-10-30`

Replay verifies the bars/calendar SHA256, anchor, exchange-session horizon,
daily path alignment and saved labels. A supervised label cutoff at or after
the origin is rejected. Upstream pretraining cutoffs and point-in-time
adjustment limitations still apply. Exporting a node includes its saved
predictions, verified realized bars and computed errors as JSON.

## Tests

Offline regression tests do not pretend to run real foundation models:

```bash
.venv/bin/python -m pytest tests/test_forecasting.py tests/test_forecast_dashboard.py \
  tests/test_factor_search.py tests/test_factor_live.py \
  tests/test_factor_search_service.py -q
```
