"""志愿者分配领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class VolunteerService(BaseModuleService):
    MODULE = "volunteer"
    ENTITY = "志愿者"
    OPERATION_TERM = "分配岗位"
    ACTION_HOLD = None
    LIST_FIELDS = ["姓名", "服务岗位", "服务时段", "培训情况", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["姓名", "服务岗位", "服务时段"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"分配岗位": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
