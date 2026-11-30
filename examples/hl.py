"""模板：钢筋混凝土矩形梁（正截面受弯 + 斜截面受剪 + 裂缝宽度）。

计算依据：
- 《混凝土结构设计标准》GB/T 50010-2010（2024 年版）——原《混凝土结构设计规范》
  GB 50010-2010，2024 年局部修订后改名换号，计算书统一按此版本引用；
- 《混凝土结构通用规范》GB 55008-2021——强制性工程建设规范，其中混凝土强度
  等级、保护层厚度、最小配筋率属必须执行的最低要求。

**关于版本的核对说明**：模板实现的公式（6.2.10 正截面、6.3.1/6.3.4 斜截面、
7.1.2 裂缝、8.2.1 保护层、8.5.1 最小配筋率、9.2 梁构造）的条文号与算式，已逐条
对照 2015 年版原文校核。2024 年局部修订公开的修改内容为：耐久性（表 3.5.3 氯离子
表述）、混凝土最低强度等级提高并删除 C15、删除 HRB335 牌号、8.5.1 中「板类受弯
构件 0.15%」的适用条件收紧为「仅 500MPa 级钢筋」、现浇板最小厚度提高。**其中
与矩形梁计算有关的只有牌号与强度等级删除这两项，本模板的等级表本不含 C15 与
HRB335，数值结果不受修订影响；8.5.1 的 0.15% 只适用板类受弯构件，梁仍按
max(0.20%, 45ft/fy) 取值。**若日后条文算式另有修订，请以新版原文为准。

参数取值：几何、内力、实配钢筋由使用者填写；材料等级下拉选，混凝土与钢筋的
强度、模量等指标在模板里查表（计算书第三节列出）；**保护层厚度 c 也是派生值**——
按环境类别查表 8.2.1、按 C25 及以下加 5mm、再与 2.0.10 条的「不小于钢筋公称直径
与 15mm」取大，界面上只读显示、不让人填。

**图纸另有更大保护层要求（常见于耐久性、防火加厚）时不能直接用本模板结果**：
本模板按规范最低值布置钢筋，算出的 h0 偏大——受弯承载力会高估、裂缝宽度会低估。
遇到这种情况应按图纸保护层另写模板（或直接按图纸尺寸建模），不要在本模板上改数。

适用范围（边界是刻意划的，超出请另写模板）：
- 矩形截面、单筋（不配受压钢筋）、一般受弯构件的一个控制截面；
- 内力由使用者算好后输入：M（基本组合弯矩）、Mq（准永久组合弯矩）、
  V（剪力设计值）。模板不做荷载统计、不做内力分析、不做荷载组合；
- 不做挠度验算（7.2 节），因此不输入跨度与 Mk——Mk 唯一去处就是挠度；
- 不做抗震构造（GB 55008-2021 表 4.4.8-2 梁端加密区），按非抗震构件算；
- 不做 T 形截面（受压区带翼缘）、不做抗扭（6.4 节）、不做疲劳（6.7 节）。

与雨篷、楼梯两个**板**模板相比，梁有三处不能照搬：
1. **h₀ 要扣箍筋**：保护层从最外层钢筋（含箍筋）外缘算起（8.2.1 条文说明），
   板没有箍筋所以没这个差别——梁漏扣 8mm 会高估承载力；
2. **纵筋用「根数×直径」表达**（5Φ20），不是板的「直径@间距」，
   所以 stair.py / canopy.py 的选筋表与选筋函数不能复用；
3. **要算配箍**：Vcs 含混凝土项与箍筋项（6.3.4-2），板只核对混凝土项。
"""

from __future__ import annotations

import math

from pydantic import BaseModel

from probatrix import Probatrix, Field, template

#: 运行本模板所需的导入名，用于界面检查依赖。Windows 便携包预装 matplotlib。
__probatrix_requires__ = ["matplotlib"]

#: 计算书里 cite() 用的规范号（2024 年局部修订后为 GB/T）
_GB = "GB/T 50010-2010"
#: 计算书正文里写的名称（含版本年号）
_GB_FULL = "《混凝土结构设计标准》GB/T 50010-2010（2024 年版）"
#: 强制性工程建设规范的规范号
_GB55 = "GB 55008-2021"


# ----------------------------------------------------------------------
# 材料常数（等级 → 常数映射）
# ----------------------------------------------------------------------
#: 混凝土等级 → (fc 抗压强度设计值, ft 抗拉强度设计值, ftk 抗拉强度标准值)
#: GB/T 50010-2010 表 4.1.4-1 / 表 4.1.4-2 / 表 4.1.3-2
CONCRETE: dict[str, tuple[float, float, float]] = {
    "C25": (11.9, 1.27, 1.78),
    "C30": (14.3, 1.43, 2.01),
    "C35": (16.7, 1.57, 2.20),
    "C40": (19.1, 1.71, 2.39),
    "C45": (21.1, 1.80, 2.51),
    "C50": (23.1, 1.89, 2.64),
    "C55": (25.3, 1.96, 2.74),
    "C60": (27.5, 2.04, 2.85),
}

#: 混凝土等级 → 立方体抗压强度标准值 fcu,k（N/mm²）
#: α1、β1、βc、εcu 由它在 C50~C80 之间线性内插
FCUK: dict[str, float] = {
    "C25": 25.0, "C30": 30.0, "C35": 35.0, "C40": 40.0,
    "C45": 45.0, "C50": 50.0, "C55": 55.0, "C60": 60.0,
}

#: 钢筋级别 → (fy 抗拉强度设计值, Es 弹性模量, νi 相对粘结特性系数)
#: 强度与模量：表 4.2.3-1 / 表 4.2.5；νi：表 7.1.2-2（光圆 0.7，带肋 1.0）
REBAR: dict[str, tuple[float, float, float]] = {
    "HPB300": (270.0, 2.10e5, 0.7),
    "HRB400": (360.0, 2.00e5, 1.0),
    "HRB500": (435.0, 2.00e5, 1.0),
}

#: 环境类别 → (wlim 最大裂缝宽度限值 mm, cmin 梁最小保护层厚度 mm)
#: 三级裂缝控制等级下钢筋混凝土构件：一类 0.30（相对湿度<60% 可放宽到 0.40），
#: 二 a 及更差 0.20 —— 表 3.4.5；保护层取「梁、柱、杆」列 —— 表 8.2.1
ENV: dict[str, tuple[float, float]] = {
    "一类": (0.30, 20.0),
    "二a类": (0.20, 25.0),
    "二b类": (0.20, 35.0),
    "三a类": (0.20, 40.0),
    "三b类": (0.20, 50.0),
}

#: 箍筋用作受剪承载力计算时抗拉强度设计值上限（表 4.2.3-1 注），N/mm²
FYV_CAP: float = 360.0

#: 构件受力特征系数 αcr（表 7.1.2-1，钢筋混凝土受弯 / 偏心受压）
ALPHA_CR: float = 1.9


def _lerp(x: float, lo: float, hi: float, a: float, b: float) -> float:
    """分段线性内插：x≤lo 取 a，x≥hi 取 b，其间按比例内插。"""
    if x <= lo:
        return a
    if x >= hi:
        return b
    return a + (x - lo) / (hi - lo) * (b - a)


def cover_required(p) -> float:
    """派生值 c：保护层厚度的规范最低要求（界面只读，不让用户手填）。

    取两条底线的较大值：
    - GB/T 50010-2010 表 8.2.1 按环境类别（梁、柱、杆列）的最低值，
      表下注 1：混凝土强度等级 C25 及以下加 5mm；
    - GB 55008-2021 第 2.0.10 条：不应小于受力钢筋公称直径，且不应小于 15mm。

    实际工程中图纸可能要求更大的保护层（耐久性、防火）；本模板按最低要求取，
    图纸另有时请据此调整钢筋位置或另写模板。
    """
    _, c_env = ENV[p.env]
    c_table = c_env + (5.0 if FCUK[p.concrete] <= 25.0 else 0.0)
    return max(c_table, float(p.d), 15.0)


# ----------------------------------------------------------------------
# 参数契约：声明即界面（label/unit/choices/group 驱动表单与批量表格列）
# ----------------------------------------------------------------------
class HLParams(BaseModel):
    """钢筋混凝土矩形梁参数。几何、内力、纵筋、箍筋逐根输入；材料与构造可整组统一。"""

    # —— 几何（每根梁各自输入）——
    b: float = Field(300, label="梁宽 b", unit="mm", gt=0, group="几何",
                     row="sec")
    h: float = Field(500, label="梁高 h", unit="mm", gt=0, group="几何",
                     row="sec")

    # —— 材料（批量时整组统一设置）——
    concrete: str = Field(
        "C30", label="混凝土等级", choices=list(CONCRETE),
        group="材料", batch_hidden=True, row="mat",
    )
    rebar: str = Field(
        "HRB400", label="纵筋级别", choices=list(REBAR),
        group="材料", batch_hidden=True, row="mat",
    )
    rebar_sv: str = Field(
        "HPB300", label="箍筋级别", choices=list(REBAR),
        group="材料", batch_hidden=True, row="mat",
    )

    # —— 内力（使用者按组合算好后填入）——
    M: float = Field(
        150.0, label="弯矩设计值 M", unit="kN·m", gt=0, group="内力",
        description="荷载基本组合的弯矩设计值",
    )
    Mq: float = Field(
        110.0, label="准永久组合弯矩 Mq", unit="kN·m", ge=0, group="内力",
        row="force",
        description="裂缝验算用（7.1.1 第 3 款：三级裂缝控制按准永久组合）",
    )
    V: float = Field(
        120.0, label="剪力设计值 V", unit="kN", gt=0, group="内力",
        row="force",
        description="取支座边缘处的剪力（6.3.2 第 1 款）；若手上是支座中心"
                    "线剪力，需先减去支座宽一半范围内的荷载",
    )

    # —— 纵筋（受拉区，实配）——
    n: int = Field(5, label="纵筋根数 n", unit="根", ge=2, group="纵筋",
                   row="bar", description="9.2.1-1：伸入支座的纵向钢筋不应少于 2 根")
    d: float = Field(20, label="纵筋直径 d", unit="mm", gt=0, group="纵筋",
                     row="bar")

    # —— 箍筋（实配）——
    dsv: float = Field(8, label="箍筋直径 dsv", unit="mm", gt=0, group="箍筋",
                       row="sv")
    n_legs: int = Field(2, label="箍筋肢数", unit="肢", ge=2, group="箍筋",
                        row="sv")
    s: float = Field(200, label="箍筋间距 s", unit="mm", gt=0, group="箍筋",
                     row="sv")

    # —— 构造与受剪系数 ——
    env: str = Field("一类", label="环境类别", choices=list(ENV),
                     group="构造", batch_hidden=True, row="env")
    c: float = Field(
        20.0, label="保护层厚度 c", unit="mm", gt=0, group="构造",
        batch_hidden=True, row="env", derived=cover_required,
        description="最外层钢筋（箍筋）外缘至混凝土表面的距离：按环境类别与"
                    "混凝土等级查表 8.2.1、并满足 2.0.10 条取最低要求，自动带出",
    )
    alpha_cv_mode: str = Field(
        "一般受弯构件", label="αcv 取法",
        choices=["一般受弯构件", "集中荷载独立梁"], group="构造", row="cv",
        description="6.3.4-2：一般受弯构件取 0.7；集中荷载对支座截面产生的"
                    "剪力占总剪力 75% 以上的独立梁取 1.75/(λ+1)",
    )
    shear_a: float = Field(
        1500, label="集中荷载至支座边缘距离 a", unit="mm", gt=0,
        group="构造", row="cv", show_if="alpha_cv_mode == '集中荷载独立梁'",
    )


# ----------------------------------------------------------------------
# 计算入口
# ----------------------------------------------------------------------
@template(
    "钢筋混凝土矩形梁计算",
    description="矩形单筋梁：正截面受弯 + 斜截面受剪 + 裂缝宽度"
                "（GB/T 50010-2010 2024年版，内力求入）",
)
def calc(p: HLParams, *, name: str = "") -> Probatrix:
    """name：批量行的「名称」列，用作计算书的项目编号；未填时显示「未命名」。"""
    beam_no = name or "未命名"

    # ---- 材料指标 ----
    fc, ft, ftk = CONCRETE[p.concrete]
    fy, Es, nu = REBAR[p.rebar]
    fy_sv, _, _ = REBAR[p.rebar_sv]
    fyv = min(fy_sv, FYV_CAP)                    # 表 4.2.3-1 注
    fcu = FCUK[p.concrete]
    alpha1 = _lerp(fcu, 50.0, 80.0, 1.00, 0.94)   # 6.2.6
    beta1 = _lerp(fcu, 50.0, 80.0, 0.80, 0.74)    # 6.2.6
    beta_c = _lerp(fcu, 50.0, 80.0, 1.00, 0.80)   # 6.3.1
    eps_cu = min(0.0033, 0.0033 - (fcu - 50.0) * 1e-5)   # 6.2.1-5 及其注
    xi_b = beta1 / (1.0 + fy / (Es * eps_cu))            # 6.2.7-1
    w_lim, _ = ENV[p.env]          # 仅取裂缝限值；保护层下限已由派生值 p.c 带出

    # ---- 截面与配筋几何 ----
    h0 = p.h - (p.c + p.dsv + p.d / 2)           # 8.2.1：保护层含箍筋
    if h0 <= 0:
        raise ValueError(
            f"截面有效高度 h0 = {h0:.1f} mm ≤ 0：请检查梁高 h={p.h:g}、保护层 "
            f"c={p.c:g}、箍筋 dsv={p.dsv:g}、纵筋 d={p.d:g} 的取值")
    As = p.n * math.pi * p.d ** 2 / 4            # 实配纵筋面积
    Asv = p.n_legs * math.pi * p.dsv ** 2 / 4    # 同一截面内箍筋各肢面积

    # ---- 最小配筋率（8.5.1：0.20% 与 45ft/fy 取大）----
    rho_min = max(0.20, 45.0 * ft / fy)          # %
    As_min = rho_min / 100.0 * p.b * p.h

    # ---- 正截面：需求配筋 ----
    a_s = p.M * 1e6 / (alpha1 * fc * p.b * h0 ** 2)
    if a_s >= 0.5:
        # αs = 0.5 对应 ξ = 1（受压区高度等于 h0），再大则 1-2αs 为负，
        # 等效矩形应力图已无法表达，属于截面根本不够——只能报错，不能出结论。
        raise ValueError(
            f"αs = {a_s:.4f} ≥ 0.5（对应 ξ ≥ 1，受压区高度已不小于 h0），"
            f"单筋矩形截面无法承受该弯矩：请增大梁截面（b 或 h）"
            f"或提高混凝土等级（当前 {p.concrete}）")
    xi_req = 1.0 - math.sqrt(1.0 - 2.0 * a_s)
    gamma_s = 1.0 - 0.5 * xi_req
    As_req = p.M * 1e6 / (fy * gamma_s * h0)

    # ---- 正截面：实配承载力 ----
    x_real = fy * As / (alpha1 * fc * p.b)       # 实配对应的受压区高度
    x_cap = xi_b * h0                             # 界限受压区高度
    x_use = min(x_real, x_cap)                    # 6.2.13：超配部分不计入
    Mu = alpha1 * fc * p.b * x_use * (h0 - x_use / 2) / 1e6

    # ---- 构造要求的下限值（第七节核对用，此处统一算好）----
    # 纵筋直径（9.2.1-2）
    d_min = 10.0 if p.h >= 300 else 8.0
    # 纵筋水平净距（9.2.1-3：下部钢筋 ≥ 25mm 和 d）
    sn = (p.b - 2 * (p.c + p.dsv) - p.n * p.d) / (p.n - 1)
    sn_min = max(25.0, p.d)
    # 箍筋直径（9.2.9-2）
    dsv_min = 8.0 if p.h > 800 else 6.0

    # ---- 斜截面：截面限制（6.3.1）----
    hw_ratio = h0 / p.b                           # 矩形截面 hw = h0
    if hw_ratio <= 4.0:
        k_v = 0.25
    elif hw_ratio >= 6.0:
        k_v = 0.20
    else:
        k_v = 0.25 - (hw_ratio - 4.0) / 2.0 * 0.05
    V_lim = k_v * beta_c * fc * p.b * h0 / 1e3

    # ---- 斜截面：混凝土 + 箍筋受剪承载力（6.3.4-2）----
    if p.alpha_cv_mode == "集中荷载独立梁":
        lam = min(max(p.shear_a / h0, 1.5), 3.0)  # 6.3.4-2 剪跨比范围
        alpha_cv = 1.75 / (lam + 1.0)
    else:
        lam = None
        alpha_cv = 0.7
    V_c = alpha_cv * ft * p.b * h0 / 1e3          # 混凝土项
    V_s = fyv * (Asv / p.s) * h0 / 1e3            # 箍筋项
    V_cs = V_c + V_s
    V_07 = 0.7 * ft * p.b * h0 / 1e3              # 6.3.7 / 表 9.2.9 的判别值
    rho_sv = Asv / (p.b * p.s)
    rho_sv_min = 0.24 * ft / fyv

    # ---- 裂缝宽度（7.1.2 / 7.1.4-3）----
    deq = p.d / nu                                # 单一钢筋的等效直径
    cs = min(max(p.c + p.dsv, 20.0), 65.0)        # 箍筋在纵筋外侧，故含 dsv
    A_te = 0.5 * p.b * p.h                        # 矩形受弯构件有效受拉面积
    if p.Mq > 0:
        sigma_sq = p.Mq * 1e6 / (0.87 * h0 * As)
        rho_te_raw = As / A_te
        rho_te = max(rho_te_raw, 0.01)
        psi = min(max(1.1 - 0.65 * ftk / (rho_te * sigma_sq), 0.2), 1.0)
        w_max = (ALPHA_CR * psi * sigma_sq / Es
                 * (1.9 * cs + 0.08 * deq / rho_te))
    else:                                         # Mq = 0：不开裂，裂缝宽度为 0
        sigma_sq = rho_te_raw = 0.0
        rho_te, psi, w_max = 0.01, 0.0, 0.0

    # ---- 批量结果列 ----
    b = Probatrix(title=f"钢筋混凝土梁计算书 · {beam_no}")
    b.metric("实配纵筋", f"{p.n}Φ{p.d:g}")
    b.metric("实配配箍", f"Φ{p.dsv:g}@{p.s:g}（{p.n_legs} 肢）")
    b.metric("Mu", f"{Mu:.1f} kN·m")
    b.metric("Vcs", f"{V_cs:.1f} kN")
    b.metric("wmax", f"{w_max:.3f} mm")

    # ==================================================================
    b.h2("一、编号")
    b.table(["项目", "内容"], [
        ["梁编号", beam_no],
        ["构件类型", f"钢筋混凝土矩形梁 {p.b:g}×{p.h:g}（单筋，一般受弯）"],
        ["计算依据", _GB_FULL],
        ["验算范围", "正截面受弯、斜截面受剪、裂缝宽度；不含挠度与抗震构造"],
    ])

    b.h2("二、计算说明")
    b.p("本计算书按使用者提供的**内力设计值**验算，不含荷载统计、内力分析与"
        "荷载组合。输入的三个内力：")
    b.table(["符号", "含义", "所用组合", "用于"], [
        ["M", "弯矩设计值", "基本组合", "正截面受弯承载力（第四章）"],
        ["Mq", "准永久组合弯矩", "准永久组合", "裂缝宽度（第六章）"],
        ["V", "剪力设计值", "基本组合", "斜截面受剪承载力（第五章）"],
    ])
    b.p("剪力 V 应取**支座边缘处**的数值（6.3.2 第 1 款）。若手上的数值来自"
        "支座中心线，需先减去支座宽一半范围内的荷载再填入。")
    b.p("**未做的验算，请注意自行补充**：① 挠度（7.2 节）——本模板不输入跨度"
        "与 Mk，故不验算挠度；② 抗震构造（GB 55008-2021 表 4.4.8-2 梁端箍筋"
        "加密区）——按非抗震构件处理。")
    b.image_bytes(_section_fig(p.b, p.h, p.c, p.dsv, p.n, p.d),
                  caption="梁截面配筋简图")

    # ==================================================================
    b.h2("三、计算条件")
    b.h3("1. 参数")
    acv_txt = (f"集中荷载独立梁（λ={lam:.3f}）" if lam is not None
               else "一般受弯构件")
    b.table(["参数", "取值", "参数", "取值"], [
        ["梁宽 b", f"{p.b:g} mm", "混凝土等级", p.concrete],
        ["梁高 h", f"{p.h:g} mm", "纵筋级别", p.rebar],
        ["保护层厚度 c", f"{p.c:g} mm", "箍筋级别", p.rebar_sv],
        ["环境类别", p.env, "弯矩设计值 M", f"{p.M:g} kN·m"],
        ["纵筋", f"{p.n}Φ{p.d:g}", "准永久弯矩 Mq", f"{p.Mq:g} kN·m"],
        ["箍筋", f"Φ{p.dsv:g}@{p.s:g}（{p.n_legs} 肢）", "剪力设计值 V",
         f"{p.V:g} kN"],
        ["αcv 取法", acv_txt, "梁截面尺寸", f"{p.b:g}×{p.h:g} mm"],
    ])

    b.h3("2. 材料指标")
    b.table(["指标", "数值", "依据"], [
        ["fc（混凝土轴心抗压强度设计值）", f"{fc:g} N/mm²", "表 4.1.4-1"],
        ["ft（混凝土轴心抗拉强度设计值）", f"{ft:g} N/mm²", "表 4.1.4-2"],
        ["ftk（混凝土轴心抗拉强度标准值）", f"{ftk:g} N/mm²", "表 4.1.3-2"],
        ["fy（纵筋抗拉强度设计值）", f"{fy:g} N/mm²", "表 4.2.3-1"],
        ["fyv（箍筋抗拉强度设计值）", f"{fyv:g} N/mm²",
         "表 4.2.3-1（受剪计算大于 360 取 360）"],
        ["Es（钢筋弹性模量）", f"{Es:.0f} N/mm²", "表 4.2.5"],
        ["α1（受压区等效矩形应力图系数）", f"{alpha1:g}", "6.2.6"],
        ["β1（受压区高度折减系数）", f"{beta1:g}", "6.2.6"],
        ["βc（混凝土强度影响系数）", f"{beta_c:g}", "6.3.1"],
        ["εcu（混凝土极限压应变）", f"{eps_cu:g}", "6.2.1-5"],
        ["νi（纵筋相对粘结特性系数）", f"{nu:g}", "表 7.1.2-2"],
    ])

    b.h3("3. 截面有效高度")
    b.p("保护层厚度按**最外层钢筋**（梁的箍筋）外缘计（8.2.1 条文说明），"
        "故计算 h0 时须扣除箍筋直径：")
    b.derive(
        r"h_0",
        r"h - \left(c + d_{sv} + \dfrac{d}{2}\right)",
        rf"{p.h:g} - \left({p.c:g} + {p.dsv:g} + \dfrac{{{p.d:g}}}{{2}}\right)"
        rf" = {h0:.1f}\ \mathrm{{mm}}",
        cite=(_GB, "8.2.1"),
    )

    b.h3("4. 强制性工程建设规范的底线")
    b.p(f"《混凝土结构通用规范》{_GB55} 是强制性工程建设规范，其要求优先于"
        f"设计标准的推荐值。与梁有关的三条底线：")
    b.p(f"- 第 2.0.2 条：钢筋混凝土结构构件的混凝土强度等级**不应低于 C25**；"
        f"采用 500MPa 及以上等级钢筋时**不应低于 C30**。")
    b.p(f"- 第 2.0.10 条：保护层厚度不应小于普通钢筋的公称直径，"
        f"且不应小于 15mm。")
    b.p(f"- 第 4.4.6 条：受弯构件一侧受拉钢筋的最小配筋率与 {_GB} 表 8.5.1 "
        f"一致，取 0.20% 和 45ft/fy 中的较大值。")
    # 「500MPa 级钢筋」指屈服强度标准值 500 的牌号（HRB500/HRBF500），
    # 不是设计值 435 —— 判断必须看牌号，不能看 fy。
    if p.rebar.startswith("HRB500") or p.rebar.startswith("HRBF500"):
        b.check("混凝土强度等级下限（500MPa 级钢筋）", value=fcu, limit=30.0,
                op="ge", unit="MPa", expr=r"f_{cu,k} \ge 30",
                cite=(_GB55, "2.0.2"))
    else:
        b.p(f"本设计采用 {p.rebar} 钢筋，不触发 500MPa 级的 C30 要求；"
            f"混凝土等级 {p.concrete} 已满足不低于 C25 的底线。")

    b.h3("5. 相对界限受压区高度与最小配筋率")
    b.derive(
        r"\xi_b",
        r"\dfrac{\beta_1}{1 + \dfrac{f_y}{E_s \varepsilon_{cu}}}",
        rf"\dfrac{{{beta1:g}}}{{1 + \dfrac{{{fy:g}}}{{{Es:.0f} \times "
        rf"{eps_cu:g}}}}} = {xi_b:.4f}",
        cite=(_GB, "6.2.7-1"),
    )
    _min_left = r"\max\left\{"
    _min_right = r"\right\}"
    b.derive(
        r"\rho_{\min}",
        rf"{_min_left}0.20\%,\ \dfrac{{45 f_t}}{{f_y}}{_min_right}",
        rf"{_min_left}0.20\%,\ \dfrac{{45 \times {ft:g}}}{{{fy:g}}}{_min_right}"
        rf" = {rho_min:.3f}\%",
        cite=(_GB, "8.5.1"),
    )
    b.p(f"最小配筋面积：$A_{{s,\\min}} = \\rho_{{\\min}} b h = {rho_min:.3f}\\% "
        f"\\times {p.b:g} \\times {p.h:g} = {As_min:.1f}\\ \\mathrm{{mm^2}}$。")

    # ==================================================================
    b.h2("四、正截面受弯承载力")
    b.h3("1. 按弯矩设计值求所需纵筋")
    b.derive(
        r"\alpha_s",
        r"\dfrac{M}{\alpha_1 f_c b h_0^2}",
        rf"\dfrac{{{p.M:g} \times 10^6}}{{{alpha1:g} \times {fc:g} \times "
        rf"{p.b:g} \times {h0:.1f}^2}} = {a_s:.4f}",
        cite=(_GB, "6.2.10-1"),
    )
    b.derive(
        r"\xi",
        r"1 - \sqrt{1 - 2\alpha_s}",
        rf"1 - \sqrt{{1 - 2 \times {a_s:.4f}}} = {xi_req:.4f}",
    )
    b.check("相对受压区高度（需求）", value=xi_req, limit=xi_b,
            expr=r"\xi \le \xi_b",
            cite=(_GB, "6.2.10-3"))
    b.derive(
        r"\gamma_s",
        r"1 - 0.5\xi",
        rf"1 - 0.5 \times {xi_req:.4f} = {gamma_s:.4f}",
    )
    b.derive(
        r"A_{s,\mathrm{req}}",
        r"\dfrac{M}{f_y \gamma_s h_0}",
        rf"\dfrac{{{p.M:g} \times 10^6}}{{{fy:g} \times {gamma_s:.4f} \times "
        rf"{h0:.1f}}} = {As_req:.1f}\ \mathrm{{mm^2}}",
        cite=(_GB, "6.2.10-2"),
    )
    if xi_req > xi_b:
        b.p(f"**截面不满足**：$\\xi = {xi_req:.4f} > \\xi_b = {xi_b:.4f}$，"
            f"所需的受压区高度已超过界限值，单筋矩形截面承受不了该弯矩——"
            f"继续增加纵筋没有意义（受拉钢筋达不到 $f_y$，属脆性破坏）。"
            f"应增大梁截面（尤其梁高 h）、提高混凝土等级，或改为双筋截面。"
            f"上面的 $A_{{s,\\mathrm{{req}}}}$ 仅作参考，不可直接采用。")

    b.h3("2. 实配纵筋与受弯承载力")
    b.derive(
        r"A_s",
        r"n \cdot \dfrac{\pi d^2}{4}",
        rf"{p.n} \times \dfrac{{\pi \times {p.d:g}^2}}{{4}}"
        rf" = {As:.1f}\ \mathrm{{mm^2}}",
    )
    if xi_req <= xi_b:
        b.p(f"实配 $A_s = {As:.1f}\\ \\mathrm{{mm^2}}$，"
            f"需求 $A_{{s,\\mathrm{{req}}}} = {As_req:.1f}\\ \\mathrm{{mm^2}}$，"
            + (f"富余 {(As / As_req - 1) * 100:.1f}%。" if As >= As_req
               else f"**尚缺 {As_req - As:.1f}\\ \\mathrm{{mm^2}}$"
                    f"（{As:.1f} / {As_req:.1f} = {(As / As_req) * 100:.1f}%）**。"))
    b.check("最小配筋面积", value=As, limit=As_min, op="ge", unit="mm²",
            expr=r"A_s \ge \rho_{\min} b h",
            cite=(_GB, "8.5.1"))
    if x_real > x_cap:
        b.p(f"实配钢筋全量代入得 $x = {x_real:.1f}\\ \\mathrm{{mm}}$，超过界限值 "
            f"$\\xi_b h_0 = {x_cap:.1f}\\ \\mathrm{{mm}}$。这与上一节「相对受压区"
            f"高度（需求）」的结论要分开看：那条判的是**给定弯矩**能否由单筋"
            f"截面承担，这条判的是**给出的钢筋**是否落在规范公式适用范围内。")
        b.p("按 6.2.13 条，实配钢筋多于受弯所需时，受压区高度可只计入受弯所需"
            "的钢筋，故下面按界限受压区高度计算 $M_u$。由于受拉钢筋此时达不到 "
            "$f_y$，实际承载力高于此值，取界限值是偏安全的一侧。")
        b.derive(
            r"x",
            r"\xi_b h_0",
            rf"{xi_b:.4f} \times {h0:.1f} = {x_cap:.1f}\ \mathrm{{mm}}",
            cite=(_GB, "6.2.10-3"),
        )
        if xi_req > xi_b:
            b.p(f"**但本截面属真正的超筋**：上一节 $\\xi_{{\\mathrm{{req}}}} = "
                f"{xi_req:.4f} > \\xi_b = {xi_b:.4f}$，弯矩本身已超出该截面的"
                f"单筋承载力，按界限值算出的 $M_u$ 不代表可以这样配筋。"
                f"必须加大截面、提高混凝土等级或改用双筋截面。")
    else:
        b.derive(
            r"x",
            r"\dfrac{f_y A_s}{\alpha_1 f_c b}",
            rf"\dfrac{{{fy:g} \times {As:.1f}}}{{{alpha1:g} \times {fc:g} \times "
            rf"{p.b:g}}} = {x_real:.1f}\ \mathrm{{mm}}",
            cite=(_GB, "6.2.10-2"),
        )
    b.check("实配受压区高度", value=x_real, limit=x_cap, unit="mm",
            expr=r"x \le \xi_b h_0",
            cite=(_GB, "6.2.10-3"))
    b.derive(
        r"M_u",
        r"\alpha_1 f_c b x \left(h_0 - \dfrac{x}{2}\right)",
        rf"{alpha1:g} \times {fc:g} \times {p.b:g} \times {x_use:.1f} \times "
        rf"\left({h0:.1f} - \dfrac{{{x_use:.1f}}}{{2}}\right)",
        rf"{Mu * 1e6:.0f}\ \mathrm{{N\cdot mm}} = {Mu:.2f}\ \mathrm{{kN\cdot m}}",
        cite=(_GB, "6.2.10-1"),
    )
    b.check("受弯承载力", value=p.M, limit=Mu, unit="kN·m",
            expr=r"M \le M_u",
            cite=(_GB, "6.2.10-1"))

    # ==================================================================
    b.h2("五、斜截面受剪承载力")
    b.h3("1. 截面尺寸限制条件")
    b.p("矩形截面的腹板高度取有效高度，故 $h_w/b = h_0/b$。按 6.3.1 条，"
        "$h_w/b \\le 4$ 时取系数 0.25，$\\ge 6$ 时取 0.20，其间线性内插"
        "（混凝土影响系数 $\\beta_c = " + f"{beta_c:g}$）。")
    b.derive(
        r"\dfrac{h_w}{b}",
        r"\dfrac{h_0}{b}",
        rf"\dfrac{{{h0:.1f}}}{{{p.b:g}}} = {hw_ratio:.3f}",
    )
    b.p(f"本截面 $h_w/b = {hw_ratio:.3f}$，系数取 $\\lambda_v = {k_v:.4f}$。")
    b.derive(
        r"V",
        r"\lambda_v \beta_c f_c b h_0",
        rf"{k_v:.4f} \times {beta_c:g} \times {fc:g} \times {p.b:g} \times "
        rf"{h0:.1f} = {V_lim * 1e3:.0f}\ \mathrm{{N}}"
        rf" = {V_lim:.2f}\ \mathrm{{kN}}",
        cite=(_GB, "6.3.1"),
    )
    b.check("受剪截面限制", value=p.V, limit=V_lim, unit="kN",
            expr=r"V \le \lambda_v \beta_c f_c b h_0",
            cite=(_GB, "6.3.1"))

    b.h3("2. 混凝土与箍筋的受剪承载力")
    if lam is not None:
        b.p(f"按集中荷载独立梁取 $\\lambda = a/h_0 = {p.shear_a:g}/"
            f"{h0:.1f} = {p.shear_a / h0:.4f}$，限值区间 $[1.5, 3.0]$，"
            f"取 $\\lambda = {lam:.4f}$。")
        b.derive(
            r"\alpha_{cv}",
            r"\dfrac{1.75}{\lambda + 1}",
            rf"\dfrac{{1.75}}{{{lam:.4f} + 1}} = {alpha_cv:.4f}",
            cite=(_GB, "6.3.4-2"),
        )
    else:
        b.p("一般受弯构件，取 $\\alpha_{cv} = 0.7$（6.3.4-2）。")
    b.derive(
        r"A_{sv}",
        r"n A_{sv1} = n \cdot \dfrac{\pi d_{sv}^2}{4}",
        rf"{p.n_legs} \times \dfrac{{\pi \times {p.dsv:g}^2}}{{4}}"
        rf" = {Asv:.1f}\ \mathrm{{mm^2}}",
    )
    b.derive(
        r"V_{cs}",
        r"\alpha_{cv} f_t b h_0 + f_{yv} \dfrac{A_{sv}}{s} h_0",
        rf"{alpha_cv:.4f} \times {ft:g} \times {p.b:g} \times {h0:.1f}"
        rf" + {fyv:g} \times \dfrac{{{Asv:.1f}}}{{{p.s:g}}} \times {h0:.1f}",
        rf"{V_c * 1e3:.0f} + {V_s * 1e3:.0f}\ \mathrm{{N}}"
        rf"= {V_c:.2f} + {V_s:.2f} = {V_cs:.2f}\ \mathrm{{kN}}",
        cite=(_GB, "6.3.4-2"),
    )
    if p.V <= V_c:
        b.p(f"$V = {p.V:g}\\ \\mathrm{{kN}} \\le \\alpha_{{cv}} f_t b h_0 = "
            f"{V_c:.2f}\\ \\mathrm{{kN}}$，按 6.3.7 条可不进行斜截面受剪承载力"
            f"计算，箍筋按构造要求配置（见第七节）。")
    b.check("斜截面受剪承载力", value=p.V, limit=V_cs, unit="kN",
            expr=r"V \le V_{cs}",
            cite=(_GB, "6.3.4-2"))

    b.h3("3. 箍筋配筋率")
    b.p(f"判别值 $0.7 f_t b h_0 = {V_07:.2f}\\ \\mathrm{{kN}}$，"
        f"剪力设计值 $V = {p.V:g}\\ \\mathrm{{kN}}$，"
        + ("$V > 0.7 f_t b h_0$，需满足最小配箍率要求（9.2.9 第 3 款）。"
           if p.V > V_07 else
           "$V \\le 0.7 f_t b h_0$，9.2.9 第 3 款的最小配箍率不作要求。"))
    b.derive(
        r"\rho_{sv}",
        r"\dfrac{A_{sv}}{b s}",
        rf"\dfrac{{{Asv:.1f}}}{{{p.b:g} \times {p.s:g}}} = {rho_sv:.6f}",
        cite=(_GB, "9.2.9"),
    )
    if p.V > V_07:
        b.derive(
            r"\rho_{sv,\min}",
            r"0.24 \dfrac{f_t}{f_{yv}}",
            rf"0.24 \times \dfrac{{{ft:g}}}{{{fyv:g}}} = {rho_sv_min:.6f}",
            cite=(_GB, "9.2.9"),
        )
        b.check("最小配箍率", value=rho_sv, limit=rho_sv_min, op="ge",
                expr=r"\rho_{sv} \ge \rho_{sv,\min}",
                cite=(_GB, "9.2.9"))

    # ==================================================================
    b.h2("六、裂缝宽度验算")
    b.p("按荷载准永久组合并考虑长期作用影响计算（7.1.1 第 3 款）。"
        f"限值 $w_{{\\lim}} = {w_lim:.2f}\\ \\mathrm{{mm}}$"
        f"（表 3.4.5，{p.env}环境、三级裂缝控制等级）。")
    if p.env == "一类":
        b.p("表 3.4.5 注 1：一类环境下年平均相对湿度小于 60% 的受弯构件，"
            "限值可放宽到 0.40 mm。本模板按一般情形取 0.30 mm；若适用该注，"
            "请自行按 0.40 mm 复核。")
    if p.Mq > 0:
        b.derive(
            r"\sigma_{sq}",
            r"\dfrac{M_q}{0.87 h_0 A_s}",
            rf"\dfrac{{{p.Mq:g} \times 10^6}}{{0.87 \times {h0:.1f} \times "
            rf"{As:.1f}}} = {sigma_sq:.2f}\ \mathrm{{N/mm^2}}",
            cite=(_GB, "7.1.4-3"),
        )
    else:
        b.p("准永久组合弯矩 $M_q = 0$，截面不开裂，裂缝宽度为 0。")
    b.derive(
        r"\rho_{te}",
        r"\dfrac{A_s}{0.5 b h}",
        rf"\dfrac{{{As:.1f}}}{{0.5 \times {p.b:g} \times {p.h:g}}}"
        rf" = {rho_te_raw:.4f}",
        cite=(_GB, "7.1.2-4"),
    )
    if p.Mq > 0 and rho_te_raw < 0.01:
        b.p(f"$\\rho_{{te}} = {rho_te_raw:.4f} < 0.01$，按 7.1.2 条取 "
            f"$\\rho_{{te}} = 0.01$ 计算。")
    b.p(f"等效直径 $d_{{eq}} = d/\\nu_i = {p.d:g}/{nu:g} = {deq:g}\\ "
        f"\\mathrm{{mm}}$；最外层纵筋外缘至受拉边距离 "
        f"$c_s = c + d_{{sv}} = {p.c + p.dsv:g}\\ \\mathrm{{mm}}$，"
        f"按 20~65mm 取 $c_s = {cs:g}\\ \\mathrm{{mm}}$。")
    if p.Mq > 0:
        b.derive(
            r"\psi",
            r"1.1 - 0.65 \dfrac{f_{tk}}{\rho_{te}\sigma_{sq}}",
            rf"1.1 - 0.65 \times \dfrac{{{ftk:g}}}{{{rho_te:.4f} \times "
            rf"{sigma_sq:.2f}}} = {psi:.4f}",
            cite=(_GB, "7.1.2-2"),
        )
        b.p("$\\psi$ 取值区间为 $[0.2,\\ 1.0]$，超出时按边界取值。")
        b.derive(
            r"w_{\max}",
            r"\alpha_{cr} \psi \dfrac{\sigma_{sq}}{E_s} \left(1.9 c_s"
            r" + 0.08 \dfrac{d_{eq}}{\rho_{te}}\right)",
            rf"1.9 \times {psi:.4f} \times \dfrac{{{sigma_sq:.2f}}}{{{Es:.0f}}}"
            rf" \times \left(1.9 \times {cs:g} + 0.08 \times "
            rf"\dfrac{{{deq:g}}}{{{rho_te:.4f}}}\right)",
            rf"{w_max:.4f}\ \mathrm{{mm}}",
            cite=(_GB, "7.1.2-1"),
        )
    b.check("最大裂缝宽度", value=w_max, limit=w_lim, unit="mm",
            expr=r"w_{\max} \le w_{\lim}",
            cite=(_GB, "7.1.2-1"))

    # ==================================================================
    b.h2("七、构造要求核对")
    # 箍筋最大间距（表 9.2.9，按 V 与 0.7ft·b·h0 的关系分档）
    over = p.V > V_07
    if p.h <= 300:
        s_max = 150.0 if over else 200.0
    elif p.h <= 500:
        s_max = 200.0 if over else 300.0
    elif p.h <= 800:
        s_max = 250.0 if over else 350.0
    else:
        s_max = 300.0 if over else 400.0

    b.p("构造要求不是承载力问题，但它决定配筋在截面里放不放得下、箍筋能不能"
        "形成骨架，因此单列一节核对。**用「不应」措辞的条文是强制要求，"
        "逐项写入验算结论（不满足时批量表格同样标红）；用「宜」措辞的是"
        "推荐值，只列表供核对，不参与判定。**保护层是唯一例外：它由本模板"
        "按规范自动取值，使用者无法调小，因此只写算式、不做判定。")

    # —— 强制性构造要求（条文用「不应」）：走 check，进汇总表与批量状态 ——
    b.h3("1. 强制性构造要求")
    # 保护层不占 check：它按环境类别与混凝土等级由模板自动取值，用户无法调小，
    # 因此恒满足 8.2.1 与 2.0.10 的底线 —— 一条永远显示「满足」的判定会稀释
    # 其他验算项的醒目程度，改为只写算式。
    b.p(rf"保护层按表 8.2.1（{p.env} 环境、{p.concrete}）与 2.0.10 条自动取 "
        rf"$c = {p.c:g}\ \mathrm{{mm}} \ge c_{{\min}} = "
        rf"{cover_required(p):g}\ \mathrm{{mm}}$。")
    b.check("纵筋直径", value=p.d, limit=d_min, op="ge", unit="mm",
            expr=r"d \ge d_{\min}", cite=(_GB, "9.2.1-2"))
    b.derive(
        r"s_n",
        r"\dfrac{b - 2(c + d_{sv}) - n d}{n - 1}",
        rf"\dfrac{{{p.b:g} - 2 \times ({p.c:g} + {p.dsv:g}) - {p.n} \times "
        rf"{p.d:g}}}{{{p.n} - 1}} = {sn:.1f}\ \mathrm{{mm}}",
        cite=(_GB, "9.2.1-3"),
    )
    b.p("9.2.1 条第 3 款规定梁下部钢筋水平方向净间距**不应**小于 25mm 和 d；"
        "本模板按单排布置计算净距。")
    b.check("纵筋水平净距", value=sn, limit=sn_min, op="ge", unit="mm",
            expr=r"s_n \ge \max(25,\ d)", cite=(_GB, "9.2.1-3"))
    if sn < sn_min:
        b.p("净距不足的处理：减小纵筋直径、改用两排布置，或加大梁宽。"
            "两排布置时第二排的净距要求更严（上层中距加倍），请另行核对。")

    # —— 推荐性构造要求（条文用「宜」）：列表核对，不参与判定 ——
    b.h3("2. 推荐性构造要求")
    b.p("以下条文的规范措辞是「宜」或「不宜」，属推荐值，不计入验算结论。"
        "工程实践中通常按表取值，不满足时请复核是否另有依据。")
    b.table(["核对项", "本设计取值", "规范推荐值", "依据"], [
        ["箍筋直径 dsv", f"{p.dsv:g} mm", f"不宜小于 {dsv_min:g} mm",
         "9.2.9-2"],
        ["箍筋间距 s", f"{p.s:g} mm", f"宜不大于 {s_max:g} mm",
         "表 9.2.9"],
    ])
    b.p(f"箍筋肢数取 {p.n_legs} 肢。本模板按单筋截面计算（不配计算需要的纵向"
        f"受压钢筋），故 9.2.9 第 4 款关于复合箍筋的条件不适用；若实际配有"
        f"受压钢筋，肢数与形式须另行按该款确定。")
    if p.h < 150:
        b.p("梁高小于 150mm，按 9.2.9 第 1 款可不设箍筋，上表箍筋各项仅作参考。")

    return b


# ----------------------------------------------------------------------
# 截面配筋简图（matplotlib：矩形截面 + 箍筋 + 底部纵筋 + 净距标注）
# ----------------------------------------------------------------------
def _section_fig(b_: float, h_: float, c: float, dsv: float,
                 n_bar: int, d_bar: float) -> bytes:
    """生成梁截面配筋简图 PNG（全部尺寸单位为 mm）。"""
    import io
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle, Rectangle

    old_font = matplotlib.rcParams["font.sans-serif"]
    old_uminus = matplotlib.rcParams["axes.unicode_minus"]
    try:
        matplotlib.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
        matplotlib.rcParams["axes.unicode_minus"] = False

        # 画布尺寸固定：set_aspect("equal") 保证截面按真实比例，
        # bbox_inches="tight" 裁掉多余空白，因此不必按 b/h 调 figsize。
        fig, ax = plt.subplots(figsize=(5.6, 6.4))
        # 混凝土截面
        ax.add_patch(Rectangle((0, 0), b_, h_, facecolor="#eef3f8",
                               edgecolor="black", lw=1.4))
        # 箍筋：外缘距混凝土表面 c
        ax.add_patch(Rectangle((c, c), b_ - 2 * c, h_ - 2 * c,
                               facecolor="none", edgecolor="#b5483a", lw=1.4))
        # 底部纵筋：净距均分
        gap = (b_ - 2 * (c + dsv) - n_bar * d_bar) / (n_bar - 1) if n_bar > 1 else 0.0
        y_bar = c + dsv + d_bar / 2
        xs = [c + dsv + d_bar / 2 + i * (d_bar + gap) for i in range(n_bar)]
        for x in xs:
            ax.add_patch(Circle((x, y_bar), d_bar / 2, facecolor="#3a6ea5",
                                edgecolor="black", lw=0.8, zorder=5))
        # 架立筋（构造，示意）
        for x in (c + dsv + d_bar / 2, b_ - c - dsv - d_bar / 2):
            ax.add_patch(Circle((x, h_ - y_bar), d_bar / 2,
                                facecolor="white", edgecolor="#888888",
                                lw=1.0, linestyle="--", zorder=5))

        # ---- 尺寸标注 ----
        off = max(b_, h_) * 0.09
        ax.annotate("", xy=(0, -off), xytext=(b_, -off),
                    arrowprops=dict(arrowstyle="<->", color="black", lw=0.9))
        ax.text(b_ / 2, -off * 1.45, f"b = {b_:g}", ha="center", fontsize=9)
        ax.annotate("", xy=(-off, 0), xytext=(-off, h_),
                    arrowprops=dict(arrowstyle="<->", color="black", lw=0.9))
        ax.text(-off * 1.15, h_ / 2, f"h = {h_:g}", va="center", ha="right",
                rotation=90, fontsize=9)
        # 净距
        if n_bar > 1:
            x1, x2 = xs[0] + d_bar / 2, xs[1] - d_bar / 2
            y_m = y_bar - d_bar / 2 - off * 0.55
            ax.annotate("", xy=(x1, y_m), xytext=(x2, y_m),
                        arrowprops=dict(arrowstyle="<->", color="#2f7d32",
                                        lw=0.9))
            ax.text((x1 + x2) / 2, y_m - off * 0.42, f"净距 {gap:.0f}",
                    ha="center", fontsize=8, color="#2f7d32")
        # 引出标注
        ax.text(b_ * 0.5, h_ + off * 0.35,
                f"{n_bar}Φ{d_bar:g}　箍筋Φ{dsv:g}　保护层 c={c:g}",
                ha="center", fontsize=9)
        ax.text(b_ + off * 0.25, y_bar, "受拉纵筋", va="center", fontsize=8,
                color="#3a6ea5")
        ax.text(b_ + off * 0.25, h_ - y_bar, "架立筋（构造）", va="center",
                fontsize=8, color="#888888")

        ax.set_aspect("equal")
        ax.axis("off")
        ax.set_xlim(-off * 2.0, b_ + off * 2.2)
        ax.set_ylim(-off * 2.4, h_ + off * 1.1)
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=160, bbox_inches="tight")
        plt.close(fig)
        return buf.getvalue()
    finally:
        matplotlib.rcParams["font.sans-serif"] = old_font
        matplotlib.rcParams["axes.unicode_minus"] = old_uminus
