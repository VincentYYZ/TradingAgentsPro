# -*- coding: utf-8 -*-
"""申万 31 个一级行业：官方分类表（.xls）→ 每只股票当前所属一级行业，带本地缓存。

数据源：申万宏源官网公开文件
https://www.swsresearch.com/swindex/pdf/SwClass2021/StockClassifyUse_stock.xls
（6 位层级码：一级=前 2 位 + 0000；官方只发代码不发名称，名称表按代码前缀映射）

移植自 xu-agent（`xuagent/sectors.py`）。
"""
from __future__ import annotations

import io
import json
import time
from pathlib import Path

import pandas as pd
import requests

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
SW_XLS_URL = "https://www.swsresearch.com/swindex/pdf/SwClass2021/StockClassifyUse_stock.xls"


def _fetch_sw_xls(timeout: int = 60) -> bytes:
    """下载申万官方分类表（走 datasource 的直连优先/代理兜底；SSL 异常时降级 verify=False）。"""
    from .datasource import _DIRECT, _PROXY

    last = None
    for sess, verify in ((_DIRECT, True), (_PROXY, True), (_DIRECT, False), (_PROXY, False)):
        try:
            r = sess.get(SW_XLS_URL, headers={"User-Agent": UA}, timeout=timeout, verify=verify)
            r.raise_for_status()
            return r.content
        except requests.exceptions.SSLError:
            last = "SSL"
            continue
        except Exception as e:  # noqa: BLE001
            last = e
    raise RuntimeError(f"申万分类表下载失败：{last}")


# 申万 2021 版 31 个一级行业（代码前 2 位 -> 名称；已用平安银行/茅台/宁德时代等验证）
SW_L1_MAP = {
    "11": "农林牧渔", "22": "基础化工", "23": "钢铁", "24": "有色金属",
    "27": "电子", "28": "汽车", "33": "家用电器", "34": "食品饮料",
    "35": "纺织服饰", "36": "轻工制造", "37": "医药生物", "41": "公用事业",
    "42": "交通运输", "43": "房地产", "45": "商贸零售", "46": "社会服务",
    "48": "银行", "49": "非银金融", "51": "综合", "61": "建筑材料",
    "62": "建筑装饰", "63": "电力设备", "64": "机械设备", "65": "国防军工",
    "71": "计算机", "72": "传媒", "73": "通信", "74": "煤炭",
    "75": "石油石化", "76": "环保", "77": "美容护理",
}
SW_L1_LIST = list(SW_L1_MAP.values())


def build_sw_cache(cache_dir: Path, force: bool = False) -> dict:
    """构建/刷新 申万一级行业映射缓存。返回 {code: 行业名}。"""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    fp = cache_dir / "sw_industry.json"
    if not force and fp.exists():
        try:
            d = json.loads(fp.read_text(encoding="utf-8"))
            if d.get("industries") and d.get("updated"):
                return d["industries"]
        except Exception:  # noqa: BLE001
            pass

    content = _fetch_sw_xls()
    df = pd.read_excel(io.BytesIO(content))
    df = df.rename(columns={"股票代码": "code", "计入日期": "start_date", "行业代码": "industry_code"})
    df["code"] = df["code"].astype(str).str.zfill(6)
    df["industry_code"] = df["industry_code"].astype(str).str.zfill(6)
    df["start_date"] = pd.to_datetime(df["start_date"], errors="coerce")
    df = df.sort_values(["code", "start_date"])
    latest = df.groupby("code").tail(1)  # 每只股票最后一次分类调整 = 当前归属

    industries = {}
    for code, icode in zip(latest["code"], latest["industry_code"]):
        name = SW_L1_MAP.get(icode[:2])
        if name:
            industries[code] = name

    fp.write_text(
        json.dumps(
            {"updated": time.strftime("%Y-%m-%d %H:%M:%S"), "source": SW_XLS_URL,
             "industries": industries},
            ensure_ascii=False, indent=1,
        ),
        encoding="utf-8",
    )
    return industries


def load_sw_cache(cache_dir: Path) -> dict:
    fp = Path(cache_dir) / "sw_industry.json"
    if fp.exists():
        try:
            d = json.loads(fp.read_text(encoding="utf-8"))
            if d.get("industries"):
                return d["industries"]
        except Exception:  # noqa: BLE001
            pass
    try:
        return build_sw_cache(cache_dir)
    except Exception:  # noqa: BLE001
        return {}


def sw_cache_meta(cache_dir: Path) -> dict:
    fp = Path(cache_dir) / "sw_industry.json"
    if not fp.exists():
        return {"updated": None, "count": 0}
    try:
        d = json.loads(fp.read_text(encoding="utf-8"))
        return {"updated": d.get("updated"), "count": len(d.get("industries", {}))}
    except Exception:  # noqa: BLE001
        return {"updated": None, "count": 0}
