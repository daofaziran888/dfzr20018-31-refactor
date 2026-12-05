"""仓储准入预核与复检时段预约的可追踪存储。

预核记录保存提交内容快照与共用校验依据，供断线续办、撤回回查使用；
复检时段按日期独占预约，释放前不得承诺给其他批次。
预核与时段存放在独立表中，不进入业务模块统计，也不产生入库记录。
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
import json
import sqlite3
from typing import Any

from app.store import store

# 每日复检时段表；最后一个即“当天最后一个复检时段”
RECHECK_SLOT_SCHEDULE = [
    "09:00-10:00", "10:00-11:00", "11:00-12:00",
    "14:00-15:00", "15:00-16:00", "16:00-17:00",
]

# 时段表中的占用状态
SLOT_FREE = "空闲"
SLOT_BOOKED = "已预约"
SLOT_RELEASED = "已释放"

# 预核记录上的时段状态
SLOT_STATE_NONE = "未预约"
SLOT_STATE_HELD = "保留中"
SLOT_STATE_RELEASED = "已释放"

_SLOT_HINTS = {
    SLOT_STATE_NONE: "未预约复检时段",
    SLOT_STATE_HELD: "仍保留复检时段，可按约定时段安排补检",
    SLOT_STATE_RELEASED: "原复检时段已释放，须与其他待检批次一起重新预约",
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class PrecheckStore:
    """预核与复检时段的持久化；与业务模块共用一个库文件但互不影响。"""

    def __init__(self) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS prechecks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    precheck_no TEXT UNIQUE NOT NULL,
                    module TEXT NOT NULL,
                    batch_ref TEXT,
                    report_ref TEXT,
                    values_json TEXT NOT NULL,
                    basis_json TEXT NOT NULL,
                    errors_json TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    route_message TEXT NOT NULL,
                    slot_date TEXT,
                    slot_name TEXT,
                    slot_status TEXT NOT NULL,
                    followups_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS recheck_slots (
                    slot_date TEXT NOT NULL,
                    slot_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    holder_precheck_no TEXT,
                    batch_ref TEXT,
                    report_ref TEXT,
                    note TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (slot_date, slot_name)
                )
                """
            )

    @staticmethod
    def _connect():
        return sqlite3.connect(store.path, timeout=10)

    # ---- 预核记录 -------------------------------------------------

    def create_precheck(
        self,
        *,
        module: str,
        values: dict[str, Any],
        basis: dict[str, Any],
        errors: list[str],
        decision: str,
        route_message: str,
    ) -> str:
        """登记一条预核：只留校验依据快照，不产生任何入库记录。"""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            seq = db.execute(
                "SELECT COALESCE(MAX(id), 0) + 1 FROM prechecks"
            ).fetchone()[0]
            precheck_no = f"PREC-{datetime.now():%Y%m%d}-{seq:04d}"
            db.execute(
                "INSERT INTO prechecks (id, precheck_no, module, batch_ref, report_ref,"
                " values_json, basis_json, errors_json, decision, route_message,"
                " slot_status, followups_json, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    seq, precheck_no, module,
                    values.get("批次编号"), values.get("关联检测报告"),
                    json.dumps(values, ensure_ascii=False),
                    json.dumps(basis, ensure_ascii=False),
                    json.dumps(list(errors), ensure_ascii=False),
                    decision, route_message,
                    SLOT_STATE_NONE, "[]", _now(),
                ),
            )
        return precheck_no

    def get_precheck(self, precheck_no: str) -> dict[str, Any] | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT precheck_no, module, batch_ref, report_ref, values_json, basis_json,"
                " errors_json, decision, route_message, slot_date, slot_name, slot_status,"
                " followups_json, created_at FROM prechecks WHERE precheck_no=?",
                (precheck_no,),
            ).fetchone()
        return self._to_precheck(row) if row else None

    def list_prechecks(
        self,
        *,
        batch: str | None = None,
        report: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT precheck_no, module, batch_ref, report_ref, values_json, basis_json,"
            " errors_json, decision, route_message, slot_date, slot_name, slot_status,"
            " followups_json, created_at FROM prechecks"
        )
        clauses, params = [], []
        if batch:
            clauses.append("batch_ref=?")
            params.append(batch)
        if report:
            clauses.append("report_ref=?")
            params.append(report)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC"
        with closing(self._connect()) as db:
            rows = db.execute(sql, params).fetchall()
        return [self._to_precheck(row) for row in rows]

    def record_followup(self, precheck_no: str, followup: dict[str, Any]) -> bool:
        """把旧入口（登记/确认）的实际返回挂到预核上。

        预核只是历史依据，续办时仍以实时校验为准；这里只负责让
        “旧预核依据”和“本次实际返回”可以相互回查。
        """
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT followups_json FROM prechecks WHERE precheck_no=?",
                (precheck_no,),
            ).fetchone()
            if row is None:
                return False
            followups = json.loads(row[0])
            followups.append(followup)
            db.execute(
                "UPDATE prechecks SET followups_json=? WHERE precheck_no=?",
                (json.dumps(followups, ensure_ascii=False), precheck_no),
            )
        return True

    @staticmethod
    def _to_precheck(row) -> dict[str, Any]:
        (precheck_no, module, batch_ref, report_ref, values_json, basis_json,
         errors_json, decision, route_message, slot_date, slot_name, slot_status,
         followups_json, created_at) = row
        return {
            "预核编号": precheck_no,
            "模块": module,
            "批次编号": batch_ref,
            "关联检测报告": report_ref,
            "提交内容": json.loads(values_json),
            "校验依据": json.loads(basis_json),
            "错误": json.loads(errors_json),
            "准入结论": decision,
            "登记口径回执": route_message,
            "复检日期": slot_date,
            "复检时段": slot_name,
            "时段状态": slot_status,
            "时段提示": _SLOT_HINTS.get(slot_status, ""),
            "后续记录": json.loads(followups_json),
            "登记时间": created_at,
        }

    # ---- 复检时段 -------------------------------------------------

    def book_slot(
        self,
        *,
        precheck_no: str,
        slot_date: str,
        slot_name: str,
        batch_ref: str,
        report_ref: str,
    ) -> tuple[bool, str]:
        """预约复检时段；同时段已被其他预核持有时返回冲突，绝不重复承诺。"""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT holder_precheck_no, batch_ref, status FROM recheck_slots"
                " WHERE slot_date=? AND slot_name=?",
                (slot_date, slot_name),
            ).fetchone()
            if row and row[2] == SLOT_BOOKED and row[0] != precheck_no:
                return False, (
                    f"复检时段 {slot_date} {slot_name} 已被批次 {row[1]}"
                    f"（预核 {row[0]}）预约"
                )
            if row:
                db.execute(
                    "UPDATE recheck_slots SET status=?, holder_precheck_no=?, batch_ref=?,"
                    " report_ref=?, note=?, updated_at=?"
                    " WHERE slot_date=? AND slot_name=?",
                    (SLOT_BOOKED, precheck_no, batch_ref, report_ref, "", _now(),
                     slot_date, slot_name),
                )
            else:
                db.execute(
                    "INSERT INTO recheck_slots VALUES (?,?,?,?,?,?,?,?)",
                    (slot_date, slot_name, SLOT_BOOKED, precheck_no, batch_ref,
                     report_ref, "", _now()),
                )
            db.execute(
                "UPDATE prechecks SET slot_date=?, slot_name=?, slot_status=?"
                " WHERE precheck_no=?",
                (slot_date, slot_name, SLOT_STATE_HELD, precheck_no),
            )
        return True, f"已预约复检时段 {slot_date} {slot_name}"

    def release_slots_for_report(self, report_ref: str, *, keep: bool) -> list[str]:
        """检测报告被撤回时处理其预核持有的复检时段。

        keep=True（撤回备注标明“补检”）时段保留，批次仍可按原时段补检；
        否则时段释放，批次须与其他待检批次一起重新预约。
        返回涉及的预核编号。
        """
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT slot_date, slot_name, holder_precheck_no FROM recheck_slots"
                " WHERE report_ref=? AND status=?",
                (report_ref, SLOT_BOOKED),
            ).fetchall()
            for slot_date, slot_name, holder in rows:
                if keep:
                    db.execute(
                        "UPDATE recheck_slots SET note=?, updated_at=?"
                        " WHERE slot_date=? AND slot_name=?",
                        (f"检测报告 {report_ref} 已撤回（待补检），时段保留", _now(),
                         slot_date, slot_name),
                    )
                else:
                    db.execute(
                        "UPDATE recheck_slots SET status=?, note=?, updated_at=?"
                        " WHERE slot_date=? AND slot_name=?",
                        (SLOT_RELEASED, f"检测报告 {report_ref} 已撤回，时段释放", _now(),
                         slot_date, slot_name),
                    )
                    db.execute(
                        "UPDATE prechecks SET slot_status=? WHERE precheck_no=?",
                        (SLOT_STATE_RELEASED, holder),
                    )
        return [row[2] for row in rows]

    def slots_for_date(self, slot_date: str) -> list[dict[str, Any]]:
        """当天的全部时段及其实际归属，供质检页面与库管回看。"""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT slot_name, status, holder_precheck_no, batch_ref, report_ref,"
                " note, updated_at FROM recheck_slots WHERE slot_date=?",
                (slot_date,),
            ).fetchall()
        booked = {row[0]: row for row in rows}
        slots = []
        for name in RECHECK_SLOT_SCHEDULE:
            row = booked.get(name)
            if row is None:
                slots.append({
                    "日期": slot_date, "时段": name, "状态": SLOT_FREE,
                    "持有预核": None, "批次编号": None, "关联检测报告": None,
                    "备注": "", "更新时间": None,
                })
            else:
                slots.append({
                    "日期": slot_date, "时段": name, "状态": row[1],
                    "持有预核": row[2], "批次编号": row[3],
                    "关联检测报告": row[4], "备注": row[5], "更新时间": row[6],
                })
        return slots

    def slots_for_report(self, report_ref: str) -> list[dict[str, Any]]:
        """某检测报告关联预核所持有的全部时段（含已释放的历史归属）。"""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT slot_date, slot_name, status, holder_precheck_no, batch_ref,"
                " report_ref, note, updated_at FROM recheck_slots WHERE report_ref=?"
                " ORDER BY slot_date DESC, slot_name",
                (report_ref,),
            ).fetchall()
        return [
            {
                "日期": row[0], "时段": row[1], "状态": row[2], "持有预核": row[3],
                "批次编号": row[4], "关联检测报告": row[5],
                "备注": row[6], "更新时间": row[7],
            }
            for row in rows
        ]


precheck_store = PrecheckStore()
