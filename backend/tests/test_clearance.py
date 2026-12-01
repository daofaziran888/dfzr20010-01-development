"""清场交接与提前开场：相邻场次视图、确认单核实、预留/退回、开场记录回查。"""
from __future__ import annotations

import importlib
import os
import sys
from unittest.mock import patch

import pytest

from app.services import clearance_rules as rules


@pytest.fixture
def fresh_store(tmp_path):
    """为每个测试创建独立的临时数据库。"""
    db_path = str(tmp_path / "test.sqlite3")

    for key in list(sys.modules):
        if key.startswith("app.") or key == "app":
            del sys.modules[key]

    with patch.dict(os.environ, {"WORKBENCH_DB": db_path}):
        import app.store as mod_store
        mod_store.store = mod_store.Store()

        import app.services.base
        import app.services

        names = [
            "athlete", "award", "certificate", "contingency", "equipment",
            "legacy", "match_slot", "media_broadcast", "protest", "ranking",
            "referee", "score_entry", "sport_event", "summary", "team_roster",
            "timeline", "venue_plan", "volunteer", "clearance",
        ]
        for n in names:
            importlib.reload(importlib.import_module(f"app.services.{n}"))
        importlib.reload(importlib.import_module("app.services"))

        import app.services.clearance_rules as fresh_rules
        importlib.reload(fresh_rules)
        yield mod_store.store


def publish_slot(ms, event, time, teams, venue="主体育场"):
    entry, missing = ms.create_entry({
        "所属赛项": event,
        "比赛时间": time,
        "对阵双方": teams,
        "场地名称": venue,
    })
    assert entry is not None, missing
    result, message = ms.run_action(entry["id"], "发布赛程")
    assert result is not None, message
    return result


def make_form(cs, **values):
    defaults = {
        "场地名称": "主体育场",
        "申请开场时间": "2026-09-01 12:30",
        "原定开场时间": "2026-09-01 13:00",
    }
    defaults.update(values)
    entry, missing = cs.create_entry(defaults)
    assert entry is not None, missing
    return entry


class TestHandoverView:
    def test_pairs_follow_still_valid_slots_after_cancellation(self, fresh_store):
        from app.services.match_slot import MatchSlotService
        from app.services.clearance import ClearanceService

        ms = MatchSlotService()
        cs = ClearanceService()
        morning = publish_slot(ms, "男子100米", "2026-09-01 10:00", "上午A")
        middle = publish_slot(ms, "女子跳远", "2026-09-01 11:30", "中间B")
        noon = publish_slot(ms, "女子跳水", "2026-09-01 13:00", "午场C")

        form = make_form(cs, 前一场次=middle["id"], 后一场次=noon["id"])
        view = cs.handover_view("主体育场")
        assert any(
            pair["前一场次"]["id"] == middle["id"]
            and pair["后一场次"]["id"] == noon["id"]
            and pair["相邻关系有效"]
            for pair in view["pairs"]
        )

        # 前一场取消：交接视图要按仍有效的场次显示实际需要清场的那一对。
        ms.run_action(middle["id"], "撤回记录")
        view = cs.handover_view("主体育场")
        assert [(p["前一场次"]["id"], p["后一场次"]["id"]) for p in view["pairs"]] == [
            (morning["id"], noon["id"])
        ]
        assert form["id"] in [f["id"] for f in view["pairs"][0]["清场确认单列表"]]

    def test_timeline_cancellation_uses_remaining_slots(self, fresh_store):
        from app.services.match_slot import MatchSlotService
        from app.services.clearance import ClearanceService
        from app.store import store

        ms = MatchSlotService()
        cs = ClearanceService()
        morning = publish_slot(ms, "男子100米", "2026-09-01 10:00", "上午A")
        middle = publish_slot(ms, "女子跳远", "2026-09-01 11:30", "中间B")
        noon = publish_slot(ms, "女子跳水", "2026-09-01 13:00", "午场C")

        with store.edit("timeline"):
            nodes = store.rows("timeline")
            nodes.append({
                "id": max((int(n.get("id", 0)) for n in nodes), default=0) + 1,
                "status": "已撤回",
                "pending": False,
                "abnormal": True,
                "节点名称": "女子跳远临时取消",
                "开始时间": "2026-09-01 11:30",
                "结束时间": "2026-09-01 12:30",
                "关联场次": "女子跳远",
                "登记编号": "TIME-9001",
                "负责人": "张赛程",
                "生效版本": "v1.0",
                "备注说明": "临时取消",
            })

        view = cs.handover_view("主体育场")
        assert [(p["前一场次"]["id"], p["后一场次"]["id"]) for p in view["pairs"]] == [
            (morning["id"], noon["id"])
        ]

    def test_confirmation_covers_only_listed_venue_and_pair(self, fresh_store):
        from app.services.match_slot import MatchSlotService
        from app.services.clearance import ClearanceService

        ms = MatchSlotService()
        cs = ClearanceService()
        middle = publish_slot(ms, "女子跳远", "2026-09-01 11:30", "中间B")
        noon = publish_slot(ms, "女子跳水", "2026-09-01 13:00", "午场C")
        publish_slot(ms, "女子跳远", "2026-09-01 11:30", "别场B", venue="田径场沙坑")
        publish_slot(ms, "女子跳水", "2026-09-01 13:00", "别场C", venue="田径场沙坑")

        entry, missing = cs.create_entry({
            "场地名称": "田径场沙坑",
            "前一场次": middle["id"],
            "后一场次": noon["id"],
            "申请开场时间": "2026-09-01 12:30",
        })
        assert entry is None
        assert "只覆盖所列场地" in missing[0] or "场地" in missing[0]

        view = cs.handover_view("田径场沙坑")
        assert all(p["场地名称"] == "田径场沙坑" for p in view["pairs"])
        assert all(p["清场确认单"] is None for p in view["pairs"])



    def test_unverified_form_cannot_open_match(self, fresh_store):
        from app.services.match_slot import MatchSlotService
        from app.services.clearance import ClearanceService

        ms = MatchSlotService()
        cs = ClearanceService()
        morning = publish_slot(ms, "男子100米", "2026-09-01 10:00", "上午A")
        middle = publish_slot(ms, "女子跳远", "2026-09-01 11:30", "中间B")
        noon = publish_slot(ms, "女子跳水", "2026-09-01 13:00", "午场C")

        form = make_form(
            cs, 前一场次=middle["id"], 后一场次=noon["id"],
            清场完成时间="2026-09-01 12:15", 签字状态="待签字",
        )
        result, message = ms.run_action(
            noon["id"], "发布赛程",
            {"清场确认单": form["id"], "提前开场时间": "2026-09-01 12:30"},
        )
        assert result is None
        assert "尚未核实" in message or "签字" in message

    def test_verified_form_records_opening_for_post_race_lookup(self, fresh_store):
        from app.services.match_slot import MatchSlotService
        from app.services.clearance import ClearanceService

        ms = MatchSlotService()
        cs = ClearanceService()
        morning = publish_slot(ms, "男子100米", "2026-09-01 10:00", "上午A")
        middle = publish_slot(ms, "女子跳远", "2026-09-01 11:30", "中间B")
        noon = publish_slot(ms, "女子跳水", "2026-09-01 13:00", "午场C")

        form = make_form(
            cs, 前一场次=middle["id"], 后一场次=noon["id"],
            清场完成时间="2026-09-01 12:20", 现场签认人="陈场地", 负责人="张调度",
        )
        verified, message = cs.run_action(form["id"], "核验清场")
        assert verified is not None, message
        assert verified["status"] == "已确认"

        result, message = ms.run_action(
            noon["id"], "发布赛程",
            {"清场确认单": form["id"], "提前开场时间": "2026-09-01 12:30"},
        )
        assert result is not None, message
        assert result["提前开场时间"] == "2026-09-01 12:30"
        assert result["开场采用清场确认单"] == form["id"]
        record = result["开场采用记录"]
        assert record["清场确认单ID"] == form["id"]
        assert record["申请开场时间"] == "2026-09-01 12:30"
        assert record["现场签认人"] == "陈场地"

        saved = ms.get_entry(noon["id"])
        assert saved is not None
        assert saved["开场采用清场确认单"] == form["id"]
        assert saved["开场采用记录"]["清场完成时间"] == "2026-09-01 12:20"

    def test_stale_pair_after_intervening_cancellation(self, fresh_store):
        from app.services.match_slot import MatchSlotService
        from app.services.clearance import ClearanceService

        ms = MatchSlotService()
        cs = ClearanceService()
        morning = publish_slot(ms, "男子100米", "2026-09-01 10:00", "上午A")
        middle = publish_slot(ms, "女子跳远", "2026-09-01 11:30", "中间B")
        noon = publish_slot(ms, "女子跳水", "2026-09-01 13:00", "午场C")

        form = make_form(
            cs, 前一场次=middle["id"], 后一场次=noon["id"],
            清场完成时间="2026-09-01 12:20", 现场签认人="陈场地",
            签字状态="待签字", 预留截止时间="2026-09-01 12:25",
        )
        ms.run_action(middle["id"], "撤回记录")

        result, message = cs.run_action(form["id"], "核验清场")
        assert result is None
        assert "相邻场次已变化" in message

        # 手续没办完的申请可以延续预留，也可能退回调度重新安排。
        held, message = cs.run_action(form["id"], "延续预留")
        assert held is not None, message
        assert held["status"] == "已预留"
        returned, message = cs.run_action(form["id"], "退回重排")
        assert returned is not None, message
        assert returned["status"] == "已退回"

        replaced = make_form(
            cs, 前一场次=morning["id"], 后一场次=noon["id"],
            清场完成时间="2026-09-01 12:22", 现场签认人="陈场地",
        )
        verified, message = cs.run_action(replaced["id"], "核验清场")
        assert verified is not None, message
        result, message = ms.run_action(
            noon["id"], "发布赛程",
            {"清场确认单": replaced["id"], "提前开场时间": "2026-09-01 12:30"},
        )
        assert result is not None, message
        assert result["开场采用清场确认单"] == replaced["id"]

    def test_supplementary_clearance_time_then_verification(self, fresh_store):
        from app.services.match_slot import MatchSlotService
        from app.services.clearance import ClearanceService

        ms = MatchSlotService()
        cs = ClearanceService()
        middle = publish_slot(ms, "女子跳远", "2026-09-01 11:30", "中间B")
        noon = publish_slot(ms, "女子跳水", "2026-09-01 13:00", "午场C")

        form = make_form(cs, 前一场次=middle["id"], 后一场次=noon["id"])
        result, message = cs.run_action(form["id"], "核验清场")
        assert result is None
        assert "清场完成时间" in message

        # 值班组随后补报清场完成时间。
        updated, message = cs.complete_action(
            form["id"], "核验清场",
            "现场补报：清场完成时间 2026-09-01 12:18；现场签认人 陈场地",
        )
        assert updated is not None, message
        assert updated["清场完成时间"] == "2026-09-01 12:18"
        assert updated["现场签认人"] == "陈场地"
        assert updated["status"] == "已确认"


class TestFirstOccupant:
    def test_first_occupant_blocks_second_match(self, fresh_store):
        from app.services.match_slot import MatchSlotService
        from app.services.clearance import ClearanceService

        ms = MatchSlotService()
        cs = ClearanceService()
        morning = publish_slot(ms, "男子100米", "2026-09-01 10:00", "上午A")
        middle = publish_slot(ms, "女子跳远", "2026-09-01 11:30", "中间B")
        noon = publish_slot(ms, "女子跳水", "2026-09-01 13:00", "午场C")
        later = publish_slot(ms, "女子跳远", "2026-09-01 13:30", "另一项D")

        first = make_form(
            cs, 前一场次=middle["id"], 后一场次=noon["id"],
            清场完成时间="2026-09-01 12:20", 现场签认人="陈场地", 负责人="张调度",
        )
        second = make_form(
            cs, 前一场次=noon["id"], 后一场次=later["id"],
            原定开场时间="2026-09-01 13:30",
            清场完成时间="2026-09-01 12:22", 现场签认人="陈场地", 负责人="李编排",
        )
        assert cs.run_action(first["id"], "核验清场")[0] is not None
        assert cs.run_action(second["id"], "核验清场")[0] is not None

        opened, message = ms.run_action(
            noon["id"], "发布赛程",
            {"清场确认单": first["id"], "提前开场时间": "2026-09-01 12:30"},
        )
        assert opened is not None, message

        blocked, message = ms.run_action(
            later["id"], "发布赛程",
            {"清场确认单": second["id"], "提前开场时间": "2026-09-01 12:30"},
        )
        assert blocked is None
        assert "最先占用" in message
        # 另一场仍可按自己的办理记录继续核准时间。
        assert cs.get_entry(second["id"])["status"] == "已确认"
        assert ms.get_entry(later["id"])["status"] == "已确认"

        occupation = next(
            g for g in cs.handover_view("主体育场")["occupancies"]
            if g["时间"].endswith("12:30")
        )
        assert occupation["最先占用"]["场次ID"] == noon["id"]
        assert second["id"] in [form["id"] for form in occupation["其他申请"]]


class TestClearanceRules:
    def test_form_must_reference_published_previous_slot(self, fresh_store):
        from app.services.match_slot import MatchSlotService
        from app.services.clearance import ClearanceService

        ms = MatchSlotService()
        cs = ClearanceService()
        middle = publish_slot(ms, "女子跳远", "2026-09-01 11:30", "中间B")
        draft = ms.create_entry({
            "所属赛项": "女子跳水",
            "比赛时间": "2026-09-01 13:00",
            "对阵双方": "午场C",
            "场地名称": "主体育场",
        })[0]

        entry, missing = cs.create_entry({
            "场地名称": "主体育场",
            "前一场次": middle["id"],
            "后一场次": draft["id"],
            "申请开场时间": "2026-09-01 12:30",
        })
        assert entry is None
        assert "尚未发布" in missing[0]

    def test_early_request_cannot_be_later_than_original(self, fresh_store):
        from app.services.match_slot import MatchSlotService
        from app.services.clearance import ClearanceService

        ms = MatchSlotService()
        cs = ClearanceService()
        middle = publish_slot(ms, "女子跳远", "2026-09-01 11:30", "中间B")
        noon = publish_slot(ms, "女子跳水", "2026-09-01 13:00", "午场C")
        entry, missing = cs.create_entry({
            "场地名称": "主体育场",
            "前一场次": middle["id"],
            "后一场次": noon["id"],
            "申请开场时间": "2026-09-01 13:30",
            "原定开场时间": "2026-09-01 13:00",
        })
        assert entry is None
        assert "不能晚于" in missing[0]
