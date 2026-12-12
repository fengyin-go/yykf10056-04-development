"""施肥作业的现场办理、交回与实用回执。

这里回答的是“谁在田里、谁有资格确认这袋肥”。交接单只登记接班人与遗留
事项，不能替代现场办理；一袋待用料在同一时刻只能有一个班握着现场资格：

* 原经办先领走现场办理 → 接班凭证转为“已转交”，接班人只能查到还在等哪笔
  交回或实用回执，拿不到第二份执行资格；
* 原经办交出待用料并确认未实际使用 → 现场资格释放，接班凭证恢复有效，
  接班人才能在自己的作业入口实际办理；
* 两班同时提交用肥确认 → ``store.edit_many`` 以同一把写锁串行核对田块占用，
  只有仍握着现场资格的一班生效；
* 回执丢失后重进原办件 → 已确认的结果按原时间、原用量、原经办返回，重提
  不会改写实际结果。
"""
from __future__ import annotations

from typing import Any

from app.services import handover_flow as flow
from app.store import store

FERTILIZE = flow.FERTILIZE_MODULE
HANDOVER = flow.HANDOVER_MODULE
CLAIMS = flow.CLAIM_MODULE
TOKENS = flow.TOKEN_MODULE


class ActionError(Exception):
    def __init__(self, message: str, entry: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.entry = entry


def _field_of(fertilize: dict[str, Any], values: dict[str, Any]) -> str:
    field = str(values.get("田块编号") or fertilize.get("田块编号") or "").strip()
    if not field:
        raise ActionError("施肥记录缺少田块编号，无法核对现场办理资格。")
    return field


def _operator(values: dict[str, Any]) -> str:
    operator = str(values.get("经办人") or "").strip()
    if not operator:
        raise ActionError("请写明实际经办人，现场资格按人核对。")
    return operator


def _live_claim(fertilize_id: int, field: str) -> dict[str, Any] | None:
    """这一条施肥作业自己的现场资格；同田另一项待办不占它的资格。"""
    return flow.claim_for_item(fertilize_id, field)


def _handover_for(field: str, token: dict[str, Any] | None,
                  handover_id: Any = None) -> dict[str, Any] | None:
    if token:
        return flow.find_handover(int(token.get("交接单") or 0))
    if handover_id:
        return flow.find_handover(int(handover_id))
    candidates = [
        row for row in store.rows(HANDOVER)
        if field in flow.coverage(row) and row.get("status") != "已撤回"
    ]
    return candidates[-1] if candidates else None


def _check_token(
    token: dict[str, Any],
    *,
    field: str,
    operator: str,
    moment: str,
) -> None:
    if token.get("status") == flow.TOKEN_VOID:
        raise ActionError(
            f"接班办理凭证 #{token['id']} 已失效（{token.get('凭证状态') or '已失效'}），不能办理。")
    if token.get("接班农技") != operator:
        raise ActionError(
            f"接班办理凭证 #{token['id']} 属于接班农技 {token.get('接班农技')}，{operator} 不能使用。")
    if str(token.get("田块编号") or "") != field:
        raise ActionError(
            f"接班办理凭证 #{token['id']} 只覆盖田块 {token.get('田块编号')}，"
            f"不能用于田块 {field}。")
    handover = flow.find_handover(int(token.get("交接单") or 0))
    if handover is None or handover.get("status") == "已撤回":
        raise ActionError(f"接班办理凭证 #{token['id']} 对应的交接单已撤回或归档。")
    if field not in flow.coverage(handover):
        raise ActionError(
            f"田块 {field} 不在交接单 {handover['id']} 覆盖范围内，凭证不适用。")
    if str(token.get("接班时刻") or "") > moment:
        # 现场钟点没到接班时刻时，凭证尚未生效。
        raise ActionError(
            f"田块 {field} 的接班时刻是 {token.get('接班时刻')}，{moment} 时凭证尚未生效。")


def _refresh_token_after_release(token: dict[str, Any], claim: dict[str, Any]) -> None:
    if token is None:
        return
    flow.note_live_claims(token)
    token["凭证状态"] = (
        f"原经办 {claim.get('经办人')} 已交回待用料并确认未实际使用，可实际办理")
    token["释放时刻"] = flow.now_text()


def _bind_handover(fertilize: dict[str, Any], field: str,
                   token: dict[str, Any] | None, handover_id: Any) -> int | None:
    handover = _handover_for(field, token, handover_id)
    if handover is not None:
        fertilize["交接单"] = handover.get("id")
        return int(handover.get("id"))
    return None


# ------------------------------------------------------------------ 操作入口

def take_field_claim(fertilize_id: int, values: dict[str, Any]) -> tuple[dict, str]:
    """从施肥记录领取现场办理：同一田块只发一份现场资格。"""
    with store.edit_many(FERTILIZE, CLAIMS, TOKENS):
        fertilize = store.find(FERTILIZE, fertilize_id)
        if fertilize is None:
            return None, f"施肥记录 {fertilize_id} 不存在或已归档"
        operator = _operator(values)
        field = _field_of(fertilize, values)
        moment = str(values.get("办理时刻") or flow.now_text())
        existing = _live_claim(fertilize_id, field)
        if existing is not None and existing.get("经办人") == operator:
            # 同一经办人重复领取：返回原资格，不重复发放。
            return fertilize, (
                f"田块 {field} 的现场资格已在办理凭证 #{existing['id']} 上，"
                f"当前状态：{existing.get('status')}。")
        if existing is not None and existing.get("status") == flow.CLAIM_USED:
            return None, (
                f"田块 {field} 的本袋用肥已由 {existing.get('经办人')} 实际确认使用，"
                f"不能再领取第二份现场资格。")

        token_id = values.get("凭证编号")
        token = store.find(TOKENS, int(token_id)) if token_id else None
        if token_id and token is None:
            return None, f"接班办理凭证 {token_id} 不存在"
        if token:
            try:
                _check_token(token, field=field, operator=operator, moment=moment)
            except ActionError as error:
                return None, error.message
        if existing is not None:
            return None, _blocked_message(existing, operator)

        if str(fertilize.get("status")) == "已确认":
            return None, "该施肥记录已确认施用，不能再次领取现场资格。"

        handover_id = _bind_handover(fertilize, field, token, values.get("交接单"))
        claims = store.rows(CLAIMS)
        claim = {
            "id": flow.next_id(claims),
            "status": flow.CLAIM_HELD,
            "pending": True,
            "abnormal": False,
            "交接单": handover_id,
            "田块编号": field,
            "凭证编号": token.get("id") if token else None,
            "经办人": operator,
            "原经办": values.get("原经办") or operator,
            "接班农技": token.get("接班农技") if token else values.get("接班农技"),
            "领取时刻": moment,
            "现场资格": True,
            "关联施肥": fertilize_id,
            "登记编号": f"CLM-{fertilize_id:04d}-{flow.next_id(claims):03d}",
            "负责人": operator,
            "备注说明": str(values.get("备注说明") or ""),
        }
        claims.append(claim)
        fertilize["交接单"] = handover_id
        fertilize["现场办理"] = claim["id"]
        fertilize["现场经办"] = operator
        fertilize["现场领取时刻"] = moment
        fertilize["status"] = "办理中"
        fertilize["pending"] = True
        fertilize["abnormal"] = False
        if token:
            token["pending"] = True
            token["凭证状态"] = f"已由 {operator} 领取现场办理"
            token["领取时刻"] = moment
            token["领取次数"] = int(token.get("领取次数") or 0) + 1
            flow.note_live_claims(token)
        # 同一张交接单上其他田块的凭证也同步“还有哪笔在原经办手里”。
        for other in store.rows(TOKENS):
            if other.get("id") == (token or {}).get("id"):
                continue
            if other.get("交接单") == (token or {}).get("交接单"):
                flow.note_live_claims(other)
        handover = flow.find_handover(handover_id) if handover_id else None
        if handover is not None:
            handover["当前办理"] = (
                f"{field} 已由 {operator} 领走现场办理，另一班暂不能确认用肥")
            handover["交接进度"] = "办理中"
        return fertilize, f"田块 {field} 的现场办理已由 {operator} 领取，凭证 #{claim['id']}"


def _blocked_message(claim: dict[str, Any], operator: str) -> str:
    if claim.get("status") == flow.CLAIM_SUBMITTED:
        return (
            f"田块 {claim.get('田块编号')} 的用肥确认已由原经办 {claim.get('经办人')} 提交，"
            f"正在等实用回执（凭证 #{claim.get('id')}）；回执未返回前 {operator} 不能取得执行资格。")
    return (
        f"田块 {claim.get('田块编号')} 的现场资格仍在原经办 {claim.get('经办人')} 手里"
        f"（凭证 #{claim.get('id')}，{claim.get('status')}）；"
        f"需其交回待用料并确认没有实际使用后，{operator} 才能接手。")


def release_materials(fertilize_id: int, values: dict[str, Any]) -> tuple[dict, str]:
    """交回待用料：原经办确认未实际使用，释放现场资格给接班人。"""
    with store.edit_many(FERTILIZE, CLAIMS, TOKENS, HANDOVER):
        fertilize = store.find(FERTILIZE, fertilize_id)
        if fertilize is None:
            return None, f"施肥记录 {fertilize_id} 不存在或已归档"
        operator = _operator(values)
        claim = _claim_for_entry(fertilize_id, values, operator)
        if claim is None:
            return None, "该施肥记录没有可交回的现场办理资格。"
        if claim.get("经办人") != operator:
            return None, (
                f"现场资格属于 {claim.get('经办人')}，{operator} 不能代为交回。")
        if claim.get("status") == flow.CLAIM_USED:
            return None, (
                f"该袋用肥已由 {claim.get('经办人')} 实际确认使用，不能按“未使用”交回。")
        if claim.get("status") == flow.CLAIM_SUBMITTED:
            return None, (
                "用肥确认已经提交，正在等实用回执；回执返回前不能按未使用交回。")
        if claim.get("status") == flow.CLAIM_RELEASED:
            return fertilize, f"该现场资格已于 {claim.get('交回时刻')} 交回，接班人可继续办理。"

        field = str(claim.get("田块编号") or "")
        claim["status"] = flow.CLAIM_RELEASED
        claim["pending"] = False
        claim["现场资格"] = False
        claim["交回时刻"] = str(values.get("交回时刻") or flow.now_text())
        claim["交回说明"] = str(values.get("说明") or "待用料已交回，确认没有实际使用")
        claim["失效时刻"] = claim["交回时刻"]
        fertilize["status"] = "待确认"
        fertilize["pending"] = True
        fertilize["现场办理"] = None
        fertilize["现场经办"] = None
        fertilize["现场资格"] = "已交回"
        fertilize["交回时刻"] = claim["交回时刻"]

        handover = flow.find_handover(int(claim.get("交接单") or 0)) if claim.get("交接单") else None
        token = store.find(TOKENS, int(claim.get("凭证编号") or 0)) if claim.get("凭证编号") else None
        if token is None and handover is not None:
            token = next(
                (row for row in store.rows(TOKENS)
                 if row.get("交接单") == handover.get("id")
                 and row.get("田块编号") == field
                 and row.get("status") == flow.TOKEN_ACTIVE),
                None,
            )
        if token is not None:
            _refresh_token_after_release(token, claim)
        if handover is not None:
            handover["当前办理"] = (
                f"{operator} 已交回 {field} 的待用料并确认未实际使用，"
                f"接班农技可继续实际办理")
            handover["交接进度"] = "已交回待办理"
            _append_line(handover, f"{field}：{operator} 已交回待用料，未实际使用")
        return fertilize, (
            f"{operator} 已交回 {field} 的待用料，现场资格释放；"
            f"接班农技可继续实际办理该袋用肥。")


def _claim_for_entry(fertilize_id: int, values: dict[str, Any],
                     operator: str) -> dict[str, Any] | None:
    claim_id = values.get("现场办理") or values.get("办理凭证")
    if claim_id:
        claim = store.find(CLAIMS, int(claim_id))
        if claim and claim.get("关联施肥") == fertilize_id:
            return claim
    field = str(values.get("田块编号") or "")
    for claim in store.rows(CLAIMS):
        if claim.get("关联施肥") == fertilize_id:
            if field and claim.get("田块编号") != field:
                continue
            return claim
    for claim in store.rows(CLAIMS):
        if claim.get("经办人") == operator and claim.get("status") in (
                flow.CLAIM_HELD, flow.CLAIM_SUBMITTED):
            if not field or claim.get("田块编号") == field:
                return claim
    return None


def _append_line(handover: dict[str, Any], line: str) -> None:
    existing = str(handover.get("办理实况") or "").strip()
    lines = [part for part in existing.split("；") if part]
    if line not in lines:
        lines.append(line)
    handover["办理实况"] = "；".join(lines)


def submit_use_confirmation(fertilize_id: int,
                            values: dict[str, Any]) -> tuple[dict, str]:
    """提交实际用肥结果；同一袋肥只有仍握现场资格的一班能生效。"""
    with store.edit_many(FERTILIZE, CLAIMS, TOKENS, HANDOVER):
        fertilize = store.find(FERTILIZE, fertilize_id)
        if fertilize is None:
            return None, f"施肥记录 {fertilize_id} 不存在或已归档"
        operator = _operator(values)
        field = _field_of(fertilize, values)
        moment = str(values.get("实际施用时刻") or values.get("提交时刻") or flow.now_text())
        amount = flow.parse_amount(values.get("实际用量公斤", values.get("用量公斤")))
        if amount is None or amount <= 0:
            return None, "实际用量公斤需为大于 0 的数字。"
        if str(fertilize.get("status")) == "已确认" and (
                fertilize.get("实际用量公斤") is not None
                or fertilize.get("实际经办") is not None):
            return _already_confirmed(
                fertilize,
                {"经办人": fertilize.get("实际经办") or fertilize.get("负责人"),
                 "实际用量公斤": fertilize.get("实际用量公斤"),
                 "实际施用时刻": fertilize.get("实际施用时刻")},
                operator, amount)

        claim = _live_claim(fertilize_id, field)
        if claim is not None and claim.get("status") == flow.CLAIM_USED:
            return _already_confirmed(fertilize, claim, operator, amount)
        if claim is not None and claim.get("经办人") != operator:
            return None, _blocked_message(claim, operator)

        holds_claim = claim is not None and claim.get("经办人") == operator
        token_id = values.get("凭证编号")
        token = store.find(TOKENS, int(token_id)) if token_id else None
        if token_id and token is None:
            return None, f"接班办理凭证 {token_id} 不存在"
        if token and not holds_claim:
            # 凭证只用于接班人在没有其它现场资格时取得执行权。
            try:
                _check_token(token, field=field, operator=operator, moment=moment)
            except ActionError as error:
                return None, error.message
        elif token is not None and holds_claim:
            # 原经办凭现场资格办理，只需凭证覆盖这块田。
            if str(token.get("田块编号") or "") != field:
                return None, (
                    f"接班办理凭证 #{token['id']} 只覆盖田块 {token.get('田块编号')}，"
                    f"不能用于田块 {field}。")
        elif claim is not None and claim.get("凭证编号"):
            token = store.find(TOKENS, int(claim.get("凭证编号")))

        if claim is not None and claim.get("经办人") != operator:
            return None, _blocked_message(claim, operator)

        if claim is None:
            claim = _claim_implicit(fertilize, field, operator, values, moment, token)
        else:
            claim["status"] = flow.CLAIM_USED
            claim["pending"] = False
            claim["现场资格"] = False
            claim["提交时刻"] = moment
            claim["实际用量公斤"] = amount
            claim["实际施用时刻"] = moment
            claim["结果来源"] = str(values.get("结果来源") or "现场实用回执")

        fertilize["status"] = "已确认"
        fertilize["pending"] = False
        fertilize["abnormal"] = False
        fertilize["用量公斤"] = amount
        fertilize["实际用量公斤"] = amount
        fertilize["实际施用时刻"] = moment
        fertilize["实际经办"] = operator
        fertilize["现场经办"] = operator
        fertilize["现场办理"] = claim.get("id")
        fertilize["实际田块"] = field
        fertilize["确认来源"] = claim["结果来源"]

        handover = flow.find_handover(int(claim.get("交接单") or 0)) if claim.get("交接单") else None
        if handover is None:
            handover = _handover_for(field, token, values.get("交接单"))
        if handover is not None:
            flow.record_handover_item(
                handover,
                field=field,
                operator=operator,
                amount=amount,
                moment=moment,
                fertilize_id=fertilize_id,
                handover_recorded=True,
            )
            handover["当前办理"] = f"{field} 的用肥已由 {operator} 实际确认 {amount} 公斤"
            _append_line(handover, f"{field}：{operator} 实际确认 {amount} 公斤")
        if token is not None:
            token["实际田块"] = field
            token["实际用量公斤"] = amount
            token["实际经办"] = operator
            token["办理时刻"] = moment
            token["status"] = flow.TOKEN_ACTIVE
            token["pending"] = True
            token["凭证状态"] = (
                f"已由 {operator} 实际办理 {field}，可继续办理交接单其他未占用作业")
            token["办理次数"] = int(token.get("办理次数") or 0) + 1
        return fertilize, f"{operator} 已实际确认 {field} 用肥 {amount} 公斤"


def _already_confirmed(fertilize: dict[str, Any], claim: dict[str, Any],
                       operator: str, amount: float) -> tuple[dict, str]:
    """回执丢失后的重进：返回既有结果，绝不改写时间和用量。"""
    confirmed_by = (
        claim.get("经办人")
        or fertilize.get("实际经办")
        or fertilize.get("负责人")
    )
    confirmed_amount = claim.get("实际用量公斤")
    if confirmed_amount is None:
        confirmed_amount = fertilize.get("实际用量公斤", fertilize.get("用量公斤"))
    confirmed_at = (
        claim.get("实际施用时刻")
        or fertilize.get("实际施用时刻")
        or fertilize.get("确认时刻")
    )
    actual_field = fertilize.get("实际田块") or claim.get("田块编号")
    if operator == confirmed_by and flow.parse_amount(amount) == flow.parse_amount(confirmed_amount):
        return fertilize, (
            f"实际结用已存在：{actual_field} 由 {confirmed_by} 于 {confirmed_at} "
            f"确认 {confirmed_amount} 公斤，重复提交未改变结果。")
    return None, (
        f"实际结果已由 {confirmed_by} 于 {confirmed_at} 确认 {actual_field} "
        f"实用 {confirmed_amount} 公斤；本次由 {operator} 重提 {amount} 公斤不生效，"
        f"原时间、原用量和原经办保持不变。")


def _claim_implicit(
    fertilize: dict[str, Any], field: str, operator: str,
    values: dict[str, Any], moment: str, token: dict[str, Any] | None,
) -> dict[str, Any]:
    handover_id = _bind_handover(fertilize, field, token, values.get("交接单"))
    claims = store.rows(CLAIMS)
    claim = {
        "id": flow.next_id(claims),
        "status": flow.CLAIM_HELD,
        "pending": True,
        "abnormal": False,
        "交接单": handover_id,
        "田块编号": field,
        "凭证编号": token.get("id") if token else None,
        "经办人": operator,
        "原经办": fertilize.get("现场经办") or operator,
        "接班农技": token.get("接班农技") if token else values.get("接班农技"),
        "领取时刻": fertilize.get("现场领取时刻") or moment,
        "现场资格": True,
        "关联施肥": fertilize.get("id"),
        "登记编号": f"CLM-{fertilize.get('id'):04d}-{flow.next_id(claims):03d}",
        "负责人": operator,
        "结果来源": str(values.get("结果来源") or "现场实用回执"),
    }
    claims.append(claim)
    fertilize["交接单"] = handover_id
    fertilize["现场办理"] = claim["id"]
    return claim


def withdraw(fertilize_id: int, values: dict[str, Any]) -> tuple[dict, str]:
    """撤回记录：现场资格一并撤销，但已实际确认的结果不可撤回。"""
    with store.edit_many(FERTILIZE, CLAIMS, TOKENS, HANDOVER):
        fertilize = store.find(FERTILIZE, fertilize_id)
        if fertilize is None:
            return None, f"施肥记录 {fertilize_id} 不存在或已归档"
        if str(fertilize.get("status")) == "已确认":
            return None, "已实际确认的用肥结果不能撤回，需按实际结果核对。"
        field = str(fertilize.get("田块编号") or "")
        claim = _live_claim(fertilize_id, field) if field else None
        if claim is not None and claim.get("关联施肥") == fertilize_id:
            if claim.get("status") == flow.CLAIM_USED:
                return None, "现场办理已形成实际结果，不能撤回。"
            claim["status"] = flow.CLAIM_RELEASED
            claim["pending"] = False
            claim["现场资格"] = False
            claim["交回时刻"] = flow.now_text()
            claim["交回说明"] = "记录撤回"
            for token in store.rows(TOKENS):
                if token.get("占用办理") == claim.get("id"):
                    token["status"] = flow.TOKEN_ACTIVE
                    token["pending"] = True
                    token["凭证状态"] = "原办理已撤回，凭证恢复有效"
                    token["占用办理"] = None
        fertilize["status"] = "已撤回"
        fertilize["pending"] = False
        fertilize["abnormal"] = True
        return fertilize, "施肥记录已撤回"


# ------------------------------------------------------------------ 查询

def entry_result(fertilize_id: int, operator: str | None = None) -> dict[str, Any]:
    fertilize = store.find(FERTILIZE, fertilize_id)
    if fertilize is None:
        raise ActionError(f"施肥记录 {fertilize_id} 不存在或已归档")
    claims = [row for row in store.rows(CLAIMS) if row.get("关联施肥") == fertilize_id]
    claim = claims[-1] if claims else None
    result = {
        "ok": True,
        "fertilize_id": fertilize_id,
        "田块编号": fertilize.get("田块编号"),
        "status": fertilize.get("status"),
        "实际用量公斤": fertilize.get("实际用量公斤"),
        "实际施用时刻": fertilize.get("实际施用时刻"),
        "实际经办": fertilize.get("实际经办"),
        "确认来源": fertilize.get("确认来源"),
        "现场资格": claim.get("现场资格") if claim else None,
        "等待回执": (
            claim.get("status") == flow.CLAIM_SUBMITTED if claim else False),
        "办理凭证": claim.get("id") if claim else None,
        "凭证状态": claim.get("status") if claim else None,
        "原经办": claim.get("原经办") if claim else None,
        "接班农技": claim.get("接班农技") if claim else None,
        "请求经办人": operator,
        "message": "",
    }
    if claim is None:
        result["message"] = "该施肥记录还没有现场办理记录。"
    elif claim.get("status") == flow.CLAIM_USED:
        result["message"] = (
            f"实际结果：{result['田块编号']} 由 {result['实际经办']} 于 "
            f"{result['实际施用时刻']} 实际使用 {result['实际用量公斤']} 公斤。")
    elif claim.get("status") == flow.CLAIM_SUBMITTED:
        result["message"] = "用肥确认已提交，正在等实用回执；重进原办件可见返回结果。"
    elif claim.get("status") == flow.CLAIM_HELD:
        result["message"] = (
            f"现场资格仍在 {claim.get('经办人')} 手里，尚未确认实际使用。")
    else:
        result["message"] = f"现场资格已交回（{claim.get('交回时刻')}），等待实际办理。"
    return result
