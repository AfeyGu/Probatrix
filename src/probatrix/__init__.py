"""Probatrix —— 结构构件批量计算书工具。

公开 API（模板作者只需 import 这三个名字）::

    from probatrix import Probatrix, Field, template
"""

from .probatrix import Probatrix
from .fields import Field, param_meta
from .template import TemplateMeta, template


def _detect_version() -> str:
    """版本号只有 pyproject.toml 一处声明，这里读取而不另存副本。

    两条路径，按「谁是当下的真相」排序：

    1. 源码树（能向上找到 pyproject.toml）——读文件。构建脚本
       `tools/build_release.py` 也是读同一处，两者因此永远一致。不能走
       安装元数据：`pip install -e .` 的元数据在安装那一刻就固定了，
       之后改 pyproject 它仍报旧版本号，拿它会给出版本错位的假象。
    2. 已安装的 wheel / 便携包（没有 pyproject.toml）——读安装元数据。
       wheel 的 METADATA 正是构建时 pyproject 的值。

    历史教训：此处曾手抄一份 `"0.1.0a16"` 字符串，与 pyproject 不同步时，
    `probatrix --version` 与便携包文件名会对不上，且没有任何机制发现。
    """
    from pathlib import Path

    source = _read_pyproject_version(Path(__file__).resolve().parents)
    if source is not None:
        return source
    try:
        from importlib.metadata import version

        return version("probatrix")
    except Exception:
        return "0.0.0+unknown"


def _read_pyproject_version(parents) -> str | None:
    """从仓库根的 pyproject.toml 读 version；不在源码树里返回 None。"""
    import re

    for parent in parents:
        candidate = parent / "pyproject.toml"
        if not candidate.is_file():
            continue
        try:
            text = candidate.read_text(encoding="utf-8")
        except OSError:
            return None
        m = re.search(r'^version = "([^"]+)"', text, re.M)
        return m.group(1) if m else None
    return None


__version__ = _detect_version()

__all__ = ["Probatrix", "Field", "param_meta", "template", "TemplateMeta", "__version__"]
