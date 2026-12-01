"""清场交接专用接口：按场地、日期列出相邻两场的交接对，并给出办理建议。

数据本身仍保存在 ``clearance`` 模块中，登记与动作走通用资源接口；
这里只补充按已发布场次串起的交接视图。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.services import service_for
from app.services import clearance_rules as rules

router = APIRouter(prefix="/api/clearance", tags=["清场交接"])


def _service():
    service = service_for("clearance")
    if service is None:  # pragma: no cover - 注册表始终包含该模块
        raise HTTPException(status_code=500, detail="清场确认单模块未注册")
    return service


@router.get("/handover")
def handover(
    venue: str | None = Query(default=None, description="场地名称"),
    date: str | None = Query(default=None, description="日期，例如 2026-09-01"),
    next_slot: str | None = Query(default=None, description="只看某一后一场次（id/赛项/登记编号）"),
) -> dict[str, Any]:
    """清场交接视图：按仍有效的已发布场次串起相邻两场。"""
    return _service().handover_view(venue, date, next_slot)


@router.get("/handover/pairs")
def handover_pairs(
    venue: str | None = Query(default=None),
    date: str | None = Query(default=None),
    next_slot: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    return _service().handover_view(venue, date, next_slot)["交接对"]


@router.get("/occupancies")
def occupancies(
    venue: str = Query(description="场地名称"),
    date: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    """按场地+时间列出最先占用和可继续核准的办理记录。"""
    return rules.build_occupancies(venue, date)
