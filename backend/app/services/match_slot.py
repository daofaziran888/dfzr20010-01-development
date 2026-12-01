"""场次编排领域服务：发布赛程时校验场地和裁判可用性，防止同一时段重复编排。

提前开场同样走「发布赛程」接口：调用方可以附上清场确认单号，或让服务
自动匹配该场次对应的清场确认单。只有已核实（已确认）、且所列相邻场次
仍是当前实际相邻两场的确认单，才允许提前开场。开场后会在场次记录上写入
``开场采用记录``，赛后可以回查当时采用的确认单。
"""
from __future__ import annotations

from typing import Any

from app.services import clearance_rules as rules
from app.services.base import BaseModuleService
from app.store import store


class MatchSlotService(BaseModuleService):
    MODULE = "match_slot"
    ENTITY = "场次"
    OPERATION_TERM = "发布赛程"
    ACTION_HOLD = None
    LIST_FIELDS = ["所属赛项", "比赛时间", "对阵双方", "裁判安排", "场地名称", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["所属赛项", "比赛时间", "对阵双方"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"发布赛程": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
    CLEARANCE_FIELDS = ("清场确认单", "清场确认单号", "清场单", "清场单号", "确认单", "确认单编号")
    OPENING_TIME_FIELDS = (
        "提前开场时间", "开场时间", "申请开场时间", "新开场时间", "计划开场时间",
    )

    def _normalize_values(self, values: dict[str, Any]) -> dict[str, Any]:
        values = dict(values)
        for canonical, names in (
            ("清场确认单", self.CLEARANCE_FIELDS),
            ("提前开场时间", self.OPENING_TIME_FIELDS),
        ):
            if rules.text(values.get(canonical)) == "":
                for name in names:
                    if rules.text(values.get(name)) != "":
                        values[canonical] = values.get(name)
                        break
        return values

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        values = self._normalize_values(dict(values))
        return super()._create_entry(values)

    def _apply_action_values(self, entry: dict[str, Any], action: str,
                             values: dict[str, Any]) -> None:
        normalized = self._normalize_values(dict(values))
        for field, value in normalized.items():
            if value is None:
                continue
            if field in self.LIST_FIELDS or field in ("清场确认单", "提前开场时间"):
                entry[field] = value

    # ---------- 登记校验 ----------

    def _cross_create_validate(self, values: dict[str, Any]) -> str | None:
        event_name = (values.get("所属赛项") or "").strip()
        if event_name:
            events = store.cross_read("sport_event")
            event = next((e for e in events if e.get("项目名称") == event_name), None)
            if event is None:
                return f"所属赛项「{event_name}」不在比赛项目列表中"
            if event.get("status") != "已确认":
                return f"所属赛项「{event_name}」尚未确认，无法编排场次"

        # 校验时间段格式
        time_str = (values.get("比赛时间") or "").strip()
        if time_str and not self._validate_time_format(time_str):
            return f"比赛时间「{time_str}」格式不正确（建议格式：YYYY-MM-DD 或 YYYY-MM-DD HH:MM）"

        # 提前开场必须有对应的、尚未被核实作废的清场确认单。
        if rules.text(values.get("提前开场时间")) in ("", None):
            values.pop("提前开场时间", None)
        opening_time = rules.text(values.get("提前开场时间"))
        clearance_ref = rules.text(values.get("清场确认单"))
        if opening_time or clearance_ref:
            form = rules.find_clearance(clearance_ref) if clearance_ref else None
            if clearance_ref and form is None:
                return f"清场确认单「{clearance_ref}」不存在"
            if form is None:
                form = self._match_clearance(values, opening_time)
            if form is None:
                return "提前开场需要对应的清场确认单，请先登记清场确认单"
            problem = rules.verification_error(form)
            if problem:
                return problem
            target_time = opening_time or rules.text(values.get("比赛时间"))
            pair_problem = self._clearance_mismatch(form, target_time, values)
            if pair_problem:
                return pair_problem
            values["清场确认单"] = form.get("id")

        # 校验场地与时间是否已有冲突
        venue_name = (values.get("场地名称") or "").strip()
        if venue_name and time_str:
            conflicts = store.find_slots_by_time(None, time_str)
            for c in conflicts:
                c_venue = (c.get("场地名称") or "").strip()
                if c_venue == venue_name and c.get("status") == "已确认":
                    return f"场地「{venue_name}」在时段「{time_str}」已被场次 {c['id']} 占用"

        return None

    def _cross_create_post(self, entry: dict[str, Any], values: dict[str, Any]) -> None:
        if rules.text(values.get("清场确认单")):
            entry["清场确认单"] = values.get("清场确认单")
        if rules.text(values.get("提前开场时间")):
            entry["提前开场时间"] = values.get("提前开场时间")

    # ---------- 动作后联动 ----------

    def _cross_action_post(self, entry_id: int, action: str, entry: dict[str, Any],
                           old_status: str) -> None:
        if action == "发布赛程":
            # Trigger timeline snapshot update
            timeline_nodes = list(store.rows("timeline"))
            event_name = (entry.get("所属赛项") or "").strip()
            for node in timeline_nodes:
                if (node.get("关联场次") or "").strip() == event_name:
                    if node.get("status") == "草稿":
                        node["status"] = "待确认"
                        node["pending"] = True

            if rules.text(entry.get("清场确认单")):
                self._record_clearance_opening(entry)

    # ---------- 发布校验 ----------

    def _cross_action_validate(self, entry_id: int, action: str, entry: dict[str, Any]) -> str | None:
        if action == "发布赛程":
            # 1. Check sport_event confirmed
            event_name = (entry.get("所属赛项") or "").strip()
            if event_name:
                events = store.cross_read("sport_event")
                event = next((e for e in events if e.get("项目名称") == event_name), None)
                if event is None:
                    return f"所属赛项「{event_name}」不在比赛项目列表中"
                if event.get("status") != "已确认":
                    return f"所属赛项「{event_name}」尚未确认，无法发布赛程"

            # 2. Check venue availability via store method
            venue_name = (entry.get("场地名称") or "").strip()
            time_slot = (entry.get("比赛时间") or "").strip()
            if venue_name and time_slot:
                ok, msg = store.check_venue_availability(venue_name, time_slot, entry_id)
                if not ok:
                    return f"场地冲突：{msg}"

            # 3. Check referee availability
            referee_name = (entry.get("裁判安排") or "").strip()
            if referee_name and time_slot and event_name:
                ok, msg = store.check_referee_availability(
                    referee_name, time_slot, event_name, entry_id
                )
                if not ok:
                    return f"裁判冲突：{msg}"

            # 4. Check equipment readiness for the venue
            if venue_name:
                equipments = store.cross_read("equipment")
                related_equipment = [
                    e for e in equipments
                    if (event_name in str(e.get("负责人员", "") or "")
                        or event_name in str(e.get("器材名称", "") or "")
                        or venue_name in str(e.get("负责人员", "") or ""))
                ]
                if related_equipment:
                    ok, not_ready = store.check_equipment_ready(
                        [e["器材名称"] for e in related_equipment]
                    )
                    if not ok:
                        return f"器材未就绪：{'; '.join(not_ready)}"

            # 5. 提前开场必须凭已核实的清场确认单
            opening_problem = self._opening_error(entry_id, entry)
            if opening_problem:
                return opening_problem

        return None

    def _opening_error(self, entry_id: int, entry: dict[str, Any]) -> str | None:
        if rules.is_opened(entry):
            # 已据确认单开场的场次保留开场时的记录，不再重算相邻关系。
            return None

        record_problem = self._record_pair_error(entry)
        if record_problem:
            return record_problem

        clearance_ref = rules.text(entry.get("清场确认单"))
        opening_time = rules.text(entry.get("提前开场时间"))
        if not clearance_ref and not opening_time:
            return None

        venue = rules.text(entry.get("场地名称"))
        form = rules.find_clearance(clearance_ref) if clearance_ref else None
        if clearance_ref and form is None:
            return f"清场确认单「{clearance_ref}」不存在，不能开场"
        if form is None:
            form = self._match_clearance(entry, opening_time, entry_id=entry_id)
        if form is None:
            return "提前开场需要对应的清场确认单，不能用未登记的清场材料开场"

        problem = rules.verification_error(form)
        if problem:
            return problem

        target_time = opening_time or rules.text(entry.get("比赛时间"))
        pair_problem = self._clearance_mismatch(form, target_time, entry)
        if pair_problem:
            return pair_problem

        # 同一场地同一开场时间只能有一场最先占用。另一场仍可保留办理记录，
        # 但必须等最先占用的场次释放后再核准时间。
        holder = rules.occupancy_conflict(venue, target_time, entry)
        if holder is not None:
            holder_form = rules.find_clearance(holder.get("清场确认单"))
            holder_label = (
                f"场次 {holder.get('id')}（{rules.text(holder.get('所属赛项'))}）"
            )
            if holder_form is not None:
                holder_label += f"，采用清场确认单 {holder_form.get('id')}"
            return (
                f"时段「{target_time}」最先占用的是{holder_label}，"
                "本场可保留办理记录，待该场次释放后再核准开场时间"
            )

        entry["清场确认单"] = form.get("id")
        entry["提前开场时间"] = target_time
        return None

    @staticmethod
    def _target_slot(entry: dict[str, Any], target_time: Any) -> dict[str, Any]:
        """构造用于相邻关系校验的场次视图（不依赖记录是否已入库）。"""
        return {
            "id": entry.get("id"),
            "登记编号": entry.get("登记编号"),
            "场地名称": rules.text(entry.get("场地名称")),
            "所属赛项": rules.text(entry.get("所属赛项")),
            "对阵双方": rules.text(entry.get("对阵双方")),
            "比赛时间": rules.text(target_time) or rules.text(entry.get("比赛时间")),
            "status": "已确认",
        }

    def _clearance_mismatch(self, form: dict[str, Any], target_time: Any,
                            entry: dict[str, Any]) -> str | None:
        """确认单必须覆盖本场次，且所列相邻两场仍是实际需要清场的那一对。"""
        venue = rules.text(entry.get("场地名称")) or rules.text(form.get("场地名称"))
        target_slot = self._target_slot(entry, target_time)
        if rules.text(form.get("场地名称")) and venue and rules.text(form.get("场地名称")) != venue:
            return f"清场确认单 {form.get('id')} 只覆盖场地「{rules.text(form.get('场地名称'))}」"
        if not rules.form_next_matches(form, target_slot):
            return (
                f"清场确认单 {form.get('id')} 所列后一场次为 {rules.text(form.get('后一场次'))}，"
                "与本场次不一致，不能用于本场开场"
            )
        pair_problem = rules.pair_error(form, target_slot)
        if pair_problem:
            return f"清场确认单 {form.get('id')} 失效：{pair_problem}"
        return None

    def _record_pair_error(self, entry: dict[str, Any]) -> str | None:
        """场次记录上留存的确认单也要按当前时间线重新核实相邻关系。"""
        ref = rules.text(entry.get("清场确认单"))
        if not ref:
            return None
        form = rules.find_clearance(ref)
        if form is None:
            return f"场次记录关联的清场确认单「{ref}」不存在，不能开场"
        target_time = (
            rules.text(entry.get("提前开场时间"))
            or rules.text(entry.get("比赛时间"))
        )
        return self._clearance_mismatch(form, target_time, entry)

    def _match_clearance(self, entry: dict[str, Any], opening_time: Any,
                         entry_id: int | None = None) -> dict[str, Any] | None:
        """按场次、场地和开场时间匹配仍在办理中的清场确认单。"""
        venue = rules.text(entry.get("场地名称"))
        target_time = opening_time or rules.text(entry.get("比赛时间"))
        target = dict(entry, id=entry_id or entry.get("id"))
        candidates = [
            form for form in store.cross_read("clearance")
            if rules.text(form.get("场地名称")) == venue
            and rules.text(form.get("status")) in rules.ACTIVE_CLEARANCE_STATUSES
            and rules.form_next_matches(form, target)
        ]
        if target_time:
            at_time = [
                form for form in candidates
                if rules.times_equal(form.get("申请开场时间"), target_time)
            ]
            if at_time:
                candidates = at_time
        candidates.sort(key=lambda form: int(form.get("id") or 0))
        return candidates[0] if candidates else None

    def _record_clearance_opening(self, entry: dict[str, Any]) -> None:
        """在场次记录上留痕：开场采用的确认单及其核验内容。"""
        form = rules.find_clearance(entry.get("清场确认单"))
        if form is None:
            return
        entry["开场采用清场确认单"] = form.get("id")
        entry["开场采用记录"] = {
            "清场确认单ID": form.get("id"),
            "登记编号": rules.text(form.get("登记编号")),
            "确认单状态": rules.text(form.get("status")),
            "场地名称": rules.text(form.get("场地名称")),
            "前一场次": form.get("前一场次"),
            "后一场次": form.get("后一场次"),
            "申请开场时间": rules.text(form.get("申请开场时间")),
            "清场完成时间": rules.text(form.get("清场完成时间")),
            "现场签认人": rules.text(form.get("现场签认人")),
            "签字状态": rules.text(form.get("签字状态")),
            "核验人": rules.text(form.get("核验人")) or rules.text(form.get("负责人")),
            "采用时间": entry.get("比赛时间"),
        }
        entry.setdefault("开场记录", []).append(dict(entry["开场采用记录"]))

    @staticmethod
    def _validate_time_format(time_str: str) -> bool:
        """简单校验时间段格式。"""
        import re
        patterns = [
            r'^\d{4}-\d{2}-\d{2}$',
            r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$',
            r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$',
            r'^\d{4}/\d{2}/\d{2}$',
        ]
        return any(re.match(p, time_str) for p in patterns)
