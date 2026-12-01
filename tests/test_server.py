"""FastAPI API 层测试：模板列表/schema、单项与批量计算、工程读写、hash 校验、HTML 导出。"""

from __future__ import annotations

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
    assert "验算项" in data["md"]
    assert data["checks"][0]["ratio"] == pytest.approx(0.443, abs=1e-3)
    # 派生只读值随结果返回：界面直接显示这一格，不依赖前端再查表
    assert data["derived"] == {"f": 215.0}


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
    r = client.post("/api/run-batch", json={
        "template_id": "gl.calc",
        "items": [
            {"template_id": "gl.calc", "name": "GL-1", "params": {}},
            {"template_id": "gl.calc", "name": "GL-2", "params": {"Mx": 500}},
            {"template_id": "gl.calc", "name": "GL-3", "params": {"Wx": 0}},  # 坏行
        ],
    })
    results = r.json()["results"]
    assert [x["id"] for x in results] == ["GL-1", "GL-2", "GL-3"]
    assert results[0]["all_ok"] is True
    assert results[1]["all_ok"] is False
    assert results[2]["ok"] is False and "Wx" in results[2]["error"]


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


def test_load_project_bad_file_400(client: TestClient, tmp_path: Path) -> None:
    """坏工程文件：400 + 可读原因（而非 500）。"""
    bad = tmp_path / "bad.pbproj"
    bad.write_text("{oops", encoding="utf-8")
    r = client.post("/api/project/load", json={"path": str(bad)})
    assert r.status_code == 400
    assert "载入工程失败" in r.json()["detail"]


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
    """直通管线:/api/run 直接返回 html;md 仍保留为导出物。"""
    r = client.post("/api/run", json={"template_id": "gl.calc", "params": {}}).json()
    assert r["ok"] is True
    assert "<h1>" in r["html"] and "class='formula'" in r["html"]
    assert r["md"].startswith("# ")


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
