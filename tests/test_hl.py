"""钢筋混凝土矩形梁模板（examples/hl.py）的契约与数值测试。

**关于数值期望值**：本模板没有第三方算例（xlsm / RTF / 教材例题）可对账，
下面的期望值是按 GB 50010-2010 条文**逐式手算**得到的，写死在测试里用于
**锁口径**（防止后续改动悄悄改了算法），不构成「算法正确」的证明。
拿到真实工程算例后，应新增对账测试与本节并列。

手算过程（默认参数 b=300, h=500, C30, HRB400/HPB300, dsv=8(2 肢),
d=20(5 根), M=150 kN·m, Mq=110 kN·m, V=120 kN, 一类环境）。
保护层 c 不再是手填项，由模板派生：表 8.2.1 一类环境梁取 20mm，
又与 2.0.10 条的「不小于 d 与 15mm」取大 → c = max(20, 20, 15) = 20 mm：

    h0  = 500 - (20 + 8 + 20/2)                       = 462 mm
    εcu = min(0.0033, 0.0033-(30-50)e-5)              = 0.0033
    ξb  = 0.8 / (1 + 360/(2e5 × 0.0033))               = 0.51765
    αs  = 150e6 / (1×14.3×300×462²)                   = 0.163814
    ξ   = 1-√(1-2αs)                                  = 0.180017
    γs  = 1-0.5ξ                                      = 0.909992
    As,req = 150e6/(360×0.909992×462)                 = 991.1 mm²
    As  = 5×π×20²/4                                   = 1570.8 mm²
    ρmin = max(0.20%, 45×1.43/360)                    = 0.20 %
    As,min = 0.20%×300×500                            = 300 mm²
    x   = 360×1570.8/(1×14.3×300)                     = 131.8 mm
    Mu  = 14.3×300×131.8×(462-131.8/2)                = 224.0 kN·m
    hw/b = 462/300 = 1.54 ≤ 4 → 系数 0.25
    Vlim = 0.25×1×14.3×300×462                        = 495.5 kN
    Vc  = 0.7×1.43×300×462                            = 138.7 kN
    Asv = 2×π×8²/4                                    = 100.5 mm²
    Vs  = 270×(100.5/200)×462                         = 62.7 kN
    Vcs = 138.7+62.7                                  = 201.4 kN
    σsq = 110e6/(0.87×462×1570.8)                     = 174.23 N/mm²
    ρte = 1570.8/(0.5×300×500)                        = 0.020944
    ψ   = 1.1-0.65×2.01/(0.020944×174.23)             = 0.74195
    cs  = 20+8 = 28 mm，deq = 20/1.0 = 20 mm
    wmax = 1.9×0.74195×(174.23/2e5)×(1.9×28+0.08×20/0.020944)
                                                      = 0.159 mm
"""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from probatrix.engine import run_template

ROOT = Path(__file__).resolve().parent.parent


def _load_hl():
    path = ROOT / "examples" / "hl.py"
    spec = importlib.util.spec_from_file_location("hl", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["hl"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def meta():
    return _load_hl().calc.__probatrix_template__


def _run(meta, name="", **params):
    return run_template(meta, params, name=name)


def _check(result, name: str) -> dict:
    """按验算项名称取结果，找不到直接失败（比断言 md 里的文字稳）。"""
    for c in result.checks:
        if c["name"] == name:
            return c
    raise AssertionError(f"没有名为「{name}」的验算项，现有："
                         f"{[c['name'] for c in result.checks]}")


def _close(actual: float, expected: float, tol: float = 1e-3) -> bool:
    return abs(actual - expected) <= tol * max(abs(expected), 1.0)


# ----------------------------------------------------------------------
# 契约：参数声明
# ----------------------------------------------------------------------
def test_hl_contract(meta):
    """参数元信息：分组、下拉、批量默认隐藏、条件显隐都按声明驱动。"""
    metas = {m["name"]: m for m in __import__(
        "probatrix").param_meta(meta.params_model)}

    assert list(metas) == [
        "b", "h", "concrete", "rebar", "rebar_sv",
        "M", "Mq", "V", "n", "d", "dsv", "n_legs", "s",
        "env", "c", "alpha_cv_mode", "shear_a",
    ]
    # 材料与构造整组统一设置：批量表格默认隐藏
    for name in ("concrete", "rebar", "rebar_sv", "env", "c"):
        assert metas[name].get("batch_hidden") is True, name
    # 每根梁各自填的：几何、内力、配筋，不隐藏
    for name in ("b", "h", "M", "Mq", "V", "n", "d", "dsv", "n_legs", "s"):
        assert not metas[name].get("batch_hidden"), name
    # 条件显隐：a 只在集中荷载独立梁时出现
    assert metas["shear_a"].get("show_if") == \
        "alpha_cv_mode == '集中荷载独立梁'"
    # 环境类别下拉
    assert metas["env"]["choices"] == ["一类", "二a类", "二b类", "三a类", "三b类"]
    # 保护层是派生只读值（按环境类别与混凝土等级自动带出），不是用户输入项
    assert metas["c"].get("derived") is True
    # 单位
    assert metas["M"]["unit"] == "kN·m"
    assert metas["V"]["unit"] == "kN"
    assert metas["b"]["unit"] == "mm"


def test_hl_uses_matplotlib(meta):
    assert _load_hl().__probatrix_requires__ == ["matplotlib"]


def test_hl_declares_name_param(meta):
    """声明了 name 形参：批量行的名称进计算书标题。"""
    assert meta.accepts_name is True


def test_hl_rejects_nonpositive_dimensions(meta):
    with pytest.raises(ValidationError):
        meta.make_params({"b": 0})
    with pytest.raises(ValidationError):
        meta.make_params({"h": -1})
    with pytest.raises(ValidationError):
        meta.make_params({"n": 1})          # 9.2.1-1：不少于 2 根


# ----------------------------------------------------------------------
# 默认参数：与上面的手算逐项对账
# ----------------------------------------------------------------------
def test_hl_default_case(meta):
    r = _run(meta)
    assert r.ok, r.error
    assert r.all_ok is True
    # 保护层已由模板自动取值，不再产生 0.8 那个恒等比值；
    # 最大比值来自纵筋净距 36/25 = 0.694
    assert _close(r.max_ratio, 0.694444, 1e-5)
    assert r.derived["c"] == 20.0

    # 受弯承载力
    c = _check(r, "受弯承载力")
    assert _close(c["value"], 150.0)
    assert _close(c["limit"], 223.985, 1e-3)
    assert c["passed"] is True

    # 需求配筋对应的受压区高度
    c = _check(r, "相对受压区高度（需求）")
    assert _close(c["value"], 0.180017, 1e-4)
    assert _close(c["limit"], 0.517647, 1e-4)

    # 最小配筋面积
    c = _check(r, "最小配筋面积")
    assert _close(c["value"], 1570.80, 1e-4)
    assert _close(c["limit"], 300.0)

    # 受剪截面限制
    c = _check(r, "受剪截面限制")
    assert _close(c["value"], 120.0)
    assert _close(c["limit"], 495.495, 1e-3)

    # 斜截面受剪承载力
    c = _check(r, "斜截面受剪承载力")
    assert _close(c["limit"], 201.44, 1e-3)

    # 裂缝宽度（一类环境，限值 0.30）
    c = _check(r, "最大裂缝宽度")
    assert _close(c["value"], 0.15915, 1e-3)
    assert _close(c["limit"], 0.30)
    assert c["passed"] is True

    # V ≤ 0.7ftbh0：最小配箍率的验算项不应出现
    names = [x["name"] for x in r.checks]
    assert "最小配箍率" not in names
    # 保护层恒满足（模板自动取值），不占一条 check，只在正文写算式
    assert "保护层厚度" not in names


def test_hl_metrics(meta):
    """批量结果列：实配、承载力、裂缝宽度。"""
    m = _run(meta).metrics
    assert m["实配纵筋"] == "5Φ20"
    assert m["实配配箍"] == "Φ8@200（2 肢）"
    assert m["Mu"].startswith("224.0")
    assert m["Vcs"].startswith("201.4")
    assert m["wmax"].startswith("0.159")


def test_hl_book_structure(meta):
    """计算书章节齐全，且明确写出未做的两项验算。"""
    md = _run(meta).md
    for h in ("## 一、编号", "## 二、计算说明", "## 三、计算条件",
              "## 四、正截面受弯承载力", "## 五、斜截面受剪承载力",
              "## 六、裂缝宽度验算", "## 七、构造要求核对"):
        assert h in md, h
    assert "挠度" in md and "抗震" in md       # 未做项必须写在正文里
    assert "支座边缘处" in md                  # V 的取值口径
    assert "| 验算项" in md                    # 自动汇总表


def test_hl_section_figure(meta):
    """截面简图：matplotlib 可用时渲染成 PNG，否则跳过。"""
    pytest.importorskip("matplotlib")
    md = _run(meta).md
    assert "data:image/png;base64," in md


# ----------------------------------------------------------------------
# 各验算项的反例：改一个参数把某一项做不满足
# ----------------------------------------------------------------------
def test_hl_bending_fails_when_moment_too_large(meta):
    """弯矩超实配承载力：受弯不满足，其余项不受牵连地仍是及格。"""
    r = _run(meta, M=230.0)
    assert r.ok
    c = _check(r, "受弯承载力")
    assert c["passed"] is False and c["value"] > c["limit"]
    assert r.all_ok is False


def test_hl_over_reinforced_raises(meta):
    """αs ≥ 0.5（截面太小 / 弯矩太大）：给出可读的报错，而不是算出复数。"""
    r = _run(meta, b=200, h=300, M=400.0)
    assert r.ok is False
    assert "超筋" in r.error or "αs" in r.error


def test_hl_invalid_h0_raises(meta):
    """梁高小于保护层+箍筋+半个纵筋：h0 ≤ 0，报错而不是负面积。"""
    r = _run(meta, h=35, dsv=8, d=20)           # 派生 c=20 → h0 = 35-20-8-10 = -3 mm
    assert r.ok is False
    assert "h0" in r.error


def test_hl_shear_limit_fails(meta):
    """剪力大使截面限制不过（V > 0.25βc·fc·b·h0）。"""
    r = _run(meta, V=600.0)
    assert r.ok
    c = _check(r, "受剪截面限制")
    assert c["passed"] is False


def test_hl_min_stirrup_ratio_appears_when_v_exceeds(meta):
    """V > 0.7ft·b·h0 时才出现最小配箍率验算（9.2.9 第 3 款）。"""
    # V_07 = 0.7×1.43×300×457 = 137.2 kN；取 150 kN 越线
    r = _run(meta, V=150.0)
    names = [x["name"] for x in r.checks]
    assert "最小配箍率" in names
    c = _check(r, "最小配箍率")
    # ρsv = 100.53/(300×200) = 0.0016755 ≥ 0.24×1.43/270 = 0.0012711
    assert c["passed"] is True

    # 箍筋间距放大到 400：ρsv 掉到 0.000838，小于下限
    r2 = _run(meta, V=150.0, s=400.0)
    c2 = _check(r2, "最小配箍率")
    assert c2["passed"] is False


def test_hl_crack_exceeds_limit(meta):
    """准永久弯矩大 + 二 a 类环境（限值 0.20）：裂缝超限。"""
    r = _run(meta, Mq=200.0, env="二a类")
    assert r.ok
    c = _check(r, "最大裂缝宽度")
    assert c["passed"] is False and c["value"] > 0.20


def test_hl_crack_zero_when_mq_zero(meta):
    """Mq = 0：不开裂，裂缝宽度为 0，仍算通过。"""
    r = _run(meta, Mq=0.0)
    assert r.ok
    c = _check(r, "最大裂缝宽度")
    assert c["value"] == 0.0 and c["passed"] is True


def test_hl_concentrated_load_mode(meta):
    """集中荷载独立梁：αcv = 1.75/(λ+1)，λ 夹在 [1.5, 3]。"""
    # a=1500, h0=457 → λ=3.282 > 3 → 取 3；αcv = 1.75/4 = 0.4375
    # Vc = 0.4375×1.43×300×457 = 85.8 kN，Vcs = 85.8+62.0 = 147.8 kN
    r = _run(meta, alpha_cv_mode="集中荷载独立梁", shear_a=1500)
    assert r.ok
    c = _check(r, "斜截面受剪承载力")
    assert _close(c["limit"], 149.413, 1e-3)
    assert r"\lambda = 3.0000" in r.md

    # a=500 → λ=500/457=1.094 < 1.5 → 取 1.5；αcv = 1.75/2.5 = 0.7
    r2 = _run(meta, alpha_cv_mode="集中荷载独立梁", shear_a=500)
    c2 = _check(r2, "斜截面受剪承载力")
    assert _close(c2["limit"], 201.44, 1e-3)    # 与一般受弯构件相同


# ----------------------------------------------------------------------
# 材料内插：C50 以上 α1/β1/βc/εcu 随 fcu,k 变化
# ----------------------------------------------------------------------
def test_hl_high_strength_concrete_interpolation():
    """C60：α1=0.94, β1=0.74, βc=0.80, εcu=0.0032（6.2.6 / 6.3.1 / 6.2.1-5）。"""
    mod = _load_hl()
    _lerp = mod._lerp
    assert _close(_lerp(60.0, 50.0, 80.0, 1.00, 0.94), 1.00 - 10 / 30 * 0.06)
    assert _close(_lerp(60.0, 50.0, 80.0, 0.80, 0.74), 0.80 - 10 / 30 * 0.06)
    assert _close(_lerp(60.0, 50.0, 80.0, 1.00, 0.80), 1.00 - 10 / 30 * 0.20)
    assert _lerp(50.0, 50.0, 80.0, 1.00, 0.94) == 1.00      # 下端点
    assert _lerp(80.0, 50.0, 80.0, 1.00, 0.94) == 0.94      # 上端点
    assert _lerp(30.0, 50.0, 80.0, 1.00, 0.94) == 1.00      # 低于区间取左端


def test_hl_c60_eps_cu(meta):
    """C60：β1 内插到 0.78，εcu 降到 0.0032，ξb 与 C30 不同。"""
    r = _run(meta, concrete="C60")
    assert r.ok
    c = _check(r, "相对受压区高度（需求）")
    # β1 = 0.80-(60-50)/30×0.06 = 0.78；εcu = 0.0033-(60-50)e-5 = 0.0032
    expected_xib = 0.78 / (1 + 360 / (2.0e5 * 0.0032))
    assert _close(c["limit"], expected_xib, 1e-4)
    # C30 的 0.5176 与 C60 的 0.4992 必须不同（否则说明内插没生效）
    assert abs(c["limit"] - 0.5176) > 0.01


def test_hl_fyv_capped_at_360(meta):
    """HRB500 作箍筋：受剪计算的 fyv 取 360，不是 435（表 4.2.3-1 注）。"""
    r = _run(meta, rebar_sv="HRB500")
    assert r.ok
    c = _check(r, "斜截面受剪承载力")
    # Vc = 138.739；Vs = 360×(100.53/200)×462 = 83.60 → Vcs = 222.34
    assert _close(c["limit"], 138.739 + 360 * (100.531 / 200) * 462 / 1000, 1e-3)


# ----------------------------------------------------------------------
# 构造核对（第七节表格是文字，不做 check；用 md 断言锁口径）
# ----------------------------------------------------------------------
def test_hl_detail_checks_enter_conclusion(meta):
    """强制性构造要求走 check：进汇总表，也让 all_ok 变 False。

    保护层是例外：它由模板按规范自动取值（派生只读），不可能不满足，
    因此不占 check，只在正文里写出算式。
    """
    # 纵筋净距不足：b=200、4Φ25，c 派生为 25 → (200-2×33-100)/3 = 11.3 mm < 25
    r2 = _run(meta, b=200, n=4, d=25)
    assert r2.ok and r2.all_ok is False
    assert _check(r2, "纵筋水平净距")["passed"] is False

    # 默认算例：仍走 check 的两项构造要求都满足
    r3 = _run(meta)
    for name in ("纵筋直径", "纵筋水平净距"):
        assert _check(r3, name)["passed"] is True

    # 箍筋相关内容属「宜」，不进 check，只在推荐性表格里
    names = [x["name"] for x in _run(meta, s=400.0).checks]
    assert "箍筋间距" not in names


def test_hl_c25_forces_thicker_cover(meta):
    """C25 及以下保护层按表 8.2.1 注 1 加 5mm：一类环境由 20 变 25。"""
    assert _run(meta, concrete="C25").derived["c"] == 25.0
    # 二 a 类（表值 25）再叠加 C25 的 +5 → 30
    assert _run(meta, concrete="C25", env="二a类").derived["c"] == 30.0
    # C30 不受注 1 影响
    assert _run(meta, concrete="C30", env="二a类").derived["c"] == 25.0


def test_hl_cover_follows_env(class_meta=None):
    """保护层随环境类别派生：一类 20、二 a 25、三 b 50。"""
    meta = _load_hl().calc.__probatrix_template__
    assert _run(meta, env="一类").derived["c"] == 20.0
    assert _run(meta, env="三b类").derived["c"] == 50.0


def test_hl_cover_not_less_than_bar_diameter():
    """2.0.10 条：保护层不小于受力钢筋公称直径（大直径钢筋时由 d 抬起来）。"""
    meta = _load_hl().calc.__probatrix_template__
    # 一类环境表值 20，Φ25 纵筋：20 < 25 → 取 25
    assert _run(meta, n=5, d=25).derived["c"] == 25.0


def test_hl_stirrup_spacing_limit_tracks_v(meta):
    """表 9.2.9 的两档：V 越线时间距推荐值收紧（h=500 档 300 → 200）。"""
    assert _check(_run(meta), "斜截面受剪承载力")["passed"] is True
    assert "宜不大于 300 mm" in _run(meta).md            # V=120 ≤ 137.2
    assert "宜不大于 200 mm" in _run(meta, V=150.0).md   # V=150 > 137.2


def test_hl_over_provided_steel_capped_by_xi_b_h0(meta):
    """超配很多时按 6.2.13 取 x = ξb·h0 计承载力，正文里写明这一步。

    b=300, h=500, 8Φ25：派生 c = max(表值 20, d 25, 15) = 25 →
    h0 = 500-(25+8+12.5) = 454.5
    As = 3927.0 mm²，x_real = 360×3927/(14.3×300) = 329.5 mm
    ξb·h0 = 0.51765×454.5 = 235.3 mm → 取 x = 235.3 计 Mu
    """
    r = _run(meta, n=8, d=25)
    assert r.ok
    c = _check(r, "受弯承载力")
    x_cap = 0.8 / (1 + 360 / (2.0e5 * 0.0033)) * 454.5
    mu = 14.3 * 300 * x_cap * (454.5 - x_cap / 2) / 1e6
    assert _close(c["limit"], mu, 1e-4)
    assert "235.3" in r.md
    # 实配超出界限配筋：单列一条 check，判不满足（正文说明属超配/超筋之别）
    assert _check(r, "实配受压区高度")["passed"] is False


def test_hl_insufficient_steel_is_stated_in_prose(meta):
    """需求配筋超筋时正文直接判截面不满足，不用「还差多少面积」误导继续加筋。"""
    r = _run(meta, M=400.0, Mq=300.0)
    assert r.ok and r.all_ok is False
    assert "截面不满足" in r.md
    assert "尚缺" not in r.md
    assert _check(r, "相对受压区高度（需求）")["passed"] is False
    # 实配 5Φ20 本身没超界限（x_real 131.8 < ξb·h0 239.2），只是不够——
    # 所以「实配受压区高度」通过，受弯承载力不通过。
    assert _check(r, "实配受压区高度")["passed"] is True
    assert _check(r, "受弯承载力")["passed"] is False


def test_hl_cover_check_regression_250x1200(meta):
    """回归：250×1200 单排 6Φ25 净距只有 4mm，必须让 all_ok 变 False。

    曾经的漏报：构造要求在正文表格里写「不满足」，但没走 check，
    批量表格与导出仍显示「满足」——正文说一套、状态说另一套。
    """
    r = _run(meta, b=250, h=1200, dsv=10, n=6, d=25)
    assert r.ok
    c = _check(r, "纵筋水平净距")
    assert _close(c["value"], 6.0, 1e-9)      # (250-2×(25+10)-6×25)/5
    assert c["limit"] == 25.0
    assert c["passed"] is False
    assert r.all_ok is False


def test_hl_clear_spacing_exactly_at_limit_passes(meta):
    """净距恰好等于限值时判满足（边界不误报）。"""
    # 求 b 使 (b - 2(c+dsv) - n*d)/(n-1) = max(25, d) = 25（n=4, d=25, c=25(派生), dsv=8）
    # b = 25*3 + 2*33 + 4*25 = 75 + 66 + 100 = 241
    r = _run(meta, b=241, n=4, d=25)
    c = _check(r, "纵筋水平净距")
    assert _close(c["value"], 25.0, 1e-9)
    assert c["passed"] is True
    # 再小 1mm 就不过
    assert _check(_run(meta, b=240, n=4, d=25), "纵筋水平净距")["passed"] is False


def test_hl_500mpa_steel_needs_c30(meta):
    """GB 55008-2021 2.0.2：用 500MPa 级钢筋时混凝土不应低于 C30。

    这里「500MPa 级」指牌号（HRB500 屈服强度标准值 500），不是设计值 435——
    早期实现按 fy >= 500 判断，永远为假，这条 check 从未真正生效过。
    """
    r = _run(meta, rebar="HRB500", concrete="C25")
    assert r.ok and r.all_ok is False
    c = _check(r, "混凝土强度等级下限（500MPa 级钢筋）")
    assert c["passed"] is False and c["limit"] == 30.0

    r2 = _run(meta, rebar="HRB500", concrete="C30")
    assert _check(r2, "混凝土强度等级下限（500MPa 级钢筋）")["passed"] is True

    # 非 500MPa 级钢筋不触发这条 check（C25 已满足 C25 底线）
    r3 = _run(meta, rebar="HRB400", concrete="C25")
    assert not [x for x in r3.checks if "强度等级" in x["name"]]
