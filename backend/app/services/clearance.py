"""清场确认单领域服务：把同一场地相邻两场的清场交接串成可核实的凭据。

确认单只覆盖所列的场地和相邻场次；后一场取消或夹在中间的一场取消时，
相邻关系会变化，必须在开场前重新核实。已经据确认单开场的场次会在场次
记录上留下 ``开场采用记录``，赛后可以回查开场时到底用了哪一张确认单。
"""
from __future__ import annotations

import re
from typing import Any

from app.services import clearance_rules as rules
from app.services.base import BaseModuleService


def _parse_remainder(remainder: str) -> dict[str, Any]:
    """从补充报文里解析现场补报的清场完成时间、签认人等字段。"""
    parsed: dict[str, Any] = {}
    patterns = (
        ("清场完成时间", r"(?:清场完成时间|清场完毕时间|清场完成|清场时间)\s*[:：]?\s*([0-9]{4}[-/][0-9]{1,2}[-/][0-9]{1,2}(?:[ T][0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?)?)"),
        ("预留截止时间", r"(?:预留截止时间|保留截止时间|延续至)\s*[:：]?\s*([0-9]{4}[-/][0-9]{1,2}[-/][0-9]{1,2}(?:[ T][0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?)?)"),
        ("现场签认人", r"(?:现场签认人|签认人|签字人|现场负责人)\s*[:：]?\s*([^\s，,；;]+)"),
        ("签字状态", r"(?:签字状态|现场签字|签认状态)\s*[:：]?\s*([^\s，,；;]+)"),
    )
    for field, pattern in patterns:
        matched = re.search(pattern, remainder)
        if matched:
            parsed[field] = matched.group(1)
    return parsed


class ClearanceService(BaseModuleService):
    MODULE = "clearance"
    ENTITY = "清场确认单"
    OPERATION_TERM = "核验清场"
    ACTION_HOLD = None
    LIST_FIELDS = list(rules.CLEARANCE_FIELDS)
    REQUIRED_FIELDS = ["场地名称", "前一场次", "后一场次", "申请开场时间"]
    STATUS_ORDER = ["待确认", "已预留", "已确认", "草稿", "已撤回", "已退回"]
    ACTION_RULES = {
        "核验清场": "已确认",
        "确认清场": "已确认",
        "核实清场": "已确认",
        "补报清场完成": "已确认",
        "提交确认": "待确认",
        "延续预留": "已预留",
        "延长预留": "已预留",
        "保留预留": "已预留",
        "退回重排": "已退回",
        "退回调度": "已退回",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = [
        "退回重排", "退回调度", "撤回记录",
    ]

    # ---------- 字段归一 ----------

    def _normalize_values(self, values: dict[str, Any]) -> dict[str, Any]:
        values = rules.normalize_clearance_values(values)
        target = rules.resolve_slot(values.get("后一场次"), values.get("场地名称"))
        if target is not None:
            values["后一场次"] = target.get("id")
            values.setdefault("后一场次ID", target.get("id"))
            values.setdefault("所属赛项", target.get("所属赛项"))
            values.setdefault("比赛时间", target.get("比赛时间"))
            values.setdefault("原比赛时间", target.get("比赛时间"))
            if not rules.text(values.get("场地名称")):
                values["场地名称"] = target.get("场地名称")
            if not rules.text(values.get("原定开场时间")):
                values["原定开场时间"] = target.get("比赛时间")
            if not rules.text(values.get("申请开场时间")):
                values["申请开场时间"] = target.get("比赛时间")
        prev_ref = values.get("前一场次")
        if prev_ref not in (None, ""):
            prev = rules.resolve_slot(prev_ref, values.get("场地名称"))
            if prev is not None:
                values["前一场次"] = prev.get("id") or prev_ref
                values.setdefault("前一场次ID", prev.get("id"))
                values.setdefault("前一场景项", prev.get("所属赛项"))
        return values

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        values = self._normalize_values(dict(values))
        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        entry.update({
            key: value for key, value in values.items()
            if value is not None and key not in entry
        })
        entry["申请类型"] = "提前开场"
        entry["办理记录"] = [{
            "动作": "登记",
            "状态": entry.get("status"),
            "申请开场时间": rules.text(entry.get("申请开场时间")),
            "前一场次": entry.get("前一场次"),
            "后一场次": entry.get("后一场次"),
        }]
        return entry, missing

    # ---------- 登记校验 ----------

    def _cross_create_validate(self, values: dict[str, Any]) -> str | None:
        venue = rules.text(values.get("场地名称"))
        prev = rules.resolve_slot(values.get("前一场次"), venue) if rules.text(values.get("前一场次")) else None
        target = rules.resolve_slot(values.get("后一场次"), venue)
        if target is None:
            return f"后一场次「{rules.text(values.get('后一场次'))}」不存在"
        if venue and rules.text(target.get("场地名称")) and venue != rules.text(target.get("场地名称")):
            return (
                f"场地「{venue}」与后一场次场次 {target.get('id')} 的场地"
                f"「{target.get('场地名称')}」不一致，一份清场确认单只覆盖所列场地"
            )
        if prev is None:
            return f"前一场次「{rules.text(values.get('前一场次'))}」不存在"
        if rules.text(prev.get("id")) == rules.text(target.get("id")):
            return "前一场次与后一场次不能是同一场"

        if rules.text(prev.get("status")) != "已确认":
            return (
                f"前一场次 {prev.get('id')}（{rules.text(prev.get('所属赛项'))}）"
                f"当前为「{rules.text(prev.get('status'))}」，尚未发布，无法登记清场确认单"
            )
        target_status = rules.text(target.get("status"))
        if target_status in ("已撤回", "已取消", "已作废"):
            return f"后一场次 {target.get('id')} 已取消，无法登记清场确认单"
        if target_status != "已确认":
            return (
                f"后一场次 {target.get('id')}（{rules.text(target.get('所属赛项'))}）"
                f"当前为「{target_status}」，尚未发布，无法登记清场确认单"
            )

        requested = rules.text(values.get("申请开场时间"))
        original = rules.text(values.get("原定开场时间"))
        if requested and rules.parse_datetime(requested) is None:
            return f"申请开场时间「{requested}」格式不正确"
        if requested and original:
            request_dt = rules.parse_datetime(requested)
            original_dt = rules.parse_datetime(original)
            if request_dt and original_dt and request_dt > original_dt:
                return "提前开场申请时间不能晚于原定开场时间"
        cleared = rules.text(values.get("清场完成时间"))
        if cleared and rules.parse_datetime(cleared) is None:
            return f"清场完成时间「{cleared}」格式不正确"
        return None

    def _normalize_action_values(self, entry: dict[str, Any], action: str,
                                 values: dict[str, Any]) -> dict[str, Any]:
        normalized = rules.normalize_clearance_values(dict(values))
        # 补报清场完成可以直接把时间写进动作报文，也可以调用"补报清场完成"。
        if action in rules.OPENING_ACTION_NAMES + ("补报清场完成",):
            if rules.text(normalized.get("清场完成时间")) == "":
                remainder = rules.text(normalized.get("备注")) or rules.text(
                    normalized.get("补充说明"))
                if remainder:
                    normalized.update(_parse_remainder(remainder))
        return normalized

    def _apply_action_values(self, entry: dict[str, Any], action: str,
                             values: dict[str, Any]) -> None:
        normalized = self._normalize_action_values(entry, action, values)
        for field, value in normalized.items():
            if value is None:
                continue
            if field in self.LIST_FIELDS or field in ("预留截止时间", "核验人", "核验时间"):
                entry[field] = value
        if action in rules.OPENING_ACTION_NAMES:
            # 调度可以在同一个动作里改派前一场次（中间场取消后重新确认相邻关系）。
            for field in ("前一场次", "后一场次", "场地名称"):
                value = normalized.get(field)
                if value not in (None, ""):
                    entry[field] = value

    def _run_action(self, entry_id: int, action: str,
                    values: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
        result = super()._run_action(entry_id, action, values)
        entry, message = result
        if entry is None:
            return result
        entry.setdefault("办理记录", []).append({
            "动作": action,
            "状态": entry.get("status"),
            "申请开场时间": rules.text(entry.get("申请开场时间")),
            "前一场次": entry.get("前一场次"),
            "后一场次": entry.get("后一场次"),
        })
        return entry, message

    # ---------- 动作校验 ----------

    def _cross_action_validate(self, entry_id: int, action: str,
                               entry: dict[str, Any]) -> str | None:
        status = rules.text(entry.get("status"))
        if action in rules.HOLD_ACTION_NAMES:
            if status in rules.CLOSED_CLEARANCE_STATUSES:
                return f"清场确认单当前为「{status}」，不能延续预留"
            if not rules.text(entry.get("预留截止时间")):
                # 未指定新的截止时间时，按原定开场时间继续预留。
                entry["预留截止时间"] = (
                    rules.text(entry.get("原定开场时间"))
                    or rules.text(entry.get("申请开场时间"))
                )
            return None
        if action in rules.RETURN_ACTION_NAMES:
            if status in rules.CLOSED_CLEARANCE_STATUSES:
                return f"清场确认单当前为「{status}」，不能重复退回"
            return None
        if action == "撤回记录":
            return None
        if action in rules.OPENING_ACTION_NAMES or action in ("补报清场完成", "提交确认"):
            if status in rules.CLOSED_CLEARANCE_STATUSES:
                return f"清场确认单当前为「{status}」，请重新登记后再核验"

        if action in rules.OPENING_ACTION_NAMES or action == "补报清场完成":
            if action == "补报清场完成" and not rules.text(entry.get("清场完成时间")):
                return "补报清场完成需填写清场完成时间（可在报文里补报）"
            target = rules.clearance_next_slot(entry)
            if target is None:
                return "清场确认单未列明有效的后一场次"
            pair_problem = rules.pair_error(entry, target)
            if pair_problem:
                return pair_problem
            if not rules.text(entry.get("清场完成时间")):
                return "清场完成时间尚未补报，不能核验清场"
            signature = rules.text(entry.get("签字状态"))
            if signature and signature not in rules.SIGNED_VALUES and "已签" not in signature:
                return "现场签字尚未完成，不能核验清场"
        return None

    # ---------- 动作后联动 ----------

    def _cross_action_post(self, entry_id: int, action: str, entry: dict[str, Any],
                           old_status: str) -> None:
        if action in rules.OPENING_ACTION_NAMES:
            entry["核验时间"] = entry.get("核验时间") or "自动记录"
            entry["核验人"] = entry.get("核验人") or rules.text(entry.get("负责人"))

        if action in rules.RETURN_ACTION_NAMES:
            entry["退回原因"] = entry.get("退回原因") or "相邻关系变化，退回调度重新安排"
        if action in rules.HOLD_ACTION_NAMES:
            entry["预留状态"] = "已延续"

    # ---------- 补报处理 ----------

    def _apply_remainder(self, entry: dict[str, Any], remainder: str) -> None:
        for field, value in _parse_remainder(remainder).items():
            if field == "签字状态":
                value = "已签字" if value in rules.SIGNED_VALUES else value
            entry[field] = value
        entry.setdefault("补报记录", []).append(remainder)
        if rules.text(entry.get("签字状态")) in rules.SIGNED_VALUES or "已签" in rules.text(entry.get("签字状态")):
            entry["status"] = "已确认"
            entry["pending"] = False

    # ---------- 只读查询 ----------

    def handover_view(self, venue: str | None = None, date: str | None = None,
                      next_ref: Any = None) -> dict[str, Any]:
        return rules.build_handover_view(venue, date, next_ref)

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        snapshot["artifact"] = "清场交接视图"
        return snapshot
