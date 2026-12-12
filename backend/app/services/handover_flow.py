"""接班办理凭证与现场办理资格。

交接单本身只回答“谁接班、还遗留什么”。田块上的施肥作业由各班的“作业入口”
实际办理，所以另设两本账：

* ``handover_token``：接班办理凭证。交班人写明田块与接班时刻后生成，只有
  “接班农技”本人、且在接班时刻之后、且田块仍在交接单覆盖范围内，才能用它
  在自己的入口办理。
* ``field_claim``：现场办理记录。同一田块同一办理项只能有一份“有效”的办理
  资格；原经办先领走现场办理时，接班凭证不会生效，接班人只能查到
  “还在等哪一笔交回或实用回执”。

两个班同时提交用肥确认时，先原子地核对同一田块是否已有另一方领走，再写
施肥记录、交接单和凭证，因此只有仍握有现场资格的一班生效。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.store import store

TOKEN_MODULE = "handover_token"
CLAIM_MODULE = "field_claim"
HANDOVER_MODULE = "handover"
FERTILIZE_MODULE = "fertilize"

TOKEN_ACTIVE = "有效"
TOKEN_VOID = "已失效"
TOKEN_USED = "已办理"

CLAIM_HELD = "现场办理中"
CLAIM_SUBMITTED = "待回执"
CLAIM_USED = "已实用"
CLAIM_RELEASED = "已交回"


def next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def parse_amount(value: Any) -> float | None:
    """用量按公斤计；接受 12、12.0、"12 公斤" 这类现场写法。"""
    if value is None or value == "":
        return None
    text = str(value).strip().replace("公斤", "").replace("kg", "").replace("KG", "").strip()
    try:
        return round(float(text), 3)
    except ValueError:
        return None


def coverage(handover: dict[str, Any]) -> list[str]:
    text = str(handover.get("田块") or handover.get("遗留事项") or "")
    parts = text.replace("，", ",").replace("、", ",").replace("；", ",").replace(";", ",")
    return [part.strip() for part in parts.split(",") if part.strip()]


def find_handover(handover_id: int) -> dict[str, Any] | None:
    return store.find(HANDOVER_MODULE, handover_id)


def find_token(token_id: int) -> dict[str, Any] | None:
    return store.find(TOKEN_MODULE, token_id)


def live_claims(field: str) -> list[dict[str, Any]]:
    """同一田块上所有还握着现场资格的办理记录。

    现场资格按“办理项”发放：一块田上的这袋肥被领走后，同田另一项没办过
    的待办仍然可以办理，不会因为田块相同被整块锁死。
    """
    return [
        row for row in store.rows(CLAIM_MODULE)
        if row.get("田块编号") == field and row.get("status") not in (CLAIM_RELEASED,)
    ]


def claim_for_field(field: str) -> dict[str, Any] | None:
    """同一田块当前最近一笔仍有效的现场办理（用于“还在等哪一笔回执”）。"""
    claims = live_claims(field)
    return claims[-1] if claims else None


def claim_for_item(fertilize_id: int, field: str = "") -> dict[str, Any] | None:
    """某一条施肥作业自己的现场资格。"""
    for row in store.rows(CLAIM_MODULE):
        if row.get("关联施肥") != fertilize_id:
            continue
        if field and row.get("田块编号") != field:
            continue
        if row.get("status") == CLAIM_RELEASED:
            continue
        return row
    return None


def token_view(token: dict[str, Any]) -> dict[str, Any]:
    """凭证列表只回可以核对的事实。"""
    view = dict(token)
    view["状态"] = token.get("status")
    view["pending"] = token.get("status") == TOKEN_ACTIVE
    return view


class HandoverFlowError(Exception):
    def __init__(self, message: str, entry: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.entry = entry


# ---------------------------------------------------------------- 作业入口查询

def _matches(values: dict[str, Any], who: str, moment: str | None) -> bool:
    return str(values.get("经办人") or "").strip() == who


def pending_for_operator(
    operator: str, at: str | None = None
) -> dict[str, Any]:
    """作业入口：按经办人列出接班凭证覆盖、但还没实际领走的作业。

    这不发放任何资格，只是让接班人（或改由原经办继续时）看到还缺哪一笔
    交回 / 实用回执。真正办理仍要走 fertilize 的“现场办理”。
    """
    who = (operator or "").strip()
    # 只在调用方明确给了核对时刻时才按钟点筛选；作业入口本身不发资格。
    when = (at or "").strip()
    if not who:
        raise HandoverFlowError("请先说明经办人，作业入口才能核对交接凭证。")
    items: list[dict[str, Any]] = []
    fields: list[str] = []
    handover_id: int | None = None
    for token in store.rows(TOKEN_MODULE):
        if token.get("接班农技") != who:
            continue
        if token.get("status") == TOKEN_VOID:
            continue
        if when and str(token.get("接班时刻") or "") > when:
            continue
        field = str(token.get("田块编号") or "")
        handover_id = handover_id or int(token.get("交接单") or 0)
        if field not in fields:
            fields.append(field)
        item = {
            "凭证": token.get("id"),
            "交接单": token.get("交接单"),
            "田块编号": field,
            "状态": token.get("status"),
            "办理入口": "fertilize.现场办理",
            "可实际办理": token.get("status") == TOKEN_ACTIVE,
        }
        # 同一田块上每一条还没办完的施肥作业都要单独核对，不能只看最近一条。
        for fertilize in store.rows(FERTILIZE_MODULE):
            if fertilize.get("田块编号") != field:
                continue
            claim = claim_for_item(int(fertilize["id"]), field)
            if claim is None:
                if fertilize.get("status") in ("已确认", "已撤回"):
                    continue
                item["未占用作业"] = item.get("未占用作业", 0) + 1
                continue
            if claim.get("status") == CLAIM_USED:
                continue
            item["等待回执"] = claim.get("status")
            item["死结"] = claim.get("status") == CLAIM_SUBMITTED
            item["办理项"] = fertilize["id"]
            item["原经办"] = claim.get("经办人")
            item["原凭证"] = claim.get("id")
            item["占用人"] = claim.get("经办人")
            item["说明"] = (
                "原经办已递出用肥确认，还在等是否实用的回执；在回执返回前不能另发执行资格。"
                if claim.get("status") == CLAIM_SUBMITTED
                else "原经办仍握着该田块的现场办理资格，需其交出待用料并确认未实际使用。"
            )
        items.append(item)
    return {
        "ok": True,
        "经办人": who,
        "handover_id": handover_id,
        "fields": fields,
        "items": items,
        "message": "以下作业还没有落到实际办理，按交回或实用回执逐笔核对。" if items else "没有需要接手的待办。",
    }


# ---------------------------------------------------------------- 接班办理凭证

def revoke_all_for_handover(handover: dict[str, Any], reason: str) -> None:
    """交接单撤回时，其下仍在流转的凭证一并失效。"""
    for token in store.rows(TOKEN_MODULE):
        if token.get("交接单") == handover.get("id") and token.get("status") == TOKEN_ACTIVE:
            token["status"] = TOKEN_VOID
            token["pending"] = False
            token["凭证状态"] = reason
            token["失效时刻"] = now_text()


def issue_token(handover_id: int, values: dict[str, Any]) -> dict[str, Any]:
    """接班办理：交班人写明田块和接班时刻，交班人交出后凭证才可实际办理。"""
    handover = find_handover(handover_id)
    if handover is None:
        raise HandoverFlowError(f"交接单 {handover_id} 不存在或已归档")
    successor = str(handover.get("接班农技") or "").strip()
    if not successor:
        raise HandoverFlowError("交接单未登记接班农技，不能生成接班办理凭证。")
    field = str(values.get("田块编号") or "").strip()
    moment = str(values.get("接班时刻") or "").strip()
    hander = str(values.get("交班人") or handover.get("交出人员") or "").strip()
    if not field:
        raise HandoverFlowError("交班人需要写明交接覆盖的田块编号。")
    if not moment:
        raise HandoverFlowError("交班人需要写明接班时刻，凭证按该时刻生效。")
    if field not in coverage(handover):
        raise HandoverFlowError(
            f"交接单 {handover_id} 未覆盖田块 {field}，不能生成接班办理凭证。")
    if str(handover.get("status")) in ("已撤回",):
        raise HandoverFlowError("交接单已撤回，不能生成接班办理凭证。")
    with store.edit(TOKEN_MODULE):
        tokens = store.rows(TOKEN_MODULE)
        for token in tokens:
            if (token.get("交接单") == handover_id
                    and token.get("田块编号") == field
                    and token.get("status") == TOKEN_ACTIVE):
                raise HandoverFlowError(
                    f"交接单 {handover_id} 的田块 {field} 已有办理凭证 #{token['id']}，不能重复领取。")
        token = {
            "id": next_id(tokens),
            "status": TOKEN_ACTIVE,
            "pending": True,
            "abnormal": False,
            "交接单": handover_id,
            "交出人员": hander,
            "接班农技": successor,
            "田块编号": field,
            "接班时刻": moment,
            "登记编号": f"HTK-{handover_id:04d}-{next_id(tokens):03d}",
            "负责人": successor,
            "生效版本": str(handover.get("生效版本") or ""),
            "备注说明": str(values.get("备注说明") or ""),
            "凭证状态": "交接完成，待实际办理",
            "下发时刻": now_text(),
        }
        tokens.append(token)
        return dict(token)


def revoke_token(token_id: int, reason: str = "") -> dict[str, Any]:
    token = find_token(token_id)
    if token is None:
        raise HandoverFlowError(f"接班办理凭证 {token_id} 不存在")
    if token.get("status") == TOKEN_VOID:
        return dict(token)
    with store.edit(TOKEN_MODULE):
        current = find_token(token_id)
        current["status"] = TOKEN_VOID
        current["pending"] = False
        current["凭证状态"] = reason or "已失效"
        current["失效时刻"] = now_text()
        return dict(current)


def note_live_claims(token: dict[str, Any]) -> None:
    """把同田还在原经办手里的办理项挂到凭证上，方便接班人核对在等哪笔回执。"""
    field = str(token.get("田块编号") or "")
    waiting = [
        {
            "现场办理": claim.get("id"),
            "办理项": claim.get("关联施肥"),
            "经办人": claim.get("经办人"),
            "状态": claim.get("status"),
        }
        for claim in live_claims(field)
        if claim.get("经办人") != token.get("接班农技")
    ]
    token["等待办理"] = waiting
    token["同步时刻"] = now_text()


# ---------------------------------------------------------------- 写回交接单

def sync_handover(handover: dict[str, Any]) -> None:
    """把办理实况回写交接单，接班人据此在交接清单里继续领走未占用作业。"""
    items = [
        dict(item)
        for item in (handover.get("办理明细") or [])
        if not (item.get("接手人") and not item.get("田块编号"))
    ]
    note_lines = [str(handover.get("办理实况") or "").strip()]
    for item in items:
        if item.get("田块编号") and item.get("接手人"):
            note_lines.append(
                f"{item['田块编号']} 由 {item['接手人']} 实际办理"
                f"（{item.get('接手时刻', '')}，{item.get('实际用量公斤', '')} 公斤）")
    handover["办理明细"] = items
    handover["办理实况"] = "；".join(line for line in note_lines if line)
    handover["交接进度"] = "部分办理" if items else "待办理"


def record_handover_item(
    handover: dict[str, Any],
    *,
    field: str,
    operator: str,
    amount: float,
    moment: str,
    fertilize_id: int,
    handover_recorded: bool,
) -> None:
    items = [dict(item) for item in (handover.get("办理明细") or [])]
    for item in items:
        if item.get("田块编号") == field and item.get("fertilize_id") == fertilize_id:
            return
    items.append({
        "田块编号": field,
        "接手人": operator,
        "接手时刻": moment,
        "实际用量公斤": amount,
        "fertilize_id": fertilize_id,
        "交接单已回写": handover_recorded,
    })
    handover["办理明细"] = items
    sync_handover(handover)


def handover_history(handover_id: int) -> dict[str, Any]:
    """驳回 / 交回 / 失效都留痕，方便原经办按凭证号追溯。"""
    handover = find_handover(handover_id)
    if handover is None:
        raise HandoverFlowError(f"交接单 {handover_id} 不存在")
    claims = [dict(row) for row in store.rows(CLAIM_MODULE)
              if row.get("交接单") == handover_id]
    tokens = [dict(row) for row in store.rows(TOKEN_MODULE)
              if row.get("交接单") == handover_id]
    return {"ok": True, "handover_id": handover_id,
            "claims": claims, "tokens": tokens, "办理明细": handover.get("办理明细") or []}
