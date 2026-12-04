"""FastAPI API 层测试：模板列表/schema、单项与批量计算、工程读写、hash 校验、HTML 导出。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pydantic import BaseModel

from probatrix import Probatrix, Field, template
from probatrix.engine import run_template
from probatrix.server import create_app

def _boom(p) -> float:                                    # noqa: ARG001
    raise LookupError("表里没有这个牌号")


class _BadParams(BaseModel):
    """派生函数会抛异常的参数模型（派生失败通道测试用）。"""

    steel: str = "Q999"
    f: float = Field(-1.0, label="强度", derived=_boom)


def _bad_meta():
    @template("坏表模板")
    def calc(p: _BadParams) -> Probatrix:                 # noqa: ARG001
        return Probatrix().p("跑了")

    return calc.__probatrix_template__


ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    (tmp_path / "gl.py").write_text(
        (EXAMPLES / "gl.py").read_text(encoding="utf-8"), encoding="utf-8",
    )
    return TestClient(create_app(tmp_path), raise_server_exceptions=False)


# ----------------------------------------------------------------------
# 模板
# ----------------------------------------------------------------------
def test_list_templates(client: TestClient) -> None:
    r = client.get("/api/templates")
    assert r.status_code == 200
    data = r.json()
    assert data["templates"][0]["template_id"] == "gl.calc"
    assert data["templates"][0]["name"] == "钢梁强度验算"
    assert data["errors"] == []


def test_template_schema(client: TestClient) -> None:
    r = client.get("/api/templates/gl.calc/schema")
    assert r.status_code == 200
    params = r.json()["params"]
    names = [p["name"] for p in params]
    # 声明顺序；f（抗弯强度）是派生只读值，紧跟在它所依赖的牌号后面
    assert names == ["steel", "f", "gamma_x", "Wx", "Mx"]
    steel = params[0]
    assert steel["label"] == "钢材牌号" and steel["choices"] == ["Q235B", "Q355B"]
    # 派生标记透到 schema（前端据此渲染只读读数，不给输入框）
    assert params[1]["derived"] is True
    assert "derived" not in params[2]


def test_table_validation_is_independent_of_other_required_params(tmp_path: Path) -> None:
    (tmp_path / "two.py").write_text('''
from pydantic import BaseModel, ConfigDict, model_validator
from probatrix import Field, Probatrix, template


class Load(BaseModel):
    model_config = ConfigDict(extra="forbid")
    axial: float = Field(unit="N", ge=0)
    note: str | None = None


class Layer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    depth: float = Field(unit="m", gt=0)


class Params(BaseModel):
    loads: list[Load] = Field(table=True, min_length=1, max_length=2)
    layers: list[Layer] = Field(table=True, min_length=1)
    length: float = 3

    @model_validator(mode="after")
    def check_depth(self):
        if sum(layer.depth for layer in self.layers) < self.length:
            raise ValueError("土层厚度不足")
        return self


@template("表格参数")
def calc(p: Params) -> Probatrix:
    return Probatrix().p(", ".join(str(row.axial) for row in p.loads))
''', encoding="utf-8")
    with TestClient(create_app(tmp_path)) as client:
        url = "/api/templates/two.calc"
        schema = client.get(f"{url}/schema").json()
        loads, layers, _ = schema["params"]
        assert [field["type"] for field in (loads, layers)] == ["table", "table"]
        assert loads["required"] and "default" not in loads
        request = {"field": "loads", "template_hash": schema["hash"]}

        def validate(rows):
            return client.post(f"{url}/validate-table", json=request | {"value": rows}).json()

        data = validate([{"axial": "10"}, {"axial": 0, "note": "工况 2"}])
        assert data == {"errors": [], "value": [{"axial": 10.0, "note": None}, {"axial": 0.0, "note": "工况 2"}]}
        assert validate([{"axial": 0}, {"axial": -1}])["errors"][0]["path"] == [1, "axial"]
        assert validate([{"axial": 0, "retired": 6}])["errors"][0]["path"] == [0, "retired"]
        for rows in ([], [{"axial": 0}] * 3):
            assert validate(rows)["errors"][0]["path"] == []
        stale = client.post(f"{url}/validate-table", json=request | {"value": data["value"], "template_hash": "old"})
        assert stale.status_code == 409

        run = {"template_id": "two.calc", "params": {"loads": data["value"]}}
        assert client.post("/api/run", json=run).json()["parameter_errors"][0]["path"] == ["layers"]
        run["params"]["layers"] = [{"depth": 2.0}]
        invalid = client.post("/api/run", json=run).json()
        assert not invalid["ok"] and "土层厚度不足" in invalid["parameter_errors"][0]["message"]
        run["params"]["layers"].append({"depth": 1.0})
        assert "10.0, 0.0" in client.post("/api/run", json=run).json()["html"]


def test_template_404(client: TestClient) -> None:
    assert client.get("/api/templates/nope.calc/schema").status_code == 404


def test_refresh(client: TestClient, tmp_path: Path) -> None:
    src = (tmp_path / "gl.py").read_text(encoding="utf-8")
    (tmp_path / "gl.py").write_text(
        src.replace('template("钢梁强度验算"', 'template("钢梁V2"'), encoding="utf-8",
    )
    r = client.post("/api/templates/refresh")
    assert r.json()["templates"][0]["name"] == "钢梁V2"


# ----------------------------------------------------------------------
# 计算
# ----------------------------------------------------------------------
def test_run_ok(client: TestClient) -> None:
    r = client.post("/api/run", json={"template_id": "gl.calc", "params": {}})
    data = r.json()
    assert data["ok"] is True and data["all_ok"] is True
    assert "md" not in data                       # md 不在预览响应：导出走 /api/export/md
    assert data["checks"][0]["ratio"] == pytest.approx(0.443, abs=1e-3)
    # 派生只读值随结果返回：界面直接显示这一格，不依赖前端再查表
    assert data["derived"] == {"f": 215.0}


def test_export_md_on_demand(client: TestClient) -> None:
    """Markdown 是导出物：按需重算一次返回，预览高频响应不携带。"""
    r = client.post("/api/export/md", json={"template_id": "gl.calc", "params": {}})
    assert r.status_code == 200
    md = r.json()["md"]
    assert md.startswith("# ") and "验算项" in md
    assert r.json() == {"md": md}
    bad = client.post("/api/export/md",
                      json={"template_id": "gl.calc", "params": {"Wx": 0}})
    assert bad.status_code == 422            # 算不出来的项导出即报错，不产出半份 md


def test_run_all_ok_none_without_checks(client: TestClient, tmp_path: Path) -> None:
    """无验算项的模板（纯图文报告）：all_ok 为 None（不适用），不是不满足。"""
    (tmp_path / "plain.py").write_text(
        "from pydantic import BaseModel\n"
        "from probatrix import Probatrix, template\n"
        "class P(BaseModel):\n"
        "    pass\n"
        "@template('纯文本说明')\n"
        "def calc(p: P):\n"
        "    return Probatrix().p('只有说明，没有验算项')\n",
        encoding="utf-8",
    )
    assert client.post("/api/templates/refresh").status_code == 200
    data = client.post("/api/run",
                       json={"template_id": "plain.calc", "params": {}}).json()
    assert data["ok"] is True
    assert data["checks"] == [] and data["all_ok"] is None and data["max_ratio"] is None


def test_derived_not_stored_in_project(client: TestClient) -> None:
    """派生只读值不落盘：工程里存着旧值（换表前算死的 f=100）时，回写即清掉。"""
    doc = {
        "name": "P", "views": {},
        "items": [{
            "id": "i1", "name": "GL-1", "template_id": "gl.calc",
            "template_hash": "h",
            "params": {"steel": "Q235B", "f": 100.0, "Mx": 100},   # f 是派生字段
        }],
    }
    client.put("/api/project", json=doc)
    params = client.get("/api/project").json()["items"][0]["params"]
    assert "f" not in params and params["steel"] == "Q235B"


def test_derived_old_value_does_not_block_run(client: TestClient) -> None:
    """老工程存着越界的派生值（gt=0 但为 0）：校验不因此失败，按当前选择重算。"""
    r = client.post("/api/run",
                    json={"template_id": "gl.calc",
                          "params": {"steel": "Q355B", "f": 0}})
    data = r.json()
    assert data["ok"] is True
    assert data["derived"]["f"] == 305.0          # 按 Q355B 重算，旧值 0 无效
    assert data["derived_errors"] == {}


def test_derived_failure_reported(client: TestClient) -> None:
    """派生求值失败要把「用了默认值」告诉界面，而不是默默换个数。"""
    result = run_template(_bad_meta(), {"steel": "Q999"})
    assert result.ok
    assert result.derived == {}
    assert "f" in result.derived_errors


def test_run_derived_follows_choice(client: TestClient) -> None:
    """换牌号 → 派生值跟着变（界面读数与计算取值同源）。"""
    r = client.post("/api/run",
                    json={"template_id": "gl.calc", "params": {"steel": "Q355B"}})
    data = r.json()
    assert data["derived"]["f"] == 305.0
    # 计算书里的强度也跟着变（0.443 → 0.312）
    assert data["checks"][0]["ratio"] == pytest.approx(0.312, abs=1e-3)


def test_run_error_visible(client: TestClient) -> None:
    r = client.post("/api/run", json={"template_id": "gl.calc", "params": {"Wx": 0}})
    data = r.json()
    assert data["ok"] is False
    assert data["error_title"] == "参数校验失败"
    assert "Wx" in data["error"]


def test_run_batch(client: TestClient) -> None:
    body = {
        "template_id": "gl.calc",
        "items": [
            {"template_id": "gl.calc", "name": "GL-1", "params": {}},
            {"template_id": "gl.calc", "name": "GL-2", "params": {"Mx": 500}},
            {"template_id": "gl.calc", "name": "GL-3", "params": {"Wx": 0}},  # 坏行
        ],
    }
    full = client.post("/api/run-batch", json=body)
    assert full.status_code == 200, full.text
    results = full.json()["results"]
    assert [x["id"] for x in results] == ["GL-1", "GL-2", "GL-3"]
    assert results[0]["all_ok"] is True
    assert results[1]["all_ok"] is False
    assert results[2]["ok"] is False and "Wx" in results[2]["error"]
    assert results[0]["html"] and results[1]["html"] and results[2]["html"] == ""

    summary = client.post("/api/run-batch", json=body | {"include_html": False})
    assert summary.status_code == 200, summary.text
    assert summary.json()["results"] == [
        {key: value for key, value in item.items() if key != "html"}
        for item in results
    ]


def test_run_batch_rejects_template_mismatch(client: TestClient, tmp_path: Path) -> None:
    """行内声明了别的模板：点名拒绝，而不是静默按批次模板算出错误结果。"""
    (tmp_path / "other.py").write_text(
        (EXAMPLES / "gl.py").read_text(encoding="utf-8"), encoding="utf-8",
    )
    r = client.post("/api/run-batch", json={
        "template_id": "gl.calc",
        "items": [{"template_id": "other.calc", "name": "梁 1", "params": {}}],
    })
    assert r.status_code == 422
    assert "other.calc" in r.json()["detail"] and "gl.calc" in r.json()["detail"]


def test_run_batch_rejects_duplicate_names(client: TestClient) -> None:
    """同名/空名混用导致结果 id 撞车：拒绝并点名，按 id 索引的调用方不会丢行。"""
    r = client.post("/api/run-batch", json={
        "template_id": "gl.calc",
        "items": [
            {"template_id": "gl.calc", "name": "梁 1", "params": {}},
            {"template_id": "gl.calc", "name": "梁 1", "params": {"Mx": 500}},
        ],
    })
    assert r.status_code == 422
    assert "梁 1" in r.json()["detail"]


# ----------------------------------------------------------------------
# 工程
# ----------------------------------------------------------------------
def _proj_doc() -> dict:
    return {
        "name": "测试工程",
        "items": [
            {"name": "GL-1", "template_id": "gl.calc", "template_hash": "x" * 64,
             "params": {"Mx": 100}},
        ],
        "views": {"gl.calc": {"hidden_cols": ["fy"]}},
    }


def test_project_put_get_save_load(client: TestClient, tmp_path: Path) -> None:
    r = client.put("/api/project", json=_proj_doc())
    assert r.status_code == 200
    assert r.json()["items"][0]["name"] == "GL-1"
    assert r.json()["items"][0]["id"]                      # 服务端补 id

    path = str(tmp_path / "p.pbproj")
    assert client.post("/api/project/save", json={"path": path}).status_code == 200

    client.post("/api/project/new", json={"name": "空工程"})
    assert client.get("/api/project").json()["items"] == []

    r = client.post("/api/project/load", json={"path": path})
    assert r.json()["name"] == "测试工程"
    assert r.json()["items"][0]["params"]["Mx"] == 100


def test_hash_check_stale(client: TestClient, tmp_path: Path) -> None:
    doc = _proj_doc()
    doc["items"][0]["template_hash"] = "0" * 64            # 伪造旧 hash
    client.put("/api/project", json=doc)
    rows = client.get("/api/hash-check").json()["items"]
    assert rows[0]["stale"] is True

    # 换成真实 hash → 不失效
    real = client.get("/api/templates/gl.calc/schema").json()["hash"]
    doc["items"][0]["template_hash"] = real
    client.put("/api/project", json=doc)
    rows = client.get("/api/hash-check").json()["items"]
    assert rows[0]["stale"] is False


def test_hash_check_detects_file_edit_without_refresh(
        client: TestClient, tmp_path: Path) -> None:
    """模板文件被改但没点「刷新模板」：hash-check 以磁盘为准，立刻标记失效。"""
    doc = _proj_doc()
    doc["items"][0]["template_hash"] = \
        client.get("/api/templates/gl.calc/schema").json()["hash"]
    client.put("/api/project", json=doc)
    assert client.get("/api/hash-check").json()["items"][0]["stale"] is False

    tpl = tmp_path / "gl.py"
    tpl.write_text(tpl.read_text(encoding="utf-8") + "\n# 改代码\n", encoding="utf-8")
    rows = client.get("/api/hash-check").json()["items"]    # 不 refresh
    assert rows[0]["stale"] is True


def test_hash_check_reads_each_file_once(client: TestClient, monkeypatch) -> None:
    """同请求内按文件去重：200 项共用一个模板也只读盘一次（此前 200 次）。"""
    row = _proj_doc()["items"][0]
    doc = {"name": "N", "views": {}, "items": [dict(row, id=f"i{i}") for i in range(200)]}
    client.put("/api/project", json=doc)

    import probatrix.server as srv
    calls = []
    real = srv.file_hash

    def counting(path):
        calls.append(path)
        return real(path)

    monkeypatch.setattr(srv, "file_hash", counting)
    rows = client.get("/api/hash-check").json()["items"]
    assert len(rows) == 200 and len(calls) == 1


def test_load_project_bad_file_400(client: TestClient, tmp_path: Path) -> None:
    """坏工程文件：400 + 可读原因（而非 500）。"""
    bad = tmp_path / "bad.pbproj"
    bad.write_text("{oops", encoding="utf-8")
    r = client.post("/api/project/load", json={"path": str(bad)})
    assert r.status_code == 400
    assert "载入工程失败" in r.json()["detail"]


def test_project_params_normalized_on_write(client: TestClient) -> None:
    """工程参数入库前按模板 schema 规范化：类型统一、死键清除。

    Excel 复制的 TRUE/FALSE、Agent 提交的字符串数字、模板删参后的旧键，
    都不该让工程里存一套与计算分家的类型。
    """
    doc = {
        "name": "N", "views": {},
        "items": [{
            "id": "i1", "name": "GL-1", "template_id": "gl.calc",
            "template_hash": "h", "params": {"steel": "Q235B", "retired": 6.0},
        }],
    }
    got = client.put("/api/project", json=doc).json()["items"][0]["params"]
    assert "retired" not in got            # 模板已删的参数不留死键
    assert got["Mx"] == 100 and got["gamma_x"] == 1.05    # 缺省键补齐完整值
    assert isinstance(got["Mx"], float)

    # 字符串数字/布尔：入库即转正类型（外部生成的 .pbproj 与 Agent 都可能带来）
    doc["items"][0]["params"] = {"Mx": "500", "gamma_x": "1.05"}
    got = client.put("/api/project", json=doc).json()["items"][0]["params"]
    assert got["Mx"] == 500 and got["gamma_x"] == 1.05

    # 类型对不上模板声明的：保留原样（打开工程不该失败），计算时照常报错
    doc["items"][0]["params"] = {"Mx": "五百"}
    r = client.put("/api/project", json=doc)
    assert r.status_code == 200
    assert r.json()["items"][0]["params"] == {"Mx": "五百"}


def test_project_preserves_original_tables_until_review(tmp_path: Path) -> None:
    source = (EXAMPLES / "load_cases.py").read_text(encoding="utf-8")
    template_path = tmp_path / "load_cases.py"
    template_path.write_text(source, encoding="utf-8")
    with TestClient(create_app(tmp_path)) as client:
        tid = "load_cases.calc"
        schema_url = f"/api/templates/{tid}/schema"
        original_hash = client.get(schema_url).json()["hash"]
        updated = source.replace('unit="kN"', 'unit="N"').replace(
            '    case: str', '    factor: float = 1.0\n    case: str',
        )
        template_path.write_text(updated, encoding="utf-8")
        assert client.post("/api/templates/refresh").status_code == 200
        new_hash = client.get(schema_url).json()["hash"]
        assert new_hash != original_hash

        original = {"loads": [{"case": "旧工况", "axial": "80", "moment": 0}],
                    "old_table": [{"depth": 10}]}
        items = [
            {"id": "old", "template_id": tid, "template_hash": original_hash, "params": original},
            {"id": "unknown", "template_id": tid, "params": original},
        ]
        project = {"format_version": 1, "name": "旧版工程", "items": items}
        path = tmp_path / "old.pbproj"
        path.write_text(json.dumps(project, ensure_ascii=False), encoding="utf-8")
        for response in (client.post("/api/project/load", json={"path": str(path)}),
                         client.put("/api/project", json=project)):
            assert response.status_code == 200
            assert [item["params"] for item in response.json()["items"]] == [original, original]
        rows = client.get("/api/hash-check").json()["items"]
        assert all(row["stale"] and row["table_review"] and row["retired_tables"] == ["old_table"] for row in rows)
        assert client.post("/api/project/save", json={"path": str(path)}).status_code == 200
        assert json.loads(path.read_text(encoding="utf-8"))["items"][0]["params"] == original

        trial = {"template_id": tid, "template_hash": original_hash, "params": original}
        assert client.post("/api/run", json=trial).json()["error_title"] == "表格参数待复核"
        assert client.post("/api/export/md", json=trial).status_code == 422
        reviewed = trial | {"template_hash": new_hash, "params": {"loads": original["loads"]}}
        saved = client.put("/api/project", json={"items": [reviewed]}).json()["items"][0]
        assert saved["params"]["loads"] == [{"factor": 1.0, "case": "旧工况", "axial": 80.0, "moment": 0.0}]
        assert client.post("/api/run", json=saved).json()["ok"] is True


def test_project_params_not_object_400(client: TestClient) -> None:
    """params 不是对象（手改坏的工程）：PUT 与 load 都给 400，不给 500。"""
    doc = {"name": "N", "views": {}, "items": [
        {"id": "i1", "name": "GL-1", "template_id": "gl.calc",
         "template_hash": "h", "params": [1, 2]},
    ]}
    r = client.put("/api/project", json=doc)
    assert r.status_code == 400 and "参数必须是对象" in r.json()["detail"]


def test_load_project_bad_params_views_400(client: TestClient, tmp_path: Path) -> None:
    for key, bad in (("params", [1, 2]), ("views", [1, 2])):
        doc = {
            "format_version": 1, "name": "N", "views": {},
            "items": [{
                "id": "i1", "name": "GL-1", "template_id": "gl.calc",
                "template_hash": "h", "params": {},
            }],
        }
        if key == "params":
            doc["items"][0]["params"] = bad
        else:
            doc["views"] = bad
        path = tmp_path / f"bad_{key}.pbproj"
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        r = client.post("/api/project/load", json={"path": str(path)})
        assert r.status_code == 400, key
        assert "工程文件损坏" in r.json()["detail"]


def test_project_doc_carries_server_id(client: TestClient) -> None:
    """GET /api/project 带本次进程的 server_id：前端把保存句柄绑定到它。"""
    doc = client.get("/api/project").json()
    assert doc["server_id"]
    with TestClient(create_app(client.app.state.ctx.loader.directory)) as fresh:
        assert fresh.get("/api/project").json()["server_id"] != doc["server_id"]


def test_save_project_bad_dir_400(client: TestClient, tmp_path: Path) -> None:
    r = client.post("/api/project/save",
                    json={"path": str(tmp_path / "no_such_dir" / "p.pbproj")})
    assert r.status_code == 400
    assert "保存工程失败" in r.json()["detail"]


def test_refresh_missing_dir_400(client: TestClient, tmp_path: Path) -> None:
    """模板目录被删后刷新：400 + 中文提示（而非 500）。"""
    import shutil
    shutil.rmtree(tmp_path)
    r = client.post("/api/templates/refresh")
    assert r.status_code == 400
    assert "模板目录不存在" in r.json()["detail"]


# ----------------------------------------------------------------------
# CORS：仅放行本机开发端口，其余来源不加许可头
# ----------------------------------------------------------------------
def test_cors_foreign_origin_rejected(client: TestClient) -> None:
    r = client.get("/api/project", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in r.headers

    ok = client.get("/api/project", headers={"Origin": "http://127.0.0.1:5173"})
    assert ok.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"


# ----------------------------------------------------------------------
# 导出 HTML
# ----------------------------------------------------------------------
def test_run_returns_html(client: TestClient) -> None:
    """直通管线:/api/run 直接返回 html;md 按需从 /api/export/md 取。"""
    r = client.post("/api/run", json={"template_id": "gl.calc", "params": {}}).json()
    assert r["ok"] is True
    assert "<h1>" in r["html"] and "class='formula'" in r["html"]
    md = client.post("/api/export/md",
                     json={"template_id": "gl.calc", "params": {}}).json()["md"]
    assert md.startswith("# ")


def test_export_html(client: TestClient) -> None:
    html = client.post("/api/run", json={
        "template_id": "gl.calc", "params": {},
    }).json()["html"]
    r = client.post("/api/export/html", json={
        "html": html, "title": "钢梁验算",
        "meta": {"工程名称": "测试", "计算人": "张三", "日期": "2026-09-05"},
    })
    page = r.json()["html"]
    assert "&amp;= \\dfrac{\\left|100\\right|" in page       # 推导链原样留给 KaTeX（弯矩按幅值代入）
    assert "工程名称：测试" in page
    assert "renderMathInElement" in page
    assert "window.print" in page


def test_export_html_passthrough(client: TestClient) -> None:
    """服务端对内容不做任何再加工：原样注入模板(分页 div 由前端拼)。"""
    r = client.post("/api/export/html", json={
        "html": "<p>第一页</p><div class='page-break'></div><p>第二页</p>",
    })
    page = r.json()["html"]
    assert "<p>第一页</p><div class='page-break'></div><p>第二页</p>" in page


def test_export_html_offline(client: TestClient) -> None:
    """离线版：KaTeX 样式/脚本/字体全部内联，不依赖任何外部 URL。"""
    html = client.post("/api/run", json={"template_id": "gl.calc", "params": {}}
                       ).json()["html"]
    page = client.post("/api/export/html", json={
        "html": html, "title": "离线", "inline_assets": True,
    }).json()["html"]

    assert "cdn.jsdelivr" not in page             # 无外部依赖
    assert "url(fonts/" not in page               # 字体已 base64，无残留相对路径
    assert page.count("data:font/woff2") >= 20     # woff2 字体已内联
    assert "katex" in page.lower()                 # KaTeX 样式与脚本在文内
    assert len(page) > 500_000                     # 体量符合预期（~0.65 MB）


def test_export_html_cdn_default(client: TestClient) -> None:
    """默认仍为 CDN 轻量版，保持小文件。"""
    html = client.post("/api/run", json={"template_id": "gl.calc", "params": {}}
                       ).json()["html"]
    page = client.post("/api/export/html", json={"html": html}).json()["html"]
    assert "cdn.jsdelivr" in page
    assert "data:font/woff2" not in page
    assert len(page) < 100_000
