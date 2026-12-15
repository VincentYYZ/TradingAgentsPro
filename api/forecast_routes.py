"""Read-only forecasting dashboard. Main app supplies the existing auth guard."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Query

from api.services import forecast_dashboard_service as service
from api.services import forecast_replay_service

router = APIRouter(prefix="/v1/forecasting", tags=["forecasting"])


@router.get("/replay")
def replay(
    experiment: str = Query(..., min_length=1, max_length=96),
    symbol: str = Query(..., pattern=r"^(sh|sz|bj)\d{6}$"),
    origin: date | None = None,
) -> dict:
    try:
        return forecast_replay_service.replay(experiment, symbol, origin.isoformat() if origin else None)
    except FileNotFoundError as exc:
        raise HTTPException(404, detail="该实验、股票或日期暂无历史预测，请选择已保存的回放节点。") from exc
    except (ValueError, KeyError, TypeError, OSError) as exc:
        raise HTTPException(409, detail="历史预测与快照不一致或记录不完整，不能进行可信回放。") from exc


@router.get("/experiments")
def experiments() -> dict:
    return service.experiments()


@router.get("/dashboard")
def dashboard(
    experiment: str | None = Query(None, min_length=1, max_length=96),
    symbol: str | None = Query(None, pattern=r"^(sh|sz|bj)\d{6}$"),
    split: str = Query("test", pattern=r"^(validation|test)$"),
) -> dict:
    try:
        return service.dashboard(experiment, symbol, split)
    except FileNotFoundError as exc:
        raise HTTPException(404, detail="暂无完整实验，请先完成一次本地滚动验证。") from exc
    except (ValueError, KeyError, TypeError, OSError) as exc:
        raise HTTPException(409, detail="实验文件不完整、参数不匹配或快照校验失败，请检查本地实验。") from exc
