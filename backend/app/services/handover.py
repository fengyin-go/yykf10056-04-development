"""农技交接领域服务：登记交接单之外，还要让接班人真正接得走田块上的作业。"""
from __future__ import annotations

from typing import Any

from app.services import handover_flow
from app.services.base import BaseModuleService
from app.store import store


class HandoverService(BaseModuleService):
    MODULE = "handover"
    ENTITY = "交接单"
    OPERATION_TERM = "完成交接"
    ACTION_HOLD = None
    LIST_FIELDS = ["交出人员", "接班农技", "田块", "遗留事项", "接班时刻", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["交出人员", "接班农技", "遗留事项"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "完成交接": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "接班办理": "已确认",
        "作废接班人凭证": "已确认",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        field = str(values.get("田块") or "").strip()
        moment = str(values.get("接班时刻") or "").strip()
        if field:
            entry["田块"] = field
        if moment:
            entry["接班时刻"] = moment
        entry["交接进度"] = "待办理"
        entry["办理明细"] = []
        entry["办理实况"] = ""
        return entry, []

    def _run_action(self, entry_id: int, action: str,
                    values: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        if action == "接班办理":
            return self.issue_successor_token(entry_id, values)
        if action == "作废接班人凭证":
            return self.void_successor_token(entry_id, values)
        if action == "撤回记录":
            with store.edit_many(self.MODULE, handover_flow.TOKEN_MODULE):
                entry = store.find(self.MODULE, entry_id)
                if entry is None:
                    return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
                handover_flow.revoke_all_for_handover(entry, "交接单已撤回")
                entry["status"] = "已撤回"
                entry["pending"] = False
                entry["abnormal"] = True
                entry["交接进度"] = "已撤回"
            return entry, "交接单已撤回"
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if action == "完成交接":
                message = self._check_handover_ready_for_complete(entry, values)
                if message:
                    return None, message
            entry, message = self._run_default_action(entry_id, action, values)
            if entry is not None and action == "完成交接":
                entry["交接进度"] = "已交接待办理"
            return entry, message

    def _check_handover_ready_for_complete(self, entry: dict[str, Any],
                                           values: dict[str, Any]) -> str | None:
        field = str(values.get("田块") or entry.get("田块") or "").strip()
        moment = str(values.get("接班时刻") or entry.get("接班时刻") or "").strip()
        if field and not entry.get("田块"):
            entry["田块"] = field
        if moment and not entry.get("接班时刻"):
            entry["接班时刻"] = moment
        if not entry.get("田块"):
            return "完成交接前需写明交接覆盖的田块编号。"
        if not entry.get("接班时刻"):
            return "完成交接前需写明接班时刻，凭证按该时刻生效。"
        entry["交接进度"] = entry.get("交接进度") or "待办理"
        return None

    # ------------------------------------------------------------- 接班办理凭证

    def issue_successor_token(self, handover_id: int,
                              values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        with store.edit_many(self.MODULE, handover_flow.TOKEN_MODULE):
            entry = store.find(self.MODULE, handover_id)
            try:
                token = handover_flow.issue_token(handover_id, values)
            except handover_flow.HandoverFlowError as error:
                return None, error.message
            field = str(token.get("田块编号") or "")
            moment = str(token.get("接班时刻") or "")
            entry["田块"] = entry.get("田块") or field
            entry["接班时刻"] = entry.get("接班时刻") or moment
            entry["接班办理凭证"] = token.get("id")
            entry["交接进度"] = "已出凭证待办理"
            handover_flow.sync_handover(entry)
            return entry, (
                f"已生成接班办理凭证 #{token['id']}：{token.get('接班农技')} 可凭该凭证"
                f"在 {field} 办理交接单覆盖的作业。")

    def void_successor_token(self, handover_id: int,
                             values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        with store.edit_many(self.MODULE, handover_flow.TOKEN_MODULE):
            entry = store.find(self.MODULE, handover_id)
            if entry is None:
                return None, f"交接单 {handover_id} 不存在或已归档"
            token_id = values.get("凭证编号") or entry.get("接班办理凭证")
            if not token_id:
                return None, "该交接单没有可作废的接班办理凭证。"
            try:
                token = handover_flow.revoke_token(
                    int(token_id), str(values.get("说明") or "交班人作废"))
            except handover_flow.HandoverFlowError as error:
                return None, error.message
            entry["交接进度"] = "凭证已作废"
            entry["接班办理凭证"] = None
            handover_flow.sync_handover(entry)
            return entry, f"接班办理凭证 #{token['id']} 已作废。"

    # ------------------------------------------------------------- 查询

    def tokens_for(self, handover_id: int) -> list[dict[str, Any]]:
        return [
            handover_flow.token_view(row)
            for row in store.rows(handover_flow.TOKEN_MODULE)
            if row.get("交接单") == handover_id
        ]

    def pending_work(self, handover_id: int) -> dict[str, Any]:
        """交接清单里的待办：每条施肥作业是否已被领走、还有哪些能实际办理。"""
        entry = store.find(self.MODULE, handover_id)
        if entry is None:
            raise handover_flow.HandoverFlowError(f"交接单 {handover_id} 不存在")
        items = []
        for field in handover_flow.coverage(entry):
            work = [
                row for row in store.rows("fertilize")
                if row.get("田块编号") == field and row.get("status") != "已撤回"
            ]
            if not work:
                items.append({"田块编号": field, "可实际办理": False,
                              "说明": "该田块没有登记施肥作业"})
            for fertilize in work:
                claim = handover_flow.claim_for_item(int(fertilize["id"]), field)
                item = {
                    "田块编号": field,
                    "办理项": fertilize["id"],
                    "施肥记录": fertilize.get("登记编号"),
                    "作业状态": fertilize.get("status"),
                    "可实际办理": claim is None and fertilize.get("status") != "已确认",
                }
                if fertilize.get("status") == "已确认":
                    item["可实际办理"] = False
                    item["实际用量公斤"] = fertilize.get("实际用量公斤")
                    item["实际施用时刻"] = fertilize.get("实际施用时刻")
                    item["实际经办"] = fertilize.get("实际经办")
                if claim is not None:
                    item.update({
                        "办理状态": claim.get("status"),
                        "占用人": claim.get("经办人"),
                        "办理凭证": claim.get("id"),
                    })
                    if claim.get("status") == handover_flow.CLAIM_SUBMITTED:
                        item["等待"] = "实用回执"
                    elif claim.get("status") == handover_flow.CLAIM_HELD:
                        item["等待"] = "交回或实用回执"
                items.append(item)
        return {"ok": True, "handover_id": handover_id,
                "fields": handover_flow.coverage(entry),
                "available": sum(1 for item in items if item.get("可实际办理")),
                "items": items}

    def freeze_incomplete(self) -> dict:
        """农事交接 → 冻结未完成项：列出全模块中待处理或异常条目。"""
        module_names = store.module_names()
        incomplete = []
        for name in module_names:
            rows = store.rows(name)
            for r in rows:
                if r.get("pending") or r.get("abnormal"):
                    incomplete.append({
                        "module": name,
                        "id": r["id"],
                        "status": r.get("status"),
                        "pending": r.get("pending"),
                        "abnormal": r.get("abnormal"),
                    })
        return {
            "ok": True,
            "total_incomplete": len(incomplete),
            "items": incomplete,
            "can_handover": len(incomplete) == 0,
            "message": "所有事项已完成，可以交接" if len(incomplete) == 0 else f"还有{len(incomplete)}项待解决，建议冻结后交接",
        }


class HandoverTokenService(BaseModuleService):
    """接班办理凭证的只读台账；凭证只能由交接单“接班办理”生成。"""

    MODULE = handover_flow.TOKEN_MODULE
    ENTITY = "接班办理凭证"
    OPERATION_TERM = "查看凭证"
    LIST_FIELDS = ["交接单", "交出人员", "接班农技", "田块编号", "接班时刻", "凭证状态", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["有效", "已失效"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []

    def list_entries(self, *, filters=None, keyword=None, status=None,
                     page=1, size=20):
        rows = [handover_flow.token_view(row) for row in store.rows(self.MODULE)]
        for field, expected in (filters or {}).items():
            if field in self.LIST_FIELDS:
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword and self.LIST_FIELDS:
            field = self.LIST_FIELDS[0]
            rows = [row for row in rows
                    if keyword.casefold() in str(row.get(field, "")).casefold()]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def create_entry(self, values: dict[str, Any]):
        return None, ["接班办理凭证只能通过交接单的“接班办理”动作生成"]


class FieldClaimService(BaseModuleService):
    """现场办理记录只读台账：核对田块、经办人和实际结果。"""

    MODULE = handover_flow.CLAIM_MODULE
    ENTITY = "现场办理记录"
    OPERATION_TERM = "查看办理"
    LIST_FIELDS = ["交接单", "田块编号", "经办人", "凭证编号", "实际用量公斤",
                   "实际施用时刻", "登记编号", "负责人", "备注说明"]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["现场办理中", "待回执", "已实用", "已交回"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]):
        return None, ["现场办理记录由施肥记录的“现场办理”动作生成"]
