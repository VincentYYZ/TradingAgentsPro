# -*- coding: utf-8 -*-
"""手动/定时执行「自选股池（前一交易日成交量前20/东财二级行业）」维护任务。

默认由后端内置调度每天 08:00–20:00 每 10 分钟自动执行；也可单独运行：
`.venv/bin/python scripts/xu_volume_pool_job.py [--no-llm]`
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tradingagents.xu import volume_pool  # noqa: E402


def main() -> None:
    use_llm = "--no-llm" not in sys.argv
    pool = volume_pool.run_daily_job(use_llm=use_llm)
    print(f"date={pool['date']} industries={pool['count']} stocks={pool['stock_count']} "
          f"run_date={pool['last_run_date']} status={pool['last_attempt_status']}")
    llm = pool.get("llm") or {}
    print(f"llm ok={llm.get('ok')} model={llm.get('model')}")
    if llm.get("summary"):
        print(llm["summary"])


if __name__ == "__main__":
    main()
