"""仓储管理领域服务：登记与确认共用同一份检测报告校验依据。

报告准入只认登记编号：内容相同而编号不同的报告不共享使用资格。
预核只输出校验依据与结论，不产生入库记录，也不给旧登记入口增加必填参数。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.prechecks import RECHECK_SLOT_SCHEDULE, precheck_store
from app.services.base import BaseModuleService
from app.store import store


def report_admission_basis(report_ref: Any) -> dict[str, Any]:
    """仓储准入的校验依据：草稿登记、提交确认与准入预核共用同一份判断。

    只按登记编号定位报告；编号不同即使内容相同也不合并使用资格。
    返回的依据可持久化、可回查，空关联保持既有的可选行为（不产生错误）。
    """
    basis: dict[str, Any] = {
        "关联检测报告": report_ref,
        "报告存在": None,
        "报告状态": None,
        "错误": [],
        "核验时间": datetime.now().isoformat(timespec="seconds"),
    }
    if report_ref:
        report = store.find_by_field("quality_test", "登记编号", report_ref)
        if report is None:
            basis["报告存在"] = False
            basis["错误"].append(f"检测报告 {report_ref} 不存在")
        else:
            basis["报告存在"] = True
            basis["报告状态"] = report.get("status")
            if report.get("status") != "已确认":
                basis["错误"].append(
                    f"检测报告 {report_ref} 状态为 {report.get('status')}，需先确认检测结果"
                )
    return basis


def _resolve_recheck_slot(
    slot_date: str | None, slot_name: str | None
) -> tuple[str | None, str | None, str | None]:
    """归一化复检时段请求；缺省时段为当天最后一个复检时段。"""
    day = (slot_date or "").strip() or date.today().isoformat()
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        return None, None, f"复检日期 {day} 格式应为 YYYY-MM-DD"
    name = (slot_name or "").strip()
    if name in ("", "last", "最后", "最后一个"):
        name = RECHECK_SLOT_SCHEDULE[-1]
    if name not in RECHECK_SLOT_SCHEDULE:
        return None, None, f"未知复检时段 {name}，可选：{'、'.join(RECHECK_SLOT_SCHEDULE)}"
    return day, name, None


class WarehouseService(BaseModuleService):
    MODULE = "warehouse"
    ENTITY = "入库记录"
    OPERATION_TERM = "登记入库"
    LIST_FIELDS = ["批次编号", "入库数量", "仓储条件", "入库日期", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["批次编号", "入库数量", "仓储条件"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记入库": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
    ACTION_HOLD = None

    # ---- 共用校验依据：草稿登记阶段（错误文案与顺序保持原样） ----
    def _validate_entry(self, values: dict[str, Any]) -> list[str]:
        return list(report_admission_basis(values.get("关联检测报告"))["错误"])

    # ---- 共用校验依据：确认阶段（错误文案与触发条件保持原样） ----
    def _validate_action(self, entry: dict[str, Any], action: str) -> str | None:
        if action in ("登记入库", "提交确认"):
            basis = report_admission_basis(entry.get("关联检测报告"))
            # 与重构前一致：仅拦截“报告存在但未确认”，引用缺失不在此阶段报错
            if basis["报告存在"] and basis["报告状态"] != "已确认":
                return f"检测报告 {entry.get('关联检测报告')} 未确认，无法{action}"
        return None

    # ---- 准入预核：与登记共用校验管线，只留依据，不产生入库记录 ----
    def precheck(
        self,
        values: dict[str, Any],
        slot_date: str | None = None,
        slot_name: str | None = None,
    ) -> tuple[bool, str, dict[str, Any]]:
        errors = self._validate_all(values)
        basis = report_admission_basis(values.get("关联检测报告"))
        decision = "通过" if not errors else "未通过"
        # 登记口径回执：与旧登记入口在相同输入下会返回的文案逐字一致
        route_message = (
            f"{self.ENTITY}已登记" if not errors
            else f"缺少必填字段：{'、'.join(errors)}"
        )
        precheck_no = precheck_store.create_precheck(
            module=self.MODULE,
            values=values,
            basis=basis,
            errors=errors,
            decision=decision,
            route_message=route_message,
        )
        ok = not errors
        parts = [
            "准入预核通过（未产生入库记录）" if not errors
            else f"准入预核未通过：{route_message}"
        ]
        if slot_date is not None or slot_name is not None:
            day, name, slot_error = _resolve_recheck_slot(slot_date, slot_name)
            if slot_error:
                ok = False
                parts.append(slot_error)
            else:
                booked, book_message = precheck_store.book_slot(
                    precheck_no=precheck_no,
                    slot_date=day,
                    slot_name=name,
                    batch_ref=str(values.get("批次编号") or ""),
                    report_ref=str(values.get("关联检测报告") or ""),
                )
                if not booked:
                    ok = False
                parts.append(book_message)
        return ok, "；".join(parts), precheck_store.get_precheck(precheck_no)

    # ---- 旧入口联动：持旧预核续办时留下相互可查的痕迹 ----
    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, errors = super()._create_entry(values)
        if entry is not None:
            precheck_no = str(values.get("预核编号") or "").strip()
            if precheck_no:
                # 可选关联，不是新增的必填参数；仅用于回查
                entry["预核编号"] = precheck_no
        return entry, errors

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, errors = super().create_entry(values)
        precheck_no = str(values.get("预核编号") or "").strip()
        if precheck_no:
            # 续办仍以实时校验为准（上面已完成），这里只记录本次实际返回
            route_message = (
                f"{self.ENTITY}已登记" if entry is not None
                else f"缺少必填字段：{'、'.join(errors)}"
            )
            precheck_store.record_followup(precheck_no, {
                "操作": "草稿登记",
                "时间": datetime.now().isoformat(timespec="seconds"),
                "结果": "成功" if entry is not None else "失败",
                "本次实际返回": route_message,
                "本次校验依据": report_admission_basis(values.get("关联检测报告")),
                "入库记录id": entry.get("id") if entry else None,
            })
        return entry, errors

    def run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry, message = super().run_action(entry_id, action, remark)
        target = entry if entry is not None else self.get_entry(entry_id)
        precheck_no = (target or {}).get("预核编号")
        if precheck_no:
            precheck_store.record_followup(precheck_no, {
                "操作": action,
                "时间": datetime.now().isoformat(timespec="seconds"),
                "结果": "成功" if entry is not None else "失败",
                "本次实际返回": message,
                "本次校验依据": report_admission_basis((target or {}).get("关联检测报告")),
                "入库记录id": entry_id,
            })
        return entry, message
