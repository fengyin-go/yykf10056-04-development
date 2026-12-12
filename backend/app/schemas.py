"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 部分动作要带办理信息（经办人、实际用量、接班凭证等），由领域服务自行校验。
    values: dict[str, Any] = Field(default_factory=dict)


class HandoverPendingResult(BaseModel):
    ok: bool
    handover_id: int | None = None
    fields: list[str] = Field(default_factory=list)
    items: list[dict[str, Any]] = Field(default_factory=list)
    message: str = ""
