# -*- coding: utf-8 -*-
"""重建「东财二级行业 × 沪深主板可交易股票」快照（data_cache_xu/em_industry_universe.json）。

用法：`.venv/bin/python scripts/build_em_industry_universe.py`
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tradingagents.xu.em_industry import DEFAULT_TOP_N, build_snapshot, catalog  # noqa: E402


def main() -> None:
    cache_dir = ROOT / "data_cache_xu"
    snap = build_snapshot(cache_dir, top_n=DEFAULT_TOP_N)
    info = catalog(snap)
    print(f"date={snap['date']} universe={snap['count']} industries={info['count']}")
    for row in info["industries"][:10]:
        print(f"  {row['industry']}: members={row['members']} selected={row['selected']}")


if __name__ == "__main__":
    main()
