"""FastAPI 服务：Probatrix 本地后端（单用户本地应用，服务端持有状态）。

端点一览（均挂 /api 前缀）：

    GET    /api/templates                模板列表（含加载报错的文件）
    POST   /api/templates/refresh        重扫模板目录（改代码免重启）
    GET    /api/templates/{tid}/schema   参数元信息（驱动表单/表格列）
    POST   /api/run                      单项计算 → RunResult
    POST   /api/run-batch                批量试算 → 逐项结果，可选省略 HTML
    GET    /api/project                  当前工程
    PUT    /api/project                  整体替换当前工程（前端持有编辑态）
    POST   /api/project/new              新建工程
    POST   /api/project/save             保存到 .pbproj
    POST   /api/project/load             从 .pbproj 载入
    GET    /api/agent                    桌面编辑状态
    POST   /api/agent/requests           申请当前工程编辑权
    POST   /api/agent/approve|revoke      桌面窗口批准或收回编辑权
    POST   /api/agent/finish             标记 Agent 任务已完成
    POST   /api/agent/items              Agent 批量加项并计算
    PATCH  /api/agent/items/{id}         Agent 修改单项并重算
    DELETE /api/agent/items/{id}         Agent 删除单项和缓存结果
    GET    /api/hash-check               工程内模板 hash 与当前文件比对（失效提示）
    GET    /api/doc.css                  计算书文档排版 CSS（前端预览用）
    POST   /api/export/html              html → 自包含 HTML（KaTeX + 打印样式）
    POST   /api/export/md               按需重算 → Markdown 导出物（预览响应不带 md）
"""

from __future__ import annotations

import base64
import html
import json
import logging
import re
import secrets
import webbrowser
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from threading import RLock
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel as APIModel
from pydantic import Field, ValidationError

from .agent import AgentSession, EditApplication, EditDecision, EditRequest, ItemBatch, ItemEdit, agent_params
from .docstyle import DOC_CSS
from .engine import RunResult, run_template
from .fields import input_errors, param_meta
from .loader import TemplateEntry, TemplateLoader, file_hash
from .project import CalcItem, Project, load_project, new_project, save_project

__all__ = ["create_app", "AppContext", "DESKTOP_HOST"]

#: 桌面宿主只服务 IPv4 回环（WebView2 与 /api 同源，端口由系统分配）
DESKTOP_HOST = "127.0.0.1"

#: 导出页模板：@@...@@ 为填充标记（不用 str.format，避开 CSS 花括号冲突）
_HTML_TMPL = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>@@TITLE@@</title>
@@ASSETS@@
<style>
@@DOCSTYLE@@
  body { max-width: 210mm; margin: 0 auto; padding: 24px 32px; }
  .meta { border-bottom: 2px solid #333; padding-bottom: 8px; margin-bottom: 20px;
          font-size: 14px; color: #444; }
  .meta b { margin-right: 24px; }
  @media print {
    body { padding: 0; }
    .no-print { display: none; }
    .page-break { page-break-before: always; }
  }
</style>
</head>
<body class="cb-doc">
<div class="meta">@@META@@</div>
<div class="no-print" style="text-align:right;margin-bottom:8px">
  <button onclick="window.print()">打印 / 存为 PDF</button>
</div>
<div id="content">@@CONTENT@@</div>
<script>
  renderMathInElement(document.getElementById("content"), {
    delimiters: [
      {left: "$$", right: "$$", display: true},
      {left: "$", right: "$", display: false},
    ],
  });
</script>
</body>
</html>"""

_KATEX_CDN = """<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css">
<script src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js"></script>"""

#: 离线导出仅内联 woff2（现代浏览器全支持）：约 0.65 MB；
#: 再加 woff/ttf 会膨胀到 1.7 MB，收益只覆盖十几年前的旧浏览器。
_SRC_RE = re.compile(r"src:(.*?)(?=;|\})", re.S)
_FACE_ITEM_RE = re.compile(r'''url\(([^)]+)\)\s*format\("([^"]+)"\)''')


@dataclass
class AppContext:
    """服务端状态：模板加载器 + 当前工程（单用户本地应用）。"""

    loader: TemplateLoader
    project: Project = field(default_factory=new_project)
    project_lock: RLock = field(default_factory=RLock)
    #: 本次服务进程的标识：浏览器把「保存文件句柄」绑定到它，服务重启后
    #: 新会话不再沿用旧句柄，防止空白工程静默覆盖上一次保存的文件。
    server_id: str = field(default_factory=lambda: secrets.token_hex(8))

    def ensure_template(self, template_id: str) -> TemplateEntry:
        entry = self.loader.entries.get(template_id)
        if entry is None:
            raise HTTPException(404, f"模板不存在：{template_id}")
        return entry


# ----------------------------------------------------------------------
# 请求/响应模型
# ----------------------------------------------------------------------
class RunReq(APIModel):
    template_id: str
    params: dict[str, Any] = {}
    name: str = ""
    strict: bool = False
    template_hash: str | None = None


class TableValidationReq(APIModel):
    field: str
    value: list[dict[str, Any]]
    template_hash: str


class BatchReq(APIModel):
    template_id: str
    items: list[RunReq]
    strict: bool = False
    include_html: bool = Field(default=True, description="在每项响应中附上计算书 HTML 正文")


class ProjectDoc(APIModel):
    name: str = "未命名工程"
    items: list[dict[str, Any]] = []
    views: dict[str, Any] = {}


class ApproveEdit(EditDecision):
    project: ProjectDoc


class PathReq(APIModel):
    path: str


class ExportReq(APIModel):
    html: str
    title: str = "计算书"
    meta: dict[str, str] = {}          # 工程名/计算人/日期/校对人等页眉字段
    inline_assets: bool = False        # 离线版：内联 KaTeX 与字体（~0.7 MB）


# ----------------------------------------------------------------------
# 应用工厂
# ----------------------------------------------------------------------
def create_app(template_dir: str | Path | None = None, *, desktop: bool = False,
               agent_session: AgentSession | None = None) -> FastAPI:
    """浏览器和桌面宿主共用计算路由，桌面宿主传入本次运行的 Agent 会话。"""
    app = FastAPI(title="Probatrix API", version="0.1.0")
    if desktop:
        app.add_middleware(TrustedHostMiddleware,
                           allowed_hosts=[DESKTOP_HOST], www_redirect=False)
    else:
        # 浏览器/webview 模式与前端同源，不需要 CORS；仅放行 vite 开发服务器（web/ 开发用）。
        # 桌面宿主走 desktop=True（自带专用来源规则），不经过这条白名单。
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
            allow_methods=["*"], allow_headers=["*"],
        )
    ctx = AppContext(loader=TemplateLoader(template_dir or default_template_dir()))
    ctx.loader.scan()
    app.state.ctx = ctx

    def _show_diagnostics(request: Request) -> bool:
        return agent_session is None or agent_session.is_controller(request)

    def _retired_tables(entry: TemplateEntry, params: dict[str, Any]) -> list[str]:
        fields = entry.meta.params_model.model_fields
        return [key for key, value in params.items()
                if (key not in fields or key in entry.meta.derived)
                and isinstance(value, list) and all(isinstance(row, dict) for row in value)]

    def _table_review_needed(entry: TemplateEntry, stored_hash: str | None, params: dict[str, Any]) -> bool:
        # 独立试算省略 hash。工程里的空字符串表示没有可确认的旧模板版本。
        return (stored_hash is not None and stored_hash != entry.hash
                and bool(entry.meta.tables or _retired_tables(entry, params)))

    # ---- 模板 --------------------------------------------------------
    @app.get("/api/templates")
    def list_templates(request: Request) -> dict[str, Any]:
        diagnostics = _show_diagnostics(request)
        return {
            "templates": [
                {
                    "template_id": e.meta.template_id,
                    "name": e.meta.name,
                    "description": e.meta.description,
                    "manual": e.meta.manual,
                    "hash": e.hash,
                    "requires": e.meta.requires,
                    "missing_deps": e.meta.missing_deps,
                }
                for e in ctx.loader.entries.values()
            ],
            "errors": [
                {"file": str(err.file) if diagnostics else err.file.name,
                 "error": err.error if diagnostics else "模板加载失败，请在桌面窗口查看详情"}
                for err in ctx.loader.errors
            ],
        }

    @app.post("/api/templates/refresh")
    def refresh_templates(request: Request) -> dict[str, Any]:
        with ctx.project_lock:
            if agent_session is not None:
                agent_session.require_human(request)
            try:
                ctx.loader.scan()
            except FileNotFoundError as e:      # 模板目录被删/改名：可读报错而非 500
                raise HTTPException(400, str(e))
            if agent_session is not None:
                agent_session.results.clear()
            return list_templates(request)

    @app.get("/api/templates/{template_id}/schema")
    def template_schema(template_id: str) -> dict[str, Any]:
        entry = ctx.ensure_template(template_id)
        return {
            "template_id": entry.meta.template_id,
            "name": entry.meta.name,
            "description": entry.meta.description,
            "manual": entry.meta.manual,
            "hash": entry.hash,
            "requires": entry.meta.requires,
            "missing_deps": entry.meta.missing_deps,
            "params": param_meta(entry.meta.params_model, entry.meta.tables),
        }

    @app.post("/api/templates/{template_id}/validate-table")
    def validate_table(template_id: str, req: TableValidationReq) -> dict[str, Any]:
        entry = ctx.ensure_template(template_id)
        if req.template_hash != entry.hash:
            raise HTTPException(409, "模板已刷新，请重新打开表格")
        table = entry.meta.tables.get(req.field)
        if table is None:
            raise HTTPException(422, "该参数不是表格")
        try:
            rows = table.adapter.validate_python(req.value)
            value = table.adapter.dump_python(rows, mode="json")
            json.dumps(value, allow_nan=False)
        except ValidationError as error:
            return {"errors": input_errors(error)}
        except Exception as error:
            logging.getLogger(__name__).warning("表格参数校验失败：%s", type(error).__name__)
            return {"errors": [{"path": [], "message": "请检查表格内容和数值范围"}]}
        return {"value": value, "errors": []}

    def _run(req: RunReq, entry: TemplateEntry, strict: bool = False, *, label: str = "") -> RunResult:
        if _table_review_needed(entry, req.template_hash, req.params):
            return RunResult(error_title="表格参数待复核", error="请用当前模板核对表头、单位和工程中的原始参数。")
        params = req.params
        if strict or req.strict:
            params = agent_params(entry.meta, params, req.name or label or req.template_id)
        return run_template(entry.meta, params, name=req.name)

    # ---- 计算 --------------------------------------------------------
    @app.post("/api/run")
    def run(req: RunReq, request: Request) -> dict[str, Any]:
        entry = ctx.ensure_template(req.template_id)
        return _result_json(_run(req, entry), diagnostics=_show_diagnostics(request))

    @app.post("/api/run-batch")
    def run_batch(req: BatchReq, request: Request) -> dict[str, Any]:
        entry = ctx.ensure_template(req.template_id)
        diagnostics = _show_diagnostics(request)
        results = []
        seen_ids: set[str] = set()
        for i, item in enumerate(req.items):
            if item.template_id != req.template_id:
                # 一次批量只用一个模板：行内声明了别的模板还静默换算，
                # 数字是错的却报成功，比直接拒绝危险得多。
                raise HTTPException(
                    422,
                    f"第 {i + 1} 项声明的模板 {item.template_id} 与批次模板 "
                    f"{req.template_id} 不一致，批量计算一次只用一个模板",
                )
            item_id = item.name or str(i)
            if item_id in seen_ids:
                # 结果按 id（默认取名称）返回：重名会让按 id 索引的调用方丢行
                raise HTTPException(
                    422,
                    f"第 {i + 1} 项的名称「{item.name}」与前面的项重复，"
                    "结果按名称返回会无法区分，请为每一项起唯一名称",
                )
            seen_ids.add(item_id)
            result = _run(item, entry, req.strict, label=f"第 {i + 1} 项")
            data = _result_json(result, diagnostics=diagnostics, include_html=req.include_html)
            results.append({"id": item_id, **data})
        return {"results": results}

    # ---- 工程 --------------------------------------------------------
    def _agent_status() -> dict[str, Any]:
        if agent_session is None:
            return {"enabled": False}
        return agent_session.status(ctx.project.name)

    def _doc(include_results: bool = False, *, diagnostics: bool = True) -> dict[str, Any]:
        doc = {
            "name": ctx.project.name,
            "server_id": ctx.server_id,
            "items": [
                {
                    "id": it.id, "name": it.name,
                    "template_id": it.template_id,
                    "template_hash": it.template_hash,
                    "params": _drop_derived(it.template_id, it.params, it.template_hash),
                    "deps": it.deps,
                }
                for it in ctx.project.items
            ],
            "views": ctx.project.views,
        }
        if agent_session is not None:
            doc["agent"] = _agent_status()
            if include_results:
                doc["results"] = {item_id: _result_json(result, diagnostics=diagnostics)
                                  for item_id, result in agent_session.results.items()}
        return doc

    def _drop_derived(template_id: str, params: dict[str, Any], stored_hash: str) -> dict[str, Any]:
        """剔除只读结果，保留旧模板中曾由用户录入的表格供复核。"""
        entry = ctx.loader.entries.get(template_id)
        if entry is None or not entry.meta.derived:
            return params
        retired = _retired_tables(entry, params) if stored_hash != entry.hash else []
        return {k: v for k, v in params.items() if k not in entry.meta.derived or k in retired}

    def _normalize_params(template_id: str, params: Any, stored_hash: str) -> dict[str, Any] | None:
        """工程参数按模板 schema 规范化：类型统一（"FALSE"→false、"10"→10）、
        补齐默认值、剔除派生与未知键（模板删参后不留在工程里的死键）。

        校验失败返回 None：打开工程不该因为旧数据不合法而失败，调用方保留
        原始值（该项计算时照常报错点名，人可改）。模板未加载的项同样跳过。
        """
        entry = ctx.loader.entries.get(template_id)
        if entry is None or not isinstance(params, dict) or _table_review_needed(entry, stored_hash, params):
            return None
        try:
            model = entry.meta.make_params(params)
        except Exception:
            return None
        return model.model_dump(mode="json", exclude=set(entry.meta.derived))

    def _project_from_doc(doc: ProjectDoc) -> Project:
        proj = Project(name=doc.name, views=doc.views)
        for it in doc.items:
            raw = it.get("params", {})
            if not isinstance(raw, dict):
                raise HTTPException(
                    400, f"计算项 {it.get('name') or it.get('template_id') or '?'} 的参数必须是对象")
            template_id = it.get("template_id", "")
            stored_hash = it.get("template_hash") or ""
            normalized = _normalize_params(template_id, raw, stored_hash)
            params = (normalized if normalized is not None
                      else _drop_derived(template_id, raw, stored_hash))
            item = CalcItem(
                name=it.get("name", ""),
                template_id=template_id,
                template_hash=stored_hash,
                params=params,
                deps=it.get("deps", {}),
            )
            if it.get("id"):
                item.id = it["id"]          # 保留前端已有 id，否则用新生成
            proj.items.append(item)
        return proj

    def _set_project(project: Project, *, new_identity: bool = False) -> None:
        if agent_session is not None:
            if new_identity:
                agent_session.replace_project()
            else:
                previous = {item.id: item for item in ctx.project.items}
                agent_session.results = {
                    item.id: agent_session.results[item.id] for item in project.items
                    if item.id in agent_session.results and item == previous.get(item.id)
                }
            agent_session.revision += 1
        ctx.project = project

    @app.get("/api/project")
    def get_project(request: Request, include_results: bool = False) -> dict[str, Any]:
        with ctx.project_lock:
            return _doc(include_results, diagnostics=_show_diagnostics(request))

    @app.put("/api/project")
    def put_project(doc: ProjectDoc, request: Request, replace_project: bool = False) -> dict[str, Any]:
        with ctx.project_lock:
            if agent_session is not None:
                agent_session.require_human(request)
            _set_project(_project_from_doc(doc), new_identity=replace_project)
            return _doc()

    @app.post("/api/project/new")
    def new_proj(request: Request, doc: ProjectDoc | None = None) -> dict[str, Any]:
        with ctx.project_lock:
            if agent_session is not None:
                agent_session.require_human(request)
            _set_project(new_project((doc or ProjectDoc()).name), new_identity=True)
            return _doc()

    @app.post("/api/project/save")
    def save_proj(req: PathReq, request: Request) -> dict[str, Any]:
        with ctx.project_lock:
            if agent_session is not None:
                agent_session.require_human(request)
            try:
                path = save_project(ctx.project, req.path)
            except OSError as error:
                raise HTTPException(400, f"保存工程失败：{error}") from error
            return {"saved": str(path)}

    @app.post("/api/project/load")
    def load_proj(req: PathReq, request: Request) -> dict[str, Any]:
        with ctx.project_lock:
            if agent_session is not None:
                agent_session.require_human(request)
            try:
                project = load_project(req.path)
            except (ValueError, OSError) as error:
                raise HTTPException(400, f"载入工程失败：{error}") from error
            for item in project.items:
                normalized = _normalize_params(item.template_id, item.params, item.template_hash)
                item.params = (normalized if normalized is not None
                               else _drop_derived(item.template_id, item.params, item.template_hash))
            _set_project(project, new_identity=True)
            return _doc()

    # ---- 桌面 Agent 编辑 ------------------------------------------------
    @app.get("/api/agent")
    def agent_status() -> dict[str, Any]:
        with ctx.project_lock:
            return _agent_status()

    if agent_session is not None:
        session = agent_session

        @app.post("/api/agent/requests", status_code=201)
        def request_edit(req: EditApplication) -> dict[str, str]:
            with ctx.project_lock:
                if req.project_id != session.project_id:
                    raise HTTPException(409, "当前工程已切换，请重新读取工程信息")
                if session.pending or session.active:
                    raise HTTPException(409, "当前工程已有 Agent 申请或授权")
                session.pending = EditRequest(req.name.strip() or "Agent")
                return {"request_id": session.pending.id, "token": session.pending.token}

        @app.post("/api/agent/approve")
        def approve_edit(req: ApproveEdit, request: Request) -> dict[str, Any]:
            with ctx.project_lock:
                session.require_human(request)
                if session.pending is None or session.pending.id != req.request_id:
                    raise HTTPException(409, "编辑申请已失效")
                # 先保存桌面草稿，再切换写入者。保存与授权共用同一把锁。
                _set_project(_project_from_doc(req.project))
                session.active, session.pending = session.pending, None
                return _doc(include_results=True)

        @app.post("/api/agent/revoke")
        def revoke_edit(req: EditDecision, request: Request) -> dict[str, Any]:
            with ctx.project_lock:
                session.require_controller(request)
                if session.active is not None and session.active.id == req.request_id:
                    session.active = None
                    session.revision += 1
                elif session.pending is not None and session.pending.id == req.request_id:
                    session.pending = None
                else:
                    raise HTTPException(409, "编辑申请或授权已失效")
                return _doc(include_results=True)

        @app.post("/api/agent/finish")
        def finish_agent(request: Request) -> dict[str, Any]:
            with ctx.project_lock:
                session.require_agent(request).completed = True
                return _agent_status()

        @app.post("/api/agent/items", status_code=201)
        def add_agent_items(req: ItemBatch, request: Request) -> dict[str, Any]:
            with ctx.project_lock:
                session.require_agent(request)
                entry = ctx.ensure_template(req.template_id)
            items = []
            for row in req.items:
                params = agent_params(entry.meta, {**req.shared, **row.params}, row.name)
                item = CalcItem(name=row.name, template_id=req.template_id,
                                template_hash=entry.hash, params=params)
                if row.id is not None:
                    item.id = row.id
                items.append(item)
            ids = {item.id for item in items}
            if len(ids) != len(items):
                raise HTTPException(422, "同一批次的计算项 ID 重复")
            results = [_calculate_agent_item(entry, item) for item in items]
            with ctx.project_lock:
                session.require_agent(request)
                if ids.intersection(item.id for item in ctx.project.items):
                    raise HTTPException(409, "计算项 ID 已存在，请读取当前工程确认")
                ctx.project.items.extend(items)
                session.results.update((item.id, result) for item, result in zip(items, results))
                session.revision += 1
                return {
                    "items": [_item_summary(item, result) for item, result in zip(items, results)],
                    "revision": session.revision,
                }

        def _require_item_index(item_id: str, *, action: str) -> int:
            matches = [index for index, item in enumerate(ctx.project.items) if item.id == item_id]
            if not matches:
                raise HTTPException(404, "计算项不存在")
            if len(matches) > 1:
                raise HTTPException(409, f"工程内有重复 ID，无法确定要{action}的计算项")
            return matches[0]

        @app.patch("/api/agent/items/{item_id}")
        def edit_agent_item(item_id: str, req: ItemEdit, request: Request) -> dict[str, Any]:
            with ctx.project_lock:
                session.require_agent(request)
                index = _require_item_index(item_id, action="修改")
                original = ctx.project.items[index]
                entry = ctx.ensure_template(original.template_id)
                if _table_review_needed(entry, original.template_hash, original.params):
                    raise HTTPException(409, "请先在界面复核模板改动和表格参数")
                previous = _drop_derived(original.template_id, original.params, original.template_hash)
            name = original.name if req.name is None else req.name
            params = agent_params(entry.meta, req.params, name, previous=previous)
            changed = replace(original, name=name, params=params, template_hash=entry.hash)
            result = _calculate_agent_item(entry, changed)
            with ctx.project_lock:
                session.require_agent(request)
                for index, item in enumerate(ctx.project.items):
                    if item is original:
                        ctx.project.items[index] = changed
                        break
                else:
                    raise HTTPException(409, "计算项在试算期间已更新，请重新读取后修改")
                session.results[item_id] = result
                session.revision += 1
                return {"item": _item_summary(changed, result), "revision": session.revision}

        @app.delete("/api/agent/items/{item_id}")
        def delete_agent_item(item_id: str, request: Request) -> dict[str, Any]:
            with ctx.project_lock:
                session.require_agent(request)
                index = _require_item_index(item_id, action="删除")
                del ctx.project.items[index]
                session.results.pop(item_id, None)
                session.revision += 1
                return {"id": item_id, "revision": session.revision}

    # ---- hash 校验 ----------------------------------------------------
    @app.get("/api/hash-check")
    def hash_check() -> dict[str, Any]:
        rows = []
        file_hashes: dict[Path, str] = {}   # 同请求内按文件去重：200 行同模板也只读盘一次
        for it in ctx.project.items:
            entry = ctx.loader.entries.get(it.template_id)
            current = None
            if entry is not None:
                cached = file_hashes.get(entry.file)
                if cached is not None:
                    current = cached
                else:
                    try:
                        current = file_hash(entry.file)   # 以磁盘上的当前文件为准
                    except OSError:
                        current = None                    # 模板文件被删/不可读
                    else:
                        file_hashes[entry.file] = current
            rows.append({
                "id": it.id, "template_id": it.template_id,
                "stored": it.template_hash, "current": current,
                "stale": current is not None and current != it.template_hash,
                "missing": entry is None,
                "table_review": bool(entry and _table_review_needed(entry, it.template_hash, it.params)),
                "retired_tables": _retired_tables(entry, it.params) if entry else [],
            })
        return {"items": rows}

    # ---- 导出 --------------------------------------------------------
    @app.post("/api/export/html")
    def export_html(req: ExportReq) -> dict[str, str]:
        """items 直出的 HTML 原样注入导出模板（不做任何再加工）。"""
        meta_cells = "".join(f"<b>{html.escape(k)}：{html.escape(v)}</b>"
                             for k, v in req.meta.items())
        try:
            assets = _assets_html(req.inline_assets)
        except RuntimeError as e:
            raise HTTPException(500, str(e))
        page = (_HTML_TMPL
                .replace("@@TITLE@@", html.escape(req.title))
                .replace("@@ASSETS@@", assets)
                .replace("@@META@@", meta_cells)
                .replace("@@DOCSTYLE@@", DOC_CSS)
                .replace("@@CONTENT@@", req.html))
        return {"html": page, "inline": str(req.inline_assets)}

    @app.post("/api/export/md")
    def export_md(req: RunReq, request: Request) -> dict[str, Any]:
        """导出 Markdown：按需重算一次并渲染（/api/run 的响应不带 md，见
        RunResult.md 的惰性说明——预览高频路径不背双份图文导出物）。"""
        entry = ctx.ensure_template(req.template_id)
        result = _run(req, entry)
        if not result.ok:
            raise HTTPException(422, f"{req.name or req.template_id}：{result.error_title}")
        return {"md": result.md}

    # ---- 文档排版 CSS：前端预览与导出共用 docstyle.DOC_CSS ---------------
    @app.get("/api/doc.css")
    def doc_css() -> Response:
        return Response(DOC_CSS, media_type="text/css")

    # 前端：构建产物在包内 probatrix/web（由 vite 输出），有则静态托管
    dist = Path(__file__).resolve().parent / "web"
    if (dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    else:
        @app.get("/")
        def index() -> dict[str, str]:
            return {"app": "Probatrix", "api": "/docs"}

    return app


# ----------------------------------------------------------------------
def _assets_html(inline: bool) -> str:
    """头部资源：CDN（默认，文件小）或全量内联（离线可看）。"""
    if not inline:
        return _KATEX_CDN
    css, kjs, arjs = _katex_inline_assets()
    return (f"<style>{css}</style>"
            f"<script>{kjs}</script><script>{arjs}</script>")


@lru_cache(maxsize=1)
def _katex_inline_assets() -> tuple[str, str, str]:
    """读包内 vendor/katex（由 web/scripts/vendor-katex.mjs 构建时拷入）。

    字体只保留 woff2 并转 base64，其余格式从 src 列表剔除（避免拼出无效 CSS）。
    结果进进程缓存：改了 KaTeX 版本需重启服务。
    """
    k = Path(__file__).resolve().parent / "vendor" / "katex"
    needed = ("katex.min.css", "katex.min.js", "contrib/auto-render.min.js")
    missing = [n for n in needed if not (k / n).is_file()]
    if missing:
        raise RuntimeError(
            f"缺少内嵌 KaTeX 资源：{missing}——请重新构建前端（cd web && npm run build）"
        )

    def _data_uri(rel: str, fmt: str) -> str:
        path = (k / rel.lstrip("./")).resolve()
        if not path.is_file():
            return f'url("{rel}") format("{fmt}")'
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        mime = {"woff2": "font/woff2", "woff": "font/woff",
                "truetype": "font/ttf"}.get(fmt, "application/octet-stream")
        return f'url(data:{mime};base64,{b64}) format("{fmt}")'

    def _rewrite_src(m: re.Match[str]) -> str:
        items = _FACE_ITEM_RE.findall(m.group(1))
        keep = [it for it in items if it[0].endswith(".woff2")] or items[:1]
        return "src:" + ", ".join(_data_uri(u, f) for u, f in keep)

    css = _SRC_RE.sub(_rewrite_src, (k / "katex.min.css").read_text(encoding="utf-8"))
    return (css,
            (k / "katex.min.js").read_text(encoding="utf-8"),
            (k / "contrib" / "auto-render.min.js").read_text(encoding="utf-8"))


def _calculate_agent_item(entry: TemplateEntry, item: CalcItem) -> RunResult:
    result = run_template(entry.meta, item.params, name=item.name)
    if not result.ok:
        detail = _trial_error(result)
        raise HTTPException(422, f"{item.name}：{result.error_title}。{detail}")
    # 确保快照和计算结果可经 JSON 返回，再提交整批工程变更。
    try:
        json.dumps(jsonable_encoder((item.params, _result_json(result))), allow_nan=False)
    except (ValueError, TypeError) as error:
        raise HTTPException(422, f"{item.name}：参数或计算结果含无法保存的数值") from error
    return result


def _item_summary(item: CalcItem, result: RunResult) -> dict[str, Any]:
    return {
        "id": item.id, "name": item.name, "ok": result.ok,
        "all_ok": result.all_ok, "max_ratio": result.max_ratio,
        "checks": result.checks, "metrics": result.metrics,
    }


def _trial_error(result: RunResult) -> str:
    if result.ok or result.error_title == "参数校验失败":
        return result.error
    logging.getLogger(__name__).warning("模板试算失败：%s\n%s", result.error_title, result.error)
    if result.error_title == "缺少依赖":
        return "请检查模板所需的依赖，或在桌面窗口查看详情。"
    return "请检查计算参数，或在桌面窗口查看详情。"


def _result_json(r: RunResult, *, diagnostics: bool = True,
                 include_html: bool = True) -> dict[str, Any]:
    derived_errors = r.derived_errors
    if not diagnostics:
        derived_errors = dict.fromkeys(derived_errors, "自动取值失败，本次计算使用默认值")
    return {
        # md 不在预览响应里：图文报告的 md 与 html 各带一份同图 base64，
        # 每次计算都生成会让响应体近乎翻倍；导出 Markdown 走 /api/export/md。
        "ok": r.ok,
        **({"html": r.html} if include_html else {}),
        "checks": r.checks,
        "metrics": r.metrics, "derived": r.derived,
        "derived_errors": derived_errors,
        "max_ratio": r.max_ratio, "all_ok": r.all_ok,
        "error_title": r.error_title, "error": r.error if diagnostics else _trial_error(r),
        **({"parameter_errors": r.parameter_errors} if r.parameter_errors else {}),
    }


def default_template_dir() -> Path:
    return Path.home() / "Probatrix模板"


def find_free_port(host: str, port: int) -> int:
    """从 port 起找第一个可绑定端口（含本身），最多试 100 个。"""
    import socket
    for p in range(port, port + 100):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, p))
                return p
            except OSError:
                continue
    raise SystemExit(f"端口 {port}-{port + 99} 均被占用，无法启动服务")


def main(host: str = "127.0.0.1", port: int = 8317,
         template_dir: str | Path | None = None, open_browser: bool = True) -> None:
    import uvicorn
    base_port = port
    port = find_free_port(host, port)
    if port != base_port:
        print(f"端口 {base_port} 已被占用，改用 {port}", flush=True)
    url = f"http://{host}:{port}"
    print(f"Probatrix 已启动：{url}（Ctrl+C 退出）", flush=True)
    if open_browser:
        webbrowser.open(url)
    uvicorn.run(create_app(template_dir), host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
