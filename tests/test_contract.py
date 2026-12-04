"""契约验证：Field 元信息、@template 注册、Probatrix 渲染与 check 闭环、示例模板端到端。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from probatrix import Probatrix, Field, param_meta, template
from probatrix.engine import run_template

ROOT = Path(__file__).resolve().parent.parent


# ----------------------------------------------------------------------
# Field / param_meta：声明即界面
# ----------------------------------------------------------------------
class DemoParams(BaseModel):
    steel: str = Field("Q235B", label="钢材牌号",
                       choices=["Q235B", "Q355B"], group="材料")
    fy: float = Field(215, label="抗弯强度设计值", unit="N/mm²", group="材料", gt=0)
    tw: float = Field(8, label="腹板厚度 tw", unit="mm", group="材料", row="dims")
    hw: float = Field(200, label="腹板高度 hw", unit="mm", group="材料", row="dims")
    t_loss: float = Field(0, label="涂层厚度", unit="mm", group="材料",
                          show_if="steel == 'Q235B'")
    note: str = "无元信息的普通字段"


def _f_demo(p) -> float:
    return {"Q235B": 215.0, "Q355B": 305.0}[p.steel]


class DerivedParams(BaseModel):
    """派生只读参数：steel 选完自动带出 f，用户不填。"""

    steel: str = Field("Q235B", label="钢材牌号",
                       choices=["Q235B", "Q355B"], group="材料")
    f: float = Field(0.0, label="抗弯强度设计值 f", unit="N/mm²",
                     group="材料", derived=_f_demo)


def test_param_meta_extracts_field_metadata() -> None:
    metas = param_meta(DemoParams)
    assert [m["name"] for m in metas] == [
        "steel", "fy", "tw", "hw", "t_loss", "note",
    ]  # 按声明顺序
    steel, fy, tw, hw, t_loss, note = metas
    assert steel["label"] == "钢材牌号"
    assert steel["choices"] == ["Q235B", "Q355B"]
    assert steel["group"] == "材料"
    assert steel["default"] == "Q235B"
    assert fy["unit"] == "N/mm²"
    # 布局原语：row（并排）与 show_if（条件显隐）原样透传
    assert tw["row"] == "dims"
    assert hw["row"] == "dims"
    assert t_loss["show_if"] == "steel == 'Q235B'"
    # 无 Field 包装的字段也应出现在列表里（label 缺省）
    assert "label" not in note


def test_derived_keeps_json_schema_serializable() -> None:
    """派生函数不进 json_schema_extra：model_json_schema() 仍能正常序列化。"""
    import json

    schema = DerivedParams.model_json_schema()       # 不可序列化时这里会抛异常
    json.dumps(schema)
    assert schema["properties"]["f"]["label"] == "抗弯强度设计值 f"
    assert "derived" not in schema["properties"]["f"]


def test_param_meta_marks_derived() -> None:
    """派生参数在 schema 里带 derived=True，且函数本身不进 schema（不可 JSON 化）。"""
    metas = {m["name"]: m for m in param_meta(DerivedParams)}
    assert metas["f"]["derived"] is True
    assert "derived" not in metas["steel"]
    assert metas["f"]["label"] == "抗弯强度设计值 f"


def test_table_metadata_and_default() -> None:
    class Row(BaseModel):
        model_config = ConfigDict(extra="forbid")
        depth: float = Field(label="层厚", unit="m", gt=0)
        remark: str | None = None

    class Params(BaseModel):
        layers: list[Row] = Field(default_factory=lambda: [Row(depth=2)], table=True,
                                  min_length=1, max_length=8, group="地质条件")

    table, = param_meta(Params)
    assert table["type"] == "table"
    assert (table["min_rows"], table["max_rows"], table["group"]) == (1, 8, "地质条件")
    assert table["default"] == [{"depth": 2.0, "remark": None}]
    depth, remark = table["columns"]
    assert (depth["name"], depth["type"], depth["unit"], depth["required"]) == ("depth", "float", "m", True)
    assert remark["nullable"] is True and remark["default"] is None

    class InvalidParams(BaseModel):
        layers: list[Row] = Field(default_factory=list, table=True, min_length=1)

    with pytest.raises(ValidationError, match="at least 1 item"):
        param_meta(InvalidParams)
    with pytest.raises(ValidationError, match="at least 1 item"):
        InvalidParams()


def _boom(p) -> float:                            # noqa: ARG001
    raise ValueError("表里没有这个牌号")


class NoTable(BaseModel):
    """派生函数会抛异常的参数模型（缺表兜底测试用）。"""

    steel: str = Field("Q999", choices=["Q999"])
    f: float = Field(-1.0, label="抗弯强度设计值 f", unit="N/mm²", derived=_boom)


class _BadDerived(BaseModel):
    steel: str = Field("Q235B", choices=["Q235B"])
    f: float = Field(label="强度", derived=_f_demo)      # 派生项没给默认值


class ChainedParams(BaseModel):
    """链式派生：第二个派生值引用第一个（选牌号 → f → 0.9f）。"""

    steel: str = Field("Q355B", choices=["Q235B", "Q355B"])
    f: float = Field(0.0, label="强度 f", derived=_f_demo)
    phi: float = Field(0.0, label="折减 φ", derived=lambda p: 0.9 * p.f)


class FrozenParams(BaseModel):
    """冻结模型：setattr 被拒，派生写回必须仍与界面读数同源。"""

    model_config = ConfigDict(frozen=True)

    steel: str = Field("Q235B", choices=["Q235B"])
    f: float = Field(305.0, label="强度 f", derived=lambda p: 215.0)


class AssignCheckedParams(BaseModel):
    """赋值校验模型：派生值越界要被拒绝，不能绕过约束直写。"""

    model_config = ConfigDict(validate_assignment=True)

    steel: str = Field("Q235B", choices=["Q235B"])
    f: float = Field(10.0, label="强度 f", gt=0, derived=lambda p: -1.0)
    s: float = Field(0.0, label="文本转数", derived=lambda p: "305")


class _UnknownGrade(BaseModel):
    """自定义校验器会抛非 ValidationError 的模型（引擎兜底测试用）。"""

    steel: str = "Q345B"

    @field_validator("steel")
    @classmethod
    def must_be_known(cls, v: str) -> str:
        raise KeyError("选筋表里没有这个牌号")


def test_derived_requires_default() -> None:
    """派生项必须带默认值：它没有输入框，缺值会在校验期直接报错。"""
    with pytest.raises(TypeError, match="derived"):
        @template("坏派生")
        def calc(p: _BadDerived) -> Probatrix:      # noqa: ARG001
            return Probatrix()


def test_derived_computed_and_written_back() -> None:
    """引擎求值派生项、写回参数实例，计算函数照常 p.f 取值（界面与计算同源）。"""
    @template("派生模板")
    def calc(p: DerivedParams) -> Probatrix:
        return Probatrix().p(f"f={p.f:g}")

    meta = calc.__probatrix_template__
    assert meta.derived == {"f": _f_demo}

    params = meta.make_params({"steel": "Q355B"})
    values, errors = meta.apply_derived(params)
    assert values == {"f": 305.0} and errors == {}
    assert params.f == 305.0                     # 已写回实例
    assert "f=305" in meta.run(params).to_markdown()


def test_derived_failure_is_isolated() -> None:
    """派生函数抛异常：该格留空、不写回，计算继续（默认值兜底）。"""
    @template("坏表模板")
    def calc(p: NoTable) -> Probatrix:             # noqa: ARG001
        return Probatrix().p("跑了")

    meta = calc.__probatrix_template__
    params = meta.make_params({})
    values, errors = meta.apply_derived(params)
    assert values == {} and "f" in errors          # 求值失败：该字段跳过并记原因
    assert params.f == -1.0                       # 保持默认值
    assert "跑了" in meta.run(params).to_markdown()


def test_derived_chain_sees_written_values() -> None:
    """链式派生按声明顺序求值即写回：第二个派生读到的是第一个生效后的值。"""
    @template("链式派生")
    def calc(p: ChainedParams) -> Probatrix:
        return Probatrix().p(f"f={p.f:g}, φ={p.phi:g}")

    meta = calc.__probatrix_template__
    result = run_template(meta, {})
    assert result.ok
    assert result.derived == {"f": 305.0, "phi": 274.5}   # 0.9×305，不再是默认值 0
    assert "f=305, φ=274.5" in result.md                 # 模板读到的与界面读数同源


def test_derived_written_back_on_frozen_model() -> None:
    """冻结模型（frozen=True）：写回退直写字段，界面读数与计算取值必须一致。"""
    @template("冻结模型")
    def calc(p: FrozenParams) -> Probatrix:
        return Probatrix().check("应力", value=250.0, limit=p.f)

    result = run_template(calc.__probatrix_template__, {})
    assert result.derived == {"f": 215.0}
    assert result.checks[0]["limit"] == 215.0    # 模板读到的是 215，不是默认值 305
    assert result.all_ok is False                # 250 > 215：不允许假「满足」


def test_derived_assignment_violation_keeps_default() -> None:
    """validate_assignment 拒绝越界派生值：按求值失败处理，不绕过约束直写。"""
    @template("赋值校验模型")
    def calc(p: AssignCheckedParams) -> Probatrix:
        return Probatrix().check("应力", value=1.0, limit=p.f)

    result = run_template(calc.__probatrix_template__, {})
    assert result.derived == {"s": 305.0}       # 合法项照常写回
    assert "f" in result.derived_errors         # -1 越界 gt=0：点名记失败
    assert result.checks[0]["limit"] == 10.0    # 计算用默认值兜底，不是 -1
    assert result.all_ok is True                # 1.0 ≤ 10：按默认值口径如实判定


def test_derived_value_read_back_from_instance() -> None:
    """界面读数回读自参数实例：lax 转换后显示与计算同份（字符串 "305" → 305.0）。"""
    @template("回读模型")
    def calc(p: AssignCheckedParams) -> Probatrix:      # noqa: ARG001
        return Probatrix()

    meta = calc.__probatrix_template__
    params = meta.make_params({})
    values, errors = meta.apply_derived(params)
    assert "f" in errors and set(values) == {"s"}     # 越界的 f 记失败，只剩合法项
    assert values["s"] == 305.0 and isinstance(values["s"], float)
    assert params.s == 305.0                    # 计算读的就是这份


def test_validator_exception_is_contained() -> None:
    """自定义校验器抛非 ValidationError（如查表 KeyError）：不逸出引擎。

    run_template 的契约是永不抛异常——否则 /api/run-batch 一行坏参数会炸掉整批。
    """
    @template("未知牌号")
    def calc(p: _UnknownGrade) -> Probatrix:     # noqa: ARG001
        return Probatrix().p("不该跑到这里")

    result = run_template(calc.__probatrix_template__, {"steel": "Q345B"})
    assert result.ok is False
    assert result.error_title == "参数校验失败"
    assert "KeyError" in result.error


def test_all_ok_none_without_checks() -> None:
    """无验算项的计算书：all_ok 为 None（不适用），不是 False（不满足）。"""
    assert Probatrix().all_ok is None
    b = Probatrix().check("强度", value=1.0, limit=2.0)
    assert b.all_ok is True


# ----------------------------------------------------------------------
# @template：参数注解契约
# ----------------------------------------------------------------------
def test_template_attaches_meta() -> None:
    @template("演示模板", description="d", manual=True)
    def calc(p: DemoParams) -> Probatrix:
        return Probatrix()

    meta = calc.__probatrix_template__  # type: ignore[attr-defined]
    assert meta.name == "演示模板"
    assert meta.description == "d"
    assert meta.manual is True
    assert meta.params_model is DemoParams


def test_template_requires_pydantic_annotation() -> None:
    with pytest.raises(TypeError):
        @template("坏模板")
        def bad(p):  # 缺类型注解
            return Probatrix()


def test_template_run_and_validate() -> None:
    @template("运行模板")
    def calc(p: DemoParams) -> Probatrix:
        return Probatrix().p(p.steel)

    meta = calc.__probatrix_template__
    params = meta.make_params({"steel": "Q355B"})
    assert params.steel == "Q355B"
    with pytest.raises(ValidationError):
        meta.make_params({"fy": -1})


# ----------------------------------------------------------------------
# Probatrix：渲染与 check 闭环
# ----------------------------------------------------------------------
def test_probatrix_markdown_structure() -> None:
    b = Probatrix(title="T")
    b.h2("1. 验算")
    b.formula(r"\sigma \le f", cite=("GB 50017-2017", "4.1.1"))
    b.subs(r"\sigma = 150.2")
    md = b.to_markdown()
    assert "# T" in md
    assert "## 1. 验算" in md
    assert "$$\\sigma \\le f$$" in md
    assert "> 依据：GB 50017-2017 第 4.1.1 条" in md
    assert "$$\\sigma = 150.2$$" in md


def test_check_pass_and_fail() -> None:
    b = Probatrix()
    b.check("抗弯强度", value=150.2, limit=215, unit="N/mm²")
    b.check("稳定", value=230, limit=215, unit="N/mm²")
    md = b.to_markdown()
    assert "**满足**" in md
    assert "**不满足**" in md
    # 比值：150.2/215=0.6986→0.6986，230/215=1.0698
    assert "比值 0.6986" in md
    assert "比值 1.07" in md or "比值 1.0698" in md
    # 末尾自动汇总表
    assert "验算项" in md and "比值" in md and "结论" in md
    assert b.max_ratio == pytest.approx(230 / 215)
    assert b.all_ok is False


def test_check_ge_op() -> None:
    b = Probatrix()
    b.check("最小配筋", value=1.2, limit=1.0, op="ge")
    assert b.all_ok is True
    assert b.max_ratio == pytest.approx(1.0 / 1.2)  # ge 时 ratio=limit/value


def test_check_zero_denominator_gives_none_ratio() -> None:
    """分母为 0 的验算不抛除零错误：比值置 None，判定照常。

    验算下限为 0（如限值=0、下限=0）在结构计算里常见；check 是模板最常调用的
    接口，不能因算术边界炸掉整个计算书。
    """
    b = Probatrix()
    b.check("限值为零", value=-1, limit=0)              # le：value/limit 除零保护
    b.check("下限为零", value=0, limit=0, op="ge")      # ge：limit/value 除零保护
    assert b.checks[0].ratio is None and b.checks[0].passed is True
    assert b.checks[1].ratio is None and b.checks[1].passed is True
    assert b.max_ratio is None                          # 无有效比值时不参与 max
    assert "比值 —" in b.to_markdown()                  # 比值列显示占位符

    # ge 且分母非零仍正常算比值；显式 ratio 原样生效
    b2 = Probatrix()
    b2.check("下限为零", value=5, limit=0, op="ge")
    assert b2.checks[0].ratio == 0
    b2.check("显式", value=140, limit=140, ratio=1.0)
    assert b2.checks[1].ratio == 1.0


def test_image_and_table() -> None:
    b = Probatrix()
    b.image("img/section.png", caption="截面简图")
    b.table(["A", "B"], [[1, 2]])
    md = b.to_markdown()
    assert "![截面简图](img/section.png)" in md
    assert "| A | B |" in md and "| 1 | 2 |" in md


def test_image_bytes_datauri() -> None:
    b = Probatrix()
    b.image_bytes(b"\x89PNG-fake", caption="简图")
    md = b.to_markdown()
    assert md.startswith("![简图](data:image/png;base64,")
    assert "iVBORy1mYWtl" in md           # b"\x89PNG-fake" 的 base64


# ----------------------------------------------------------------------
# 示例模板 gl.py 端到端
# ----------------------------------------------------------------------
def _load_example(name: str):
    path = ROOT / "examples" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_example_gl_end_to_end() -> None:
    mod = _load_example("gl")
    metas = [m.__probatrix_template__ for m in vars(mod).values()
             if hasattr(m, "__probatrix_template__")]
    assert len(metas) == 1
    meta = metas[0]
    assert meta.template_id == ""  # 加载器负责填，契约层不填

    # 参数走默认值 → 应满足
    book = meta.run(meta.make_params({}))
    md = book.to_markdown()
    assert "# 钢梁强度验算" in md
    assert "比值 0.443" in md           # 100e6/(1.05*1e6)/215 ≈ 0.443
    assert "**满足**" in md
    assert book.all_ok is True
    assert "| 验算项" in md               # 自动结论汇总表

    # 超载 → 不满足
    book2 = meta.run(meta.make_params({"Mx": 500}))
    assert book2.all_ok is False
    assert "**不满足**" in book2.to_markdown()

    # 正负弯矩同幅值 → 同一结论（应力按 |M| 验算，负弯矩不许假「满足」）
    book_neg = meta.run(meta.make_params({"Mx": -500}))
    assert book_neg.all_ok is False
    assert book_neg.checks[0].ratio == book2.checks[0].ratio
    assert book_neg.checks[0].value == book2.checks[0].value

    with pytest.raises(ValidationError):
        meta.make_params({"Wx": 0})       # gt=0 生效


def test_example_gl_beam_end_to_end() -> None:
    """进阶模板：荷载算弯矩 + 挠度，强度用设计值、挠度用标准值。"""
    mod = _load_example("gl_beam")
    metas = [m.__probatrix_template__ for m in vars(mod).values()
             if hasattr(m, "__probatrix_template__")]
    assert len(metas) == 1
    meta = metas[0]

    book = meta.run(meta.make_params({}))
    md = book.to_markdown()
    assert "# 简支梁验算" in md
    assert "比值 0.299" in md             # 1.5*10*6000^2/8/(1.05*1e6)/215 ≈ 0.299
    assert book.all_ok is True
    assert "弯矩（设计值）" in md and "挠度（标准值）" in md
    assert book.metrics["M (kN·m)"] == "67.50"
    assert book.metrics["δ (mm)"] == "6.83"

    # 仅集中力：弯矩设计值 1.5*100*1000*6000/4 = 225e6 N·mm
    only_p = meta.run(meta.make_params({"q": 0, "P": 100}))
    assert only_p.metrics["M (kN·m)"] == "225.00"
    assert only_p.metrics["δ (mm)"] == "18.20"

    # 两种荷载叠加：67.5 + 225 = 292.5 kN·m，挠度 6.83 + 18.20 = 25.03 mm
    both = meta.run(meta.make_params({"P": 100}))
    assert both.metrics["M (kN·m)"] == "292.50"
    assert both.metrics["δ (mm)"] == "25.03"

    # 挠度验算：默认 L/200 限值 30mm；收紧到 L/400 后限值 15mm 成为控制项
    assert len(book.checks) == 2             # 抗弯强度 + 跨中挠度
    deflection = [c for c in book.checks if c.name == "跨中挠度"][0]
    assert deflection.limit == pytest.approx(30.0)
    strict = meta.run(meta.make_params({"delta_limit": "L/400"}))
    strict_deflection = [c for c in strict.checks if c.name == "跨中挠度"][0]
    assert strict_deflection.limit == pytest.approx(15.0)
    assert strict.max_ratio == pytest.approx(6.83 / 15.0, abs=1e-2)

    with pytest.raises(ValidationError):
        meta.make_params({"W": 0})        # gt=0 生效
