"""施肥记录领域服务：登记施肥之外，还要核对谁实际握有这袋用肥的现场资格。"""
from __future__ import annotations

from typing import Any

from app.services import field_claim
from app.services.base import BaseModuleService
from app.store import store


class FertilizeService(BaseModuleService):
    MODULE = "fertilize"
    ENTITY = "施肥记录"
    OPERATION_TERM = "确认施肥"
    ACTION_HOLD = None
    LIST_FIELDS = ["施肥日期", "肥料种类", "用量公斤", "施用方式", "田块编号", "交接单", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["施肥日期", "肥料种类", "用量公斤"]
    STATUS_ORDER = ["草稿", "办理中", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "确认施肥": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "现场办理": "办理中",
        "交回待用料": "待确认",
        "实用回执": "已确认",
        "重进原办件": "已确认",
        "查看实际结果": "已确认",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super()._create_entry(values)
        if entry is not None:
            entry.setdefault("交接单", values.get("交接单"))
        return entry, missing

    def _run_action(self, entry_id: int, action: str,
                    values: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        try:
            if action == "现场办理":
                return field_claim.take_field_claim(entry_id, values)
            if action == "交回待用料":
                return field_claim.release_materials(entry_id, values)
            if action in ("实用回执", "确认施肥", "提交确认"):
                # 确认用肥就是把实际结果回写交接单；提交确认只走到待回执。
                if action == "提交确认":
                    return self._submit_pending(entry_id, values)
                return field_claim.submit_use_confirmation(entry_id, values)
            if action == "撤回记录":
                return field_claim.withdraw(entry_id, values)
        except field_claim.ActionError as error:
            return None, error.message
        with store.edit(self.MODULE):
            return self._run_default_action(entry_id, action, values)

    def _submit_pending(self, entry_id: int,
                        values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """提交确认：登记“已递出、等回执”，不提前写实际用量。"""
        with store.edit_many(self.MODULE, field_claim.CLAIMS):
            fertilize = store.find(self.MODULE, entry_id)
            if fertilize is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if fertilize.get("status") == "已确认":
                return None, "已实际确认的用肥结果不能改回待确认。"
            operator = str(values.get("经办人") or fertilize.get("现场经办") or "").strip()
            field = str(values.get("田块编号") or fertilize.get("田块编号") or "").strip()
            claim = field_claim.flow.claim_for_field(field) if field else None
            if claim is not None and claim.get("status") == field_claim.flow.CLAIM_USED:
                return None, (
                    f"田块 {field} 的本袋用肥已由 {claim.get('经办人')} 实际确认使用。")
            if claim is not None and claim.get("经办人") != operator:
                return None, field_claim._blocked_message(claim, operator)
            if claim is None:
                claim = field_claim._claim_implicit(
                    fertilize, field, operator, values, field_claim.flow.now_text(), None)
            if claim.get("status") == field_claim.flow.CLAIM_HELD:
                claim["status"] = field_claim.flow.CLAIM_SUBMITTED
                claim["pending"] = True
                claim["提交时刻"] = field_claim.flow.now_text()
            fertilize["status"] = "待确认"
            fertilize["pending"] = True
            fertilize["提交确认时刻"] = claim.get("提交时刻")
            return fertilize, (
                f"用肥确认已由 {operator} 提交，正在等实用回执；"
                f"回执返回前另一边不能取得执行资格。")

    def actual_result(self, entry_id: int, operator: str | None = None) -> dict[str, Any]:
        try:
            return field_claim.entry_result(entry_id, operator)
        except field_claim.ActionError as error:
            return {"ok": False, "message": error.message}

    def suggest_quality_check(self, fertilize_id: int) -> dict:
        """施肥执行 → 质检生成：施肥后建议生成土壤肥力检测项。"""
        from app.store import store
        fert = store.find(self.MODULE, fertilize_id)
        if not fert:
            return {"ok": False, "error": f"施肥记录 {fertilize_id} 不存在"}
        qualities = store.rows("quality")
        existing = [q for q in qualities if fert.get("施肥日期", "") in (q.get("登记编号", ""))]
        return {
            "ok": True,
            "fertilize_date": fert.get("施肥日期"),
            "fertilizer_type": fert.get("肥料种类"),
            "amount": fert.get("实际用量公斤") or fert.get("用量公斤"),
            "check_items": ["氮磷钾含量检测", "土壤酸碱度检测", "有机质含量检测"],
            "existing_quality_count": len(existing),
        }
