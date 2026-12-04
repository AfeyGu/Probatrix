"""演示按工况录入一张荷载表，以及在计算书中使用录入的行。"""

from pydantic import BaseModel, ConfigDict

from probatrix import Field, Probatrix, template


class LoadCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case: str = Field(label="工况", min_length=1)
    axial: float = Field(label="轴力 N", unit="kN", allow_inf_nan=False)
    moment: float = Field(label="弯矩 Mz", unit="kN·m", allow_inf_nan=False)


class Params(BaseModel):
    loads: list[LoadCase] = Field(
        [LoadCase(case="工况 1", axial=80, moment=-4)],
        label="工况荷载", group="荷载", table=True, min_length=1,
    )


@template("工况荷载输入示例", description="在一项计算中输入多组荷载，汇总输入值与最大幅值")
def calc(p: Params) -> Probatrix:
    book = Probatrix(title="工况荷载汇总")
    book.table(
        ["工况", "轴力 N（kN）", "弯矩 Mz（kN·m）"],
        [[row.case, row.axial, row.moment] for row in p.loads],
    )
    book.metric("工况数", len(p.loads))
    book.metric("最大轴力幅值（kN）", max(abs(row.axial) for row in p.loads))
    book.metric("最大弯矩幅值（kN·m）", max(abs(row.moment) for row in p.loads))
    return book
