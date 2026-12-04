"""示例模板：开口预应力混凝土管桩（含空心方桩）单桩竖向承载力特征值估算。

依据 JGJ 94-2008 第 5.3.8 条（敞口预应力混凝土空心桩）：

    Q_uk = Q_sk + Q_pk = u·Σq_sik·l_i + q_pk·(A_j + λ_p·A_p1)
    λ_p = 0.16·h_b/d   (h_b/d < 5)   |   0.8   (h_b/d ≥ 5)

本模板按**承载力特征值口径**计算（地勘报告通常给的是特征值 q_sia、q_pa，
不是极限标准值 q_sik、q_pk），即上式直接取特征值，结果就是：

    R_a = u·Σq_sia·l_i + q_pa·(A_j + λ_p·A_p1)

这与「先按极限标准值算 Q_uk、再 Ra = Q_uk/K（K=2）」在数值上完全等价
（特征值 = 极限值/2），因此**土塞效应系数 λ_p 必须保留**——它表征桩端
闭塞程度对端阻的发挥比例，与口径换算无关。实测校核：两者差 0.000000 kN。

两个要点（都是规范原文，不是本模板的取舍）：
1. 表 5.3.5-1 注 1：尚未完成自重固结的填土和以生活垃圾为主的杂填土不计
   侧阻力——所以填土层把 q_sia 填 0 即可，模板不替你判断土性；
2. 敞口桩端阻是「管壁净面积 + 折减后的敞口面积」，不是外径全截面。按全截面
   算（部分地方标准的做法）会偏高；只按净面积算会偏低。

用户输入的是外径 d 与开孔内径 d1（JGJ 94 公式里的两个几何量），壁厚 t 由
它们派生显示，避免「外径/内径/壁厚」三个数互相矛盾。
"""

from __future__ import annotations

import math

from pydantic import BaseModel, ConfigDict, model_validator

from probatrix import Field, Probatrix, template

#: 桩端土塞效应系数上限（h_b/d ≥ 5 时闭塞完全）
_LAMBDA_P_MAX = 0.8


def _wall_thickness(p) -> float:
    """派生值 t：壁厚 = (外径 − 内径)/2，单位 mm。仅用于核对，不参与公式。"""
    return (p.d - p.d1) / 2.0


def _is_square(p) -> bool:
    """空心方桩？圆形管桩与空心方桩的 Aj、u 取法不同（5.3.8 条）。"""
    return p.shape == "空心方桩"


def _net_area(p) -> float:
    """派生值 Aj：桩端净面积，单位 m²。

    圆形管桩 Aj = π(d²−d1²)/4；空心方桩 Aj = b² − πd1²/4（5.3.8 条原文）。
    注意方桩的敞口是内切圆，不是方形——所以第二项同样带 π/4。
    """
    outer = p.d / 1000.0
    d1 = p.d1 / 1000.0
    if _is_square(p):
        return outer * outer - math.pi / 4.0 * d1 * d1
    return math.pi / 4.0 * (outer * outer - d1 * d1)


def _open_area(p) -> float:
    """派生值 Ap1：桩端敞口面积，单位 m²。圆形与空心方桩同为 πd1²/4。"""
    d1 = p.d1 / 1000.0
    return math.pi / 4.0 * d1 * d1


def _perimeter(p) -> float:
    """派生值 u：桩身外周长，单位 m。圆管 πd，方桩 4b。"""
    outer = p.d / 1000.0
    return 4.0 * outer if _is_square(p) else math.pi * outer


class SoilLayer(BaseModel):
    """一个土层：层底标高 + 该层侧阻力特征值。层顶取上一层底/当前地面。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field("黏土", label="土层名称", min_length=1)
    bottom: float = Field(
        -10.0, label="层底标高", unit="m", allow_inf_nan=False,
        description="本层层底标高（向下为负）。层顶取上一层底或地面标高",
    )
    qsia: float = Field(
        30.0, label="侧阻力特征值 qsia", unit="kPa", ge=0,
        allow_inf_nan=False,
        description="地勘报告给的侧阻力特征值；未完成自重固结的填土填 0",
    )


class PileParams(BaseModel):
    """开口预应力混凝土管桩（圆形/空心方桩）单桩竖向承载力特征值。"""

    # —— 截面：圆形管桩与空心方桩共用同一组几何（内径以直径为解）——
    shape: str = Field(
        "圆形管桩", label="截面形式", choices=["圆形管桩", "空心方桩"],
        group="桩身", row="shape",
    )
    d: float = Field(
        500.0, label="外径 d（方桩为边长 b）", unit="mm", group="桩身", gt=0,
        row="shape", le=3000,
        description="圆形管桩填外径 d；空心方桩填边长 b",
    )
    d1: float = Field(
        250.0, label="开孔内径 d1", unit="mm", group="桩身", ge=0, le=2800,
        description="空心部分内径。取 0 表示闭口桩（此时 λ_p 取 1.0）",
    )
    t: float = Field(
        125.0, label="壁厚 t", unit="mm", group="桩身", batch_hidden=True,
        derived=_wall_thickness,
        description="由外径与内径派生的读数，供核对（PHC500 常规壁厚 100/125）",
    )
    # —— 场地与桩长 ——
    z_ground: float = Field(
        0.0, label="地面标高", unit="m", group="场地与桩长", row="elev",
        description="自然地面标高，作为第一层土的层顶",
    )
    z_top: float = Field(
        -1.0, label="桩顶标高", unit="m", group="场地与桩长", row="elev",
        description="桩顶（承台底）标高；桩顶常在地面以下",
    )
    length: float = Field(
        20.0, label="桩长", unit="m", group="场地与桩长", gt=0, le=100,
        description="桩身入土长度，桩端标高 = 桩顶标高 − 桩长",
    )
    # —— 桩端 ——
    qpa: float = Field(
        2500.0, label="端阻力特征值 qpa", unit="kPa", group="桩端", ge=0,
        description="持力层的端阻力特征值，由地勘报告提供",
    )
    closed: bool = Field(
        False, label="闭口桩尖", group="桩端",
        description="闭口时 λ_p 取 1.0（端阻按全截面发挥）；开口按 5.3.8 式取 0.16h_b/d 或 0.8",
    )
    # —— 荷载与判定 ——
    Nk: float = Field(
        800.0, label="单桩竖向力标准值 Nk", unit="kN", group="荷载", ge=0,
        description="荷载效应标准组合下的单桩竖向力；用于 Q_k ≤ R_a 判定，填 0 表示不判定",
    )
    # —— 持力层构造校核（JGJ 94-2008 第 3.3.3 条第 5 款）——
    k_bearing: float = Field(
        2.0, label="最小进入深度系数 k1", group="持力层校核", gt=0, le=10,
        description="桩端全断面进入持力层深度 hb ≥ k1·d。规范建议值：黏性土/粉土 2，砂土 1.5，碎石类土 1",
    )
    k_under: float = Field(
        3.0, label="桩端以下硬持力层系数 k2", group="持力层校核", gt=0, le=10,
        description="桩端以下硬持力层厚度 t ≥ k2·d（存在软弱下卧层时）。规范建议值 3；无下卧层时可不校核",
    )
    check_under: bool = Field(
        True, label="校核桩端以下硬持力层", group="持力层校核",
        description="关闭后不做 t ≥ k2·d 校核（如持力层下无软弱下卧层时）",
    )
    # —— 土层 ——
    layers: list[SoilLayer] = Field(
        [
            SoilLayer(name="(1) 素填土", bottom=-3.0, qsia=0.0),
            SoilLayer(name="(2) 淤泥质黏土", bottom=-14.0, qsia=25.0),
            SoilLayer(name="(3) 粉质黏土", bottom=-24.0, qsia=45.0),
            SoilLayer(name="(4) 中粗砂", bottom=-32.0, qsia=65.0),
        ],
        label="土层", group="土层", table=True, min_length=1, max_length=50,
        description="自地面向下逐层填写，层底标高须逐层变深",
    )

    @model_validator(mode="after")
    def _check_geometry(self):
        """几何与分层的一致性校验（都在参数阶段拦下，不进 calc）。"""
        if self.d1 >= self.d:
            raise ValueError("开孔内径 d1 必须小于外径（方桩为边长）")
        # 层底标高必须逐层变浅（严格递减），否则层厚会出现负值
        bottoms = [layer.bottom for layer in self.layers]
        for i in range(1, len(bottoms)):
            if bottoms[i] >= bottoms[i - 1]:
                raise ValueError(
                    f"第 {i + 1} 层（{self.layers[i].name}）的层底标高必须低于"
                    f"第 {i} 层（{self.layers[i - 1].name}）"
                )
        # 桩顶不能高于地面（高出的部分不埋在土中，不计侧阻，本模板不适用）
        if self.z_top > self.z_ground:
            raise ValueError(
                f"桩顶标高 {self.z_top:g} m 高于地面标高 {self.z_ground:g} m："
                f"本模板按全桩身入土计算侧阻力，请检查桩顶标高"
            )
        # 桩端必须落在土层范围内
        z_tip = self.z_top - self.length
        if z_tip >= self.z_ground:
            raise ValueError("桩端标高高于地面标高：桩长或桩顶标高有误")
        if z_tip < bottoms[-1]:
            raise ValueError(
                f"桩端标高 {z_tip:.2f} m 已低于最底层土的层底标高 "
                f"{bottoms[-1]:.2f} m，请补充土层"
            )
        return self


def segment_layers(p: PileParams):
    """把桩身按土层切开，返回 (分段列表, 桩端所在层, 桩端标高)。

    分段列表每项：(层名, 段顶标高, 段底标高, 段厚, qsia, 侧阻力 kN)。
    标高体系与土表一致：地面为上，向下为负。
    """
    z_tip = p.z_top - p.length
    u = _perimeter(p)

    # 每层的层顶/层底标高：层顶取上一层底，第一层顶取地面
    bounds = []
    top = p.z_ground
    for layer in p.layers:
        bounds.append((layer.name, top, layer.bottom, layer.qsia))
        top = layer.bottom

    rows = []
    qsk = 0.0
    tip_layer = None
    for name, z_hi, z_lo, qsia in bounds:
        # 桩段与土层区间的交集（两者都是“上高下低”）
        seg_hi = min(z_hi, p.z_top)
        seg_lo = max(z_lo, z_tip)
        thick = seg_hi - seg_lo
        if thick > 1e-9:
            contrib = u * thick * qsia
            qsk += contrib
            rows.append((name, seg_hi, seg_lo, thick, qsia, contrib))
        # 桩端落在本层：层的上界 > 桩端 ≥ 层的下界
        if z_lo < z_tip <= z_hi:
            tip_layer = (name, qsia, z_hi, z_lo)
        elif abs(z_tip - z_hi) <= 1e-9:
            # 桩端正好落在层顶：视为进入本层（h_b = 0）
            tip_layer = (name, qsia, z_hi, z_lo)
    return rows, tip_layer, z_tip, qsk


def bearing_stratum_below(p: PileParams, tip_layer, z_tip: float):
    """桩端以下硬持力层的厚度 t（JGJ 94-2008 第 3.3.3 条第 5 款）。

    返回 (t, 说明)。t 为桩端标高到持力层层底标高的距离——即持力层在桩端
    以下还能提供多少厚度。三种情况返回 None（由调用方提示而非当作满足）：
    持力层已是最底一层（其下无地勘资料）、桩端低于层底、资料矛盾。
    """
    name, _qsia, _z_hi, z_lo = tip_layer
    # 持力层在土层表里的位置：其下是否还有土层，决定 t 能否校核
    idx = next((i for i, layer in enumerate(p.layers)
                if layer.name == name and abs(layer.bottom - z_lo) <= 1e-9), None)
    # 标高向下为负：桩端以下的厚度 = 桩端标高 − 层底标高（两者都是负值，结果为厚度正值）
    t = z_tip - z_lo
    if t < -1e-9:
        return None, f"桩端已低于持力层「{name}」的层底，算稿分层有误"
    if abs(t) <= 1e-9:
        # 桩端正好落在持力层层底，等同于桩端以下没有硬持力层垫着
        return 0.0, f"桩端落在持力层「{name}」的层底，桩端以下无硬持力层"
    if idx is not None and idx == len(p.layers) - 1:
        # 持力层是最后一层：其下没有地勘资料
        return None, f"持力层「{name}」已是最底层，其下无地勘资料"
    return t, f"桩端以下硬持力层「{name}」厚度"


@template(
    "管桩单桩竖向承载力特征值",
    description="JGJ 94-2008 第 5.3.8 条：敞口预应力混凝土管桩/空心方桩，特征值口径",
)
def calc(p: PileParams, *, name: str = "") -> Probatrix:
    title = "单桩竖向承载力特征值计算"
    b = Probatrix(title=f"{name} {title}".strip() if name else title)

    rows, tip_layer, z_tip, qsk = segment_layers(p)
    aj = _net_area(p)
    ap1 = _open_area(p)
    u = _perimeter(p)
    dim = p.d / 1000.0                     # λp 用的“径”：外径或边长

    # 桩端进入持力层深度 h_b（桩端标高 → 持力层顶标高）
    tip_name, tip_qsia, tip_hi, tip_lo = tip_layer
    hb = max(tip_hi - z_tip, 0.0)
    ratio = hb / dim
    if p.closed:
        lam = 1.0
    else:
        lam = _LAMBDA_P_MAX if ratio >= 5 else 0.16 * ratio
    qpk = p.qpa * (aj + lam * ap1)
    ra = qsk + qpk

    # —— 1. 计算条件 ——
    b.h2("1. 计算条件")
    b.table(
        ["项目", "取值"],
        [
            ["截面形式", p.shape],
            ["外径 d（方桩为边长 b）", f"{p.d:g} mm"],
            ["开孔内径 d1", f"{p.d1:g} mm"],
            ["壁厚 t", f"{(p.d - p.d1) / 2:g} mm"],
            ["桩端净面积 Aj", f"{aj:.5f} m²"],
            ["桩端敞口面积 Ap1", f"{ap1:.5f} m²"],
            ["桩身外周长 u", f"{u:.4f} m"],
            ["地面标高", f"{p.z_ground:g} m"],
            ["桩顶标高", f"{p.z_top:g} m"],
            ["桩长", f"{p.length:g} m"],
            ["桩端标高", f"{z_tip:.2f} m"],
            ["桩端持力层", tip_name],
            ["端阻力特征值 qpa", f"{p.qpa:g} kPa"],
        ],
    )

    # —— 2. 桩侧阻力 ——
    b.h2("2. 桩侧阻力特征值")
    b.formula(
        r"R_{sa} = u \sum q_{sia} l_i",
        cite=("JGJ 94-2008", "5.3.8"),
    )
    b.table(
        ["土层", "桩段顶标高 (m)", "桩段底标高 (m)", "厚度 li (m)",
         "qsia (kPa)", "u·qsia·li (kN)"],
        [
            [nm, f"{hi:.2f}", f"{lo:.2f}", f"{th:.2f}", f"{q:g}", f"{c:.1f}"]
            for nm, hi, lo, th, q, c in rows
        ]
        + [["合计", "—", "—", f"{sum(r[3] for r in rows):.2f}", "—", f"{qsk:.1f}"]],
    )
    # Σ qsia·li：各层侧阻力特征值乘层厚之和（kPa·m，即 kN/m）
    sum_qsl = sum(r[3] * r[4] for r in rows)
    b.derive(
        r"R_{sa}",
        r"u \sum q_{sia} l_i",
        rf"{u:.4f} \times {sum_qsl:.1f} = {qsk:.1f}\ \mathrm{{kN}}",
        cite=("JGJ 94-2008", "5.3.8"),
    )
    b.p(
        rf"其中 $\sum q_{{sia}}l_i$ = {sum_qsl:.1f} kN/m 为各层 $q_{{sia}}l_i$ 之和"
        rf"（见上表 $u q_{{sia}} l_i$ 列除以 $u$），乘桩身外周长 "
        rf"$u$ = {u:.4f} m 得 $R_{{sa}}$ = {qsk:.1f} kN。"
    )

    # —— 3. 桩端阻力 ——
    b.h2("3. 桩端阻力特征值")
    b.formula(
        r"R_{pa} = q_{pa} \left( A_j + \lambda_p A_{p1} \right)",
        cite=("JGJ 94-2008", "5.3.8"),
    )
    b.formula(
        r"\lambda_p = 0.16\,\dfrac{h_b}{d} \quad \left( \dfrac{h_b}{d} < 5 \right)"
        r" \qquad \lambda_p = 0.8 \quad \left( \dfrac{h_b}{d} \geq 5 \right)",
        cite=("JGJ 94-2008", "5.3.8"),
    )
    b.p(
        f"桩端进入持力层「{tip_name}」的深度 $h_b$ = {tip_hi:.2f} − ({z_tip:.2f}) "
        f"= {hb:.2f} m，$h_b/d$ = {hb:.2f}/{dim:.3f} = {ratio:.3f}。"
    )
    if p.closed:
        b.p("按闭口桩尖计算，桩端完全闭塞，$\\lambda_p$ 取 1.0。")
    elif ratio >= 5:
        b.p(
            f"因 $h_b/d$ = {ratio:.3f} ≥ 5，桩端完全闭塞，"
            f"$\\lambda_p$ 取上限 0.8。"
        )
    else:
        b.p(
            f"因 $h_b/d$ = {ratio:.3f} < 5，桩端未完全闭塞，"
            f"$\\lambda_p$ = 0.16 × {ratio:.3f} = {lam:.4f}。"
        )
    if hb <= 1e-9:
        b.p(
            f"**注意**：桩端正好落在持力层层顶（$h_b$ = 0），按本模板的约定归入"
            f"下层「{tip_name}」并使 $\\lambda_p$ = 0，端阻只计管壁净面积 $A_j$。"
            f"若工程上认为桩端应归属上一层，请调整桩长或层底标高使其明确落入某一层。"
        )
    b.derive(
        r"R_{pa}",
        rf"q_{{pa}} \left( A_j + \lambda_p A_{{p1}} \right)",
        rf"{p.qpa:g} \times \left( {aj:.5f} + {lam:.4f} \times {ap1:.5f} \right)"
        rf" = {qpk:.1f}\ \mathrm{{kN}}",
        cite=("JGJ 94-2008", "5.3.8"),
    )

    # —— 4. 单桩竖向承载力特征值 ——
    b.h2("4. 单桩竖向承载力特征值")
    b.formula(
        r"R_a = u \sum q_{sia} l_i + q_{pa} \left( A_j + \lambda_p A_{p1} \right)",
        cite=("JGJ 94-2008", "5.3.8"),
    )
    b.derive(
        r"R_a",
        rf"{qsk:.1f} + {qpk:.1f}",
        rf"{ra:.1f}\ \mathrm{{kN}}",
        cite=("JGJ 94-2008", "5.3.8"),
    )
    b.p(
        f"其中桩侧阻力占 {100 * qsk / ra:.1f}%，桩端阻力占 "
        f"{100 * qpk / ra:.1f}%。"
    )
    b.h3("计算口径说明")
    b.p(
        "本计算书按**承载力特征值**口径计算：$q_{sia}$、$q_{pa}$ 应填地勘报告给出的"
        "**特征值**。若地勘给出的是极限标准值 $q_{sik}$、$q_{pk}$，请先除以 2 再填入"
        "（JGJ 94-2008 第 5.2.2 条规定 $R_a = Q_{uk}/K$，安全系数 $K$ = 2）。"
        "两种口径下土塞效应系数 $\\lambda_p$ 取法相同——它表征桩端闭塞程度对端阻的"
        "发挥比例，与口径换算无关。"
    )
    b.p(
        "桩端阻力按 JGJ 94-2008 第 5.3.8 条的**敞口空心桩**口径计算，即"
        " $A_j + \\lambda_p A_{p1}$（管壁净面积 + 折减后的敞口面积）；"
        "$q_{pa}$ 须与这一几何口径配套——若其取自按「开口视同封口、端阻按外轮廓"
        "全截面」标定的经验表（如部分地方标准），端阻一项会与本式不一致。"
    )

    # —— 5. 持力层构造校核（JGJ 94-2008 第 3.3.3 条第 5 款）——
    b.h2("5. 桩端持力层构造校核")
    b.formula(
        r"h_b \geq k_1 d \qquad t \geq k_2 d",
        cite=("JGJ 94-2008", "3.3.3"),
    )
    b.p(
        "JGJ 94-2008 第 3.3.3 条第 5 款规定：桩端**全断面**进入持力层的深度，"
        "对于黏性土、粉土不宜小于 2d，砂土不宜小于 1.5d，碎石类土不宜小于 1d；"
        "当存在软弱下卧层时，桩端以下硬持力层厚度不宜小于 3d。"
        "本条用词为「宜」，属构造要求，故下列校核按设计合理性提示，"
        "倍数 $k_1$、$k_2$ 由使用者按土类填写。"
    )
    b.check(
        "桩端进入持力层深度", value=hb, limit=p.k_bearing * dim, unit="m",
        op="ge", expr=r"h_b \geq k_1 d",
        # 不传 ratio：构造校核是「提供/需求」方向（越大越好），与承载力项的
        # 「需求/提供」相反，混进 max_ratio 会让批量视图的最大比值失去意义
        cite=("JGJ 94-2008", "3.3.3"),
    )
    b.p(
        f"其中 $k_1 d$ = {p.k_bearing:g} × {dim:.3f} = {p.k_bearing * dim:.2f} m，"
        f"$h_b$ = {hb:.2f} m。"
    )

    t_below, t_note = bearing_stratum_below(p, tip_layer, z_tip)
    if not p.check_under:
        b.p("已关闭桩端以下硬持力层校核（$t \\geq k_2 d$），本条不计入结论。")
    elif t_below is None:
        b.p(f"**桩端以下硬持力层校核未进行**：{t_note}。请补充桩端以下土层或关闭该校核。")
    else:
        b.check(
            "桩端以下硬持力层厚度", value=t_below, limit=p.k_under * dim, unit="m",
            op="ge", expr=r"t \geq k_2 d",
            # 同「进入持力层深度」：构造校核不参与 max_ratio
            cite=("JGJ 94-2008", "3.3.3"),
        )
        b.p(
            f"{t_note} $t$ = {t_below:.2f} m（桩端标高 {z_tip:.2f} m 至持力层层底 "
            f"{z_tip - t_below:.2f} m），$k_2 d$ = {p.k_under:g} × {dim:.3f} "
            f"= {p.k_under * dim:.2f} m。"
        )

    # —— 6. 承载力判定 ——
    if p.Nk > 0:
        b.h2("6. 单桩竖向承载力验算")
        b.check(
            "单桩竖向承载力", value=p.Nk, limit=ra, unit="kN",
            expr=r"Q_k \leq R_a",
            cite=("GB 50007-2011", "8.5.5"),
        )
    else:
        b.p("未输入单桩竖向力标准值，本节不进行承载力判定。")

    b.metric("桩端持力层", tip_name)
    b.metric("单桩竖向承载力特征值 Ra (kN)", round(ra, 1))
    b.metric("侧阻力占比 (%)", round(100 * qsk / ra, 1))
    b.metric("进入持力层 hb (m)", round(hb, 2))
    if t_below is not None:
        b.metric("桩端以下硬持力层 t (m)", round(t_below, 2))
    return b
