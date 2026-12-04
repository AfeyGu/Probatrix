# Probatrix 模板 API 速查（自包含版）

> 写给模板作者：会 Python 的结构工程师。一个模板 = 一个 `.py` 文件。
>
> 本文件是 `docs/manual/02-模板开发指南.md` 的精简自包含版本，**脱离 Probatrix 项目也能用**。
> 完整版（包含项目内的额外说明）见 Probatrix 仓库 `docs/manual/02-模板开发指南.md`；
> 两者若有出入以本文件为准（Pack 一年一校，与官方同步）。

## 0. 模板作者契约

模板作者只 import **三个名字**：

```python
from probatrix import Probatrix, Field, template
```

**（可选）模块级声明第三方依赖**：模板用了 matplotlib 等不在
probatrix 基础依赖里的库时，在文件顶部写：

```python
__probatrix_requires__ = ["matplotlib"]   # import 名列表
```

声明后界面可在计算前提示「缺少依赖」并提供安装指引。模板说明应给出对应的 PyPI 包名。

你只负责两件事，其余 Probatrix 全管：

| 你写 | Probatrix 自动做 |
|---|---|
| **参数声明**（Pydantic + `Field`） | 生成参数表单、批量表格的列、工程文件的参数 JSON |
| **计算 + `Probatrix` 写书** | KaTeX 实时预览、批量重算、比值列、HTML 导出 |

不写一行界面代码，不碰 HTML，不排版。

## 1. 最小模板

```python
# gl.py —— 钢梁强度验算
from pydantic import BaseModel
from probatrix import Probatrix, Field, template


class GLParams(BaseModel):
    steel: str = Field("Q235B", label="钢材牌号",
                       choices=["Q235B", "Q355B"], group="材料")
    fy: float = Field(215, label="抗弯强度设计值", unit="N/mm²",
                      group="材料", gt=0)
    gamma_x: float = Field(1.05, label="截面塑性发展系数",
                           group="截面", ge=1.0, le=1.25)
    Wx: float = Field(1.0e6, label="截面模量", unit="mm³",
                      group="截面", gt=0)
    Mx: float = Field(100, label="弯矩设计值", unit="kN·m", group="荷载")


@template("钢梁强度验算", description="GB 50017-2017 弯曲正应力验算")
def calc(p: GLParams) -> Probatrix:
    b = Probatrix(title="钢梁强度验算")
    sigma = p.Mx * 1e6 / (p.gamma_x * p.Wx)        # kN·m → N·mm

    b.h2("1. 强度验算")
    b.formula(r"\sigma = \dfrac{M_x}{\gamma_x W_x} \le f",
              cite=("GB 50017-2017", "4.1.1"))
    b.subs(rf"\sigma = \dfrac{{{p.Mx:g} \times 10^6}}"
           rf"{{{p.gamma_x:.2f} \times {p.Wx:,.0f}}}"
           rf"= {sigma:.1f}\ \mathrm{{N/mm^2}}")
    b.check("抗弯强度", value=sigma, limit=p.fy, unit="N/mm²",
            expr=r"\sigma \le f", cite=("GB 50017-2017", "4.1.1"))
    return b                                        # 必须返回 Probatrix
```

保存后界面点「刷新模板」即生效，无需重启服务。

## 2. 参数声明

### 2.1 类型 → 界面控件

| 注解类型 | 表单控件 | 批量表格控件 |
|---|---|---|
| `float` / `int` | 数字输入框 | 数字输入框（可被 Excel 粘贴填充） |
| `str` + `choices` | 下拉框 | 下拉框 |
| `str`（无 choices） | 文本框 | 文本框 |
| `bool` | 开关 | 开关 |
| 其他（`list`、`dict`…） | 文本框（JSON 串） | 同左——**不建议用** |

### 2.2 `Field` 参数

```python
Field(默认值,
      label="中文名",          # 界面显示；缺省显示字段名
      unit="N/mm²",            # 录入与显示单位（见 §6 单位约定）
      choices=["Q235B", ...],  # 下拉选项
      group="材料",            # 表单折叠分组；批量模式下成为「统一设置」的颗粒
      batch_hidden=True,       # 批量表格默认不显示该列（使用者在列显隐里可勾回）
      ge=0, gt=0, le=1.25,     # 透传 pydantic 校验
      description="补充说明",   # 透传 pydantic
      )
```

### 2.3 `group` 与批量模式

- `group` 相同的参数（如「材料」组）在批量视图顶部可整组「统一设置」：改一处 → 应用到全部行；
- 每行不同取值的参数（如弯矩、截面）单独一组或用默认组；
- **约定**：
  - 「材料/系数/参数」整组可统一 → 用一个 `group` 名（如「材料」「荷载与系数」）
  - 「几何/构件尺寸」每行不同 → 单独 `group`（如「几何」）
- 参考 `assets/example-steel-beam.py` 里的 group 划分。

### 2.4 校验失败会怎样

界面该输入框标红，预览区显示「参数校验失败 + 原因」——不会静默算错。
所以**把限值写进声明**（`gt=0`、`le=1.25`）是免费的正确性保险。

## 3. `Probatrix` API

链式调用：每个方法返回 `self`。渲染目标：**HTML**（`$$…$$` 独立公式与 `$…$` 行内公式交给前端 KaTeX；Markdown 为纯导出物，不参与渲染）。

### 内容语法契约

完整说明见仓库 `docs/manual/06-计算书排版.md` 的「内容语法契约」。

- `**粗体**` 与行内公式 `$…$` 在标题 / 段落 / 表格单元格 / 图名中生效；
- **结构只由 API 决定**：文本写得像 md（`##`、`>`、`-`、HTML 标签）一律字面显示，转义自动完成；无法字面输出成对 `**` 与 `$…$`。

| 方法 | 用途 | 渲染效果 |
|---|---|---|
| `h1/h2/h3(text)` | 标题（编号自己写，如 `"1. 强度验算"`） | `# / ## / ###` |
| `p(text)` | 文字段落，支持行内 `$…$` | 段落 |
| `derive(left, *steps, cite=None)` | **推导链**（代入过程推荐写法） | 一段一行，`aligned` 等号对齐；换行由分段决定 |
| `formula(latex, cite=None)` | **符号公式**（独立公式块） | `$$…$$` + 依据标注行 |
| `subs(latex, cite=None)` | **代入数值**（跟在 formula 后） | 独立公式块 |
| `check(…)` | 验算项（见 §4） | 判定行 + 自动汇总表 |
| `table(header, rows)` | 自由表格 | md 表格 |
| `markdown(text, base_dir=None)` | 读入 Markdown 正文 | `![图注](images/section.png)` 独占一行，按 `base_dir` 内的相对路径读取并嵌入 HTML。 |
| `image_bytes(data, mime, caption, side=None)` | **内嵌图片**（推荐，见 §5） | 居中图片 + 居中图名（小字）；`side="right"/"left"` 图文环绕 |
| `image(path, caption, side=None)` | URL 图片（导出离线文件时相对路径会裂图，**慎用**） | 同上 |
| `metric(name, value)` | 批量表格附加指标（不进正文，见 §4 末） | 无（仅进批量结果列） |

`cite=("GB 50017-2017", "4.1.1")` 渲染为公式下方的引用块「依据：GB 50017-2017 第 4.1.1 条」。

**书写惯例**（结构计算书的标准姿势，界面预览按此渲染）：

```python
b.derive(r"\sigma",                                       # ①+② 推导链（推荐）
         r"\dfrac{M_x}{\gamma_x W_x} \le f",
         rf"\dfrac{{{v}}}{{…}}",
         rf"{sigma:.1f}\ \mathrm{{N/mm^2}}")
b.check("抗弯强度", value=sigma, limit=p.fy, …)           # ③ 判定
```

推导链渲染为等式串（`aligned` 对齐）；旧写法 `formula()` + `subs()` 仍完全支持
（渲染为两个独立公式块，不自动合并）。

#### 推导链排版规则（agent 必读——换行审美靠这套规则，系统不做自动分行）

**三种布局，优先级从高到低**（能不挤就用前面的）：

| 布局 | 形态 | 判据 |
|---|---|---|
| ① 单行 | `A = 公式 = 代入 = 值` | 全串源字符（left+各段）合计 **≤120**：只给一段，段内用 ` = ` 连 |
| ② 两行 | `A = 公式` ↵ `= 代入 = 值` | 全串 >120：分两段（段1=符号公式右侧，段2=代入起连排） |
| ③ 逐行 | `A = 公式` ↵ `= 代入` ↵ `= 值` | 两行的行2（=代入=值）仍 >120：拆三段 |

硬规则：

- **截断点只允许在「符号公式 → 数值代入」的边界**。禁止行1 拖着代入、
  行2 只剩值的切法（`A = 公式 = 代入` ↵ `= 值` ✗）；
- 120 是源字符粗估（left 与各段 `len()` 之和），目测一行放不下就升一级；
- **不同左符号 = 不同推导链**，各自调 `derive`，绝不塞进同一条链
  （如 `L = a·n` 与 `L_n = L+L₁+L₂` 是两条）；
- **说明性括号**（如 (底面抹灰)、(\text{限 } [0.2, 1])）写在**最后一段的行尾**，
  不夹在公式中间；
- **取值行**（计算值须落在范围内、否则取定值）：用 `take=` 参数，渲染为
  行首带「取」字的独立行「取 A = max(计算值, 限值) = 最终值」：
  `b.derive(r"A_s", rf"…= 68.2\ \mathrm{mm^2}", take=rf"\max(68.2,\ 200) = 200.0\ \mathrm{mm^2}")`；
- 依据 `cite=` 挂在 `derive` 参数上，渲染在整条链下方。

计算深度不设限：想写多细写多细（`p()` 补文字说明、`table()` 列中间量），但每个模板自己保持风格一致。

### 属性

| 属性 | 类型 | 含义 |
|---|---|---|
| `b.checks` | `list[dict]` | 所有 check 项（调试用） |
| `b.max_ratio` | `float \| None` | 最大比值（无 check 时为 `None`） |
| `b.all_ok` | `bool` | 所有 check 是否满足（无 check 时为 `False`） |

## 4. `check` 与结论

```python
b.check(name="抗弯强度",
        value=sigma, limit=p.fy,        # 数值 vs 限值
        op="le",                        # "le"=value≤limit 为满足（默认）；"ge"=value≥limit
        expr=r"\sigma \le f",           # 可选：符号表达式，显示在判定行
        unit="N/mm²",                   # 展示单位
        cite=("GB 50017-2017", "4.1.1"),
        ratio=None)                     # 比值；缺省 le→value/limit、ge→limit/value
```

`check()` 自动完成三件事：

1. **正文判定行**：`抗弯强度：σ≤f：95.24 ≤ 215 N/mm²，比值 0.443 —— **满足**`（不满足加粗）；
2. **计算书末尾自动汇总「验算结论」表**（验算项/数值/比值/结论；有 `cite` 时才附「依据」列）；
3. **批量表格每行显示最大比值**（`max_ratio`，超限红色）——这是使用者筛选危险构件的依据，所以**每个模板都应至少有一个 check**。

代码里也可读：`b.checks`、`b.max_ratio`、`b.all_ok`。

**批量结果列（`metric()`）**：`b.metric("A端支座配筋", "Φ8@200")` 声明结果指标，
不进正文，随 `RunResult.metrics` 送到前端；批量视图为出现过的指标名动态增加
结果列（按首次出现顺序，全行共用一列）。适合输出选筋结果、关键截面内力等
使用者要扫一眼对比的量。

## 5. 插图：matplotlib 截面简图

用 `image_bytes()` 内嵌（base64 data URI），预览、导出、离线全可用：

```python
import io
import matplotlib
matplotlib.use("Agg")                       # 服务端无界面，必须加
import matplotlib.pyplot as plt

matplotlib.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
matplotlib.rcParams["axes.unicode_minus"] = False   # 负号显示


def section_fig(width_mm: float, height_mm: float) -> bytes:
    fig, ax = plt.subplots(figsize=(3, 4))
    # ... 按参数画截面 / 计算简图 ...
    ax.set_xlim(0, width_mm)
    ax.set_ylim(0, height_mm)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


b.image_bytes(section_fig(p.Wx, 100), caption="截面简图")
```

> ⚠️ **用了 matplotlib（或任何第三方库），必须在文件顶部声明依赖**
> （模块级，import 名）：
>
> ```python
> __probatrix_requires__ = ["matplotlib"]
> ```
>
> 声明后界面会检查 matplotlib 是否可用。Windows 便携包已预装 matplotlib，额外依赖用包内 `python/python.exe -m pip install` 安装。

> **不要用 `image(path)`**：相对路径在离线导出 HTML 时会裂图。

## 6. 单位约定

- `Field(unit=...)` 声明字段单位。用户和脚本按这个单位提交数值，界面按同一个单位显示。
- 模板选择与公式相容的计算单位，在算式附近显式换算。例如采用 N 和 mm 时，弯矩由 `kN·m` 乘 `1e6` 换成 `N·mm`。
- `b.check()` 的计算值和限值要使用同一单位，并与 `unit` 的标注一致。

## 7. 数字进公式的格式

公式里直接拼数字容易出丑，推荐：

```python
rf"\sigma = \dfrac{{{p.Mx:g} \times 10^6}}{{…}}"     # :g 避免 100000000.0
rf"{{{p.Wx:,.0f}}}"                                   # 千分位只在表格/文字里用
rf"{sigma:.1f}\ \mathrm{{N/mm^2}}"                    # 单位用 \mathrm{}，别用文字
```

- f-string 里 LaTeX 的 `{}` 要写成 `{{}}`，建议统一用 `rf""` 前缀；
- LaTeX 公式内**不要放千分位逗号**（会被当成间距），用 `\times 10^{n}`；
- `.4g` 左右的有效位数适合展示（Probatrix 结论表默认就是这个量级）。

## 8. 共享数据模块与重计算

- **共享数据表**：同目录的普通 `.py` 直接 `import`：`Hsteel.py` 放国标 H 型钢规格表，`gl.py` 里 `import Hsteel`；
- 目录就是一个 git 仓库——数据表、模板都能版本管理、同事拉取即得；
- 计算随便写：循环试算、迭代收敛都行。**计算量大的模板加 `manual=True`**，界面就不自动实时算，改用「全部重算」按钮：

```python
@template("整体稳定验算（迭代）", description="…", manual=True)
def calc(p: P) -> Probatrix: ...
```

**可选的 `name` 形参**：模板函数声明 `def calc(p: P, *, name: str = "")` 时，
计算项的「名称」（批量首列/单项标题）会传入，用作计算书里的项目编号，
不用再重复声明编号参数：

```python
@template("板式楼梯计算")
def calc(p: P, *, name: str = "") -> Probatrix:
    b = Probatrix(title=f"楼梯计算书 · {name or '未命名'}")
    ...
```

## 9. 调试与发布

| 场景 | 行为 |
|---|---|
| 改了模板代码 | 界面点「刷新模板」，立即生效，**不用重启服务** |
| 计算抛异常 | 预览区原样显示 **Python traceback**——这就是你的调试界面 |
| 参数非法 | 该行标红 + 校验原因 |
| 忘了 `return b` | 明确报「模板返回值类型错误」，指出实际返回的类型 |
| 模板文件写坏（语法错） | 只这一个文件报错，其他模板不受影响 |
| 改动已保存工程的模板 | 使用者界面出现「模板已改」标记，提示旧结果可能过期 |

**命名与版本建议**：

- 单文件用 `gl.py`，带资源的模板可以用 `gl/template.py`。两种布局的 `calc` 都对应 `gl.calc`，发布后保留该名称以便已有工程打开。
- 用 git 管模板目录；改动后旧工程的「模板已改」提示是按文件 sha256 比对的；
- 一个模板只做一类验算（宁多勿杂），参数控制在十几项以内。

## 10. 契约速查

```python
# ---------- 导入 ----------
from probatrix import Probatrix, Field, template

# ---------- 可选：第三方库依赖声明 ----------
__probatrix_requires__ = ["matplotlib"]   # import 名；缺了运行前提示

# ---------- 声明 ----------
@template(name: str, description: str = "", manual: bool = False)
def calc(p: <PydanticModel>) -> Probatrix: ...
# 或：
def calc(p: <PydanticModel>, *, name: str = "") -> Probatrix: ...

Field(default,
      label=, unit=, choices=, group=, batch_hidden=True,
      **pydantic 参数如 gt / ge / le / description)

# ---------- Probatrix 方法 ----------
h1 / h2 / h3(text)                              # 标题
p(text)                                          # 段落
formula(latex, cite=None)                        # 符号公式
subs(latex, cite=None)                           # 代入数值
check(name, value, limit,
      op="le" | "ge",                            # 默认 "le"
      expr=None, unit=None, cite=None, ratio=None)
table(header: list[str], rows: list[list])       # 自由表格
image_bytes(data: bytes, mime="image/png", caption="", side=None)
image(path, caption="", side=None)               # 不推荐；side="right"/"left" 图文环绕
metric(name: str, value)                         # 批量附加指标列（不进正文）

# ---------- 属性 ----------
b.checks: list[dict]                             # 所有 check 项
b.max_ratio: float | None                        # 最大比值
b.all_ok: bool                                   # 全部满足？
```
