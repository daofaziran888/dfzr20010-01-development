"""转播协调领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class MediaBroadcastService(BaseModuleService):
    MODULE = "media_broadcast"
    ENTITY = "转播计划"
    OPERATION_TERM = "确认转播"
    ACTION_HOLD = None
    LIST_FIELDS = ["转播场次", "转播平台", "机位数量", "解说人员", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["转播场次", "转播平台", "机位数量"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认转播": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
