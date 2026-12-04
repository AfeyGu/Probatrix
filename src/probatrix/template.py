"""模板契约：@template 装饰器与模板元数据。

模板作者用法::

    @template("钢梁强度验算", description="…")
    def calc(p: GLParams) -> Probatrix:
        b = Probatrix()
        ...
        return b

    装饰器只在函数上打 `__probatrix_template__` 标记，不做全局注册——
    加载器扫描模板目录、import 模块后按标记收集，importlib reload 安全。

参数里的派生只读项（`Field(derived=...)`）在此收集进 meta.derived，
由引擎在运行前求值写回参数实例，界面拿到 RunResult.derived 显示读数。
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any, Callable, get_type_hints

from pydantic import BaseModel, ValidationError

from .fields import TableParameter, derived_fields, table_parameters

__all__ = ["TemplateMeta", "template"]

#: 赋值被拒的错误类型中，属于「冻结限制」的（只防改、不否定这份值）。
#: 只剩这类时写回退直写；混有其他类型（gt/le 等字段校验拒绝）按求值失败处理。
_FROZEN_ERRORS = {"frozen_instance", "frozen_field"}


@dataclass
class TemplateMeta:
    """一个计算模板的完整元数据。"""

    name: str                                  # 界面显示名，如「钢梁强度验算」
    func: Callable[..., Any]                   # 计算入口，接收参数实例，返回 Probatrix
    params_model: type[BaseModel]              # 参数声明（Pydantic 模型）
    description: str = ""
    manual: bool = False                       # 仅手动计算开关（迭代试算类模板）
    template_id: str = ""                      # 加载时由加载器填：「文件名或文件夹名.函数名」
    accepts_name: bool = False                 # 模板函数声明了可选 name 形参时为 True
    requires: list[str] = field(default_factory=list)     # 模板声明的第三方库（import 名）
    missing_deps: list[str] = field(default_factory=list) # 环境检查后缺失的库（加载时填）
    derived: dict[str, Callable[[Any], Any]] = field(default_factory=dict)  # 派生只读参数
    tables: dict[str, TableParameter] = field(default_factory=dict)

    def make_params(self, data: dict[str, Any]) -> BaseModel:
        """用参数 JSON 构造参数实例（校验失败抛 pydantic.ValidationError）。

        派生只读参数的值一律丢弃：它由当前选择算出来，工程里存着的旧值
        （换表前算的、或使用者手改过的）既不该生效，也不该因为超出 gt/le
        范围把整次计算挡在校验阶段。
        """
        if self.derived:
            data = {k: v for k, v in data.items() if k not in self.derived}
        return self.params_model.model_validate(data)

    def apply_derived(
        self, params: BaseModel,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        """求值派生参数并写回参数实例，返回 ({字段名: 值}, {失败字段: 原因})。

        逐项「求值即写回」：声明顺序里排在后面的派生函数读到的是前面已生效
        的值，因此派生可以引用派生（链式）。写回是为了「界面显示的值」与
        「计算读到的值」同源：模板 calc 里照常用 p.该字段 即可，不必再查一次表；
        界面读数回读自实例，赋值经 lax 转换（"305"→305.0）后显示与计算同份。
        模型冻结（frozen）拒绝 setattr 时退 object.__setattr__ 直写——冻结只是
        防改，不是拒绝这份派生值；validate_assignment 的字段校验拒绝（派生值
        越界等）则按求值失败处理：该格保持默认值、记入 errors。单个字段求值
        抛异常时同样跳过——界面那一格标「默认值」，计算继续（默认值兜底），
        不因为一个读数坏掉整份计算书。

        返回值而不是挂在 self 上：一个 meta 被同模板的所有行、所有并发请求共用，
        状态挂在 meta 上会被别人覆盖。
        """
        values: dict[str, Any] = {}
        errors: dict[str, str] = {}
        for name, fn in self.derived.items():
            try:
                value = fn(params)
            except Exception as e:
                errors[name] = f"{type(e).__name__}: {e}"
                continue
            try:
                setattr(params, name, value)
            except ValidationError as e:
                kinds = {err["type"] for err in e.errors()}
                if not kinds <= _FROZEN_ERRORS:
                    # 赋值校验明确拒绝（如派生值越界 gt/le）：按求值失败处理，
                    # 该格保持默认值并记原因——直写会绕过模型作者声明的约束。
                    errors[name] = f"{type(e).__name__}: {e}"
                    continue
                object.__setattr__(params, name, value)  # 仅冻结限制：直写保同源
            except Exception:
                object.__setattr__(params, name, value)
            # 界面读数回读自实例：赋值可能经 lax 转换（"305"→305.0），
            # 计算读的就是实例上的这份，显示必须同一份。
            values[name] = getattr(params, name)
        return values, errors

    def run(self, params: BaseModel, name: str = "") -> Any:
        if self.accepts_name:
            return self.func(params, name=name)
        return self.func(params)


def template(
    name: str,
    *,
    description: str = "",
    manual: bool = False,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """把计算函数标记为 Probatrix 模板。"""

    def deco(func: Callable[..., Any]) -> Callable[..., Any]:
        params_model = _first_param_model(func)
        if params_model is None:
            raise TypeError(
                f"模板 {func.__module__}.{func.__qualname__} 的第一个参数必须带 "
                f"Pydantic 模型类型注解（参数声明），如 def calc(p: GLParams)"
            )
        derived = derived_fields(params_model)
        # 派生参数由引擎求值，用户永远不填——它必须带默认值，
        # 否则校验参数时会报「字段缺失」而界面没有可填的输入框。
        no_default = [
            name for name in derived
            if params_model.model_fields[name].is_required()
        ]
        if no_default:
            raise TypeError(
                f"模板 {func.__module__}.{func.__qualname__} 的参数 "
                f"{'、'.join(no_default)} 声明了 derived（派生只读值），"
                f"必须同时给出默认值，如 "
                f"Field(0.0, label=..., derived=...)"
            )
        func.__probatrix_template__ = TemplateMeta(
            name=name,
            func=func,
            params_model=params_model,
            description=description,
            manual=manual,
            accepts_name="name" in inspect.signature(func).parameters,
            derived=derived,
            tables=table_parameters(params_model),
        )
        return func

    return deco


def _first_param_model(func: Callable[..., Any]) -> type[BaseModel] | None:
    """取第一个参数的类型注解，必须是 Pydantic 模型子类。"""
    sig = inspect.signature(func)
    params = [
        p for p in sig.parameters.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if not params:
        return None
    first = params[0].name
    # 注解可能是字符串（模块带 from __future__ import annotations 时），统一解析
    try:
        hints = get_type_hints(func)
    except Exception:
        return None
    ann = hints.get(first)
    if ann is None:
        return None
    if isinstance(ann, type) and issubclass(ann, BaseModel):
        return ann
    return None
