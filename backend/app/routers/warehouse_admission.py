"""仓储准入预核与复检时段接口。

预核与登记共用同一份校验依据，只留快照不产生入库记录；
既有登记/动作写入口的表单与错误优先顺序不变。
本路由必须先于通用资源路由注册，避免具体路径被 /{module}/{entry_id} 抢占。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.prechecks import RECHECK_SLOT_SCHEDULE, precheck_store
from app.schemas import PrecheckPayload, PrecheckResult
from app.services import service_for
from app.services.warehouse import WarehouseService
from app.store import store

router = APIRouter(prefix="/api", tags=["仓储准入预核"])


def _warehouse_service() -> WarehouseService:
    service = service_for("warehouse")
    if not isinstance(service, WarehouseService):
        raise HTTPException(status_code=500, detail="仓储服务未注册")
    return service


@router.post("/warehouse/precheck", response_model=PrecheckResult)
def warehouse_precheck(payload: PrecheckPayload) -> PrecheckResult:
    """入库准入预核：复用登记的校验依据，不产生入库记录。

    可选预约复检时段（slot_name 缺省为当天最后一个时段）；
    时段按日期独占，已被预约时返回当前归属，不会重复承诺。
    """
    service = _warehouse_service()
    ok, message, precheck = service.precheck(
        payload.values, payload.slot_date, payload.slot_name)
    return PrecheckResult(ok=ok, message=message, precheck=precheck)


@router.get("/warehouse/prechecks")
def list_prechecks(
    batch: str | None = Query(default=None),
    report: str | None = Query(default=None),
) -> dict[str, Any]:
    """预核列表：可按批次编号或检测报告登记编号回查旧预核。"""
    items = precheck_store.list_prechecks(batch=batch, report=report)
    return {"items": items, "total": len(items)}


@router.get("/warehouse/prechecks/{precheck_no}")
def get_precheck(precheck_no: str) -> dict[str, Any]:
    """旧预核回看：校验依据、复检时段去向与后续实际返回相互可查。"""
    precheck = precheck_store.get_precheck(precheck_no)
    if precheck is None:
        raise HTTPException(status_code=404, detail=f"预核 {precheck_no} 不存在")
    return precheck


@router.get("/warehouse/recheck_slots")
def recheck_slots(day: str | None = Query(default=None)) -> dict[str, Any]:
    """当天（或指定日）复检时段表及其实际归属，质检页面同样可读。"""
    slot_date = (day or "").strip() or date.today().isoformat()
    return {
        "date": slot_date,
        "schedule": RECHECK_SLOT_SCHEDULE,
        "slots": precheck_store.slots_for_date(slot_date),
    }


@router.get("/quality_test/{entry_id}/withdrawal_impact")
def withdrawal_impact(entry_id: int) -> dict[str, Any]:
    """撤回影响回查：该检测报告关联的预核、受影响待办与时段归属。"""
    service = service_for("quality_test")
    entry = service.get_entry(entry_id) if service else None
    if entry is None:
        raise HTTPException(status_code=404, detail=f"检测报告 {entry_id} 不存在或已归档")
    report_ref = entry.get("登记编号")
    affected_todos = [
        row for row in store.rows("warehouse")
        if str(row.get("关联检测报告", "")) == str(report_ref) and row.get("pending")
    ]
    return {
        "report": entry,
        "prechecks": precheck_store.list_prechecks(report=report_ref),
        "affected_todos": affected_todos,
        "slots": precheck_store.slots_for_report(str(report_ref)),
    }
