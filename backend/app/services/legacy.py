"""赛果归档领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class LegacyService(BaseModuleService):
    MODULE = "legacy"
    ENTITY = "归档记录"
    OPERATION_TERM = "归档"
    ACTION_HOLD = None
    LIST_FIELDS = ["归档类型", "关联赛项", "归档日期", "保存方式", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["归档类型", "关联赛项", "归档日期"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"归档": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
