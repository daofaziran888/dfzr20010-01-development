"""模块服务基类：共享查询、登记、动作和统计骨架，业务差异留在各模块文件。"""
from __future__ import annotations

from typing import Any

from app.store import store


class BaseModuleService:
    MODULE = ""
    ENTITY = ""
    LIST_FIELDS: list[str] = []
    REQUIRED_FIELDS: list[str] = []
    STATUS_ORDER: list[str] = []
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []
    ACTION_HOLD = None

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = list(store.rows(self.MODULE))
        for field, expected in (filters or {}).items():
            if field in self.LIST_FIELDS:
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword and self.LIST_FIELDS:
            field = self.LIST_FIELDS[0]
            rows = [row for row in rows if keyword.casefold() in str(row.get(field, "")).casefold()]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        return store.find(self.MODULE, entry_id)

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit(self.MODULE):
            return self._create_entry(values)

    def _normalize_values(self, values: dict[str, Any]) -> dict[str, Any]:
        """子类可覆盖：登记前收敛字段别名或补全派生字段。"""
        return values

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        values = self._normalize_values(dict(values))
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        # Cross-module validation hook
        cross_error = self._cross_create_validate(values)
        if cross_error:
            return None, [cross_error]
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        self._cross_create_post(entry, values)
        return entry, []

    def _cross_create_validate(self, values: dict[str, Any]) -> str | None:
        """子类可覆盖：创建时的跨模块校验，返回错误信息或 None。"""
        return None

    def _cross_create_post(self, entry: dict[str, Any], values: dict[str, Any]) -> None:
        """子类可覆盖：创建后的跨模块联动操作。"""
        pass

    def run_action(self, entry_id: int, action: str,
                   values: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            return self._run_action(entry_id, action, values)

    def _run_action(self, entry_id: int, action: str,
                    values: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        self._apply_action_values(entry, action, dict(values or {}))
        target = self._target_status(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        hold = self.ACTION_HOLD
        if hold and action == hold['action']:
            field = hold['match_field']
            if not entry.get(field):
                return None, f"缺少{field}，无法核验"
            if any(row.get(field) == entry[field] and row['status'] == hold['source_status']
                   for row in store.rows(hold['source'])):
                return None, hold['message']
        # Cross-module action validation
        cross_error = self._cross_action_validate(entry_id, action, entry)
        if cross_error:
            return None, cross_error
        old_status = entry.get("status")
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        # Cross-module action post hook
        self._cross_action_post(entry_id, action, entry, old_status)
        return entry, f"{self.ENTITY}已{action}"

    def _target_status(self, action: str) -> str | None:
        """子类可覆盖：把动作名映射到目标状态，便于支持动作同义词。"""
        return self.ACTION_RULES.get(action)

    def _apply_action_values(self, entry: dict[str, Any], action: str,
                             values: dict[str, Any]) -> None:
        """子类可覆盖：动作请求里附带的字段（如补报时间）在动作前合并进记录。"""
        for field, value in values.items():
            if value is not None and field in self.LIST_FIELDS:
                entry[field] = value

    def _cross_action_validate(self, entry_id: int, action: str, entry: dict[str, Any]) -> str | None:
        """子类可覆盖：动作执行前的跨模块校验。"""
        return None

    def _cross_action_post(self, entry_id: int, action: str, entry: dict[str, Any],
                           old_status: str) -> None:
        """子类可覆盖：动作执行后的跨模块联动操作。"""
        pass

    def complete_action(self, entry_id: int, action: str,
                        remainder: str | None = None,
                        values: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
        """执行动作，并把动作后的补充报文（如现场补报时间）合并进记录。

        与 ``run_action`` 相同的事务语义：动作与补充信息一起落库，
        ``complete_action`` 只用于需要携带附加信息的模块。
        """
        with store.edit(self.MODULE):
            if remainder and remainder.strip():
                # 补充报文里的信息视同随动作提交的字段，动作校验前先合并。
                values = dict(values or {})
                values["备注"] = remainder.strip()
            result = self._run_action(entry_id, action, values)
            entry, message = result
            if entry is None or remainder is None or not remainder.strip():
                return result
            note = f"{message}；补充：{remainder.strip()}"
            entry.setdefault("处理记录", []).append({
                "动作": action,
                "补充信息": remainder.strip(),
                "状态": entry.get("status"),
            })
            self._apply_remainder(entry, remainder.strip())
            return entry, note

    def _apply_remainder(self, entry: dict[str, Any], remainder: str) -> None:
        """子类可覆盖：解析动作后的补充报文。"""
        pass

    def domain_snapshot(self) -> dict[str, Any]:
        """返回本模块的状态统计与业务对象，供其他模块读取。"""
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        return {
            "module": self.MODULE,
            "entity": self.ENTITY,
            "artifact": f"{self.ENTITY}状态记录",
            "count": len(rows),
            "by_status": by_status,
            "abnormal": sum(1 for row in rows if row.get("abnormal")),
        }