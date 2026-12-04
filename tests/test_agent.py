"""桌面 Agent 编辑权（/api/agent*）与错误文本隔离的路由回归。

只测 ``create_app(desktop=True, agent_session=AgentSession())``：未批准不可写、approve 与最新草稿原子
提交、人工写入需 controller+当前 rev、批量 shared 与整批不部分落盘、PATCH 结果同步、DELETE 回收结果、
拒绝/finish/收回/换工程后旧凭据失效、执行期收回的时序保护、无 controller 时错误不外泄 traceback 与绝对路径、
strict 试算与自定义 id 规则、浏览器形态无 Agent 端点。
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from probatrix.agent import AgentSession
from probatrix.project import Project, load_project, save_project
from probatrix.server import create_app

#: 夹具 fx：calc（choices + 派生只读 f + 数值范围）、boom（计算期崩溃）、run（manual + 可挂起，
#: 往 GATE 放 (entered, release) 即停在模板里）；broken 是导入期崩溃。
GLX, GATE, BOOM, WAIT = "fx.calc", "fx.run", "fx.boom", 10.0    # WAIT：并发用例上限
FIXTURES = {"fx": '''"""夹具"""
from pydantic import BaseModel
from probatrix import Field, Probatrix, template
GATE: list = []
F = {"Q235B": 215.0, "Q355B": 305.0}
class Params(BaseModel):
    steel: str = Field("Q235B", choices=list(F))
    f: float = Field(215.0, derived=lambda p: F[p.steel])
    gx: float = Field(1.05, ge=1.0, le=1.25)
    Wx: float = Field(1.0e6, gt=0)
    Mx: float = Field(100)
class Gate(BaseModel):
    v: float = Field(1.0, gt=0)
@template("夹具强度验算")
def calc(p: Params, name: str = "") -> Probatrix:
    sigma = p.Mx * 1e6 / (p.gx * p.Wx)
    return Probatrix(title="强度").check("抗弯强度", value=sigma, limit=p.f,
                                         unit="N/mm²").metric("应力", round(sigma, 1))
@template("夹具崩溃验算")
def boom(p: Params) -> Probatrix:
    raise RuntimeError("夹具内部异常 SECRET")
@template("夹具挂起验算", manual=True)
def run(p: Gate) -> Probatrix:
    if GATE:
        entered, release = GATE[0]
        entered.set()
        release.wait(timeout=30)
    return Probatrix().check("v 为正", value=p.v, limit=0, op="ge")
''', "broken": '''"""导入期崩溃"""
raise RuntimeError("导入期异常 SECRET")
'''}


@pytest.fixture()
def desk(tmp_path: Path) -> Iterator[tuple[TestClient, AgentSession, Any]]:
    for name, body in FIXTURES.items():
        (tmp_path / f"{name}.py").write_text(body, encoding="utf-8")
    session = AgentSession()
    app = create_app(tmp_path, desktop=True, agent_session=session)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client, session, app


def human(session: AgentSession, rev: int | None = None) -> dict[str, str]:
    """人的请求头：controller 令牌 + 可选 rev。"""
    h = {"X-Probatrix-Controller": session.controller_token}
    return h if rev is None else h | {"X-Probatrix-Revision": str(rev)}


def agent(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def st(client: TestClient) -> dict[str, Any]:
    return client.get("/api/agent").json()           # 编辑权状态（含 revision）


def doc(client: TestClient) -> dict[str, Any]:
    return client.get("/api/project?include_results=true").json()   # 工程 + 结果快照


def item(name: str, params: dict[str, Any], item_id: str | None = None,
         tid: str = GLX) -> dict[str, Any]:
    it = {"name": name, "template_id": tid, "template_hash": "", "params": params, "deps": {}}
    return it if item_id is None else it | {"id": item_id}


def put(client: TestClient, session: AgentSession, items: list[dict[str, Any]],
        rev: int | None = None) -> Any:
    """人的整体写入：controller 令牌 + 当前（或指定）rev。"""
    return client.put("/api/project", json={"name": "桌面草稿", "items": items, "views": {}},
                      headers=human(session, st(client)["revision"] if rev is None else rev))


def request_edit(client: TestClient) -> tuple[str, str]:
    r = client.post("/api/agent/requests",
                    json={"project_id": st(client)["project_id"], "name": "外部助手"})
    assert r.status_code == 201, r.text
    return r.json()["request_id"], r.json()["token"]


def approve(client: TestClient, session: AgentSession, request_id: str,
            items: list[dict[str, Any]] | None = None, rev: int | None = None) -> Any:
    return client.post(
        "/api/agent/approve",
        json={"request_id": request_id,
              "project": {"name": "桌面草稿", "items": items or [], "views": {}}},
        headers=human(session, st(client)["revision"] if rev is None else rev))


def hand_over(client: TestClient, session: AgentSession,
              items: list[dict[str, Any]] | None = None) -> str:
    """申请 → 批准（可带一份草稿）→ 返回 Agent 令牌。"""
    request_id, token = request_edit(client)
    assert approve(client, session, request_id, items).status_code == 200
    return token


def bulk(client: TestClient, token: str, rows: list[dict[str, Any]],
         shared: dict[str, Any] | None = None, tid: str = GLX) -> Any:
    return client.post("/api/agent/items", json={"template_id": tid, "shared": shared or {},
                                                 "items": rows}, headers=agent(token))


def patch(client: TestClient, token: str, item_id: str, body: dict[str, Any]) -> Any:
    return client.patch(f"/api/agent/items/{item_id}", json=body, headers=agent(token))


def revoke(client: TestClient, session: AgentSession, request_id: str) -> Any:
    return client.post("/api/agent/revoke", json={"request_id": request_id},
                       headers=human(session))


def test_agent_preserves_each_items_table_and_respects_review(tmp_path: Path) -> None:
    source = Path(__file__).resolve().parents[1] / "examples" / "load_cases.py"
    (tmp_path / source.name).write_bytes(source.read_bytes())
    session = AgentSession()
    app = create_app(tmp_path, desktop=True, agent_session=session)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        tid = "load_cases.calc"
        loads = [{"case": "共用", "axial": 80, "moment": 0}]
        previous = item("待复核", {"loads": loads}, "old", tid)
        token = hand_over(client, session, [previous])
        added = bulk(client, token, [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}],
                     shared={"loads": loads}, tid=tid)
        assert added.status_code == 201, added.text
        assert patch(client, token, "old", {"params": {"loads": loads}}).status_code == 409
        replacement = [{"case": "单项", "axial": "12", "moment": 1}]
        updated = patch(client, token, "b", {"params": {"loads": replacement}})
        assert updated.status_code == 200, updated.text
        assert patch(client, token, "b", {"params": {"loads": []}}).status_code == 422
        a, b = doc(client)["items"][1:]
        assert a["params"]["loads"] == loads
        assert b["params"]["loads"] == [{"case": "单项", "axial": 12.0, "moment": 1.0}]


def test_permissions_and_handover(desk, tmp_path: Path) -> None:
    """未批准不可写（冒充 controller 无效）→ 人工写入需 controller+当前 rev → approve 把最新草稿与
    授权同锁提交 → 转交后人工写入口（含保存工程）全被挡。"""
    client, session = desk[0], desk[1]
    request_id, token = request_edit(client)
    assert st(client)["pending"]["id"] == request_id and st(client)["active"] is None
    fake = {"X-Probatrix-Controller": token, "X-Probatrix-Revision": str(st(client)["revision"])}
    empty = {"name": "x", "items": [], "views": {}}
    # 未批准：批量 / 单改 / 结束 / 自批 / 冒充 controller 的人工写入口，一律 403
    for call in (lambda: bulk(client, token, [{"name": "A-1", "params": {}}]),
                 lambda: patch(client, token, "whatever", {"params": {"Mx": 1}}),
                 lambda: client.post("/api/agent/finish", headers=agent(token)),
                 lambda: client.post("/api/agent/approve", headers=fake,
                                     json={"request_id": request_id, "project": empty}),
                 lambda: client.put("/api/project?replace_project=true", headers=fake,
                                    json=empty),
                 lambda: client.put("/api/project", json=empty)):
        assert call().status_code == 403
    for path, body in (("/api/project/new", empty), ("/api/project/save", {"path": "x"}),
                       ("/api/project/load", {"path": "x"}), ("/api/templates/refresh", None)):
        assert client.post(path, json=body, headers=fake).status_code == 403
    assert put(client, session, [], rev=st(client)["revision"] + 1).status_code == 409
    assert revoke(client, session, request_id).status_code == 200  # 清掉申请再继续
    assert doc(client)["items"] == [] and st(client)["revision"] == 0

    stale, rows = st(client)["revision"], [item("H-0", {"Mx": 100}, "human0000")]
    assert put(client, session, rows, rev=stale + 7).status_code == 409
    r = put(client, session, rows, rev=stale)
    assert r.status_code == 200 and [it["id"] for it in r.json()["items"]] == ["human0000"]
    assert put(client, session, rows, rev=stale).status_code == 409       # 旧 rev 立废
    for path, body in (("/api/project/save", {"path": str(tmp_path / "s.pbproj")}),
                       ("/api/templates/refresh", None)):   # 保存工程 / 刷新模板同一道 rev 门
        assert client.post(path, json=body, headers=human(session, stale)).status_code == 409

    request_id, token = request_edit(client)
    project_id = st(client)["project_id"]
    r = put(client, session, [item("D-1", {"Mx": 100}, "draft0001")])    # 申请后草稿再变
    staged = r.json()["agent"]["revision"]
    before = doc(client)
    assert approve(client, session, request_id, [item("D-2", {"Mx": 200}, "draft0002")],
                   rev=staged - 1).status_code == 409
    assert doc(client) == before                                    # 草稿不落库、授权未切
    r = approve(client, session, request_id,
                [item("D-1", {"Mx": 100}, "draft0001"),
                 item("D-2", {"steel": "Q355B", "Mx": 200}, "draft0002")])
    assert r.status_code == 200, r.text
    body = r.json()
    assert [it["id"] for it in body["items"]] == ["draft0001", "draft0002"]
    assert "f" not in body["items"][1]["params"]        # 派生只读值不落盘
    state = body["agent"]
    assert state["pending"] is None and state["active"]["id"] == request_id
    assert state["active"]["completed"] is False and state["revision"] == staged + 1
    assert state["project_id"] == project_id            # 授权不换工程身份，令牌继续有效
    assert approve(client, session, request_id).status_code == 409       # 不可重复批准
    assert bulk(client, token, [{"name": "A-1", "params": {"Mx": 30}}]).status_code == 201
    held = st(client)["revision"]                       # Agent 持权：人工全被挡
    assert put(client, session, [item("H-1", {"Mx": 9}, "human0001")],
               rev=held).status_code == 409
    for path, body in (("/api/project/new", {"name": "x", "items": [], "views": {}}),
                       ("/api/project/save", {"path": "s.pbproj"})):   # 同类人工写入口
        assert client.post(path, json=body, headers=human(session, held)).status_code == 409
    assert client.post("/api/export/html", json={"html": "<p>x</p>"}).status_code == 200


def test_bulk_and_patch(desk) -> None:
    """批量 shared 打底 + 逐项覆写、结果与 summary 落会话；PATCH 后参数与结果同步。"""
    client, session = desk[0], desk[1]
    token = hand_over(client, session, items=[item("B-0", {"Mx": 10}, "keep0000")])
    base = st(client)["revision"]
    r = bulk(client, token, [{"name": "B-1", "params": {"Mx": 50}},
                             {"name": "B-2", "params": {"Wx": 1.0e6, "Mx": 120}}],
             shared={"steel": "Q355B", "Wx": 2.0e6})
    assert r.status_code == 201, r.text
    rows = r.json()["items"]
    assert r.json()["revision"] == base + 1 and [x["name"] for x in rows] == ["B-1", "B-2"]
    d = doc(client)
    stored = {it["name"]: it["params"] for it in d["items"]}
    assert stored["B-1"] == {"steel": "Q355B", "gx": 1.05, "Wx": 2.0e6, "Mx": 50}
    assert stored["B-2"] == {"steel": "Q355B", "gx": 1.05, "Wx": 1.0e6, "Mx": 120}
    entry_hash = client.get(f"/api/templates/{GLX}/schema").json()["hash"]
    assert {it["template_hash"] for it in d["items"] if it["name"] != "B-0"} == {entry_hash}
    want = [50e6 / (1.05 * 2.0e6), 120e6 / (1.05 * 1.0e6)]      # 按 shared/覆写算出的应力
    for one, sigma0 in zip(rows, want):
        check = one["checks"][0]
        assert one["ok"] is True and one["all_ok"] is True and check["passed"] is True
        assert check["value"] == pytest.approx(sigma0, rel=1e-9)
        assert one["max_ratio"] == pytest.approx(check["ratio"])
        assert one["metrics"]["应力"] == pytest.approx(check["value"], abs=0.06)
        assert d["results"][one["id"]]["checks"][0]["value"] == pytest.approx(
            check["value"], rel=1e-9)       # 结果按项 id 落在会话里
    base, sigma = st(client)["revision"], 700e6 / (1.05 * 2.0e6)   # B-1：700 kN·m 超限
    r = patch(client, token, rows[0]["id"], {"params": {"Mx": 700}})
    assert r.status_code == 200 and r.json()["revision"] == base + 1
    summary = r.json()["item"]
    assert summary["name"] == "B-1" and summary["ok"] is True and summary["all_ok"] is False
    assert summary["checks"][0]["value"] == pytest.approx(sigma, rel=1e-9)
    assert summary["checks"][0]["passed"] is False                   # 333 > 305
    assert summary["max_ratio"] == pytest.approx(sigma / 305.0, rel=1e-9)
    after = doc(client)
    patched = next(it for it in after["items"] if it["id"] == rows[0]["id"])
    assert patched["params"] == {"steel": "Q355B", "gx": 1.05, "Wx": 2.0e6, "Mx": 700}
    assert "f" not in patched["params"]                              # 派生值不落盘
    assert after["results"][rows[0]["id"]]["checks"][0]["value"] == pytest.approx(
        sigma, rel=1e-9)                                             # 结果同步重算
    r = patch(client, token, rows[0]["id"], {"params": {"steel": "Q235B", "Mx": 100}})
    assert r.status_code == 200 and r.json()["item"]["checks"][0]["passed"] is True
    assert patch(client, token, rows[0]["id"], {"name": "B-1b"}).json()["item"]["name"] == "B-1b"
    snapshot, base = doc(client), st(client)["revision"]
    for body, code in (({"params": {"f": 1.0}}, 422), ({"params": {"nope": 1}}, 422),
                       ({"params": {"gx": 0.5}}, 422)):     # 派生 / 未知 / 越界参数
        assert patch(client, token, rows[0]["id"], body).status_code == code
    assert patch(client, token, "nosuchitem", {"params": {"Mx": 1}}).status_code == 404
    assert doc(client) == snapshot and st(client)["revision"] == base

    cases = (({"Mx": 100, "nope": 1}, "未知参数"), ({"Mx": 100, "f": 999}, "只读参数"),
             ({"Mx": 100, "steel": "Q999"}, "Q235B"), ({"Mx": 100, "gx": 1.5}, "gx"),
             ({"Mx": 1e308, "Wx": 1e-300}, "无法保存"))   # 末条：结果非有限（≈inf）
    base, before = st(client)["revision"], doc(client)
    for params, detail in cases:               # 好项在前、坏项在后：整批一件都不写
        r = bulk(client, token, [{"id": "bad-a", "name": "K-1", "params": {"Mx": 10}},
                                 {"id": "bad-b", "name": "K-2", "params": params}])
        assert r.status_code == 422 and detail in r.json()["detail"], r.text
        assert doc(client) == before
    r = bulk(client, token, [{"id": "dup00001", "name": "D-1", "params": {}},
                             {"id": "dup00001", "name": "D-2", "params": {}}])
    assert r.status_code == 422 and "重复" in r.json()["detail"]
    r = bulk(client, token, [{"id": "keep0000", "name": "E-1", "params": {}}])
    assert r.status_code == 409 and "ID 已存在" in r.json()["detail"]
    assert doc(client) == before and st(client)["revision"] == base
    assert bulk(client, token, [{"name": "K-ok", "params": {"Mx": 20}}]).status_code == 201
    assert st(client)["revision"] == base + 1                        # 会话没被弄坏


def test_agent_delete_removes_item_and_cached_result(desk, tmp_path: Path) -> None:
    client, session, _ = desk
    token = hand_over(client, session)
    assert bulk(client, token, [{"id": "keep-1", "name": "保留"},
                                {"id": "drop-1", "name": "删除"}]).status_code == 201
    assert revoke(client, session, st(client)["active"]["id"]).status_code == 200
    path = tmp_path / "saved.pbproj"
    save = {"path": str(path)}
    assert client.post("/api/project/save", json=save,
                       headers=human(session, st(client)["revision"])).status_code == 200
    saved = path.read_bytes()

    request_id, token = request_edit(client)
    url = "/api/agent/items/drop-1"
    assert client.delete(url, headers=agent(token)).status_code == 403
    assert approve(client, session, request_id, doc(client)["items"]).status_code == 200
    before = doc(client)
    assert set(before["results"]) == {"keep-1", "drop-1"}
    assert client.delete(url).status_code == 403
    assert client.delete(url, headers=human(session, before["agent"]["revision"])).status_code == 403
    assert doc(client) == before

    response = client.delete(url, headers=agent(token))
    assert response.status_code == 200, response.text
    revision = before["agent"]["revision"] + 1
    assert response.json() == {"id": "drop-1", "revision": revision}
    after = doc(client)
    assert after["items"] == before["items"][:1]
    assert after["results"] == {"keep-1": before["results"]["keep-1"]}
    assert after["agent"] == before["agent"] | {"revision": revision}
    assert client.delete(url, headers=agent(token)).status_code == 404
    assert doc(client) == after
    assert path.read_bytes() == saved

    keep_url = "/api/agent/items/keep-1"
    assert client.post("/api/agent/finish", headers=agent(token)).status_code == 200
    assert client.delete(keep_url, headers=agent(token)).status_code == 409
    returned = revoke(client, session, request_id)
    assert returned.status_code == 200, returned.text
    assert returned.json()["items"] == after["items"]
    assert returned.json()["results"] == after["results"]
    assert client.delete(keep_url, headers=agent(token)).status_code == 403
    assert client.post("/api/project/save", json=save,
                       headers=human(session, returned.json()["agent"]["revision"])).status_code == 200
    assert [it.id for it in load_project(path).items] == ["keep-1"]


def test_agent_delete_rejects_duplicate_item_id(desk) -> None:
    client, session, _ = desk
    rows = [item("A", {}, "duplicate"), item("B", {}, "duplicate")]
    token = hand_over(client, session, rows)
    before = doc(client)
    response = client.delete("/api/agent/items/duplicate", headers=agent(token))
    assert response.status_code == 409
    assert response.json()["detail"] == "工程内有重复 ID，无法确定要删除的计算项"
    edited = patch(client, token, "duplicate", {"name": "C"})
    assert edited.status_code == 409
    assert edited.json()["detail"] == "工程内有重复 ID，无法确定要修改的计算项"
    assert doc(client) == before


def test_inflight_patch_cannot_modify_item_recreated_after_delete(desk) -> None:
    client, session, app = desk
    token = hand_over(client, session, [item("原计算项", {"v": 1}, "same-id", tid=GATE)])
    gate = app.state.ctx.loader.entries[GATE].meta.func.__globals__["GATE"]
    entered, release = threading.Event(), threading.Event()
    gate.append((entered, release))
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(patch, client, token, "same-id", {"params": {"v": 2}})
        try:
            assert entered.wait(WAIT), "改单项没有进入挂起点"
            response = client.delete("/api/agent/items/same-id", headers=agent(token))
            assert response.status_code == 200, response.text
            created = bulk(client, token, [{"id": "same-id", "name": "重建项"}])
            assert created.status_code == 201, created.text
            before = doc(client)
        finally:
            release.set()
        response = pending.result(timeout=WAIT)
    assert response.status_code == 409, response.text
    assert doc(client) == before


def test_strict_run_and_id_rules(desk) -> None:
    """strict 试算按写入同规拒绝未知/只读/不合规参数且不动工程（非 strict 保持兼容）；
    自定义 id 限 1–64 个 URL 安全字符。"""
    client, session = desk[0], desk[1]
    base = st(client)["revision"]
    for params in ({"nope": 1}, {"f": 999}, {"steel": "Q999"}, {"gx": 1.5}):
        for body in ({"template_id": GLX, "params": params, "strict": True},
                     {"template_id": GLX, "strict": True,
                      "items": [{"name": "S", "params": params}]}):
            r = client.post("/api/run-batch" if "items" in body else "/api/run", json=body)
            assert r.status_code == 422, (body, r.text)
    assert doc(client)["items"] == [] and st(client)["revision"] == base   # 试算不动工程
    r = client.post("/api/run", json={"template_id": GLX, "params": {"Mx": 100}, "strict": True})
    assert r.status_code == 200 and r.json()["ok"] is True
    r = client.post("/api/run", json={"template_id": GLX, "params": {"nope": 1}})
    assert r.status_code == 200 and r.json()["ok"] is True                # 非 strict 保持兼容
    token = hand_over(client, session)
    for bad in ("带 空格", "a" * 65, "楼梯-01"):
        assert bulk(client, token, [{"id": bad, "name": "X", "params": {}}]).status_code == 422
    assert bulk(client, token, [{"id": "Stair-01_x", "name": "X", "params": {}}]).status_code == 201


def test_credentials_and_inflight_revoke(desk, tmp_path: Path) -> None:
    """拒绝 / finish / 收回 / 换工程后旧凭据失效；收回后人用新 rev 能写、旧 rev 不行。
    最后叠加确定性并发：被挂起的运行已越过第一道 require_agent（不锁），收回改状态后必须在
    提交前的第二道被挡住，工程保持收回那一刻的状态。"""
    client, session, app = desk
    request_id, token = request_edit(client)
    r = revoke(client, session, request_id)                      # 拒绝申请
    assert r.status_code == 200, r.text
    assert r.json()["agent"]["pending"] is None and r.json()["agent"]["active"] is None
    assert approve(client, session, request_id).status_code == 409      # 旧申请批不了
    assert revoke(client, session, request_id).status_code == 409
    assert client.post("/api/agent/finish", headers=agent(token)).status_code == 403
    token = hand_over(client, session)                          # finish 后仍需人收回
    assert client.post("/api/agent/finish", headers=agent(token)).status_code == 200
    assert st(client)["active"]["completed"] is True
    assert bulk(client, token, [{"name": "F-1", "params": {}}]).status_code == 409
    held = st(client)["revision"]
    assert put(client, session, [], rev=held).status_code == 409      # 人仍被挡
    r = revoke(client, session, st(client)["active"]["id"])
    assert r.status_code == 200, r.text
    rotated = r.json()["agent"]["revision"]
    assert r.json()["agent"]["active"] is None and rotated == held + 1
    assert put(client, session, [item("H-2", {"Mx": 9}, "human0002")],
               rev=rotated).status_code == 200                    # 新 rev 能写
    assert put(client, session, [], rev=held).status_code == 409      # 旧 rev 不行
    token = hand_over(client, session, items=[item("R-1", {"Mx": 40}, "revoke01")])
    held = st(client)["revision"]                              # 收回进行中的授权
    r = revoke(client, session, st(client)["active"]["id"])
    assert r.status_code == 200 and [it["id"] for it in r.json()["items"]] == ["revoke01"]
    assert r.json()["agent"]["revision"] == held + 1
    assert bulk(client, token, [{"name": "R-2", "params": {}}]).status_code == 403
    token2 = hand_over(client, session)                        # 重新握手后才恢复写入
    assert bulk(client, token, [{"name": "R-3", "params": {}}]).status_code == 403
    assert bulk(client, token2, [{"name": "R-4", "params": {}}]).status_code == 201

    # 更换工程（new / load 走同一条 new_identity 路径）：project_id 轮换，旧申请/旧令牌/旧 rev 作废
    save_project(Project(name="载入"), tmp_path / "loaded.pbproj")
    assert revoke(client, session, st(client)["active"]["id"]).status_code == 200
    for call in (lambda rev_: client.post("/api/project/new", headers=human(session, rev_),
                                         json={"name": "换工程", "items": [], "views": {}}),
                 lambda rev_: client.post("/api/project/load", headers=human(session, rev_),
                                         json={"path": str(tmp_path / "loaded.pbproj")})):
        request_id, token = request_edit(client)
        old_project, before_switch = st(client)["project_id"], st(client)["revision"]
        r = call(before_switch)
        assert r.status_code == 200, r.text
        state = r.json()["agent"]
        assert state["project_id"] != old_project and state["pending"] is None
        assert state["revision"] == before_switch + 1 and r.json()["items"] == []
        assert approve(client, session, request_id).status_code == 409
        assert bulk(client, token, [{"name": "S-1", "params": {}}]).status_code == 403
        assert client.post("/api/agent/requests", json={"project_id": old_project,
                                                       "name": "旧工程助手"}).status_code == 409
        assert put(client, session, [], rev=before_switch).status_code == 409   # 旧 rev 作废
        assert put(client, session, [], rev=state["revision"]).status_code == 200
        assert doc(client)["results"] == {}                    # 换身份后结果缓存清空

    # 执行期收回：模板停在 GATE 里时人收回，恢复后旧批次必须被拒、工程零改动
    token = hand_over(client, session,
                      items=[item("C-0", {"v": 1.0}, "conc0000", tid=GATE)])
    gate = app.state.ctx.loader.entries[GATE].meta.func.__globals__["GATE"]
    entered, release = threading.Event(), threading.Event()
    gate.append((entered, release))
    held, active_id, before = st(client)["revision"], st(client)["active"]["id"], doc(client)
    seen: dict[str, Any] = {}

    def worker() -> None:                       # 放行条件写在 finally，绝不挂死
        try:
            r = bulk(client, token, [{"id": "conc0001", "name": "C-1",
                                      "params": {"v": 2.0}}], tid=GATE)
            seen.update(status=r.status_code, body=r.json())
        except Exception as error:              # noqa: BLE001 - 带回主线程断言
            seen["error"] = repr(error)
        finally:
            release.set()

    thread = threading.Thread(target=worker, daemon=True)
    try:
        thread.start()
        assert entered.wait(WAIT), "运行没有进入挂起点"
        r = revoke(client, session, active_id)       # 此刻旧请求卡在模板里
        assert r.status_code == 200 and r.json()["agent"]["revision"] == held + 1
        revoked = r.json()["agent"]["revision"]
    finally:
        release.set()
        thread.join(WAIT)
        gate.clear()
        assert not thread.is_alive(), "旧请求没有被放行结束"
    assert seen.get("status") == 403, seen
    assert "编辑权" in seen.get("body", {}).get("detail", ""), seen
    after = doc(client)
    assert after["items"] == before["items"]                # 旧批次一项没落库
    assert after["results"] == before["results"] and after["agent"]["active"] is None
    assert after["agent"]["revision"] == revoked


def test_error_text_isolation(desk, tmp_path: Path) -> None:
    """桌面模式下无 controller 只得到简短错误提示；控制端与 pip 模式保留完整诊断。"""
    client, session = desk[0], desk[1]
    public = client.get("/api/templates").json()["errors"][0]
    assert public["file"] == "broken.py"                     # 文件名不带目录
    assert str(tmp_path) not in public["error"]
    assert "SECRET" not in public["error"] and "Traceback" not in public["error"]
    trusted = client.get("/api/templates", headers=human(session)).json()["errors"][0]
    assert trusted["file"] == str(tmp_path / "broken.py")    # 控制端照旧看全
    assert "Traceback" in trusted["error"] and "SECRET" in trusted["error"]
    boom = {"template_id": BOOM, "params": {}}
    batch = {"template_id": BOOM, "items": [boom]}
    calls = (("/api/run", boom), ("/api/run-batch", batch),
             ("/api/run-batch", batch | {"include_html": False}))
    for url, body in calls:                     # 单项、完整批量和摘要批量都适用诊断规则
        def payload(headers: dict[str, str] | None = None) -> dict[str, Any]:
            r = client.post(url, json=body, headers=headers).json()
            return r["results"][0] if "results" in r else r
        expect_html = body.get("include_html", True)
        got = payload()
        assert got["ok"] is False and got["error_title"] == "计算出错"
        assert got["error"] and "Traceback" not in got["error"]
        assert str(tmp_path) not in got["error"] and "SECRET" not in got["error"]
        assert {"ok", "checks", "error_title", "error"} <= set(got)
        assert ("html" in got) == expect_html
        full = payload(human(session))           # 控制端照旧完整
        assert "Traceback" in full["error"] and "SECRET" in full["error"]
        assert ("html" in full) == expect_html
    with TestClient(create_app(tmp_path), base_url="http://127.0.0.1") as plain:
        errs = plain.get("/api/templates").json()["errors"]    # pip 模式仍给完整诊断
        assert "Traceback" in errs[0]["error"] and str(tmp_path) in errs[0]["file"]
        assert "Traceback" in plain.post("/api/run", json=boom).json()["error"]
        assert plain.get("/api/agent").json() == {"enabled": False}    # 浏览器形态无 Agent 端点
        assert plain.post("/api/agent/requests", json={}).status_code in (404, 405)
        assert plain.delete("/api/agent/items/example").status_code in (404, 405)
