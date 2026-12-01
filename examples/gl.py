"""示例模板：钢梁强度验算（入门样例，最小可运行的契约样例）。

展示四件事：
1. Pydantic 模型 + Field 声明参数（label/unit/choices/group 驱动界面）；
2. @template 注册计算入口；
3. Probatrix 写计算书：符号公式 → 代入数值 → check 验算（自动结论表）；
4. 按牌号查表取强度，声明为**派生只读值**（`Field(derived=...)`）：界面上是一格
   不可编辑的读数「自动 215 N/mm²」，选了牌号就自动带出，用户不用手输。

荷载算弯矩与挠度的进阶版本见同目录的 gl_beam.py。
"""

from pydantic import BaseModel

from probatrix import Probatrix, Field, template

#: 钢材牌号 → 抗弯强度设计值 f（N/mm²，常用板厚 ≤16mm）
STEEL_F = {"Q235B": 215.0, "Q355B": 305.0}


def f_of_steel(p) -> float:
    """派生值 f：按牌号查表。界面读数与 calc 取值共用这一处，不会算两套。"""
    return STEEL_F[p.steel]


class GLParams(BaseModel):
    """钢梁强度验算参数。"""

    # —— 材料（通用参数，批量时可整组统一设置）——
    steel: str = Field(
        "Q235B", label="钢材牌号", choices=list(STEEL_F), group="材料",
    )
    f: float = Field(
        215.0, label="抗弯强度设计值 f", unit="N/mm²", group="材料",
        batch_hidden=True, derived=f_of_steel,
        description="按钢材牌号查表自动带出，不用手填",
    )
    gamma_x: float = Field(
        1.05, label="截面塑性发展系数", group="截面", ge=1.0, le=1.25,
    )
    Wx: float = Field(
        1.0e6, label="截面模量", unit="mm³", group="截面", gt=0,
    )
    # —— 荷载（每根梁各自输入）——
    Mx: float = Field(
        100, label="弯矩设计值", unit="kN·m", group="荷载",
        description="可正可负（负值表示反向弯矩），强度验算按应力幅值判定",
    )


@template("钢梁强度验算", description="GB 50017-2017 弯曲正应力验算（入门示例）")
def calc(p: GLParams) -> Probatrix:
    b = Probatrix(title="钢梁强度验算")
    fy = p.f                                   # 派生只读值：引擎按牌号查表后写回
    # 弯矩取幅值：正负弯矩（反向受弯）同一截面同样验算，不允许 -M 因应力为负而「通过」
    sigma = abs(p.Mx) * 1e6 / (p.gamma_x * p.Wx)   # kN·m→N·mm：×1e6

    b.h2("1. 计算条件")
    b.table(
        ["参数", "取值"],
        [
            ["钢材牌号", p.steel],
            ["抗弯强度设计值 f", f"{fy:g} N/mm²"],
            ["截面模量 Wx", f"{p.Wx:,.0f} mm³"],
            ["弯矩设计值 Mx", f"{p.Mx:g} kN·m"],
        ],
    )

    b.h2("2. 强度验算")
    b.derive(
        r"\sigma",
        r"\dfrac{|M_x|}{\gamma_x W_x} \le f",
        rf"\dfrac{{\left|{p.Mx:g}\right| \times 10^6}}{{{p.gamma_x:.2f} \times {p.Wx:,.0f}}} = {sigma:.1f}\ \mathrm{{N/mm^2}}",
        cite=("GB 50017-2017", "4.1.1"),
    )
    b.check(
        "抗弯强度", value=sigma, limit=fy, unit="N/mm²",
        expr=r"\sigma \le f", cite=("GB 50017-2017", "4.1.1"),
    )
    return b
