"""赛后总结领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class SummaryService(BaseModuleService):
    MODULE = "summary"
    ENTITY = "总结报告"
    OPERATION_TERM = "签发总结"
    ACTION_HOLD = None
    LIST_FIELDS = ["报告标题", "编写人", "提交日期", "审核状态", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["报告标题", "编写人", "提交日期"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"签发总结": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
