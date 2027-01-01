# AGENTS.md（本机运行备忘）

## 快速启动

```bash
cd /home/ai/data1/Learning/TradingAgents-AShare

# 后端（API + 内置调度器），端口 8002（8000 被本机 vLLM 占用）
nohup .venv/bin/python -m uvicorn api.main:app --host 0.0.0.0 --port 8002 > /tmp/ta_8002.log 2>&1 &
echo $! > /tmp/ta_8002.pid

# 前端（改了 frontend/src 后需重新构建，产物 frontend/dist 由后端直接托管）
cd frontend && npm run build && cd ..

# 前端单元测试（vitest，src/utils、src/components 下的 *.test.ts）
cd frontend && npx vitest run && cd ..

# 验证
curl -s http://127.0.0.1:8002/healthz
```

- 登录：`yongzhouyuan11@gmail.com` + 登录页显示的开发环境验证码（未配置 SMTP 时后端直接返回 `dev_code`）
- LLM：`.env` 指向本机 vLLM（`http://127.0.0.1:8000/v1`，模型 `Local_model`）
- 数据库：`tradingagents.db`（SQLite，含历史报告/用户）

## 测试

```bash
.venv/bin/python -m pytest tests/test_xu_rules.py tests/test_xu_service.py tests/test_xu_direct_provider.py -q
.venv/bin/python -m pytest tests/test_deepseek_patch_regression.py -q
```

已知上游遗留失败（与本地改动无关，纯净上游同样失败）：
`test_portfolio_import.py`（2，引用了已移除的 `_run_scheduled_job`）、`test_intent_parser.py`（3，默认 horizons/提示词不符）、
`test_stock_map_fast_path.py`（1，缓存路径）、`test_scheduled_queue.py`（挂起）。

## 徐老师选股（xu）模块

- 代码：`tradingagents/xu/`（indicators / xu_rules / datasource / sectors / sector_index / scan / service / digest）、
  `tradingagents/dataflows/providers/xu_direct_provider.py`（已注册进 provider registry）、`api/xu_routes.py`（`/v1/xu/*`）、
  前端页面 `frontend/src/pages/Xu.tsx`（路由 `/xu`，侧边栏「徐老师选股」）。
- 缓存/数据：`data_cache_xu/`（kline、stock_list.csv、sw_industry.json、portfolio.json、digest_stats.json）。
- 个股收藏：仓库根目录 `xu_stock_favorites.json` 可提交至 Git；首次使用合并本机旧的
  `data_cache_xu/stock_favorites.sqlite3`，旧库保留，之后以 JSON 为准。收藏变更不会自动
  commit/push，跨机器需手动提交、推送和拉取；同步时注意仓库可见性及 Git 冲突。
  可用 `XU_STOCK_FAVORITES_FILE` 指定其他文件，使用 `XU_CACHE_DIR` 隔离旧库和迁移标记。
- 徐老师日报目录：`XU_REPORT_DIR`（默认自动探测 `../徐老师/日报` 或 `../股票投资/徐老师/日报`）。
- 持仓日报：前端「生成持仓日报」按钮 / `POST /v1/xu/digest` / CLI `python -m tradingagents.xu.digest [日期|backfill 起始日]`，
  写入 `reports` 表（symbol=持仓日报，同日幂等更新）。

> 说明：本目录为从 Mac 部分拷贝的副本（缺失子目录已用上游 d96a5e58 补齐），
> `tradingagents/xu/*` 与前端「徐老师选股」页面为按 xu-agent 源码 + 移植版测试/文档/数据库日报样例重建，
> 已通过全部 27 个 xu 测试与真实行情回归（比亚迪=100%、中科曙光/江化微/立讯精密/海天味业/中微公司日报字段逐项一致）。

## 宏观数据看板（macro）模块

- 代码：`tradingagents/macro/`（fetchers.py 采集层 + service.py 分区聚合/缓存）、`api/macro_routes.py`（`/v1/macro/*`）、
  前端页面 `frontend/src/pages/Macro.tsx`（路由 `/macro`，侧边栏「宏观数据」，图标 Globe2）。
- 数据源：海外走 yfinance（逐个拉取，批量 yf.download 在本机会触发 TLS 报错）；
  国内走 akshare（信号量限流 3）+ 腾讯直连（复用 `tradingagents/xu/datasource.py`）。
- Section 接口：`/v1/macro/overseas|cn-market|futures|funds|options|rates|macro-monthly|flows|holders|valuation`，
  另有 `/v1/macro/dashboard`（全量汇总）与 `POST /v1/macro/memo/clear`（清缓存）；均支持 `?force=true` 绕过缓存。
- 缓存：进程内 TTL memo（2~60 分钟不等）+ 磁盘 `data_cache_macro/`（月度宏观/估值/增减持/海外兜底/ETF 份额快照历史）。
  ETF 份额为「每日快照累积」，5日/20日净申购随积累自动出现。
- 已知口径问题：QVIX 各源新鲜度不一（service 内择优，卡片标注数据日）；`repo_rate_hist` 常报 `frValueMap` 错，
  已降级 `repo_rate_query`（无 FDR/DR007 定盘列）；基差用「新浪主力连续 vs 指数收盘」，换月有跳变。
- 快速验证：`curl -s http://127.0.0.1:8002/v1/macro/futures | head -c 300`。

## 东财二级行业精选（大盘看板）

- 快照：`data_cache_xu/em_industry_universe.json`（沪深主板可交易股票，剔除科创/创业板/北交所/ST/停牌），
  由 `scripts/build_em_industry_universe.py` 重建（腾讯行情 + 东财 F10 `RPT_F10_BASIC_ORGINFO`）。
- 接口：`GET /v1/xu/em-industries`、`GET /v1/xu/em-industry/{行业}/stocks`（市值前20 ∪ 成交量前20）、
  `GET /v1/xu/em-sectors-overview`（东财二级行业板块概览，等权合成指数 + 徐氏引擎）。
- 前端「大盘看板」的板块概览已改为东财二级行业，点击行业名显示该行业精选股票。

## 自选股池（08:00–20:00 每10分钟成交量前20）

- 模块：`tradingagents/xu/volume_pool.py`；快照 `data_cache_xu/volume_top20_pool.json`
  （每个东财二级行业取前一交易日成交量前 20，沪深主板口径，剔除科创/创业板/北交所/ST/停牌）。
- 定时：后端 `api/main.py` 内置 `_xu_volume_pool_loop`，每天 08:00–20:00（Asia/Shanghai）每 10 分钟自动执行；
  完成后调用本地 8000 端口模型（`TA_BASE_URL`/`TA_LLM_QUICK`，默认 Local_model）
  生成维护说明写入 `llm.summary`（选股结果未变化时复用上次说明，避免重复调用）。
- 接口：`GET /v1/xu/volume-pool`、`GET /v1/xu/volume-pool/{行业}`、`POST /v1/xu/volume-pool/refresh`。
- 前端「大盘看板」点击行业后展示：自选股池（昨日成交量前20，仅沪深主板口径，不按持仓过滤）→ 该行业持仓股票 → 行业精选股票。
- 前端「徐老师选股」的「我的持仓」标签页已下线；`portfolio.json` 与相关接口保留。
- 手动运行：`.venv/bin/python scripts/xu_volume_pool_job.py [--no-llm]`。

## 页面数据每 10 分钟定时刷新（08:00–20:00，缓存预热）

- 后端 `api/main.py` 内置 `_xu_page_refresh_loop`：每天 08:00–20:00（Asia/Shanghai）每 10 分钟执行
  `tradingagents.xu.service.refresh_page_caches()`；窗口内启动时若缓存过期会立即补跑。
- 刷新内容：东财二级快照 `em_industry_universe.json`（腾讯行情 + 东财 F10）→ 用快照更新
  `kline/*.csv` 当日 bar（`em_industry.sync_klines_from_snapshot`）→ 重算并覆盖
  `em_sectors_overview.json`（板块概览）与 `sector_rotation_curves.json`（板块轮动曲线）→ 刷新三指数 K 线/大盘快照。
- 页面接口（`em-sectors-overview` / `sector-rotation` / `em-industries` / `em-industry/{行业}/stocks`）
  直接读取磁盘缓存，TTL 12 分钟（10 分钟刷新 + 2 分钟容错），用户打开页面秒开，无需手动刷新；手动按钮仍可用 `force=true`。
- 状态/手动触发：`GET /v1/xu/refresh-status`、`POST /v1/xu/refresh-caches`；
  状态文件 `data_cache_xu/page_refresh_status.json`（约 60 秒/次）。
- 与自选股池、涨停统计任务共用 `_xu_cache_lock`，避免并发重建快照。

## 每日涨停统计（/limit-up 页面）

- 模块：`tradingagents/limit_up.py`（东财 push2ex 四池：涨停/炸板/跌停/昨涨停）+ `api/limit_up_routes.py`；
  存储 `data_cache_limit_up/daily/YYYY-MM-DD.json` + `history.json`（含情绪指标：涨停/炸板/跌停家数、
  炸板率、最高连板、连板梯队、晋级率、昨涨停今日均涨、行业分布）。
- 定时：后端 `_limit_up_daily_loop` 每个交易日 08:00–20:00（Asia/Shanghai）每 10 分钟自动统计（开盘前跳过）；窗口内启动会补跑。
- 接口：`GET /v1/limit-up/overview?date=`、`/history`、`/status`、`POST /v1/limit-up/refresh?date=`。
- 前端：`frontend/src/pages/LimitUp.tsx`（路由 `/limit-up`，侧边栏「涨停统计」），
  含趋势图、连板梯队、行业分布、四池表格与「仅沪深主板」筛选。
