"""场地规划领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class VenuePlanService(BaseModuleService):
    MODULE = "venue_plan"
    ENTITY = "场地"
    OPERATION_TERM = "确认场地"
    ACTION_HOLD = None
    LIST_FIELDS = ["场地名称", "容纳人数", "设施配置", "可用时段", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["场地名称", "容纳人数", "设施配置"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认场地": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
