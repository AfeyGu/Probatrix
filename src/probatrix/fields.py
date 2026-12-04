"""参数声明：扩展元信息的 Field 与提取工具。

模板作者用法见 docs/manual/04-参数输入界面.md。

    from probatrix import Field
    from pydantic import BaseModel

    class GLParams(BaseModel):
        steel: str = Field("Q235B", label="钢材牌号",
                           choices=["Q235B", "Q355B"], group="材料")
        f: float = Field(0.0, label="抗弯强度设计值 f", unit="N/mm²",
                         group="材料", derived=lambda p: STEEL_F[p.steel])
        b: float = Field(60, label="截面宽 b", unit="mm", row="dims")
        h: float = Field(300, label="截面高 h", unit="mm", row="dims")   # 与 b 并排一行
        Mx: float = Field(100, label="弯矩设计值", unit="kN·m", group="荷载")
        t_loss: float = Field(0, label="防火涂层厚度", unit="mm",
                              show_if="steel == 'Q235B'")                # 条件显示
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from types import UnionType
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel, TypeAdapter, ValidationError
from pydantic.fields import FieldInfo, PydanticUndefined

__all__ = ["Field", "param_meta", "derived_fields"]


class _Derived:
    """派生函数的承载物：放进 FieldInfo.metadata，不污染 json_schema_extra。

    函数不是 JSON 能表达的东西，塞进 json_schema_extra 会让
    `Model.model_json_schema()` 直接报错（模板作者或第三方工具都可能调用它）。
    """

    __slots__ = ("fn",)

    def __init__(self, fn: Callable[[Any], Any]) -> None:
        self.fn = fn

    def __repr__(self) -> str:                      # 让 repr 可读，便于调试
        return f"derived({getattr(self.fn, '__name__', self.fn)!r})"

#: Field 支持的 Probatrix 扩展元信息键（derived 单列处理：值是函数，不进 schema）
_META_KEYS = ("label", "unit", "choices", "group", "batch_hidden", "row", "show_if")


def Field(  # noqa: N802  # 对齐 pydantic.Field 命名
    default: Any = PydanticUndefined,
    *,
    label: str | None = None,
    unit: str | None = None,
    choices: list | tuple | None = None,
    group: str | None = None,
    batch_hidden: bool = False,
    row: str | None = None,
    show_if: str | None = None,
    table: bool = False,
    derived: Callable[[Any], Any] | None = None,
    **kwargs: Any,
) -> FieldInfo:
    """pydantic.Field 的薄包装，把界面元信息收进 json_schema_extra。

    声明即界面：label（中文名）、unit（数值的录入与显示单位）、choices（下拉选项）、
    group（单项表单中的参数分组）、
    batch_hidden（True 时批量表格默认不显示该列，可在「列显隐」里勾回）、
    row（布局：声明相邻且同标记的参数在单件表单并排一行）、
    show_if（条件显隐：小表达式，不满足时单件表单隐藏该参数，值保留；
    批量表格默认隐藏该列）。show_if 只是界面提示——开关想改变计算结果，
    模板计算函数里要自己用该参数做分支。
    derived（派生只读参数）：一个可调用对象，收到参数实例、返回该参数的值
    （如按牌号查表中得到强度）。这个参数的输入框变成只读「读数」，用户不填、
    工程文件不存、批量表格默认不列；计算函数里可以正常用 p.该参数名 取值
    （引擎已把派生值写回参数实例，界面显示与计算取值同源）。
    table（表格输入）：用于 list[行模型]。行模型字段定义列，min_length/max_length 限制行数。
    其余参数原样透传 pydantic.Field（如 ge、le、description）。
    """
    if table and derived is not None:
        raise TypeError("表格参数由用户录入，不能同时声明 derived")
    if derived is not None and not callable(derived):
        raise TypeError(
            "Field(derived=...) 需要一个可调用对象（接收参数实例、返回该参数的值），"
            f"实际收到 {type(derived).__name__}"
        )
    extra: dict[str, Any] = dict(kwargs.pop("json_schema_extra", None) or {})
    for key, value in (
        ("label", label),
        ("unit", unit),
        ("choices", list(choices) if choices is not None else None),
        ("group", group),
        ("batch_hidden", batch_hidden or None),
        ("row", row),
        ("show_if", show_if),
    ):
        if value is not None:
            extra[key] = value
    if table:
        extra["table"] = True
        kwargs["validate_default"] = True
    info = _pydantic_field(default, json_schema_extra=extra or None, **kwargs)
    if derived is not None:
        # 追加到 metadata（不要写成 Field(metadata=...) 的关键字——pydantic 会
        # 当成未知 kwarg 丢掉）。函数放在这里，json schema 序列化不受影响。
        info.metadata = [*(info.metadata or ()), _Derived(derived)]
    return info


def _derived_of(info: FieldInfo) -> Callable[[Any], Any] | None:
    for item in info.metadata or ():
        if isinstance(item, _Derived):
            return item.fn
    return None


def derived_fields(model: type[BaseModel]) -> dict[str, Callable[[Any], Any]]:
    """按声明顺序取出带 derived 的字段名与求值函数（供模板元数据使用）。"""
    out: dict[str, Callable[[Any], Any]] = {}
    for name, info in model.model_fields.items():
        fn = _derived_of(info)
        if fn is not None:
            out[name] = fn
    return out


def _pydantic_field(*args: Any, **kwargs: Any) -> FieldInfo:
    from pydantic import Field as _pf

    return _pf(*args, **kwargs)


@dataclass(frozen=True)
class TableParameter:
    """表格的独立校验器与界面所需的列、行数限制。"""

    adapter: TypeAdapter
    columns: list[dict[str, Any]]
    min_rows: int
    max_rows: int | None
    default: Any


def input_errors(error: ValidationError) -> list[dict[str, Any]]:
    return [
        {"path": list(detail["loc"]), "message": detail["msg"]}
        for detail in error.errors(include_url=False, include_context=False, include_input=False)
    ]


def table_parameters(model: type[BaseModel]) -> dict[str, TableParameter]:
    tables = {}
    for name, info in model.model_fields.items():
        if not _is_table(info):
            continue
        _check_table_key(name, info, name)
        annotation = info.annotation
        args = get_args(annotation)
        row_model = args[0] if get_origin(annotation) is list and args else None
        if not isinstance(row_model, type) or not issubclass(row_model, BaseModel):
            raise TypeError(f"表格参数 {name} 须声明为 list[行模型]")
        if row_model.model_config.get("extra") != "forbid":
            raise TypeError(f"表格参数 {name} 的行模型须用 ConfigDict(extra='forbid') 检查未知列")
        columns = [_column_meta(name, key, column) for key, column in row_model.model_fields.items()]
        if not columns:
            raise TypeError(f"表格参数 {name} 至少需要一列")
        adapter = TypeAdapter(info.rebuild_annotation())
        schema = adapter.json_schema()
        if getattr(info, "default_factory_takes_validated_data", False):
            raise TypeError(f"表格参数 {name} 的默认值不能依赖其他参数")
        initial = info.get_default(call_default_factory=True)
        if initial is not PydanticUndefined:
            initial = adapter.dump_python(adapter.validate_python(initial), mode="json")
        tables[name] = TableParameter(
            adapter, columns, schema.get("minItems", 0), schema.get("maxItems"), initial,
        )
    return tables


def _is_table(info: FieldInfo) -> bool:
    return isinstance(info.json_schema_extra, dict) and info.json_schema_extra.get("table") is True


def _field_meta(name: str, info: FieldInfo) -> dict[str, Any]:
    extra: dict[str, Any] = dict(info.json_schema_extra or {})
    item: dict[str, Any] = {
        "name": name,
        "type": _type_name(info.annotation),
        "default": None if info.default is PydanticUndefined else info.default,
        "required": info.is_required(),
    }
    item.update((key, extra[key]) for key in _META_KEYS if key in extra)
    if info.description:
        item["description"] = info.description
    if _derived_of(info) is not None:
        item["derived"] = True
    return item


def _check_table_key(name: str, info: FieldInfo, path: str) -> None:
    if info.validation_alias not in (None, name) or info.serialization_alias not in (None, name):
        raise TypeError(f"表格字段 {path} 按模型字段名录入和保存，显示名称请用 label 声明")


def _column_meta(table: str, name: str, info: FieldInfo) -> dict[str, Any]:
    _check_table_key(name, info, f"{table}.{name}")
    column = _field_meta(name, info)
    annotation = info.annotation
    nullable = False
    if get_origin(annotation) in (Union, UnionType):
        args = get_args(annotation)
        nullable = type(None) in args
        alternatives = [arg for arg in args if arg is not type(None)]
        if len(alternatives) == 1:
            annotation = alternatives[0]
    if get_origin(annotation) is Annotated:
        annotation = get_args(annotation)[0]
    kind = _type_name(annotation)
    if kind == "choices":
        literals = get_args(annotation)
        nullable = nullable or None in literals
        column["choices"] = [item for item in literals if item is not None]
    if kind == "any" or column.get("derived") or _is_table(info):
        raise TypeError(f"表格列 {table}.{name} 须为数字、文本、布尔或 Literal，可声明为空")
    if info.default is PydanticUndefined:
        column.pop("default")
    column.update(type=kind, nullable=nullable)
    return column


def param_meta(model: type[BaseModel], tables: dict[str, TableParameter] | None = None) -> list[dict[str, Any]]:
    """按声明顺序提取单项表单与批量表格使用的参数信息。"""
    if tables is None:
        tables = table_parameters(model)
    items = []
    for name, info in model.model_fields.items():
        item = _field_meta(name, info)
        if (table := tables.get(name)) is not None:
            item.update(type="table", columns=table.columns, min_rows=table.min_rows, max_rows=table.max_rows)
            if table.default is PydanticUndefined:
                item.pop("default")
            else:
                item["default"] = table.default
        items.append(item)
    return items


def _type_name(annotation: Any) -> str:
    """类型的展示名：int/float/str/bool 之外的归为 any（MVP 表单按文本处理）。"""
    if annotation in (int, float, str, bool):
        return annotation.__name__
    origin = getattr(annotation, "__origin__", None)
    if annotation is Literal or origin is Literal:
        return "choices"
    return "any"
