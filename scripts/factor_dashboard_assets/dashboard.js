(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const fmt = (value, digits = 2) => Number.isFinite(value) ? value.toFixed(digits) : "—";
  const signed = value => Number.isFinite(value) ? `${value >= 0 ? "+" : ""}${value.toFixed(2)}%` : "—";
  const esc = value => String(value ?? "").replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[char]);
  const stamp = value => value ? value.slice(0, 19).replace("T", " ") : "尚未获取";
  const colors = { actual: "#172b42", nowcast: "#2563eb", forecast: "#be7b19" };
  const labels = { actual: "真实价格", nowcast: "同期估计", forecast: "提前一日预测" };
  const BUILTIN_TARGETS = new Set(["sh603019", "sz002594", "sz002475"]);
  let state = null, view = "price", busy = false, timer = null, chartRows = [], layout = null;
  let nextRefreshAt = null;
  const requestedTarget = new URLSearchParams(location.search).get("target") || "sh603019";
  const initialOption = [...$("target-select").options].find(option =>
    option.value === requestedTarget || option.value.slice(2) === requestedTarget);
  let selectedTarget = initialOption?.value || "sh603019", epoch = 0, controller = null;

  function renderCustomOptions(stocks) {
    const grp = $("custom-targets-group");
    if (!grp) return;
    grp.replaceChildren();
    if (!stocks || !stocks.length) {
      grp.hidden = true;
      return;
    }
    grp.hidden = false;
    stocks.forEach(item => {
      const opt = document.createElement("option");
      opt.value = item.target;
      opt.dataset.name = item.name;
      opt.dataset.custom = "1";
      opt.textContent = `${item.name} · ${item.target.slice(2)}`;
      grp.appendChild(opt);
    });
  }

  function beginRequest() {
    controller?.abort();
    controller = new AbortController();
    return ++epoch;
  }
  function endBusy() {
    busy = false;
    document.body.classList.remove("busy");
    $("refresh").disabled = $("sync").disabled = !state;
    $("refresh-label").textContent = "刷新最新行情";
  }

  function clearTimer() { if (timer) clearTimeout(timer); timer = null; }
  function schedule() {
    clearTimer();
    const seconds = Number($("auto-refresh").value);
    const status = $("auto-status");
    status.textContent = "";
    if (!seconds || busy) return;
    nextRefreshAt ??= Date.now() + seconds * 1000;
    if (document.hidden) {
      status.textContent = " · 页面不可见，自动刷新暂停";
      return;
    }
    const delay = Math.max(0, nextRefreshAt - Date.now());
    status.textContent = delay
      ? ` · 下次自动刷新 ${new Date(nextRefreshAt).toLocaleTimeString("zh-CN", { timeZone: "Asia/Shanghai" })}`
      : " · 即将自动刷新";
    timer = setTimeout(() => {
      if (document.hidden) return;
      if (state) refresh(false);
      else loadTarget(selectedTarget);
    }, delay);
  }
  function showError(message) {
    $("error").textContent = message;
    $("error").hidden = !message;
  }
  function priceCard(id, value) { $(id).textContent = fmt(value); }
  function display(data) {
    if (data.target?.target !== selectedTarget) throw new Error("返回数据与所选股票不一致，已拒绝显示。");
    state = data;
    const live = data.live, history = data.history;
    const last = history.points.at(-1);
    $("market").textContent = live.market_status;
    document.querySelector(".dot").classList.toggle("fresh",
      live.refresh_ok && live.market_status === "交易时段行情");
    $("quote-time").textContent = live.quote_time ? `行情 ${stamp(live.quote_time)}（北京时间）` : "尚未获取最新行情";
    priceCard("actual-price", live.actual_price ?? last.actual);
    $("actual-detail").textContent = live.quote_time
      ? `相对昨收 ${signed(live.actual_change_pct)}` : "已保存历史收盘价 · 非实时";
    $("actual-detail").className = `price-detail ${(live.actual_change_pct ?? 0) >= 0 ? "up" : "down"}`;
    $("actual-asof").textContent = live.quote_time ? `来源时间 ${stamp(live.quote_time)}` : `历史截至 ${history.end}；点击刷新获取最新报价。`;
    priceCard("nowcast-price", live.nowcast?.price);
    $("nowcast-detail").textContent = live.nowcast && live.actual_price
      ? `估计与真实价偏离 ${signed((live.nowcast.price / live.actual_price - 1) * 100)}`
      : "缺少有效实时输入，未计算同期估计";
    $("nowcast-asof").textContent = live.nowcast
      ? `昨收锚 ${fmt(live.nowcast.anchor)} · 训练截止 ${live.nowcast.train_end}。盘中为日线模型参考。`
      : "使用各因子当前涨跌计算；这不是提前预测。";
    priceCard("forecast-price", live.forecast?.price);
    const todayForecast = live.forecast && live.quote_time && live.forecast.basis_date < live.quote_time.slice(0, 10);
    $("forecast-title").textContent = todayForecast ? "本交易日收盘预测" : "下一交易日收盘预测";
    $("forecast-detail").textContent = live.forecast
      ? `相对基准收盘 ${signed((Math.exp(live.forecast.log_return) - 1) * 100)}`
      : "等待最近完整日线，不使用盘中数据训练";
    $("forecast-asof").textContent = live.forecast
      ? `基准日 ${live.forecast.basis_date} · 基准价 ${fmt(live.forecast.anchor)}。研究估计，不是目标价。`
      : "等待刷新，请结合该股票的独立验证结果评估。";
    $("warnings").hidden = !live.warnings.length;
    $("warnings").textContent = live.warnings.join("；");
    if (data.models && history.metrics) {
      for (const mode of ["nowcast", "forecast"]) {
        const model = data.models[mode], m = history.metrics[mode];
        const group = model.factors_named.length > 5 ? `${model.factors_named.length}因子` : model.factors_named.join(" + ");
        $(`${mode}-model`).textContent = `${group} · ${model.model.toUpperCase()} α=${model.alpha} · ${model.window ? model.window + "样本窗口" : "扩展窗口"}`;
        $(`${mode}-metrics`).innerHTML = `${fmt(m.r2, 3)} <small>收益R²</small> ${fmt(m.mae_pct, 2)} <small>日MAE / 百分点</small>`;
      }
      $("model-dates").textContent = `上列误差来自 ${history.start} 至 ${history.end} 的滚动检验，不包含未完成的当前交易日。模型配置锁定于实验 ${data.model_id}。`;
      const skill = history.metrics.forecast.skill_vs_zero;
      const evidence = skill > 0 ? `本段预测MSE比零收益基线低${fmt(skill * 100, 1)}%`
        : "本段预测未跑赢零收益基线";
      $("forecast-risk").textContent = `${data.target.name}：${evidence}。单段历史不证明稳定优势；日线模型盘中仅供参考，不是买卖建议。`;
      $("report-link").href = data.report_url;
      $("optimization-link").href = data.report_url;
    } else {
      for (const mode of ["nowcast", "forecast"]) {
        $(`${mode}-model`).textContent = "自选股票（未训练多因子回归模型）";
        $(`${mode}-metrics`).textContent = "—";
      }
      $("model-dates").textContent = `当前展示 ${history.start} 至 ${history.end} 真实日线走势与下方多周期量价关系。`;
      $("forecast-risk").textContent = `${data.target.name} 为自选添加标的，暂无多因子回测报告；请使用实时价格与下方分时/日线量价面板分析。`;
      $("report-link").href = "/";
      $("optimization-link").href = "/optimization";
    }
    renderFactors(live.quotes);
    draw();
  }
  function renderFactors(rows) {
    if (state && state.has_model === false) {
      $("factor-count").textContent = "自选股票";
      $("factors").innerHTML = `<tr><td colspan="5" class="muted">${esc(state.target.name)} 为自选添加标的，未配置多因子回归表；请查看上方真实走势与下方量价关系。</td></tr>`;
      return;
    }
    if (!rows.length || !rows.some(row => row.time)) {
      $("factor-count").textContent = `${state.target.factor_count}个候选因子`;
      $("factors").innerHTML = `<tr><td colspan="5" class="muted">点击刷新，读取${esc(state.target.name)}及其因子的报价。</td></tr>`;
      return;
    }
    const valid = rows.filter(row => !row.problem).length;
    $("factor-count").textContent = `${valid} / ${rows.length} 报价有效`;
    $("factors").innerHTML = rows.map(row => `<tr>
      <td>${esc(row.name)}<small>${esc(row.code)} · ${esc(row.group)}</small></td>
      <td>${fmt(row.price, row.price < 10 ? 3 : 2)}</td>
      <td class="${row.change_pct >= 0 ? "up" : "down"}">${signed(row.change_pct)}</td>
      <td>${row.time ? esc(row.time.slice(5, 10) + " " + row.time.slice(11, 19)) : "—"}</td>
      <td><span class="${row.problem ? "problem" : "ok"}">${esc(row.problem || "同日有效")}</span></td>
    </tr>`).join("");
  }
  function draw() {
    if (!state) return;
    chartRows = factorChartRows.buildRows(state.history.points, state.live, Number($("range").value));
    const svg = $("chart"), width = Math.max($("chart-wrap").clientWidth, 280);
    const height = width < 650 ? 285 : 365;
    const left = 49, top = 21, w = width - left - 16, h = height - top - 38;
    const key = name => view === "curve" && name !== "actual" ? `${name}_curve` : name;
    const values = chartRows.flatMap(row => Object.keys(colors).map(name => row[key(name)])).filter(Number.isFinite);
    if (!values.length) return;
    let lower = Math.min(...values), upper = Math.max(...values);
    const padding = Math.max((upper - lower) * .09, .5);
    lower -= padding; upper += padding;
    const x = index => left + w * index / Math.max(chartRows.length - 1, 1);
    const y = value => top + h * (upper - value) / (upper - lower);
    layout = { width, left, w, key, x, y, top, h };
    let markup = `<defs><linearGradient id="area" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#2563eb" stop-opacity=".045"/><stop offset="1" stop-color="#2563eb" stop-opacity="0"/></linearGradient></defs><rect x="${left}" y="${top}" width="${w}" height="${h}" fill="url(#area)"/>`;
    const future = chartRows.at(-1).future;
    if (future) markup += `<rect x="${x(chartRows.length - 2)}" y="${top}" width="${w / (chartRows.length - 1)}" height="${h}" fill="#be7b1910"/>`;
    for (let i = 0; i <= 4; i++) {
      const yy = top + h * i / 4, value = upper - (upper - lower) * i / 4;
      markup += `<line x1="${left}" y1="${yy}" x2="${left + w}" y2="${yy}" stroke="#e7edf4" stroke-dasharray="3 5"/>
        <text x="${left - 9}" y="${yy + 4}" text-anchor="end" fill="#8592a1" font-size="10">${fmt(value, 1)}</text>`;
    }
    for (const name of ["forecast", "nowcast", "actual"]) {
      let path = "", previousValid = false;
      chartRows.forEach((row, index) => {
        if (row.future || !Number.isFinite(row[key(name)])) { previousValid = false; return; }
        path += `${previousValid ? "L" : "M"}${x(index).toFixed(2)},${y(row[key(name)]).toFixed(2)} `;
        previousValid = true;
      });
      markup += `<path d="${path}" fill="none" stroke="${colors[name]}" stroke-width="${name === "actual" ? 2.5 : 1.8}" stroke-linejoin="round" opacity="${name === "actual" ? 1 : .86}"/>`;
    }
    const liveIndex = chartRows.findIndex(row => row.live);
    if (liveIndex >= 0) {
      for (const name of ["actual", "nowcast"]) {
        const value = chartRows[liveIndex][key(name)];
        if (Number.isFinite(value)) markup += `<circle cx="${x(liveIndex)}" cy="${y(value)}" r="4" fill="${colors[name]}" stroke="white" stroke-width="1.5"/>`;
      }
    }
    if (future) {
      const end = chartRows.at(-1), previous = chartRows.at(-2), name = "forecast";
      if (Number.isFinite(end[key(name)])) {
        if (Number.isFinite(previous[key(name)])) markup += `<path d="M${x(chartRows.length - 2)},${y(previous[key(name)])} L${x(chartRows.length - 1)},${y(end[key(name)])}" stroke="${colors[name]}" stroke-width="2" stroke-dasharray="5 4" fill="none"/>`;
        markup += `<circle cx="${x(chartRows.length - 1)}" cy="${y(end[key(name)])}" r="4" fill="white" stroke="${colors[name]}" stroke-width="2"/>`;
      }
    }
    const ticks = width < 500 ? 3 : 5;
    for (let i = 0; i < ticks; i++) {
      const index = Math.round((chartRows.length - 1) * i / (ticks - 1)), row = chartRows[index];
      markup += `<text x="${x(index)}" y="${height - 12}" fill="#8592a1" font-size="10" text-anchor="${i === 0 ? "start" : i === ticks - 1 ? "end" : "middle"}">${esc(row.future ? "下一日" : row.date.slice(5))}</text>`;
    }
    markup += `<line id="crosshair" y1="${top}" y2="${top + h}" stroke="#b5c0cd" stroke-dasharray="3 3" visibility="hidden"/>`;
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.innerHTML = markup;
    $("chart-empty").hidden = true;
    $("chart-period").textContent = `${chartRows[0].date} — ${chartRows.at(-1).date} · ${chartRows.length - (future ? 1 : 0)}个样本日`;
    $("legend-nowcast").textContent = view === "curve" ? "同期估计（累计）" : "同期估计";
    $("legend-forecast").textContent = view === "curve" ? "一日前预测（累计）" : "提前一日预测";
    const liveRow = chartRows.find(row => row.live);
    $("chart-latest").textContent = liveRow
      ? `图上最新点 ${stamp(liveRow.quote_time)} · 真实 ${fmt(liveRow.actual)} · ${view === "curve" ? "同期累计" : "同期估计"} ${fmt(liveRow[key("nowcast")])} 元${view === "curve" ? "（累计值不等于上方卡片价格）" : "（与上方卡片同一快照）"}`
      : "图中暂无有效最新行情点；请检查刷新状态和行情日期。";
    $("view-note").textContent = view === "price"
      ? "每日一个点；盘中刷新只更新当日最新点，不是分钟走势。价格每天用真实昨收作锚，视觉贴合不代表预测准确。历史前复权，最新点为实际报价。"
      : "每日一个点；盘中刷新只更新当日最新点，不是分钟走势。累计线从共同历史起点连乘估计收益，不逐日纠偏，终点不等于上方当日估计价格。";
  }
  $("chart").addEventListener("pointermove", event => {
    if (!layout) return;
    const rect = $("chart").getBoundingClientRect();
    const xx = (event.clientX - rect.left) * layout.width / rect.width;
    const index = Math.max(0, Math.min(chartRows.length - 1,
      Math.round((xx - layout.left) / layout.w * (chartRows.length - 1))));
    const row = chartRows[index], tip = $("tooltip");
    tip.innerHTML = `<strong>${esc(row.live ? stamp(row.quote_time) : row.date)}${row.future ? " · 尚无真实价格" : row.live ? " · 最新行情" : ""}</strong>` +
      Object.keys(colors).map(name => `<div><span>${labels[name]}${view === "curve" && name !== "actual" ? "（累计）" : ""}</span><b>${fmt(row[layout.key(name)])}</b></div>`).join("");
    tip.hidden = false;
    tip.style.left = `${Math.min(Math.max(event.clientX - rect.left + 14, 0), Math.max(rect.width - 205, 0))}px`;
    tip.style.top = "20px";
    const cross = $("crosshair");
    cross.setAttribute("x1", layout.x(index)); cross.setAttribute("x2", layout.x(index));
    cross.setAttribute("visibility", "visible");
  });
  $("chart").addEventListener("pointerleave", () => {
    $("tooltip").hidden = true;
    $("crosshair")?.setAttribute("visibility", "hidden");
  });
  async function refresh(sync) {
    if (busy || !state) return;
    const requestEpoch = beginRequest(), target = selectedTarget;
    busy = true; nextRefreshAt = null; schedule(); showError("");
    document.body.classList.add("busy"); $("refresh").disabled = $("sync").disabled = true;
    $("refresh-label").textContent = "正在获取…";
    $("status").textContent = sync ? "同步复权日线并重训固定配置，可能需要30—90秒；不会重新搜索组合。" : "批量读取最新报价；若跨交易日，将自动同步完整日线。";
    try {
      const isBuiltin = BUILTIN_TARGETS.has(target);
      const endpoint = isBuiltin ? "/api/dashboard/refresh" : "/api/dashboard/custom-refresh";
      const response = await fetch(endpoint, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sync_history: sync, target }), cache: "no-store", signal: controller.signal
      });
      const data = await response.json();
      if (requestEpoch !== epoch) return;
      if (!response.ok || data.error) throw new Error(data.error || `HTTP ${response.status}`);
      display(data);
      if (!data.live.refresh_ok) throw new Error("刷新未成功：价格估计已暂停，历史曲线保留。请检查页面行情提示。");
      $("status").textContent = `获取时间 ${stamp(data.live.fetched_at)} · 历史完整日线截至 ${data.history.end}${data.throttled ? " · 10秒内重复请求合并，使用同一快照" : ""}`;
    } catch (error) {
      if (requestEpoch !== epoch) return;
      if (state && state.live.refresh_ok) {
        display({ ...state, live: { ...state.live, refresh_ok: false, nowcast: null, forecast: null,
          warnings: [...state.live.warnings, "刷新失败，图表保留历史数据，已暂停最新估计"] } });
      }
      showError(error.message || "行情服务暂不可用，请稍后重试。");
      $("status").textContent = "本次刷新未成功；未成功的数据不会标作最新。";
    } finally {
      if (requestEpoch === epoch) { endBusy(); schedule(); }
    }
  }
  async function loadTarget(target) {
    const requestEpoch = beginRequest();
    selectedTarget = target;
    $("target-select").value = target;
    $("del-stock-btn").hidden = BUILTIN_TARGETS.has(target);
    const name = $("target-select").selectedOptions[0]?.dataset?.name || target;
    $("target-name").textContent = name;
    $("target-symbol").textContent = `${target.slice(2)}.${target.slice(0, 2).toUpperCase()}`;
    document.title = `${name} · 走势与模型`;
    $("chart").setAttribute("aria-label", `${name}真实与模型走势对比`);
    const url = new URL(location.href); url.searchParams.set("target", target); history.replaceState(null, "", url);
    state = null; layout = null; chartRows = [];
    endBusy(); busy = true; $("refresh").disabled = $("sync").disabled = true;
    nextRefreshAt = null; schedule();
    for (const id of ["actual-price", "nowcast-price", "forecast-price", "nowcast-model",
      "forecast-model", "nowcast-metrics", "forecast-metrics", "model-dates", "chart-period"]) $(id).textContent = "—";
    $("market").textContent = BUILTIN_TARGETS.has(target) ? `正在读取${name}模型` : `正在读取${name}行情`;
    document.querySelector(".dot").classList.remove("fresh");
    $("quote-time").textContent = "尚未获取该股票最新行情";
    for (const id of ["actual-detail", "nowcast-detail", "forecast-detail", "actual-asof",
      "nowcast-asof", "forecast-asof"]) $(id).textContent = "等待所选股票的数据";
    $("factors").replaceChildren(); $("factor-count").textContent = "加载中";
    $("report-link").removeAttribute("href");
    $("optimization-link").removeAttribute("href");
    $("forecast-risk").textContent = "等待所选股票的独立验证结果";
    $("chart").replaceChildren(); $("chart-empty").hidden = false;
    $("chart-empty").textContent = `正在读取${name}曲线…`;
    $("chart-latest").textContent = "等待所选股票的最新行情。";
    $("tooltip").hidden = true; $("warnings").hidden = true; showError("");
    $("status").textContent = `切换为${name}，不会沿用其他股票的价格、系数或行情快照。`;
    try {
      const endpoint = BUILTIN_TARGETS.has(target)
        ? `/api/dashboard?target=${encodeURIComponent(target)}`
        : `/api/dashboard/custom-snapshot?target=${encodeURIComponent(target)}`;
      const response = await fetch(endpoint, { cache: "no-store", signal: controller.signal });
      const data = await response.json();
      if (requestEpoch !== epoch) return;
      if (!response.ok || data.error) throw new Error(data.error || "历史数据加载失败");
      display(data);
      $("status").textContent = data.live.fetched_at
        ? `已加载${name}上次快照，获取时间 ${stamp(data.live.fetched_at)}。`
        : `${name}历史曲线已加载，等待最新行情。`;
    } catch (error) {
      if (requestEpoch !== epoch) return;
      showError(error.message); $("chart-empty").textContent = `${name}模型尚未就绪或暂不可用`;
      $("status").textContent = `${name}历史数据未能加载。`;
    } finally {
      if (requestEpoch === epoch) {
        endBusy();
        if (state) nextRefreshAt = Date.now();
        schedule();
      }
    }
  }
  $("refresh").addEventListener("click", () => refresh(false));
  $("sync").addEventListener("click", () => refresh(true));
  $("auto-refresh").addEventListener("change", () => {
    nextRefreshAt = null;
    schedule();
  });
  document.addEventListener("visibilitychange", schedule);
  $("range").addEventListener("change", draw);
  $("target-select").addEventListener("change", event => {
    vpFollowMain = true;
    syncIndexButtons("");
    loadTarget(event.target.value);
  });
  $("view-toggle").addEventListener("click", event => {
    const button = event.target.closest("button[data-view]");
    if (!button) return;
    view = button.dataset.view;
    document.querySelectorAll("[data-view]").forEach(item => {
      item.classList.toggle("selected", item === button);
      item.setAttribute("aria-pressed", String(item === button));
    });
    draw();
  });
  new ResizeObserver(() => { draw(); drawVpChart(); }).observe($("chart-wrap"));
  new ResizeObserver(() => drawVpRatioChart()).observe($("vp-ratio-wrap"));

  /* --- Intraday K-line & Volume-Price Analytics --- */
  let vpTarget = selectedTarget, vpFollowMain = true, vpScale = 60;
  let vpState = null, vpLayout = null, vpEpoch = 0, vpController = null;
  const VP_DEFAULT_PRESET = "5d";   // 量价面板默认只看近5个交易日
  const VP_DEFAULT_DAYS = 5;
  let vpActivePreset = VP_DEFAULT_PRESET;
  let vpLastDays = VP_DEFAULT_DAYS;  // 非空=按"最近N个交易日"取数，忽略日期输入
  let vpOverlayMode = "vol";         // 叠加曲线口径：vol 波动率 | close 收盘价 | pct 累计涨跌

  function applyVpDefaultRange(anchorEnd) {
    vpLastDays = VP_DEFAULT_DAYS;
    $("vp-start").value = "";
    $("vp-end").value = "";
    setPresetActive(VP_DEFAULT_PRESET);
    if (anchorEnd) $("vp-range-pill").textContent = `近${VP_DEFAULT_DAYS}个交易日（截至 ${anchorEnd}）`;
  }

  function shiftDateStr(dateStr, deltaDays) {
    const [y, m, d] = dateStr.split("-").map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d + deltaDays));
    return dt.toISOString().slice(0, 10);
  }
  function prevMonthStart(dateStr) {
    const [y, m] = dateStr.split("-").map(Number);
    const dt = new Date(Date.UTC(y, m - 2, 1));
    return dt.toISOString().slice(0, 10);
  }
  function relBadgeClass(rel) {
    if (!rel) return "rel-flat";
    if (rel === "显著放量上涨" || rel === "放量上涨") return "rel-up-hi";
    if (rel === "缩量上涨") return "rel-up-lo";
    if (rel === "放量急跌" || rel === "放量下跌") return "rel-dn-hi";
    if (rel === "缩量回调") return "rel-dn-lo";
    if (rel === "放量滞涨") return "rel-stall";
    return "rel-flat";
  }
  function syncIndexButtons(target) {
    const val = (target || "").toLowerCase();
    document.querySelectorAll("#index-quick-btns button[data-index]").forEach(btn => {
      btn.classList.toggle("active", btn.dataset.index === val);
    });
  }
  function setPresetActive(name) {
    vpActivePreset = name || "";
    document.querySelectorAll("#vp-presets button[data-preset]").forEach(btn => {
      btn.classList.toggle("active", btn.dataset.preset === vpActivePreset);
    });
  }
  function clearVpTable(message) {
    vpState = null;
    vpLayout = null;
    $("vp-tbody").innerHTML = `<tr><td colspan="12" class="muted">${esc(message)}</td></tr>`;
    $("vp-detail-count").textContent = "加载中…";
    for (const id of ["vp-stat-ret", "vp-stat-bars", "vp-stat-vol", "vp-stat-vol-sub",
      "vp-stat-max", "vp-stat-max-sub", "vp-stat-corr", "vp-stat-corr-sub"]) $(id).textContent = "—";
    $("vp-quadrants").innerHTML = "";
    $("vp-slots").innerHTML = "";
    $("vp-chart").replaceChildren();
    $("vp-tooltip").hidden = true;
    $("vp-chart-period").textContent = "—";
    clearVpRatioChart(message);
  }
  async function loadIntraday(force = false, options = {}) {
    const resetRange = options.resetRange === true;
    vpController?.abort();
    vpController = new AbortController();
    const myEpoch = ++vpEpoch;
    if (resetRange) applyVpDefaultRange();
    const startVal = $("vp-start").value;
    const endVal = $("vp-end").value;
    $("vp-error").hidden = true;
    $("vp-warning").hidden = true;
    const scaleLabel = vpScale === 240 ? "日线" : `${vpScale}分钟`;
    const pending = `正在刷新 ${vpTarget} ${scaleLabel}量价明细…`;
    clearVpTable(pending);
    $("vp-chart-empty").hidden = false;
    $("vp-chart-empty").textContent = `正在加载 ${vpTarget} ${scaleLabel}K线与成交量…`;
    $("vp-range-pill").textContent = "加载中…";
    const buildParams = (withRange) => {
      const params = new URLSearchParams({ target: vpTarget, scale: String(vpScale) });
      if (withRange && vpLastDays) params.set("days", String(vpLastDays));
      else if (withRange) {
        if (startVal) params.set("start", startVal);
        if (endVal) params.set("end", endVal);
      }
      if (force) params.set("force", "true");
      return params;
    };
    try {
      let resp = await fetch(`/api/intraday/kline?${buildParams(true).toString()}`,
        { cache: "no-store", signal: vpController.signal });
      let data = await resp.json();
      if (myEpoch !== vpEpoch) return;
      if (!resp.ok || data.error || data.detail) {
        throw new Error(data.error || data.detail || `HTTP ${resp.status}`);
      }
      if ((startVal || endVal) && (!data.bars || !data.bars.length)) {
        // 换股票/指数后旧日期区间可能落在新标的可用范围外：回退到数据源默认区间再取一次
        $("vp-start").value = "";
        $("vp-end").value = "";
        setPresetActive("");
        resp = await fetch(`/api/intraday/kline?${buildParams(false).toString()}`,
          { cache: "no-store", signal: vpController.signal });
        data = await resp.json();
        if (myEpoch !== vpEpoch) return;
        if (!resp.ok || data.error || data.detail) {
          throw new Error(data.error || data.detail || `HTTP ${resp.status}`);
        }
      }
      vpState = data;
      renderIntraday(data);
    } catch (err) {
      if (myEpoch !== vpEpoch || err.name === "AbortError") return;
      clearVpTable(`量价明细刷新失败：${err.message || "请稍后重试"}`);
      $("vp-detail-count").textContent = "加载失败";
      $("vp-error").textContent = err.message || "分钟线数据加载失败";
      $("vp-error").hidden = false;
      $("vp-chart-empty").hidden = false;
      $("vp-chart-empty").textContent = "分钟线暂不可用";
      $("vp-range-pill").textContent = "加载失败";
    }
  }
  function applyVpTableHeader(data) {
    const useAmount = data.vol_basis === "amount";
    $("vp-th-metric").textContent = useAmount ? "成交额(亿)" : "成交量(万手)";
    $("vp-th-basis-prev").title = useAmount
      ? "本周期成交额 ÷ 前一交易日同一时段成交额"
      : "本周期成交量 ÷ 前一交易日同一时段成交量";
    document.querySelectorAll("#vp-detail-thead .vp-prev-col").forEach(th => {
      th.title = useAmount
        ? `前${th.dataset.prev}个交易日同一时段成交额`
        : `前${th.dataset.prev}个交易日同一时段成交量`;
    });
    const ratioLabel = vpRatioLabel(data);
    $("vp-th-slot-ratio").textContent = ratioLabel;
    $("vp-ratio-title").textContent = `${ratioLabel}偏离轴 · 红上绿下`;
    $("vp-order").options[2].textContent = useAmount ? "成交额从大到小" : "成交量从大到小";
  }
  function renderIntraday(data) {
    const titleName = data.name && data.name !== data.symbol ? `${data.name} (${data.symbol.toUpperCase()})` : data.symbol.toUpperCase();
    $("vp-stock-title").textContent = titleName;
    applyVpTableHeader(data);
    if (!$("vp-start").value) $("vp-start").value = data.start_date || "";
    if (!$("vp-end").value) $("vp-end").value = data.end_date || "";
    $("vp-avail-range").textContent = `可用历史：${data.available_start} ~ ${data.available_end}`;
    if (data.warning) {
      $("vp-warning").textContent = data.warning;
      $("vp-warning").hidden = false;
    } else {
      $("vp-warning").hidden = true;
    }
    const bars = data.bars || [];
    const s = data.summary;
    if (!s || !bars.length) {
      $("vp-chart").replaceChildren();
      $("vp-chart-empty").hidden = false;
      $("vp-chart-empty").textContent = "所选时间段内无K线数据，请调整日期范围。";
      $("vp-range-pill").textContent = "0 根K线";
      $("vp-chart-period").textContent = `${data.start_date} ~ ${data.end_date}`;
      for (const id of ["vp-stat-ret", "vp-stat-bars", "vp-stat-vol", "vp-stat-vol-sub", "vp-stat-max", "vp-stat-max-sub", "vp-stat-corr", "vp-stat-corr-sub"]) {
        $(id).textContent = "—";
      }
      $("vp-quadrants").innerHTML = "";
      $("vp-slots").innerHTML = "";
      $("vp-tbody").innerHTML = `<tr><td colspan="12" class="muted">该时间段暂无数据。</td></tr>`;
      $("vp-detail-count").textContent = "共 0 条";
      clearVpRatioChart("所选时间段内无K线数据");
      return;
    }

    const scaleLabel = data.scale_label || (data.scale === 240 ? "日线" : `${data.scale}分钟`);
    $("vp-slot-title").textContent = data.scale === 240 ? "月度日均成交量对比" : "分时段成交量均值对比";
    $("vp-slot-subtitle").textContent = data.scale === 240 ? "按自然月汇总日均量价" : "识别盘中放量集中时段";
    $("vp-range-pill").textContent = `${scaleLabel} · ${s.bar_count}根 / ${s.trading_days}天`;
    const retCls = (s.range_return_pct ?? 0) >= 0 ? "up" : "down";
    $("vp-stat-ret").className = `vp-stat-val ${retCls}`;
    $("vp-stat-ret").textContent = signed(s.range_return_pct);
    $("vp-stat-bars").textContent = `低 ${fmt(s.range_low)} · 高 ${fmt(s.range_high)} · 收 ${fmt(s.range_close)}`;
    $("vp-stat-vol").textContent = `${fmt(s.total_volume_wan_lots)} 万手`;
    $("vp-stat-vol-sub").textContent = `每周期均量 ${fmt(s.avg_volume_wan_lots)} 万手${s.total_amount_yi != null ? ` · 总成交额 ${fmt(s.total_amount_yi)} 亿` : ""}`;
    $("vp-stat-max").textContent = `${fmt(s.max_volume_bar.volume_wan_lots)} 万手`;
    $("vp-stat-max-sub").textContent = `${s.max_volume_bar.time} · 涨跌 ${signed(s.max_volume_bar.change_pct)}`;
    $("vp-stat-corr").textContent = s.corr_vol_ret != null ? `${s.corr_vol_ret.toFixed(3)}` : "—";
    $("vp-stat-corr-sub").textContent = `量-|涨跌|相关 ${s.corr_vol_abs_ret != null ? s.corr_vol_abs_ret.toFixed(3) : "—"} · 涨/跌均量比 ${s.up_down_vol_ratio != null ? s.up_down_vol_ratio.toFixed(2) + "x" : "—"}`;

    $("vp-quadrants").innerHTML = (s.quadrants || []).map(q => {
      const avgCls = (q.avg_change_pct ?? 0) >= 0 ? "up" : "down";
      return `<div class="vp-quad-item">
        <div class="q-title"><span>${esc(q.label)}</span><span class="muted">${fmt(q.pct, 1)}%</span></div>
        <div class="q-num">${q.count} <small class="muted" style="font-size:11px;font-weight:400">次</small></div>
        <div class="q-sub">均涨跌 <b class="${avgCls}">${signed(q.avg_change_pct)}</b> · 均量 ${fmt(q.avg_vol_wan_lots)}万手</div>
      </div>`;
    }).join("");

    $("vp-slots").innerHTML = (data.slot_summary || []).map(slot => `<tr>
      <td>${esc(slot.slot)}</td>
      <td>${slot.count}</td>
      <td><b>${fmt(slot.avg_vol_wan_lots)}</b></td>
      <td>${fmt(slot.vol_share_pct, 1)}%</td>
      <td class="${(slot.avg_change_pct ?? 0) >= 0 ? "up" : "down"}">${signed(slot.avg_change_pct)}</td>
      <td>${fmt(slot.up_rate_pct, 1)}%</td>
    </tr>`).join("");

    drawVpChart();
    renderVpTable();
    drawVpRatioChart();
  }

  function basisValueCell(day, useAmount) {
    const val = useAmount ? day?.amount_yi : day?.volume_wan_lots;
    if (val == null) return "—";
    const txt = val >= 100 ? val.toFixed(0) : val.toFixed(2);
    const short = day.date ? day.date.slice(5) : "";
    return `<b>${txt}</b><small>${esc(short)}</small>`;
  }
  function basisRatioCell(ratio) {
    if (ratio == null) return "—";
    const cls = ratio >= 1.5 ? "up" : ratio < 0.7 ? "muted" : "";
    return `<b class="${cls}">${ratio.toFixed(2)}x</b>`;
  }
  function vpRatioLabel(data) {
    const useAmount = data.vol_basis === "amount";
    return useAmount ? (data.scale === 240 ? "5日额比" : "5日同槽额比")
      : (data.scale === 240 ? "5日量比" : "5日同槽量比");
  }
  function vpEffRatio(row) { return row.basis_ratio_5d ?? row.vol_ratio_5d ?? row.vol_ratio ?? 0; }
  function vpRowPassesFilter(row) {
    const filter = $("vp-relation-filter").value;
    if (filter === "放量") return vpEffRatio(row) >= 1.0;
    if (filter === "缩量") return vpEffRatio(row) < 1.0;
    if (filter === "上涨") return (row.change_pct ?? 0) > 0;
    if (filter === "下跌") return (row.change_pct ?? 0) < 0;
    if (filter === "放量上涨") return row.relation === "放量上涨" || row.relation === "显著放量上涨";
    if (filter === "放量滞涨") return row.relation === "放量滞涨";
    if (filter === "放量下跌") return row.relation === "放量下跌" || row.relation === "放量急跌";
    return true;
  }
  function renderVpTable() {
    if (!vpState || !vpState.bars) return;
    const useAmount = vpState.vol_basis === "amount";
    const filter = $("vp-relation-filter").value;
    const order = $("vp-order").value;
    let rows = vpState.bars.map((bar, idx) => ({ ...bar, _idx: idx }));
    if (filter !== "all") rows = rows.filter(vpRowPassesFilter);

    if (order === "desc") rows.sort((a, b) => b._idx - a._idx);
    else if (order === "vol_desc") rows.sort((a, b) =>
      useAmount ? (b.amount_yi ?? 0) - (a.amount_yi ?? 0) : (b.volume_shares ?? 0) - (a.volume_shares ?? 0));

    $("vp-detail-count").textContent = `显示 ${rows.length} / ${vpState.bars.length} 个周期`;
    if (!rows.length) {
      $("vp-tbody").innerHTML = `<tr><td colspan="12" class="muted">没有符合筛选条件的周期记录。</td></tr>`;
      return;
    }
    $("vp-tbody").innerHTML = rows.map(r => {
      const chgCls = (r.change_pct ?? 0) >= 0 ? "up" : "down";
      const metricCell = useAmount
        ? (r.amount_yi != null ? `<b>${r.amount_yi >= 100 ? r.amount_yi.toFixed(0) : r.amount_yi.toFixed(2)}</b>` : "—")
        : `<b>${fmt(r.volume_wan_lots)}</b>`;
      const r5 = r.basis_ratio_5d;
      const r5Title = useAmount
        ? (r.slot_ma5_amount_yi != null ? `前5日同槽均额 ${fmt(r.slot_ma5_amount_yi, 0)}亿` : "前5日样本不足")
        : (r.slot_ma5_wan_lots != null ? `前5日同槽均量 ${fmt(r.slot_ma5_wan_lots)}万手` : "前5日样本不足");
      const r5Html = r5 != null ? `<b title="${esc(r5Title)}" class="${r5 >= 1.5 ? "up" : r5 < 0.7 ? "muted" : ""}">${r5.toFixed(2)}x</b>` : "—";
      return `<tr data-idx="${r._idx}">
        <td>${esc(r.time)}</td>
        <td><b>${fmt(r.close)}</b></td>
        <td class="${chgCls}"><b>${signed(r.change_pct)}</b></td>
        <td>${metricCell}</td>
        <td>${basisRatioCell(r.basis_ratio_prev_day)}</td>
        ${[0, 1, 2, 3, 4].map(i => `<td>${basisValueCell((r.prev_days || [])[i], useAmount)}</td>`).join("")}
        <td>${r5Html}</td>
        <td><span class="rel-badge ${relBadgeClass(r.relation)}">${esc(r.relation)}</span></td>
      </tr>`;
    }).join("");
  }

  /* --- 量比偏离轴：1.00x 基准居中，放量红柱向上、缩量绿柱向下 --- */
  const VP_RATIO_FLAT_EPS = 2;    // 偏离基准 ±2% 以内记为"贴基准"
  const VP_RATIO_CLIP = 200;      // 刻度上限（%），超出用箭头标注
  // 时间层级分隔线：由深到浅 = 日界 / 120分钟段界(午休缺口) / 小时界 / 半小时界
  const VP_SEP_STYLES = [
    { color: "#5f7086", width: 1.4, label: "日界" },
    { color: "#8b9aad", width: 1.2, label: "120分钟段界" },
    { color: "#bcc7d4", width: 1.0, label: "小时界" },
    { color: "#dfe6ee", width: 1.0, label: "半小时界" },
  ];
  function vpSepTier(prev, cur) {
    if (!prev || !cur) return -1;
    if (prev.date !== cur.date) return 0;
    const a = prev.hm || "", b = cur.hm || "";
    if (!a || !b || a === "全天" || b === "全天") return -1;
    const blockOf = hm => (hm <= "11:30" ? 0 : 1);   // 上午段 / 下午段
    if (blockOf(a) !== blockOf(b)) return 1;
    if (a.slice(0, 2) !== b.slice(0, 2)) return 2;
    if (Math.floor(Number(a.slice(3, 5)) / 30) !== Math.floor(Number(b.slice(3, 5)) / 30)) return 3;
    return -1;
  }
  let vpRatioLayout = null;

  function vpRatioScale(maxAbs) {
    const capped = Math.max(50, Math.min(VP_RATIO_CLIP, maxAbs));
    const stepSize = capped <= 100 ? 25 : 50;
    return Math.ceil(capped / stepSize) * stepSize;
  }

  function clearVpRatioChart(message) {
    vpRatioLayout = null;
    $("vp-ratio-chart").replaceChildren();
    $("vp-ratio-caption").textContent = message || "—";
    $("vp-ratio-scale-note").textContent = "刻度：—";
    $("vp-ratio-tip").hidden = true;
    const empty = $("vp-ratio-empty");
    if (message) { empty.textContent = message; empty.hidden = false; }
    else empty.hidden = true;
  }

  function drawVpRatioChart() {
    const svg = $("vp-ratio-chart"), wrap = $("vp-ratio-wrap");
    const bars = vpState?.bars || [];
    if (!vpState || !bars.length) { clearVpRatioChart("暂无量价数据"); return; }

    const width = Math.max(wrap.clientWidth || 900, 320);
    const overlay = vpOverlayMode;              // "vol" 波动率 | "close" 收盘价 | "pct" 累计涨跌
    const showOverlay = overlay !== "off";
    const height = width < 620 ? 208 : 252;
    const left = 84, right = showOverlay ? 62 : 16, top = 16, bottom = 26;
    const plotW = width - left - right;
    const plotH = height - top - bottom;
    const halfH = plotH / 2 - 8;
    const axisY = top + plotH / 2;

    const pcts = bars.map(b => {
      const ratio = b.basis_ratio_5d ?? b.vol_ratio_5d ?? null;
      return ratio != null ? (ratio - 1) * 100 : null;
    });
    const maxAbs = pcts.reduce((m, p) => Math.max(m, p == null ? 0 : Math.abs(p)), 0);
    const scaleMax = vpRatioScale(maxAbs);

    // 叠加曲线：波动率=每周期振幅(高-低)/前收；收盘价；或相对区间首根的累计涨跌(%)
    const anchorClose = Number.isFinite(bars[0]?.close) ? bars[0].close : null;
    const overlaySeries = bars.map(b => {
      if (overlay === "vol") return Number.isFinite(b.amplitude_pct) ? b.amplitude_pct : null;
      if (overlay === "close") return Number.isFinite(b.close) ? b.close : null;
      if (!Number.isFinite(b.close) || !anchorClose || anchorClose <= 0) return null;
      return (b.close / anchorClose - 1) * 100;
    });
    const finiteValues = overlaySeries.filter(Number.isFinite);
    let pMin, pMax;
    if (overlay === "vol") {
      // 波动率从 0 起算，才能真实反映"波动放大了几倍"
      pMin = 0;
      pMax = Math.max(0.5, ...finiteValues) * 1.15;
    } else {
      pMin = finiteValues.length ? Math.min(...finiteValues) : 0;
      pMax = finiteValues.length ? Math.max(...finiteValues) : 1;
      if (pMax - pMin < 1e-6) { pMin -= Math.abs(pMin) * 0.02 + 0.01; pMax += Math.abs(pMax) * 0.02 + 0.01; }
      else { const pad = (pMax - pMin) * 0.08; pMin -= pad; pMax += pad; }
    }
    const pyOverlay = v => top + plotH * (pMax - v) / (pMax - pMin);
    const overlayMean = finiteValues.length ? finiteValues.reduce((a, b) => a + b, 0) / finiteValues.length : null;
    const overlayTitle = overlay === "vol" ? "振幅(%)" : overlay === "pct" ? "累计涨跌%" : "收盘价(元)";

    const n = bars.length;
    const step = plotW / n;
    const bw = Math.max(1.2, Math.min(14, step * 0.68));
    const cx = i => left + (i + 0.5) * step;
    const barPx = p => Math.min(halfH, halfH * Math.abs(p) / scaleMax);
    vpRatioLayout = { width, height, left, plotW, plotH, step, cx, axisY, halfH, top, bottom, n, scaleMax,
      overlay, showOverlay, pMin, pMax, pyOverlay, anchorClose, overlayMean };

    const ratioLabel = vpRatioLabel(vpState);
    let markup = `<rect x="${left}" y="${top - 6}" width="${plotW}" height="${height - top - bottom + 12}" fill="#fcfdff" stroke="#edf1f7"/>`;

    for (const frac of [0.5, 1]) {
      const pctVal = scaleMax * frac;
      for (const sgn of [1, -1]) {
        const yy = axisY - sgn * halfH * frac;
        const ratioVal = 1 + sgn * pctVal / 100;
        const ratioTxt = ratioVal >= 0 ? `<tspan fill="#aab6c4"> ${ratioVal.toFixed(2)}x</tspan>` : "";
        markup += `<line x1="${left}" y1="${yy.toFixed(1)}" x2="${left + plotW}" y2="${yy.toFixed(1)}" stroke="#e7edf4" stroke-dasharray="3 5"/>` +
          `<text x="${left - 8}" y="${(yy + 4).toFixed(1)}" text-anchor="end" fill="#8592a1" font-size="10">` +
          `${sgn > 0 ? "+" : "-"}${fmt(pctVal, 0)}%${ratioTxt}</text>`;
      }
    }
    markup += `<line x1="${left}" y1="${axisY.toFixed(1)}" x2="${left + plotW}" y2="${axisY.toFixed(1)}" stroke="#94a3b8" stroke-width="1.3"/>` +
      `<text x="${left + 4}" y="${(axisY - 5).toFixed(1)}" fill="#475569" font-size="10">1.00x 基准</text>`;

    if (showOverlay) {
      for (let k = 0; k <= 3; k++) {
        const yy = top + plotH * k / 3;
        const val = pMax - (pMax - pMin) * k / 3;
        markup += `<line x1="${left}" y1="${yy.toFixed(1)}" x2="${left + plotW}" y2="${yy.toFixed(1)}" stroke="#eef3fa" stroke-dasharray="2 6"/>` +
          `<text x="${(left + plotW + 8).toFixed(1)}" y="${(yy + 4).toFixed(1)}" fill="#8592a1" font-size="10">${fmt(val, overlay === "close" ? 2 : 1)}</text>`;
      }
      markup += `<text x="${(left + plotW + 8).toFixed(1)}" y="${(top - 3).toFixed(1)}" fill="#475569" font-size="9">${overlayTitle}</text>`;
      if (overlay === "vol" && overlayMean != null) {
        const meanY = pyOverlay(overlayMean);
        markup += `<line x1="${left}" y1="${meanY.toFixed(1)}" x2="${left + plotW}" y2="${meanY.toFixed(1)}" stroke="#8b96a6" stroke-width="1" stroke-dasharray="5 4"/>` +
          `<text x="${left + 4}" y="${(meanY - 5).toFixed(1)}" fill="#5b6778" font-size="10">区间均振幅 ${fmt(overlayMean, 2)}%</text>`;
      }
      if (overlay === "pct" && anchorClose) {
        const zeroY = pyOverlay(0);
        markup += `<line x1="${left}" y1="${zeroY.toFixed(1)}" x2="${left + plotW}" y2="${zeroY.toFixed(1)}" stroke="#94a3b8" stroke-dasharray="5 4"/>` +
          `<text x="${left + 4}" y="${(zeroY - 5).toFixed(1)}" fill="#475569" font-size="10">区间首收 ${fmt(anchorClose)}</text>`;
      }
    }

    const isDaily = vpState.scale === 240;
    const minTickGap = width < 550 ? 68 : 82;
    const sepCounts = [0, 0, 0, 0];
    let lastTickX = -999;
    bars.forEach((b, i) => {
      const xCenter = cx(i);
      if (i > 0) {
        const tier = vpSepTier(bars[i - 1], b);
        if (tier >= 0) {
          sepCounts[tier] += 1;
          const sepX = left + i * step;
          const style = VP_SEP_STYLES[tier];
          markup += `<line x1="${sepX.toFixed(1)}" y1="${top - 6}" x2="${sepX.toFixed(1)}" y2="${height - bottom + 6}" stroke="${style.color}" stroke-width="${style.width}"/>`;
        }
      }
      if (i === 0 || (i === n - 1 && xCenter - lastTickX >= minTickGap * 0.6)
        || (xCenter - lastTickX >= minTickGap && (isDaily || b.date !== bars[i - 1].date || n <= 16))) {
        const label = isDaily ? (n > 180 ? b.date.slice(2, 7) : b.date.slice(5)) : (n <= 16 ? b.time.slice(5) : b.date.slice(5));
        const anchor = i === 0 ? "start" : i === n - 1 ? "end" : "middle";
        markup += `<text x="${xCenter.toFixed(1)}" y="${height - 8}" fill="#8592a1" font-size="10" text-anchor="${anchor}">${esc(label)}</text>`;
        lastTickX = xCenter;
      }
    });

    const counts = { up: 0, down: 0, flat: 0, missing: 0, clipped: 0, pass: 0 };
    let rects = "";
    bars.forEach((b, i) => {
      const x = cx(i), pct = pcts[i];
      const passes = vpRowPassesFilter(b);
      if (passes) counts.pass += 1;
      if (pct == null) {
        counts.missing += 1;
        rects += `<circle cx="${x.toFixed(2)}" cy="${axisY.toFixed(2)}" r="1.7" fill="#cbd5e1" opacity="${passes ? 0.9 : 0.25}"/>`;
        return;
      }
      if (pct >= VP_RATIO_FLAT_EPS) counts.up += 1;
      else if (pct <= -VP_RATIO_FLAT_EPS) counts.down += 1;
      else counts.flat += 1;
      const clipped = Math.abs(pct) > scaleMax;
      if (clipped) counts.clipped += 1;
      const color = pct >= VP_RATIO_FLAT_EPS ? "#c74d44" : pct <= -VP_RATIO_FLAT_EPS ? "#17836e" : "#94a3b8";
      const h = Math.max(barPx(pct), 1.6);
      const y = pct >= 0 ? axisY - h : axisY;
      const op = passes ? 0.9 : 0.22;
      rects += `<rect x="${(x - bw / 2).toFixed(2)}" y="${y.toFixed(2)}" width="${bw.toFixed(2)}" height="${h.toFixed(2)}" fill="${color}" opacity="${op}" rx="0.6"/>`;
      if (clipped) {
        const baseY = pct > 0 ? axisY - halfH + 1 : axisY + halfH - 1;
        const tipY = pct > 0 ? axisY - halfH - 5 : axisY + halfH + 5;
        rects += `<path d="M ${(x - 3.6).toFixed(2)} ${baseY.toFixed(2)} L ${x.toFixed(2)} ${tipY.toFixed(2)} L ${(x + 3.6).toFixed(2)} ${baseY.toFixed(2)} Z" fill="${color}" opacity="${op}"/>`;
      }
    });
    markup += rects;

    if (showOverlay) {
      let d = "", pen = false;
      overlaySeries.forEach((v, i) => {
        if (!Number.isFinite(v)) { pen = false; return; }
        d += `${pen ? "L" : "M"} ${cx(i).toFixed(2)} ${pyOverlay(v).toFixed(2)} `;
        pen = true;
      });
      if (d.trim()) {
        markup += `<path d="${d.trim()}" fill="none" stroke="#ffffff" stroke-width="3.6" stroke-opacity="0.7" stroke-linejoin="round"/>` +
          `<path d="${d.trim()}" fill="none" stroke="#2563eb" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"/>`;
      }
      if (n <= 40) {
        overlaySeries.forEach((v, i) => {
          if (Number.isFinite(v)) markup += `<circle cx="${cx(i).toFixed(2)}" cy="${pyOverlay(v).toFixed(2)}" r="1.7" fill="#2563eb"/>`;
        });
      }
    }

    markup += `<rect id="vp-ratio-hi-band" y="${top - 6}" height="${height - top - bottom + 12}" fill="#2563eb14" visibility="hidden"/>` +
      `<line id="vp-ratio-cross" y1="${top - 6}" y2="${height - bottom + 6}" stroke="#64748b" stroke-dasharray="3 3" visibility="hidden"/>`;

    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.innerHTML = markup;
    $("vp-ratio-empty").hidden = true;
    $("vp-ratio-caption").textContent =
      `${ratioLabel}偏离：放量 ${counts.up} · 缩量 ${counts.down} · 贴基准 ${counts.flat} · 样本不足 ${counts.missing}` +
      `（当前筛选命中 ${counts.pass}/${n}，灰柱=未命中）`;
    $("vp-ratio-scale-note").textContent =
      `刻度 ±${fmt(scaleMax, 0)}%（${Math.max(0, 1 - scaleMax / 100).toFixed(2)}x ~ ${(1 + scaleMax / 100).toFixed(2)}x）` +
      (counts.clipped ? ` · ${counts.clipped} 根超出刻度，已用箭头标注` : "") +
      (showOverlay
        ? ` · ${overlay === "vol" ? `波动轴 0 ~ ${fmt(pMax, 1)}%（均振幅 ${fmt(overlayMean, 2)}%）`
            : overlay === "pct" ? `涨跌轴 ${fmt(pMin, 1)}% ~ ${fmt(pMax, 1)}%`
            : `价格轴 ${fmt(pMin)} ~ ${fmt(pMax)} 元`}`
        : "") +
      ` · 分隔线 日${sepCounts[0]}/120分${sepCounts[1]}/小时${sepCounts[2]}/半小时${sepCounts[3]}`;
  }

  function showVpRatioAtIndex(idx, clientX = null) {
    if (!vpRatioLayout || !vpState?.bars?.length) return;
    const bars = vpState.bars;
    const safe = Number.isFinite(idx) ? idx : 0;
    const i = Math.max(0, Math.min(bars.length - 1, safe));
    const b = bars[i];
    if (!b) return;
    const band = $("vp-ratio-hi-band"), cross = $("vp-ratio-cross");
    if (band) {
      band.setAttribute("x", vpRatioLayout.left + i * vpRatioLayout.step);
      band.setAttribute("width", Math.max(vpRatioLayout.step, 2));
      band.setAttribute("visibility", "visible");
    }
    if (cross) {
      cross.setAttribute("x1", vpRatioLayout.cx(i));
      cross.setAttribute("x2", vpRatioLayout.cx(i));
      cross.setAttribute("visibility", "visible");
    }

    const ratio = b.basis_ratio_5d ?? b.vol_ratio_5d ?? null;
    const pct = ratio != null ? (ratio - 1) * 100 : null;
    const useAmount = vpState.vol_basis === "amount";
    const cur = useAmount ? (b.amount_yi != null ? `${fmt(b.amount_yi, 3)}亿` : "—")
      : `${fmt(b.volume_wan_lots)} 万手`;
    const base = useAmount
      ? (b.slot_ma5_amount_yi != null ? `${fmt(b.slot_ma5_amount_yi, 0)} 亿` : "样本不足5日")
      : (b.slot_ma5_wan_lots != null ? `${fmt(b.slot_ma5_wan_lots)} 万手` : "样本不足5日");
    const devTxt = pct == null ? "样本不足5日"
      : `${pct >= 0 ? "+" : "-"}${fmt(Math.abs(pct), 1)}% ${pct >= VP_RATIO_FLAT_EPS ? "放量" : pct <= -VP_RATIO_FLAT_EPS ? "缩量" : "贴基准"}`;
    const tip = $("vp-ratio-tip");
    tip.innerHTML = `<strong>${esc(b.time)} · ${esc(b.relation)}</strong>` +
      `<div><span>${esc(vpRatioLabel(vpState))}</span><b>${ratio != null ? ratio.toFixed(2) + "x" : "—"}</b></div>` +
      `<div><span>偏离 1.00x 基准</span><b>${esc(devTxt)}</b></div>` +
      `<div><span>本周期${useAmount ? "成交额" : "成交量"}</span><b>${esc(cur)}</b></div>` +
      `<div><span>前5日同槽均${useAmount ? "额" : "量"}</span><b>${esc(base)}</b></div>` +
      `<div><span>较前收涨跌</span><b>${signed(b.change_pct)}</b></div>` +
      (vpRatioLayout?.overlay === "vol"
        ? `<div><span>本周期振幅 / 周期内(收/开)</span><b>${b.amplitude_pct != null ? b.amplitude_pct.toFixed(2) + "%" : "—"} / ${signed(b.bar_return_pct)}</b></div>`
        : vpRatioLayout?.overlay === "pct"
          ? `<div><span>累计涨跌 / 收盘价</span><b>${
              vpRatioLayout.anchorClose > 0 && b.close ? signed((b.close / vpRatioLayout.anchorClose - 1) * 100) : "—"
            } / ${fmt(b.close)}</b></div>`
          : vpRatioLayout?.overlay === "close"
            ? `<div><span>收盘价</span><b>${fmt(b.close)} 元</b></div>`
            : "");
    tip.hidden = false;
    const rect = $("vp-ratio-chart").getBoundingClientRect();
    const px = clientX != null ? (clientX - rect.left) : (vpRatioLayout.cx(i) * rect.width / vpRatioLayout.width);
    tip.style.left = `${Math.min(Math.max(px + 14, 0), Math.max(rect.width - 220, 0))}px`;
    tip.style.top = "10px";
  }

  function hideVpRatioTip() {
    $("vp-ratio-tip").hidden = true;
    $("vp-ratio-hi-band")?.setAttribute("visibility", "hidden");
    $("vp-ratio-cross")?.setAttribute("visibility", "hidden");
  }

  $("vp-ratio-chart").addEventListener("pointermove", event => {
    if (!vpRatioLayout || !vpState?.bars?.length) return;
    const rect = $("vp-ratio-chart").getBoundingClientRect();
    if (!rect.width) return;
    const xx = (event.clientX - rect.left) * vpRatioLayout.width / rect.width;
    const idx = Math.floor((xx - vpRatioLayout.left) / vpRatioLayout.step);
    if (!Number.isFinite(idx)) return;
    showVpRatioAtIndex(idx, event.clientX);
  });
  $("vp-ratio-chart").addEventListener("pointerleave", hideVpRatioTip);
  $("vp-ratio-overlay").addEventListener("click", event => {
    const btn = event.target.closest("button[data-overlay]");
    if (!btn) return;
    vpOverlayMode = btn.dataset.overlay;
    document.querySelectorAll("#vp-ratio-overlay button[data-overlay]").forEach(item => {
      item.classList.toggle("selected", item === btn);
      item.setAttribute("aria-pressed", String(item === btn));
    });
    drawVpRatioChart();
  });

  function drawVpChart() {
    if (!vpState || !vpState.bars || !vpState.bars.length) return;
    const bars = vpState.bars;
    const svg = $("vp-chart"), width = Math.max($("vp-chart-wrap").clientWidth, 300);
    const height = width < 650 ? 360 : 460;
    const left = 56, right = 16, top = 18;
    const w = width - left - right;
    const priceH = Math.round(height * 0.56);
    const gap = 28;
    const volTop = top + priceH + gap;
    const volH = height - volTop - 32;

    const highs = bars.map(b => b.high).filter(Number.isFinite);
    const lows = bars.map(b => b.low).filter(Number.isFinite);
    let pMin = Math.min(...lows), pMax = Math.max(...highs);
    const pPad = Math.max((pMax - pMin) * 0.08, 0.05);
    pMin -= pPad; pMax += pPad;

    const vols = bars.map(b => b.volume_wan_lots).filter(Number.isFinite);
    const vMax = Math.max(...vols, 0.01) * 1.12;
    const avgVol = vpState.summary?.avg_volume_wan_lots;

    const n = bars.length;
    const step = w / n;
    const bw = Math.max(1.2, Math.min(14, step * 0.68));
    const cx = i => left + (i + 0.5) * step;
    const py = v => top + priceH * (pMax - v) / (pMax - pMin);
    const vy = v => volTop + volH * (1 - Math.max(0, v) / vMax);

    vpLayout = { width, height, left, w, top, priceH, volTop, volH, n, step, cx, py, vy };

    let markup = `<rect x="${left}" y="${top}" width="${w}" height="${priceH}" fill="#fcfdff" stroke="#edf1f7"/>` +
      `<rect x="${left}" y="${volTop}" width="${w}" height="${volH}" fill="#fcfdff" stroke="#edf1f7"/>`;

    // Price gridlines
    for (let i = 0; i <= 4; i++) {
      const yy = top + priceH * i / 4;
      const val = pMax - (pMax - pMin) * i / 4;
      markup += `<line x1="${left}" y1="${yy}" x2="${left + w}" y2="${yy}" stroke="#e7edf4" stroke-dasharray="3 5"/>` +
        `<text x="${left - 8}" y="${yy + 4}" text-anchor="end" fill="#8592a1" font-size="10">${fmt(val)}</text>`;
    }
    // Volume gridlines
    for (let i = 0; i <= 2; i++) {
      const yy = volTop + volH * i / 2;
      const val = vMax * (1 - i / 2);
      markup += `<line x1="${left}" y1="${yy}" x2="${left + w}" y2="${yy}" stroke="#e7edf4" stroke-dasharray="3 5"/>` +
        `<text x="${left - 8}" y="${yy + 4}" text-anchor="end" fill="#8592a1" font-size="10">${fmt(val, val >= 10 ? 1 : 2)}</text>`;
    }
    markup += `<text x="${left - 8}" y="${volTop - 8}" text-anchor="end" fill="#8592a1" font-size="9">万手</text>`;

    // Day / Month separators & X ticks
    const isDaily = vpState.scale === 240;
    const minTickGap = width < 550 ? 68 : 82;
    let lastTickX = -999;
    bars.forEach((b, i) => {
      const xCenter = cx(i);
      const boundary = i > 0 && (isDaily ? b.date.slice(0, 7) !== bars[i - 1].date.slice(0, 7) : b.date !== bars[i - 1].date);
      if (boundary) {
        const sepX = left + i * step;
        markup += `<line x1="${sepX.toFixed(1)}" y1="${top}" x2="${sepX.toFixed(1)}" y2="${volTop + volH}" stroke="#eef2f7"/>`;
      }
      if (i === 0 || i === n - 1 || (xCenter - lastTickX >= minTickGap && (isDaily || b.date !== bars[i - 1].date || n <= 16))) {
        const label = isDaily ? (n > 180 ? b.date.slice(2, 7) : b.date.slice(5)) : (n <= 16 ? b.time.slice(5) : b.date.slice(5));
        const anchor = i === 0 ? "start" : i === n - 1 ? "end" : "middle";
        markup += `<text x="${xCenter.toFixed(1)}" y="${height - 10}" fill="#8592a1" font-size="10" text-anchor="${anchor}">${esc(label)}</text>`;
        lastTickX = xCenter;
      }
    });

    // Candlesticks + Volume bars
    let candles = "", volBars = "";
    bars.forEach((b, i) => {
      const xCenter = cx(i);
      const isUp = b.close >= b.open;
      const color = isUp ? "#c74d44" : "#17836e";
      const yH = py(b.high), yL = py(b.low), yO = py(b.open), yC = py(b.close);
      const rectY = Math.min(yO, yC);
      const rectH = Math.max(Math.abs(yO - yC), 1.4);
      candles += `<line x1="${xCenter.toFixed(2)}" y1="${yH.toFixed(2)}" x2="${xCenter.toFixed(2)}" y2="${yL.toFixed(2)}" stroke="${color}" stroke-width="1.1"/>` +
        `<rect x="${(xCenter - bw / 2).toFixed(2)}" y="${rectY.toFixed(2)}" width="${bw.toFixed(2)}" height="${rectH.toFixed(2)}" fill="${color}" rx="0.5"/>`;

      const vY = vy(b.volume_wan_lots || 0);
      const vH = Math.max(volTop + volH - vY, 1);
      volBars += `<rect x="${(xCenter - bw / 2).toFixed(2)}" y="${vY.toFixed(2)}" width="${bw.toFixed(2)}" height="${vH.toFixed(2)}" fill="${color}" opacity="0.85"/>`;
    });
    markup += candles + volBars;

    // Average volume dashed line
    if (Number.isFinite(avgVol) && avgVol > 0) {
      const ay = vy(avgVol);
      markup += `<line x1="${left}" y1="${ay.toFixed(1)}" x2="${left + w}" y2="${ay.toFixed(1)}" stroke="#64748b" stroke-width="1.2" stroke-dasharray="5 4"/>` +
        `<text x="${left + 6}" y="${Math.max(volTop + 11, ay - 4)}" fill="#475569" font-size="10">均量 ${fmt(avgVol)}万手</text>`;
    }

    markup += `<rect id="vp-hi-band" y="${top}" height="${volTop + volH - top}" fill="#2563eb14" visibility="hidden"/>` +
      `<line id="vp-cross-x" y1="${top}" y2="${volTop + volH}" stroke="#64748b" stroke-dasharray="3 3" visibility="hidden"/>` +
      `<line id="vp-cross-y" x1="${left}" x2="${left + w}" stroke="#94a3b8" stroke-dasharray="3 3" visibility="hidden"/>`;

    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.innerHTML = markup;
    $("vp-chart-empty").hidden = true;
    const scaleLabel = vpState.scale_label || (vpState.scale === 240 ? "日线" : `${vpState.scale}分钟`);
    $("vp-chart-period").textContent = `${bars[0].time} — ${bars.at(-1).time} · ${n}根(${scaleLabel})`;
  }

  function showVpAtIndex(idx, clientX = null) {
    if (!vpLayout || !vpState?.bars?.length) return;
    const bars = vpState.bars;
    const i = Math.max(0, Math.min(bars.length - 1, idx));
    const b = bars[i];
    const band = $("vp-hi-band"), cxLine = $("vp-cross-x"), cyLine = $("vp-cross-y");
    const xCenter = vpLayout.cx(i), yClose = vpLayout.py(b.close);
    if (band) {
      band.setAttribute("x", vpLayout.left + i * vpLayout.step);
      band.setAttribute("width", Math.max(vpLayout.step, 2));
      band.setAttribute("visibility", "visible");
    }
    if (cxLine) { cxLine.setAttribute("x1", xCenter); cxLine.setAttribute("x2", xCenter); cxLine.setAttribute("visibility", "visible"); }
    if (cyLine) { cyLine.setAttribute("y1", yClose); cyLine.setAttribute("y2", yClose); cyLine.setAttribute("visibility", "visible"); }
    const rBand = $("vp-ratio-hi-band"), rCross = $("vp-ratio-cross");
    if (rBand && vpRatioLayout) {
      rBand.setAttribute("x", vpRatioLayout.left + i * vpRatioLayout.step);
      rBand.setAttribute("width", Math.max(vpRatioLayout.step, 2));
      rBand.setAttribute("visibility", "visible");
    }
    if (rCross && vpRatioLayout) {
      rCross.setAttribute("x1", vpRatioLayout.cx(i));
      rCross.setAttribute("x2", vpRatioLayout.cx(i));
      rCross.setAttribute("visibility", "visible");
    }

    const tip = $("vp-tooltip");
    const useAmount = vpState.vol_basis === "amount";
    const lotsStr = Number.isFinite(b.volume_lots) ? Math.round(b.volume_lots).toLocaleString("zh-CN") : "—";
    const ratio5Label = useAmount
      ? (vpState.scale === 240 ? "5日额比" : "5日同槽额比")
      : (vpState.scale === 240 ? "5日量比" : "5日同槽量比");
    const ratio5Val = useAmount
      ? (b.amount_ratio_5d != null
        ? `${b.amount_ratio_5d.toFixed(2)}x (前5日同槽均 ${fmt(b.slot_ma5_amount_yi, 0)}亿)`
        : "样本不足5日")
      : (b.vol_ratio_5d != null
        ? `${b.vol_ratio_5d.toFixed(2)}x (前5日同槽均 ${fmt(b.slot_ma5_wan_lots)}万手)`
        : "样本不足5日");
    const ratioRow = `<div><span>${ratio5Label}</span><b>${esc(ratio5Val)}</b></div>`;
    const amtRow = vpState.is_index
      ? `<div><span>成交额</span><b>${b.amount_yi != null ? fmt(b.amount_yi, 2) + "亿" : "—"}</b></div>`
      : `<div><span>成交额 / 均价VWAP</span><b>${b.amount_yi != null ? fmt(b.amount_yi, 3) + "亿" : "—"} / ${fmt(b.vwap)}</b></div>`;
    const prevRatio = useAmount ? b.amount_ratio_prev_day : b.volume_ratio_prev_day;
    const prevVal = useAmount ? b.prev_day_amount_yi : b.prev_day_volume_wan_lots;
    const prevUnit = useAmount ? "亿" : "万手";
    const prevAmtRow = `<div><span>较前一日同时段${useAmount ? "成交额" : "成交量"}</span><b>${
      prevRatio != null
        ? `${prevRatio.toFixed(2)}x (前日 ${fmt(prevVal, prevVal >= 100 ? 0 : 2)}${prevUnit})`
        : "—"}</b></div>`;
    const prevList = (b.prev_days || [])
      .filter(d => d && (useAmount ? d.amount_yi != null : d.volume_wan_lots != null))
      .map(d => {
        const val = useAmount ? d.amount_yi : d.volume_wan_lots;
        return `${(d.date || "").slice(5)}: ${val >= 100 ? val.toFixed(0) : val.toFixed(2)}${prevUnit}`;
      })
      .join(" · ");
    const prevListRow = `<div><span>前5日同槽${useAmount ? "成交额" : "成交量"}</span><b>${esc(prevList || "—")}</b></div>`;
    tip.innerHTML = `<strong>${esc(b.time)} · ${esc(b.relation)}</strong>` +
      `<div><span>开 / 高 / 低 / 收</span><b>${fmt(b.open)} / ${fmt(b.high)} / ${fmt(b.low)} / ${fmt(b.close)}</b></div>` +
      `<div><span>较前收涨跌</span><b>${signed(b.change_pct)}</b></div>` +
      `<div><span>时段内(收/开) / 振幅</span><b>${signed(b.bar_return_pct)} / ${b.amplitude_pct != null ? b.amplitude_pct.toFixed(2) + "%" : "—"}</b></div>` +
      `<div><span>成交量</span><b>${fmt(b.volume_wan_lots)} 万手 (${lotsStr}手)</b></div>` +
      amtRow +
      prevAmtRow +
      prevListRow +
      ratioRow;
    tip.hidden = false;
    const rect = $("vp-chart").getBoundingClientRect();
    const px = clientX != null ? (clientX - rect.left) : (xCenter * rect.width / vpLayout.width);
    tip.style.left = `${Math.min(Math.max(px + 14, 0), Math.max(rect.width - 235, 0))}px`;
    tip.style.top = "16px";
  }

  function hideVpTip() {
    $("vp-tooltip").hidden = true;
    $("vp-hi-band")?.setAttribute("visibility", "hidden");
    $("vp-cross-x")?.setAttribute("visibility", "hidden");
    $("vp-cross-y")?.setAttribute("visibility", "hidden");
    hideVpRatioTip();
  }

  $("vp-chart").addEventListener("pointermove", event => {
    if (!vpLayout) return;
    const rect = $("vp-chart").getBoundingClientRect();
    const xx = (event.clientX - rect.left) * vpLayout.width / rect.width;
    const idx = Math.floor((xx - vpLayout.left) / vpLayout.step);
    showVpAtIndex(idx, event.clientX);
  });
  $("vp-chart").addEventListener("pointerleave", hideVpTip);

  $("vp-tbody").addEventListener("mouseover", event => {
    const tr = event.target.closest("tr[data-idx]");
    if (!tr) return;
    document.querySelectorAll("#vp-tbody tr.active-row").forEach(el => el.classList.remove("active-row"));
    tr.classList.add("active-row");
    showVpAtIndex(Number(tr.dataset.idx));
  });
  $("vp-tbody").addEventListener("mouseleave", () => {
    document.querySelectorAll("#vp-tbody tr.active-row").forEach(el => el.classList.remove("active-row"));
    hideVpTip();
  });

  $("vp-scale-toggle").addEventListener("click", event => {
    const btn = event.target.closest("button[data-scale]");
    if (!btn) return;
    vpScale = Number(btn.dataset.scale);
    document.querySelectorAll("#vp-scale-toggle button[data-scale]").forEach(item => {
      item.classList.toggle("selected", item === btn);
      item.setAttribute("aria-pressed", String(item === btn));
    });
    loadIntraday();
  });

  $("vp-presets").addEventListener("click", event => {
    const btn = event.target.closest("button[data-preset]");
    if (!btn) return;
    const preset = btn.dataset.preset;
    if (preset === "5d") {          // 走 days 参数，由数据源精确切最近N个交易日
      applyVpDefaultRange(vpState?.available_end);
      loadIntraday();
      return;
    }
    vpLastDays = null;
    const anchorEnd = vpState?.available_end || new Date().toISOString().slice(0, 10);
    const anchorStart = vpState?.available_start || "";
    let s = "";
    if (preset === "10d") s = shiftDateStr(anchorEnd, -14);
    else if (preset === "1m") s = shiftDateStr(anchorEnd, -30);
    else if (preset === "prev-month") s = prevMonthStart(anchorEnd);
    else if (preset === "all") s = anchorStart;
    if (anchorStart && s && s < anchorStart) s = anchorStart;
    $("vp-start").value = s;
    $("vp-end").value = anchorEnd;
    setPresetActive(preset);
    loadIntraday();
  });

  $("vp-apply").addEventListener("click", () => { vpLastDays = null; setPresetActive(""); loadIntraday(); });
  $("vp-start").addEventListener("change", () => { vpLastDays = null; setPresetActive(""); });
  $("vp-end").addEventListener("change", () => { vpLastDays = null; setPresetActive(""); });
  $("vp-refresh").addEventListener("click", () => loadIntraday(true));
  $("vp-relation-filter").addEventListener("change", () => { renderVpTable(); drawVpRatioChart(); });
  $("vp-order").addEventListener("change", renderVpTable);

  $("vp-symbol-apply").addEventListener("click", () => {
    const val = $("vp-symbol-input").value.trim();
    if (!val) return;
    vpFollowMain = false;
    vpTarget = val;
    syncIndexButtons(val);
    loadIntraday(false, { resetRange: true });
  });
  $("vp-symbol-input").addEventListener("keydown", event => {
    if (event.key === "Enter") $("vp-symbol-apply").click();
  });
  $("vp-symbol-follow").addEventListener("click", () => {
    vpFollowMain = true;
    vpTarget = selectedTarget;
    $("vp-symbol-input").value = selectedTarget;
    syncIndexButtons("");
    loadIntraday(false, { resetRange: true });
  });
  $("index-quick-btns").addEventListener("click", event => {
    const btn = event.target.closest("button[data-index]");
    if (!btn) return;
    vpFollowMain = false;
    vpTarget = btn.dataset.index;
    $("vp-symbol-input").value = vpTarget;
    syncIndexButtons(vpTarget);
    loadIntraday(false, { resetRange: true });
    $("intraday-panel")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  });

  const _origLoadTarget = loadTarget;
  loadTarget = async function (target) {
    const changed = target !== selectedTarget;
    const p = _origLoadTarget(target);
    if (vpFollowMain) {
      vpTarget = target;
      $("vp-symbol-input").value = target;
      syncIndexButtons("");
      // 切换股票时量价明细必须整体重取（换标的即重置区间），避免残留上一只股票的表格
      await loadIntraday(false, { resetRange: changed });
    }
    return p;
  };

  $("add-stock-btn").addEventListener("click", () => {
    const bar = $("add-stock-bar");
    bar.hidden = !bar.hidden;
    $("add-stock-msg").hidden = true;
    renderCandidateChips([]);
    if (!bar.hidden) $("add-stock-name").focus();
  });
  $("add-stock-cancel").addEventListener("click", () => {
    $("add-stock-bar").hidden = true;
    $("add-stock-msg").hidden = true;
    renderCandidateChips([]);
  });
  function renderCandidateChips(items) {
    const box = $("add-stock-cands");
    box.replaceChildren();
    if (!items || !items.length) { box.hidden = true; return; }
    items.forEach(item => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = `${item.name} · ${String(item.code || item.target.slice(2))}`;
      btn.addEventListener("click", () => saveCustomStock({ code: item.code || item.target.slice(2), name: item.name }));
      box.appendChild(btn);
    });
    box.hidden = false;
  }
  async function saveCustomStock(override = null) {
    const nameInput = $("add-stock-name").value.trim();
    const codeInput = $("add-stock-code").value.trim();
    const name = override ? override.name : nameInput;
    const code = override ? override.code : codeInput;
    const msg = $("add-stock-msg");
    msg.hidden = true;
    renderCandidateChips([]);
    if (!name && !code) {
      msg.textContent = "请输入股票名称（如 江化微）";
      msg.hidden = false;
      return;
    }
    $("add-stock-save").disabled = true;
    $("add-stock-save").textContent = "保存中…";
    try {
      const resp = await fetch("/api/dashboard/custom-targets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code, name }),
      });
      const data = await resp.json();
      if (resp.status === 409 && data.candidates) {
        msg.textContent = data.error || "匹配到多只股票，请选择";
        msg.hidden = false;
        renderCandidateChips(data.candidates);
        return;
      }
      if (!resp.ok) throw new Error(data.detail || data.error || `HTTP ${resp.status}`);
      renderCustomOptions(data.stocks || []);
      $("add-stock-name").value = "";
      $("add-stock-code").value = "";
      $("add-stock-bar").hidden = true;
      renderCandidateChips([]);
      vpFollowMain = true;
      syncIndexButtons("");
      loadTarget(data.stock.target);
    } catch (err) {
      msg.textContent = err.message || "添加失败";
      msg.hidden = false;
    } finally {
      $("add-stock-save").disabled = false;
      $("add-stock-save").textContent = "保存并切换";
    }
  }
  $("add-stock-save").addEventListener("click", () => saveCustomStock());
  $("add-stock-name").addEventListener("keydown", event => { if (event.key === "Enter") saveCustomStock(); });
  $("add-stock-code").addEventListener("keydown", event => { if (event.key === "Enter") saveCustomStock(); });
  $("del-stock-btn").addEventListener("click", async () => {
    if (BUILTIN_TARGETS.has(selectedTarget)) return;
    const toDelete = selectedTarget;
    try {
      const resp = await fetch(`/api/dashboard/custom-targets/${encodeURIComponent(toDelete)}`, { method: "DELETE" });
      const data = await resp.json();
      renderCustomOptions(data.stocks || []);
      vpFollowMain = true;
      syncIndexButtons("");
      loadTarget("sh603019");
    } catch (err) {
      showError(err.message || "移除失败");
    }
  });

  async function initDashboard() {
    try {
      const resp = await fetch("/api/dashboard/custom-targets", { cache: "no-store" });
      if (resp.ok) {
        const data = await resp.json();
        renderCustomOptions(data.stocks || []);
        const matched = [...$("target-select").options].find(option =>
          option.value === requestedTarget || option.value.slice(2) === requestedTarget);
        if (matched) selectedTarget = matched.value;
      }
    } catch (_) {
      /* keep built-in targets */
    }
    applyVpDefaultRange();
    $("vp-symbol-input").value = selectedTarget;
    loadTarget(selectedTarget);
  }
  initDashboard();
})();
