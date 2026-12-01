"""清场交接规则：相邻场次计算、清场确认单匹配与交接视图组装。

场次是否"仍有效"以已发布（``已确认``）的场次为准，同时把时间线中已撤回的
关联场次视为取消。这样前一场取消后，交接视图会自动落到仍有效的相邻两场，
而不会继续引用旧的清场确认单。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable

from app import store as store_module

VENUE_FIELDS = ("场地名称", "场地", "场馆名称", "场馆", "比赛场地")
PREV_FIELDS = (
    "前一场次", "前场次", "前序场次", "前一场", "前一场景次", "前序",
    "上一场次", "前场", "前一场比赛",
)
NEXT_FIELDS = (
    "后一场次", "后场次", "后序场次", "后一场", "后一场景次", "后序",
    "关联场次", "场次", "下一场次", "后一场比赛",
)
REQUEST_TIME_FIELDS = (
    "申请开场时间", "提前开场时间", "申请时间", "开场时间", "新开场时间",
    "计划开场时间", "提前至", "要求开场时间",
)
ORIGINAL_TIME_FIELDS = ("原定开场时间", "原开场时间", "原定时间", "原比赛时间")
CLEARED_TIME_FIELDS = (
    "清场完成时间", "清场时间", "清场完毕时间", "完成时间", "实际清场完成时间",
)
SIGNATURE_FIELDS = ("签字状态", "现场签字", "签认状态", "确认签字")
SIGNER_FIELDS = ("现场签认人", "签字人", "签认人", "现场负责人")
HOLD_FIELDS = ("预留截止时间", "保留截止时间", "延续至")
REASON_FIELDS = ("提前原因", "申请原因", "提前理由")

CLEARANCE_FIELDS = (
    "场地名称", "前一场次", "后一场次", "申请开场时间", "原定开场时间",
    "清场完成时间", "签字状态", "现场签认人", "预留截止时间", "提前原因",
    "登记编号", "负责人", "生效版本", "备注说明",
)

ACTIVE_CLEARANCE_STATUSES = ("待确认", "已预留", "已确认")
CLOSED_CLEARANCE_STATUSES = ("已撤回", "已退回")
OPENING_ACTION_NAMES = ("核验清场", "确认清场", "核实清场", "核准开场", "确认开场", "清场确认")
HOLD_ACTION_NAMES = ("延续预留", "延长预留", "保留预留", "继续预留")
RETURN_ACTION_NAMES = ("退回重排", "退回", "退回调度", "重新安排")
SIGNED_VALUES = {"已签字", "已签认", "已确认", "已核验", "已核实", "是", "1", "true", "True"}
UNSIGNED_VALUES = {"待签字", "未签字", "待签认", "未签认", "否", "0", "false", "False"}


def text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _first_alias(values: dict[str, Any], names: Iterable[str], default: Any = None) -> Any:
    for name in names:
        value = values.get(name)
        if value is not None and text(value) != "":
            return value
    return default


def normalize_clearance_values(values: dict[str, Any]) -> dict[str, Any]:
    """把调用方常用的字段别名收敛到确认单的规范字段。"""
    normalized = dict(values or {})
    for canonical, names in (
        ("场地名称", VENUE_FIELDS),
        ("前一场次", PREV_FIELDS),
        ("后一场次", NEXT_FIELDS),
        ("申请开场时间", REQUEST_TIME_FIELDS),
        ("原定开场时间", ORIGINAL_TIME_FIELDS),
        ("清场完成时间", CLEARED_TIME_FIELDS),
        ("签字状态", SIGNATURE_FIELDS),
        ("现场签认人", SIGNER_FIELDS),
        ("预留截止时间", HOLD_FIELDS),
        ("提前原因", REASON_FIELDS),
    ):
        if text(normalized.get(canonical)) == "":
            value = _first_alias(normalized, names)
            if value is not None:
                normalized[canonical] = value

    # 现场签字既可能是布尔值，也可能是签认人姓名。
    signature = normalized.get("签字状态")
    if isinstance(signature, bool):
        normalized["签字状态"] = "已签字" if signature else "待签字"
    elif signature is not None and text(signature) != "":
        raw = text(signature)
        if raw in SIGNED_VALUES:
            normalized["签字状态"] = "已签字"
        elif raw in UNSIGNED_VALUES:
            normalized["签字状态"] = "待签字"

    # 如果只填了现场签认人，视为已完成现场签字。
    if text(normalized.get("签字状态")) == "" and text(normalized.get("现场签认人")):
        normalized["签字状态"] = "已签字"
    return normalized


def parse_datetime(value: Any) -> datetime | None:
    raw = text(value)
    if not raw:
        return None
    raw = raw.replace("年", "-").replace("月", "-").replace("日", " ")
    raw = raw.replace("/", "-").replace("T", " ").strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
    ):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    # 允许 "2026-09-01 12:30:00.000" 之类的尾随内容
    for fmt, size in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d %H:%M", 16), ("%Y-%m-%d", 10)):
        try:
            return datetime.strptime(raw[:size], fmt)
        except ValueError:
            continue
    return None


def dates_equal(left: Any, right: Any) -> bool:
    a, b = parse_datetime(left), parse_datetime(right)
    if a and b:
        return a.date() == b.date()
    left_raw, right_raw = text(left), text(right)
    return bool(left_raw and right_raw and left_raw == right_raw)


def times_equal(left: Any, right: Any) -> bool:
    a, b = parse_datetime(left), parse_datetime(right)
    if a and b:
        return a == b
    return text(left) == text(right) and text(left) != ""


def time_of_day(value: Any) -> str:
    parsed = parse_datetime(value)
    return parsed.strftime("%H:%M") if parsed and has_clock(value) else ""


def same_clock(left: Any, right: Any) -> bool:
    """比较时刻；只有日期相同且都没有具体时刻时才算相同。"""
    if time_of_day(left) or time_of_day(right):
        return time_of_day(left) == time_of_day(right)
    return dates_equal(left, right)


def has_clock(value: Any) -> bool:
    return ":" in text(value)


def slot_identity(slot: dict[str, Any]) -> set[str]:
    values = {
        text(slot.get("id")),
        text(slot.get("登记编号")),
        text(slot.get("所属赛项")),
        text(slot.get("对阵双方")),
    }
    return {value for value in values if value}


def resolve_slot(ref: Any, venue: str | None = None,
                 include_withdrawn: bool = True) -> dict[str, Any] | None:
    """按 id、登记编号、赛项或对阵双方查找场次；同赛项多场时优先同场地。"""
    if isinstance(ref, dict):
        ref = ref.get("id") or ref.get("场次") or ref.get("登记编号")
    raw = text(ref)
    if not raw:
        return None
    rows = store_module.store.cross_read("match_slot")
    if venue:
        preferred = [r for r in rows if text(r.get("场地名称")) == text(venue)]
    else:
        preferred = list(rows)
    if raw.isdigit():
        found = next((r for r in preferred if text(r.get("id")) == raw), None)
        if found is None:
            found = next((r for r in rows if text(r.get("id")) == raw), None)
        return found
    found = next((r for r in preferred if text(r.get("登记编号")) == raw), None)
    if found:
        return found
    # 同一赛项可能有多场，优先返回尚未撤回的一场，再按场次顺序取第一场。
    candidates = [
        r for r in preferred
        if raw in (text(r.get("所属赛项")), text(r.get("对阵双方")))
    ]
    if not candidates:
        candidates = [
            r for r in rows
            if raw in (text(r.get("所属赛项")), text(r.get("对阵双方")))
        ]
    if not candidates:
        return None
    if not include_withdrawn:
        candidates = [r for r in candidates if text(r.get("status")) != "已撤回"]
    candidates.sort(key=lambda r: (
        0 if text(r.get("status")) != "已撤回" else 1,
        int(r.get("id") or 0),
    ))
    return candidates[0]


def _node_covers_slot(node: dict[str, Any], slot: dict[str, Any]) -> bool:
    """时间线节点是否确实指向这场场次：日期、时段要能对上。"""
    slot_time = parse_datetime(slot.get("比赛时间"))
    if slot_time is None:
        return True
    start = parse_datetime(node.get("开始时间"))
    end = parse_datetime(node.get("结束时间"))
    if start and end:
        return start <= slot_time <= end
    if start:
        return start.date() == slot_time.date()
    return True


def slot_is_cancelled(slot: dict[str, Any]) -> bool:
    """场次是否已取消：场次自身撤回，或时间线中对应节点撤回。"""
    if text(slot.get("status")) in ("已撤回", "已取消", "已作废"):
        return True
    identities = slot_identity(slot)
    for node in store_module.store.cross_read("timeline"):
        if text(node.get("status")) != "已撤回":
            continue
        linked = text(node.get("关联场次"))
        if linked and linked in identities and _node_covers_slot(node, slot):
            return True
    return False


def published_slots(venue: str | None = None, date: str | None = None) -> list[dict[str, Any]]:
    rows = [
        row for row in store_module.store.cross_read("match_slot")
        if text(row.get("status")) == "已确认" and not slot_is_cancelled(row)
    ]
    if venue:
        rows = [row for row in rows if text(row.get("场地名称")) == text(venue)]
    if date:
        rows = [row for row in rows if dates_equal(row.get("比赛时间"), date)]
    rows.sort(key=lambda row: (
        parse_datetime(row.get("比赛时间")) or datetime.min,
        int(row.get("id") or 0),
    ))
    return rows


def slot_order(slot: dict[str, Any]) -> datetime:
    return parse_datetime(opening_time_of(slot)) or datetime.min


def actual_previous(venue: str, next_slot: dict[str, Any]) -> dict[str, Any] | None:
    """返回同一场地上、排在目标场次之前且仍有效的最后一场。

    排序使用实际开场时间：凭确认单提前开场的场次按提前后的时刻参与相邻关系。
    """
    if not next_slot:
        return None
    rows = [
        row for row in published_slots(venue)
        if text(row.get("id")) != text(next_slot.get("id"))
    ]
    target_dt = slot_order(next_slot) if opening_time_of(next_slot) else datetime.max
    target_id = int(next_slot.get("id") or 0)
    # 同一时刻的场次按登记顺序排队：先登记的场次就是后登记场次的前一场。
    # 已凭确认单提前开场的场次按提前后的时刻排序，不再占用原定时刻的位置。
    candidates = [
        row for row in rows
        if (slot_order(row), int(row.get("id") or 0)) < (target_dt, target_id)
    ]
    candidates.sort(key=lambda row: (
        slot_order(row),
        int(row.get("id") or 0),
    ))
    return candidates[-1] if candidates else None


def adjacent_pairs(venue: str, date: str | None = None) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    slots = published_slots(venue, date)
    return list(zip(slots, slots[1:]))


def find_clearance(ref: Any) -> dict[str, Any] | None:
    if isinstance(ref, dict):
        ref = ref.get("id") or ref.get("清场确认单") or ref.get("登记编号")
    raw = text(ref)
    if not raw:
        return None
    rows = store_module.store.cross_read("clearance")
    if raw.isdigit():
        found = next((row for row in rows if text(row.get("id")) == raw), None)
        if found is not None:
            return found
    return next(
        (row for row in rows
         if raw in (text(row.get("登记编号")), text(row.get("后一场次")))), None)


def clearance_next_slot(form: dict[str, Any]) -> dict[str, Any] | None:
    venue = text(form.get("场地名称"))
    slot = resolve_slot(form.get("后一场次"), venue)
    if slot is not None:
        return slot
    target_time = text(form.get("申请开场时间"))
    if not target_time:
        return None
    candidates = [
        row for row in store_module.store.cross_read("match_slot")
        if text(row.get("场地名称")) == venue
        and times_equal(row.get("比赛时间"), target_time)
    ]
    candidates.sort(key=lambda row: (
        0 if text(row.get("status")) == "已确认" else 1,
        int(row.get("id") or 0),
    ))
    return candidates[0] if candidates else None


def form_next_matches(form: dict[str, Any], slot: dict[str, Any]) -> bool:
    venue = text(form.get("场地名称"))
    if venue and text(slot.get("场地名称")) and venue != text(slot.get("场地名称")):
        return False
    declared = resolve_slot(form.get("后一场次"), venue)
    if declared is not None:
        return text(declared.get("id")) == text(slot.get("id"))
    return times_equal(form.get("申请开场时间"), slot.get("比赛时间"))


def form_rank(form: dict[str, Any]) -> tuple[int, int]:
    """办理中的确认单优先展示，已退回/已撤回的排在最后。"""
    status = text(form.get("status"))
    priority = {"已确认": 0, "已预留": 1, "待确认": 2}.get(status, 3)
    return priority, int(form.get("id") or 0)


def forms_for_slot(venue: str, slot: dict[str, Any]) -> list[dict[str, Any]]:
    forms = [
        form for form in store_module.store.cross_read("clearance")
        if text(form.get("场地名称")) == text(venue)
        and form_next_matches(form, slot)
    ]
    forms.sort(key=form_rank)
    return forms


def verification_error(form: dict[str, Any] | None,
                       require_confirmed: bool = True) -> str | None:
    if form is None:
        return "清场确认单不存在"
    status = text(form.get("status"))
    if status in CLOSED_CLEARANCE_STATUSES:
        return f"清场确认单当前为「{status}」，不能用于开场"
    if require_confirmed and status != "已确认":
        return "清场确认单尚未核实，不能用于开场"
    if not text(form.get("清场完成时间")):
        return "清场确认单尚未补报清场完成时间，不能用于开场"
    signature = text(form.get("签字状态"))
    if signature and signature not in SIGNED_VALUES and "已签" not in signature:
        return "清场确认单现场签字尚未完成，不能用于开场"
    return None


def is_opened(slot: dict[str, Any] | None) -> bool:
    """场次是否已凭清场确认单开场（开场时间可能早于原定时间）。"""
    return bool(slot) and bool(
        text(slot.get("开场采用清场确认单")) or slot.get("开场采用记录"))


def pair_error(form: dict[str, Any], target_slot: dict[str, Any] | None = None) -> str | None:
    """确认单所列场地和相邻场次是否仍是当前实际需要清场的那一对。

    已经据确认单开场的场次不再参与相邻关系重算，避免赛后回查时被后续编排
    改写当时采用的记录。
    """
    venue = text(form.get("场地名称"))
    target = target_slot or clearance_next_slot(form)
    if target is None:
        return "清场确认单未列明有效的后一场次"
    if venue and text(target.get("场地名称")) and venue != text(target.get("场地名称")):
        return f"清场确认单所列场地「{venue}」与后一场次场地不一致"
    if not form_next_matches(form, target):
        return "清场确认单所列后一场次与目标场次不一致"
    if is_opened(target):
        return None

    declared_prev = resolve_slot(form.get("前一场次"), venue) if text(form.get("前一场次")) else None
    actual = actual_previous(venue, target)
    if actual is not None:
        if declared_prev is None:
            return (
                "相邻场次已变化：当前前一场应为场次 "
                f"{actual.get('id')}（{text(actual.get('所属赛项'))}），请刷新清场确认单"
            )
        if text(declared_prev.get("id")) != text(actual.get("id")):
            return (
                "相邻场次已变化：当前前一场应为场次 "
                f"{actual.get('id')}（{text(actual.get('所属赛项'))}），"
                f"清场确认单所列场次 {declared_prev.get('id')} 已不是相邻场次"
            )
    else:
        if declared_prev is not None:
            return (
                "相邻场次已变化：清场确认单所列前一场次 "
                f"{declared_prev.get('id')} 已取消或不再有效"
            )
        # 没有任何已发布的前一场时，只能依据确认单列明的场次关系。
        if not text(form.get("前一场次")):
            return "清场确认单未列明前一场次"
    return None


def opening_time_of(slot: dict[str, Any]) -> str:
    return text(slot.get("提前开场时间")) or text(slot.get("比赛时间"))


def occupying_slots_at(venue: str, time_value: Any,
                       exclude_slot: Any = None) -> list[dict[str, Any]]:
    """这个时刻已实际占用场地的场次：正常发布或凭确认单提前开场。"""
    occupying = []
    for row in published_slots(venue):
        if text(row.get("id")) == text(exclude_slot):
            continue
        opened = is_opened(row)
        moment = opening_time_of(row) if opened else row.get("比赛时间")
        if same_clock(moment, time_value):
            occupying.append(row)
    occupying.sort(key=lambda row: (
        slot_order(row),
        int(row.get("id") or 0),
    ))
    return occupying


def occupancy_conflict(venue: str, time_value: Any,
                       slot: dict[str, Any] | None) -> dict[str, Any] | None:
    """返回该时段最先占用场地的其他场次；没有冲突时返回 None。"""
    slots = occupying_slots_at(
        venue, time_value,
        exclude_slot=slot.get("id") if slot else None,
    )
    return slots[0] if slots else None


def form_holds_time(form: dict[str, Any], time_value: Any) -> bool:
    """确认单是否仍在为某个开场时间预留（申请时间命中，或沿用原定时间）。"""
    if times_equal(form.get("申请开场时间"), time_value):
        return True
    return (
        text(form.get("申请开场时间")) == ""
        and times_equal(form.get("原定开场时间"), time_value)
    )


def _occupancy_rank(form: dict[str, Any]) -> tuple[int, int]:
    status = text(form.get("status"))
    priority = 0 if status == "已确认" else 1 if status == "已预留" else 2
    return priority, int(form.get("id") or 0)


def _occupant_summary(form: dict[str, Any] | None, slot: dict[str, Any] | None,
                      kind: str) -> dict[str, Any]:
    if kind == "清场确认单" and form is not None:
        target = clearance_next_slot(form)
        return {
            "类型": kind,
            "清场确认单": form,
            "清场确认单ID": form.get("id"),
            "场次": target,
            "场次ID": target.get("id") if target else None,
            "所属赛项": text(target.get("所属赛项")) if target else "",
            "比赛时间": text(target.get("比赛时间")) if target else text(form.get("申请开场时间")),
            "清场确认单状态": text(form.get("status")),
            "first_clearance": form.get("id"),
        }
    slot = slot or {}
    return {
        "类型": kind,
        "场次": slot,
        "场次ID": slot.get("id"),
        "所属赛项": text(slot.get("所属赛项")),
        "比赛时间": text(slot.get("比赛时间")),
        "first_match": slot.get("id"),
    }


def build_occupancies(venue: str, date: str | None = None) -> list[dict[str, Any]]:
    """按场地+时间归并已发布场次和仍在办理中的清场确认单。"""
    confirmed = published_slots(venue, date)
    forms = [
        form for form in store_module.store.cross_read("clearance")
        if text(form.get("场地名称")) == text(venue)
        and text(form.get("status")) in ACTIVE_CLEARANCE_STATUSES
        and (not date or dates_equal(form.get("申请开场时间") or form.get("原定开场时间"), date))
    ]
    times: list[Any] = [opening_time_of(row) for row in confirmed]
    times += [form.get("申请开场时间") or form.get("原定开场时间") for form in forms]
    unique: list[Any] = []
    for value in times:
        if not any(same_clock(value, seen) for seen in unique):
            unique.append(value)
    unique.sort(key=lambda value: parse_datetime(value) or datetime.min)

    groups: list[dict[str, Any]] = []
    for value in unique:
        slots = [
            row for row in confirmed
            if same_clock(opening_time_of(row), value)
        ]
        slots.sort(key=lambda row: (0 if is_opened(row) else 1, int(row.get("id") or 0)))
        slot_forms = [form for form in forms if form_holds_time(form, value)]
        slot_forms.sort(key=lambda form: int(form.get("id") or 0))
        first_slot = slots[0] if slots else None
        first_form = slot_forms[0] if slot_forms else None
        if first_slot is not None:
            first = _occupant_summary(None, first_slot, "已发布场次")
        elif first_form is not None:
            first = _occupant_summary(first_form, None, "清场确认单")
        else:  # pragma: no cover - unique values always have one source
            first = None
        # 同一时刻的其他办理记录：先给出可继续核准的记录，再按登记顺序。
        others = [
            form for form in slot_forms
            if first_form is None or text(form.get("id")) != text(first_form.get("id"))
        ]
        first_form_id = first_form.get("id") if first_form is not None else None
        # 已有发布场次占用时，场次就是最先占用；其余确认单按占用优先级排列。
        if first_slot is None and first_form is not None:
            ranked = sorted(slot_forms, key=_occupancy_rank)
            first = _occupant_summary(ranked[0], None, "清场确认单")
            first_form_id = ranked[0].get("id")
            others = [form for form in ranked if text(form.get("id")) != text(first_form_id)]
        others.sort(key=_occupancy_rank)
        groups.append({
            "场地名称": venue,
            "时间": text(value),
            "已发布场次": slots,
            "申请记录": slot_forms,
            "最先占用": first,
            "最先占用场次ID": (first or {}).get("场次ID"),
            "最先占用场次": (first or {}).get("场次"),
            "first_occupant": first,
            "其他申请": others,
            "other_forms": others,
            "可核准的办理记录": others,
        })
    return groups


def build_handover_view(venue: str | None = None, date: str | None = None,
                        next_ref: Any = None) -> dict[str, Any]:
    venues: list[str]
    if venue:
        venues = [text(venue)]
    else:
        seen: list[str] = []
        for row in store_module.store.cross_read("match_slot"):
            name = text(row.get("场地名称"))
            if name and name not in seen:
                seen.append(name)
        venues = seen

    target_slot = resolve_slot(next_ref, venue) if next_ref not in (None, "") else None
    pairs: list[dict[str, Any]] = []
    occupancies: list[dict[str, Any]] = []
    for name in venues:
        if target_slot is not None:
            if text(target_slot.get("场地名称")) not in ("", name):
                pair_slots = []
            else:
                prev = actual_previous(name, target_slot)
                pair_slots = [(prev, target_slot)] if prev is not None else []
        else:
            pair_slots = adjacent_pairs(name, date)
        venue_occupancies = build_occupancies(name, date)
        for prev, next_slot in pair_slots:
            forms = forms_for_slot(name, next_slot)
            best = forms[0] if forms else None
            pair_problem = pair_error(best, next_slot) if best else "该相邻场次尚无清场确认单"
            occupation = next(
                (group for group in venue_occupancies
                 if same_clock(group.get("时间"), opening_time_of(next_slot))), None)
            pairs.append({
                "场地名称": name,
                "日期": text(next_slot.get("比赛时间"))[:10],
                "前一场次": prev,
                "后一场次": next_slot,
                "前一场": prev,
                "后一场": next_slot,
                "previous": prev,
                "next": next_slot,
                "清场确认单": best,
                "清场确认单列表": forms,
                "clearance": best,
                "clearance_forms": forms,
                "相邻关系有效": pair_problem is None,
                "相邻关系说明": pair_problem or "相邻场次与清场确认单一致",
                "可开场": bool(best is not None and verification_error(best) is None
                           and pair_problem is None),
                "占用情况": occupation,
            })
        occupancies.extend(venue_occupancies)

    return {
        "场地名称": text(venue) if venue else "",
        "日期": text(date) if date else "",
        "交接对": pairs,
        "交接视图": pairs,
        "pairs": pairs,
        "items": pairs,
        "占用情况": occupancies,
        "occupancies": occupancies,
        "total": len(pairs),
    }
