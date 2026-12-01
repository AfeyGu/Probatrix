"""桌面版当前工程的 Agent 编辑申请与输入校验。"""

from __future__ import annotations

from dataclasses import dataclass, field
from secrets import compare_digest, token_urlsafe
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .engine import RunResult
from .template import TemplateMeta


@dataclass
class EditRequest:
    name: str
    id: str = field(default_factory=lambda: uuid4().hex)
    token: str = field(default_factory=lambda: token_urlsafe(32), repr=False)
    completed: bool = False

    def status(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "completed": self.completed}


@dataclass
class AgentSession:
    """仅随桌面后台进程存活。状态和工程一起受 AppContext.project_lock 保护。"""

    instance_id: str = field(default_factory=lambda: uuid4().hex)
    controller_token: str = field(default_factory=lambda: token_urlsafe(32), repr=False)
    project_id: str = field(default_factory=lambda: uuid4().hex)
    revision: int = 0
    pending: EditRequest | None = None
    active: EditRequest | None = None
    results: dict[str, RunResult] = field(default_factory=dict, repr=False)

    def status(self, project_name: str) -> dict[str, Any]:
        return {
            "enabled": True,
            "instance_id": self.instance_id,
            "project_id": self.project_id,
            "project_name": project_name,
            "revision": self.revision,
            "pending": self.pending.status() if self.pending else None,
            "active": self.active.status() if self.active else None,
        }

    def is_controller(self, request: Request) -> bool:
        token = request.headers.get("X-Probatrix-Controller", "")
        return compare_digest(token.encode(), self.controller_token.encode())

    def require_controller(self, request: Request) -> None:
        if not self.is_controller(request):
            raise HTTPException(403, "该操作需要在 Probatrix 桌面窗口中完成")

    def require_human(self, request: Request) -> None:
        self.require_controller(request)
        if self.active is not None:
            raise HTTPException(409, "Agent 持有编辑权，请先收回编辑权")
        if request.headers.get("X-Probatrix-Revision") != str(self.revision):
            raise HTTPException(409, "工程版本已变化，修改未写入")

    def require_agent(self, request: Request) -> EditRequest:
        editor = self.active
        token = request.headers.get("Authorization", "")
        if editor is None or not compare_digest(token.encode(), f"Bearer {editor.token}".encode()):
            raise HTTPException(403, "当前 Agent 会话没有工程编辑权")
        if editor.completed:
            raise HTTPException(409, "本次 Agent 任务已经完成")
        return editor

    def replace_project(self) -> None:
        self.project_id = uuid4().hex
        self.pending = None
        self.results.clear()


class EditApplication(BaseModel):
    project_id: str
    name: str = Field(min_length=1, max_length=60)


class EditDecision(BaseModel):
    request_id: str


class ItemInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    name: str
    params: dict[str, Any] = Field(default_factory=dict)


class ItemBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: str
    shared: dict[str, Any] = Field(default_factory=dict)
    items: list[ItemInput] = Field(min_length=1)


class ItemEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)


def agent_params(meta: TemplateMeta, values: dict[str, Any], label: str, *,
                 previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """校验新提交的键，保留已有输入，并补齐模板默认值。

    入库/试算用的是规范化后的值（model_dump）：类型统一（"FALSE"→false）、
    模板删掉的旧参数不留死键——工程里存什么，计算就读什么，不会出现
    「界面按一套类型显示、计算按另一套解析」的分叉。
    """
    fields = meta.params_model.model_fields
    unknown = values.keys() - fields.keys()
    derived = values.keys() & meta.derived.keys()
    if unknown:
        raise HTTPException(422, f"{label}：未知参数 {', '.join(sorted(unknown))}")
    if derived:
        raise HTTPException(422, f"{label}：只读参数 {', '.join(sorted(derived))} 由模板计算")
    inputs = {**(previous or {}), **values}
    try:
        model = meta.make_params(inputs)
    except ValidationError as error:
        raise HTTPException(422, f"{label}：{error}") from error
    for name, info in fields.items():
        extra = info.json_schema_extra
        choices = extra.get("choices") if isinstance(extra, dict) else None
        if name not in meta.derived and choices is not None and getattr(model, name) not in choices:
            raise HTTPException(422, f"{label}：{name} 必须是 {choices} 中的一个值")
    return model.model_dump(mode="json", exclude=set(meta.derived))
