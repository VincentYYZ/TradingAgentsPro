const test = require("node:test");
const assert = require("node:assert/strict");
const { buildRows } = require("../scripts/factor_dashboard_assets/chart_rows.js");

const historical = () => [{
  date: "2026-11-06", actual: 100, nowcast: 99, forecast: 98,
  nowcast_curve: 110, nowcast_return: Math.log(1.1),
  forecast_curve: 120, forecast_return: Math.log(1.2),
}];
const live = () => ({
  refresh_ok: true, quote_time: "2026-11-09T14:00:00+08:00", actual_price: 101,
  nowcast: { price: 102, log_return: Math.log(1.02) },
  forecast: { price: 103, log_return: Math.log(1.03), basis_date: "2026-11-06" },
});
const closeTo = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-9);

test("a new live day matches the cards and updates on each refresh", () => {
  const history = historical(), before = structuredClone(history), quote = live();
  let rows = buildRows(history, quote, 60);
  assert.equal(rows.length, 2);
  assert.equal(rows[1].actual, quote.actual_price);
  assert.equal(rows[1].nowcast, quote.nowcast.price);
  assert.equal(rows[1].forecast, quote.forecast.price);
  closeTo(rows[1].nowcast_curve, 112.2);
  quote.nowcast = { price: 104, log_return: Math.log(1.04) };
  quote.actual_price = 105;
  rows = buildRows(history, quote, 60);
  assert.equal(rows[1].nowcast, 104);
  assert.equal(rows[1].actual, 105);
  closeTo(rows[1].nowcast_curve, 114.4);
  assert.deepEqual(history, before);
});

test("same-day historical point recomputes cumulative curves instead of compounding twice", () => {
  const quote = live();
  quote.quote_time = "2026-11-06T15:00:00+08:00";
  quote.forecast.basis_date = "2026-11-05";
  const row = buildRows(historical(), quote, 60)[0];
  assert.equal(row.nowcast, 102);
  closeTo(row.nowcast_curve, 102);
  closeTo(row.forecast_curve, 103);
});

test("closed-day future forecast is separate from the live card and historic prediction", () => {
  const quote = live();
  quote.quote_time = "2026-11-06T15:00:00+08:00";
  const rows = buildRows(historical(), quote, 60);
  assert.equal(rows[0].forecast, 98);
  assert.equal(rows[1].future, true);
  assert.equal(rows[1].forecast, quote.forecast.price);
  closeTo(rows[1].forecast_curve, 123.6);
});

test("missing estimates and invalid refresh never fabricate a live curve", () => {
  const quote = live();
  quote.nowcast = null;
  let rows = buildRows(historical(), quote, 60);
  assert.equal(rows[1].nowcast, null);
  assert.equal(rows[1].nowcast_curve, null);
  quote.refresh_ok = false;
  rows = buildRows(historical(), quote, 60);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].live, undefined);
  assert.equal(rows[0].nowcast, 99);
});

test("missing cumulative bases remain missing, never zero", () => {
  const history = historical(), quote = live();
  history[0].nowcast_curve = null;
  quote.forecast.basis_date = "2026-11-09";
  let rows = buildRows(history, quote, 60);
  assert.equal(rows[1].nowcast_curve, null);
  assert.equal(rows[2].forecast_curve, null);
  quote.quote_time = "2026-11-06T15:00:00+08:00";
  history[0].nowcast_return = null;
  rows = buildRows(history, quote, 60);
  assert.equal(rows[0].nowcast_curve, null);
});

test("older quotes cannot overwrite newer history; range excludes future point", () => {
  const quote = live();
  quote.quote_time = "2026-11-05T15:00:00+08:00";
  quote.forecast = null;
  assert.equal(buildRows(historical(), quote, 60)[0].live, undefined);
  quote.quote_time = "2026-11-06T15:00:00+08:00";
  quote.forecast = live().forecast;
  const rows = buildRows(historical(), quote, 1);
  assert.equal(rows.length, 2);
  assert.equal(rows[0].live, true);
  assert.equal(rows[1].future, true);
});
