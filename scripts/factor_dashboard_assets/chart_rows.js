/* Build daily chart rows without changing the historical snapshot. */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.factorChartRows = factory();
})(globalThis, function () {
  "use strict";

  function extendCurve(base, logReturn) {
    return Number.isFinite(base) && Number.isFinite(logReturn)
      ? base * Math.exp(logReturn) : null;
  }

  function buildRows(history, live, count) {
    const data = history.map(row => ({ ...row }));
    if (!data.length) return data;
    const quoteDay = live.quote_time?.slice(0, 10);
    if (quoteDay && live.refresh_ok && Number.isFinite(live.actual_price)
        && quoteDay >= data.at(-1).date) {
      const last = data.at(-1), sameDate = quoteDay === last.date;
      const item = sameDate ? last : { date: quoteDay };
      const base = mode => {
        const previousReturn = last[`${mode}_return`];
        return sameDate
          ? (Number.isFinite(previousReturn) ? extendCurve(last[`${mode}_curve`], -previousReturn) : null)
          : last[`${mode}_curve`];
      };
      item.actual = live.actual_price;
      item.nowcast = live.nowcast?.price ?? null;
      item.nowcast_curve = live.nowcast ? extendCurve(base("nowcast"), live.nowcast.log_return) : null;
      if (live.forecast && live.forecast.basis_date < quoteDay) {
        item.forecast = live.forecast.price;
        item.forecast_curve = extendCurve(base("forecast"), live.forecast.log_return);
      } else if (!sameDate) {
        item.forecast = item.forecast_curve = null;
      }
      item.live = true;
      item.quote_time = live.quote_time;
      if (!sameDate) data.push(item);
    }
    const sliced = count ? data.slice(-count) : data;
    const last = sliced.at(-1);
    if (live.refresh_ok && live.forecast && live.forecast.basis_date === last.date) {
      sliced.push({ date: "下一交易日", future: true, actual: null, nowcast: null,
        forecast: live.forecast.price,
        forecast_curve: extendCurve(last.forecast_curve, live.forecast.log_return) });
    }
    return sliced;
  }

  return { buildRows };
});
