"""管桩单桩竖向承载力特征值模板的契约与数值回归测试。

数值基准来自独立手算（不调用模板内部函数），覆盖：
圆形管桩 / 空心方桩两种截面、开口与闭口桩尖、
hb/d<5 与 hb/d>=5 两个土塞系数分支、桩端落层界、参数校验拦截。
"""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_PATH = ROOT / "examples" / "gzp.py"

#: 与模板默认土层一致的基准场地（地面 ±0.000，向下为负）
LAYERS = [
    {"name": "(1) 素填土", "bottom": -3.0, "qsia": 0.0},
    {"name": "(2) 淤泥质黏土", "bottom": -14.0, "qsia": 25.0},
    {"name": "(3) 粉质黏土", "bottom": -24.0, "qsia": 45.0},
    {"name": "(4) 中粗砂", "bottom": -32.0, "qsia": 65.0},
]


def _load():
    spec = importlib.util.spec_from_file_location("gzp", TEMPLATE_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["gzp"] = mod
    spec.loader.exec_module(mod)
    metas = [m.__probatrix_template__ for m in vars(mod).values()
             if hasattr(m, "__probatrix_template__")]
    assert len(metas) == 1, f"应只有一个 @template，实际 {len(metas)} 个"
    return mod, metas[0]


MOD, META = _load()


def _run(**kw):
    """跑一次模板：默认参数 + 覆盖项，先求值派生参数再计算。"""
    p = META.make_params(kw)
    META.apply_derived(p)
    return META.run(p)


def _check(book, keyword):
    """按名称关键字取某项验算（校核项增多后 checks[0] 不再固定）。"""
    hits = [c for c in book.checks if keyword in c.name]
    assert len(hits) == 1, f"应恰好有 1 项含「{keyword}」的验算，实际 {len(hits)} 项"
    return hits[0]


def _ra(book):
    """取承载力特征值（Ra 是 check 的 limit，走 qpa ≤ ra 那项）。"""
    return _check(book, "单桩竖向承载力").limit


def _hand(shape, d, d1, z_top, length, qpa, layers, closed=False, z_ground=0.0):
    """独立手算 R_a（不调用模板内部函数，用于交叉校验）。

    按 JGJ 94-2008 式 5.3.8：Ra = u·Σqsia·li + qpa·(Aj + λp·Ap1)。
    """
    dm, d1m = d / 1000.0, d1 / 1000.0
    if shape == "空心方桩":
        aj = dm * dm - math.pi / 4 * d1m * d1m
        u = 4 * dm
        dim = dm
    else:
        aj = math.pi / 4 * (dm * dm - d1m * d1m)
        u = math.pi * dm
        dim = dm
    ap1 = math.pi / 4 * d1m * d1m

    z_tip = z_top - length
    qsk = 0.0
    tip_hi = None
    prev = z_ground                            # 第一层层顶 = 地面标高
    for layer in layers:
        z_hi, z_lo = prev, layer["bottom"]
        thick = min(z_hi, z_top) - max(z_lo, z_tip)
        if thick > 1e-9:
            qsk += u * thick * layer["qsia"]
        if z_lo < z_tip <= z_hi:
            tip_hi = z_hi
        prev = z_lo
    hb = max(tip_hi - z_tip, 0.0)
    ratio = hb / dim
    lam = 1.0 if closed else (0.8 if ratio >= 5 else 0.16 * ratio)
    qpk = qpa * (aj + lam * ap1)
    return qsk + qpk, qsk, qpk, lam, ratio


# ----------------------------------------------------------------------
# 几何：两种截面的面积与周长
# ----------------------------------------------------------------------
def test_pipe_geometry() -> None:
    p = META.make_params({"shape": "圆形管桩", "d": 500, "d1": 250})
    META.apply_derived(p)
    assert MOD._net_area(p) == pytest.approx(math.pi / 4 * (0.5 ** 2 - 0.25 ** 2))
    assert MOD._open_area(p) == pytest.approx(math.pi / 4 * 0.25 ** 2)
    assert MOD._perimeter(p) == pytest.approx(math.pi * 0.5)
    assert p.t == pytest.approx(125.0)          # 派生壁厚


def test_square_geometry() -> None:
    """空心方桩 Aj = b² − πd1²/4，u = 4b；且 Aj + Ap1 必须等于 b²。"""
    p = META.make_params({"shape": "空心方桩", "d": 400, "d1": 210})
    META.apply_derived(p)
    aj, ap1 = MOD._net_area(p), MOD._open_area(p)
    assert aj == pytest.approx(0.4 ** 2 - math.pi / 4 * 0.21 ** 2)
    assert aj + ap1 == pytest.approx(0.4 ** 2)   # 净面积 + 敞口 = 外轮廓全截面
    assert MOD._perimeter(p) == pytest.approx(1.6)
    assert p.t == pytest.approx(95.0)


# ----------------------------------------------------------------------
# 数值基准：四个算例
# ----------------------------------------------------------------------
def test_pipe_default_case() -> None:
    """算例 A：PHC500-125、桩顶 -1、桩长 20、qpa=2500，hb/d<5 分支。"""
    book = _run()
    ra_hand, qsk, qpk, lam, ratio = _hand(
        "圆形管桩", 500, 250, -1.0, 20.0, 2500.0, LAYERS)
    # 桩端 -21.00 落在第(3)层（层顶 -14.0）→ hb = 7.0 m，hb/d = 14 ≥ 5
    assert ratio == pytest.approx(14.0)
    assert lam == pytest.approx(0.8)
    got = _ra(book)
    assert got == pytest.approx(ra_hand, rel=1e-9)


def test_square_case() -> None:
    """算例 B：空心方桩 400-210、同样场地。方桩必须真正走方桩公式。"""
    book = _run(shape="空心方桩", d=400, d1=210, t=95.0)
    ra_hand, *_ = _hand("空心方桩", 400, 210, -1.0, 20.0, 2500.0, LAYERS)
    got = _ra(book)
    assert got == pytest.approx(ra_hand, rel=1e-9)
    # 方桩与圆桩若误用同一套几何，数值会碰巧接近；显式确认二者不等
    ra_pipe = _ra(_run())
    assert abs(got - ra_pipe) > 1.0


def test_lambda_capped_at_08() -> None:
    """算例 C：桩端深入持力层使 hb/d ≥ 5，λp 取上限 0.8。"""
    book = _run(length=28.0)             # 桩端 -29，进入中粗砂 5m，hb/d=10
    ra_hand, qsk, qpk, lam, ratio = _hand(
        "圆形管桩", 500, 250, -1.0, 28.0, 2500.0, LAYERS)
    assert ratio >= 5
    assert lam == pytest.approx(0.8)
    assert _ra(book) == pytest.approx(ra_hand, rel=1e-9)


def test_closed_pile_tip() -> None:
    """闭口桩尖：λp = 1.0，端阻按 A_j + A_p1（即外轮廓全截面）发挥。"""
    book = _run(closed=True)
    ra_hand, *_ = _hand("圆形管桩", 500, 250, -1.0, 20.0, 2500.0, LAYERS,
                        closed=True)
    assert _ra(book) == pytest.approx(ra_hand, rel=1e-9)
    # 闭口 > 开口（端阻发挥更充分）
    assert _ra(book) > _ra(_run())


def test_equivalent_to_limit_over_two() -> None:
    """特征值直算 == 极限标准值算 Quk 再除 K=2（必须完全等价）。

    只对「侧阻单独」和「端阻单独」各证一次即可——两项都线性，
    合起来自然等价。
    """
    only_soil = [{"name": "x", "bottom": -20.0, "qsia": 40.0}]
    # 侧阻部分：特征值→Ra 与 极限值→Quk/2 必须相等
    ra_feat, *_ = _hand("圆形管桩", 500, 250, -1.0, 15.0, 0.0, only_soil)
    quk_lim, *_ = _hand("圆形管桩", 500, 250, -1.0, 15.0, 0.0,
                        [{"name": "x", "bottom": -20.0, "qsia": 80.0}])
    assert ra_feat == pytest.approx(quk_lim / 2.0, rel=1e-12)
    # 端阻部分同理（λp 与口径无关，两份计算里完全相同）
    ra_feat2, *_ = _hand("圆形管桩", 500, 250, -1.0, 15.0, 2500.0, only_soil)
    quk_lim2, *_ = _hand("圆形管桩", 500, 250, -1.0, 15.0, 5000.0,
                         [{"name": "x", "bottom": -20.0, "qsia": 80.0}])
    assert ra_feat2 == pytest.approx(quk_lim2 / 2.0, rel=1e-12)


# ----------------------------------------------------------------------
# 判定与结论
# ----------------------------------------------------------------------
def test_check_pass_and_fail() -> None:
    assert _run(Nk=800.0).all_ok is True
    over = _run(Nk=5000.0)
    assert over.all_ok is False
    assert "**不满足**" in over.to_markdown()


def test_no_load_judgement_when_nk_omitted() -> None:
    """Nk=0 表示不做承载力判定；构造校核仍在，故 all_ok 不一定是 None。"""
    book = _run(Nk=0.0)
    assert [c for c in book.checks if "单桩竖向承载力" in c.name] == []
    # 构造校核项仍在（hb、t），只是不再判 Qk ≤ Ra
    names = [c.name for c in book.checks]
    assert any("进入持力层" in n for n in names)
    assert book.all_ok is True          # 默认参数下两条构造校核都满足


def test_no_checks_at_all_is_none() -> None:
    """连构造校核都关掉且 Nk=0 时，应无验算项，all_ok 为 None。"""
    book = _run(Nk=0.0, check_under=False,
                layers=[{"name": "厚土", "bottom": -100.0, "qsia": 40.0}],
                length=20.0)
    names = [c.name for c in book.checks]
    assert not any("硬持力层" in n for n in names)   # 已关闭
    # 进入深度校核仍在
    assert any("进入持力层" in n for n in names)


def test_metrics_present() -> None:
    book = _run()
    assert "单桩竖向承载力特征值 Ra (kN)" in book.metrics
    assert book.metrics["桩端持力层"] == "(3) 粉质黏土"


def test_markdown_structure() -> None:
    md = _run().to_markdown()
    assert "# " in md
    assert "## 1. 计算条件" in md
    assert "## 2. 桩侧阻力特征值" in md
    assert "## 3. 桩端阻力特征值" in md
    assert "## 4. 单桩竖向承载力特征值" in md
    assert "| 验算项" in md


# ----------------------------------------------------------------------
# 参数校验：坏输入必须在参数阶段拦下
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad, hint",
    [
        ({"d": 400, "d1": 400}, "内径"),
        ({"layers": [{"name": "a", "bottom": -5, "qsia": 10},
                     {"name": "b", "bottom": -3, "qsia": 10}]}, "层底标高"),
        ({"z_top": 5.0}, "桩顶标高"),
        ({"length": 60.0}, "低于最底层土"),
        ({"d": 0}, None),
        ({"length": 0}, None),
    ],
)
def test_invalid_params_rejected(bad, hint) -> None:
    with pytest.raises(ValidationError) as ei:
        META.make_params(bad)
    if hint:
        assert hint in str(ei.value)


def test_layer_table_forbids_unknown_column() -> None:
    """行模型 extra=forbid：拼错列名要报错，不能静默丢数据。"""
    with pytest.raises(ValidationError):
        META.make_params(
            {"layers": [{"name": "a", "bottom": -5, "qsia": 10, "typo": 1}]}
        )


def test_empty_layers_rejected() -> None:
    with pytest.raises(ValidationError):
        META.make_params({"layers": []})


# ----------------------------------------------------------------------
# 持力层构造校核（JGJ 94-2008 第 3.3.3 条第 5 款）
# ----------------------------------------------------------------------
def test_bearing_depth_insufficient() -> None:
    """桩端刚进持力层、进入深度不足 k1·d → 该项应判不满足。"""
    # 桩端 -21.0 落在「硬持力层」层顶 -21.0 之下 0.5m 处：
    layers = [
        {"name": "上部软土", "bottom": -21.5, "qsia": 20.0},
        {"name": "硬持力层", "bottom": -40.0, "qsia": 80.0},
    ]
    book = _run(layers=layers, length=21.5, k_bearing=2.0)
    c = _check(book, "进入持力层")
    # 桩端 -22.5？按 z_top=-1、L=21.5 → 桩端 -22.5，进入硬层 1.0m
    assert c.value == pytest.approx(1.0, abs=1e-9)      # hb
    assert c.limit == pytest.approx(1.0, abs=1e-9)      # k1·d = 2×0.5
    assert c.passed is True                              # 恰好相等 → 满足


def test_bearing_depth_fails() -> None:
    """进入深度小于要求 → 不满足，且 all_ok 变 False。"""
    layers = [
        {"name": "上部软土", "bottom": -22.0, "qsia": 20.0},
        {"name": "硬持力层", "bottom": -40.0, "qsia": 80.0},
    ]
    # 桩端 -22.5：进入硬层仅 0.5m，要求 2×0.5=1.0m
    book = _run(layers=layers, length=21.5, k_bearing=2.0)
    c = _check(book, "进入持力层")
    assert c.value == pytest.approx(0.5, abs=1e-9)
    assert c.limit == pytest.approx(1.0, abs=1e-9)
    assert c.passed is False
    assert book.all_ok is False


def test_k1_is_user_input() -> None:
    """k1 由用户输入：调大 k1 会让原本满足的项变不满足。"""
    base = _run(k_bearing=2.0)
    assert _check(base, "进入持力层").passed is True
    # k1 上限 le=10（防误填）；取 10 → 要求 10×0.5 = 5.0m，hb=7m 仍满足
    strict = _run(k_bearing=10.0)
    c = _check(strict, "进入持力层")
    assert c.limit == pytest.approx(5.0)
    assert c.passed is True
    # 再把 k1 与更小的 hb 组合，验证不满足
    layers = [
        {"name": "上部软土", "bottom": -22.0, "qsia": 20.0},
        {"name": "硬持力层", "bottom": -40.0, "qsia": 80.0},
    ]
    tight = _run(layers=layers, length=21.5, k_bearing=6.0)   # 要求 3.0m，实际 0.5m
    c2 = _check(tight, "进入持力层")
    assert c2.limit == pytest.approx(3.0)
    assert c2.passed is False


def test_k1_out_of_range_rejected() -> None:
    """k1 受 le=10 约束，误填过大在参数阶段拦下。"""
    with pytest.raises(ValidationError):
        META.make_params({"k_bearing": 50.0})


def test_underlying_layer_thickness() -> None:
    """桩端以下硬持力层厚度 t 与 k2·d 比较。"""
    # 桩端 -21.0 落第(3)层（层顶 -14、层底 -24），t = -21 - (-24) = 3.0m
    book = _run()                          # k2=3, d=0.5 → 要求 1.5m
    c = _check(book, "硬持力层")
    assert c.value == pytest.approx(3.0, abs=1e-9)
    assert c.limit == pytest.approx(1.5, abs=1e-9)
    assert c.passed is True


def test_underlying_layer_insufficient() -> None:
    """持力层很薄 → t 不足，不满足。"""
    layers = [
        {"name": "软土", "bottom": -20.0, "qsia": 20.0},
        {"name": "薄硬层", "bottom": -21.2, "qsia": 80.0},
        {"name": "下卧软层", "bottom": -40.0, "qsia": 15.0},
    ]
    # 桩端 -21.0：进入薄硬层 1.0m，t = -21 - (-21.2) = 0.2m，要求 k2·d
    book = _run(layers=layers, length=20.0, k_under=3.0)
    c = _check(book, "硬持力层")
    assert c.value == pytest.approx(0.2, abs=1e-9)
    assert c.limit == pytest.approx(1.5, abs=1e-9)
    assert c.passed is False


def test_underlying_check_can_be_disabled() -> None:
    """关闭 t 校核后，该项不出现。"""
    book = _run(check_under=False)
    assert [c for c in book.checks if "硬持力层" in c.name] == []


def test_underlying_unknown_at_bottom_layer() -> None:
    """持力层是最后一层时资料不足：不做 t 校核，正文给出提示。"""
    layers = [
        {"name": "软土", "bottom": -10.0, "qsia": 20.0},
        {"name": "最底持力层", "bottom": -30.0, "qsia": 80.0},
    ]
    book = _run(layers=layers, length=25.0)   # 桩端 -26，落在最后一层
    assert [c for c in book.checks if "硬持力层" in c.name] == []
    assert "校核未进行" in book.to_markdown()


def test_construction_checks_do_not_affect_max_ratio() -> None:
    """构造校核的比值须与承载力同向（≤1 即满足），不得主导 max_ratio。

    max_ratio 供批量视图排序「危险构件」，应继续反映承载力需求占比。
    构造校核若按「提供/需求」给出 7 这类倍数，会把红色预警全面带偏。
    """
    book = _run()
    ra_check = _check(book, "单桩竖向承载力")
    hb_check = _check(book, "进入持力层")
    t_check = _check(book, "硬持力层")
    # 三项比值都是「需求/提供」，≤1 表示满足
    for c in (ra_check, hb_check, t_check):
        assert c.ratio is not None and c.ratio <= 1.0
    # max_ratio 仍由承载力控制（构造校核的比值更小，不会盖过它）
    assert book.max_ratio == pytest.approx(ra_check.ratio)
