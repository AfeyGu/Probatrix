"""构建 Windows x64 便携版。解压后从 Probatrix.exe 启动，目标机需要 WebView2。

在 Windows 上使用 Python 3.11+、build 与 Rust MSVC 工具链构建。
产物含 Tauri 窗口、嵌入式 Python、示例模板（单文件与文件夹两种布局）、
用户手册（docs/manual）和使用说明。
构建时联网准备运行时与依赖，使用时可离线运行内置示例。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
import urllib.request
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent.parent
RELEASE = ROOT / "release"
TAURI = ROOT / "src-tauri"
WINDOWS_TARGET = "x86_64-pc-windows-msvc"
PY_VERSION = "3.12.10"
PY_OFFICIAL = "https://www.python.org/ftp/python"
PREINSTALL = ["numpy", "scipy", "pandas", "matplotlib", "openpyxl"]

#: 使用说明.txt 指向的手册（docs/manual 下按阅读顺序编号）
MANUAL_ENTRY = "01-使用说明.md"
MANUAL_GUIDE = "02-模板开发指南.md"

#: 打包 examples/ 时排除的目录名：Python 缓存不进包（以 . 开头的版本库目录也被排除）
EXCLUDED_DIR_NAMES = {"__pycache__"}
#: 打包 examples/ 时排除的编译产物扩展名
EXCLUDED_SUFFIXES = {".pyc", ".pyo"}

#: `--force` 跳过 preflight 的前置检查（仅供本地试构建）
_force = False


def version() -> str:
    with open(ROOT / "pyproject.toml", "rb") as f:
        ver = tomllib.load(f).get("project", {}).get("version")
    if not ver:
        raise SystemExit("pyproject.toml 的 [project] 段里找不到 version")
    return ver


def build_wheel(output: Path) -> Path:
    print("==> 构建 wheel")
    # 从源码归档构建 wheel，隔离工作树 build/ 中的旧包文件。
    subprocess.run([sys.executable, "-m", "build", "--outdir", str(output)],
                   cwd=ROOT, check=True)
    wheels = list(output.glob("probatrix-*.whl"))
    if len(wheels) != 1:
        raise SystemExit(f"应生成一个 Probatrix wheel，找到 {len(wheels)} 个")
    return wheels[0]


def build_desktop() -> Path:
    print("==> 构建 Tauri 桌面程序")
    target_dir = Path(os.environ.get("CARGO_TARGET_DIR") or TAURI / "target").resolve()
    subprocess.run(["cargo", "build", "--release", "--locked",
                    "--manifest-path", str(TAURI / "Cargo.toml"),
                    "--target", WINDOWS_TARGET, "--target-dir", str(target_dir)],
                   cwd=ROOT, check=True)
    return target_dir / WINDOWS_TARGET / "release" / "Probatrix.exe"


def fetch_embed_python(dest: Path, download: Path) -> None:
    url = f"{PY_OFFICIAL}/{PY_VERSION}/python-{PY_VERSION}-embed-amd64.zip"
    print(f"    下载 {url}")
    with urllib.request.urlopen(url, timeout=120) as source, download.open("wb") as target:
        shutil.copyfileobj(source, target)
    shutil.unpack_archive(download, dest)
    if not (dest / "python.exe").is_file():
        raise SystemExit(f"解压结果异常：{dest} 下没有 python.exe")


def setup_python(python_dir: Path) -> Path:
    """启用 site、装 pip：把嵌入版变成可 pip 管理的完整运行环境。返回 python.exe。"""
    minor = PY_VERSION.rsplit(".", 1)[0].replace(".", "")  # "3.12.10" -> "312"
    pth = python_dir / f"python{minor}._pth"
    text = pth.read_text(encoding="utf-8")
    if "#import site" not in text:
        raise SystemExit(f"{pth.name} 内容异常：找不到 #import site")
    pth.write_text(text.replace("#import site", "import site"), encoding="utf-8")

    exe = python_dir / "python.exe"
    # pip 是纯 Python：用构建机的 pip --target 直装进包内，不依赖 get-pip.py
    subprocess.run([sys.executable, "-m", "pip", "install", "--no-warn-script-location",
                    "--target", str(python_dir / "Lib" / "site-packages"), "pip"],
                   check=True)
    r = subprocess.run([str(exe), "-m", "pip", "--version"],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise SystemExit(f"包内 pip 不可用：{r.stderr}")
    return exe


def preinstall(python_exe: Path, whl: Path) -> None:
    """用预构建 wheel 安装 Probatrix 及常用模板库。"""
    subprocess.run([str(python_exe), "-m", "pip", "install", "--only-binary=:all:",
                    "--no-warn-script-location", "--progress-bar", "off",
                    str(whl), *PREINSTALL], check=True)


def verify_runtime(python_exe: Path) -> None:
    code = ("import probatrix.desktop, numpy, scipy, pandas, matplotlib, openpyxl\n"
            "print('Probatrix ' + probatrix.__version__)")
    subprocess.run([str(python_exe), "-c", code], check=True,
                   timeout=60, cwd=python_exe.parent)
    subprocess.run([str(python_exe), "-m", "pip", "check"], check=True, timeout=60)


def trim_site_packages(python_dir: Path) -> None:
    """剔除各库自带的 tests/ 目录（不参与运行，zip 体积可减约三分之一）。"""
    site_dir = python_dir / "Lib" / "site-packages"
    n = 0
    for d in list(site_dir.rglob("tests")):
        if d.is_dir():
            shutil.rmtree(d)
            n += 1
    print(f"    已剔除 {n} 个 tests 目录")


def copy_examples(dest: Path) -> None:
    """把 examples/ 整树复制进包：单文件模板、文件夹模板（<名>/template.py）与配套资源。

    模板发现规则只在 loader 里维护一份，打包这边不抄——整树复制是它的超集：
    根目录数据模块（如 Hsteel.py）、根目录资源，以及文件夹模板里的
    images/、data/、*.md 都要跟着走；多带的非入口文件不影响加载，
    漏带资源却会让模板一运行就找不到文件。缓存与版本库文件不进包。
    """
    source = ROOT / "examples"
    dest.mkdir(parents=True)
    for path in sorted(source.rglob("*")):
        rel = path.relative_to(source)
        if any(p in EXCLUDED_DIR_NAMES or p.startswith(".") for p in rel.parts):
            continue
        if path.is_file() and path.suffix in EXCLUDED_SUFFIXES:
            continue
        target = dest / rel
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def assemble(app: Path, exe: Path, tag: str) -> None:
    print("==> 组装便携目录")
    site = app / "python" / "Lib" / "site-packages" / "probatrix"
    for rel in ("web/index.html", "vendor/katex/katex.min.css"):
        if not (site / rel).is_file():
            raise SystemExit(f"包内缺少 {rel}。请先在 web/ 下执行 npm run build。")
    manual = ROOT / "docs" / "manual"
    for name in (MANUAL_ENTRY, MANUAL_GUIDE):
        if not (manual / name).is_file():
            raise SystemExit(f"docs/manual 下缺少 {name}（使用说明.txt 指向它）")
    copy_examples(app / "examples")
    shutil.copy2(exe, app / "Probatrix.exe")
    shutil.copytree(manual, app / "docs" / "manual")
    (app / "使用说明.txt").write_text(
        f"""Probatrix {tag} · Windows x64 便携版

在已安装 Microsoft Edge WebView2 Runtime 的 Windows 10/11 x64 上，完整解压后双击
Probatrix.exe。移动时请保留整个目录。Python {PY_VERSION}、计算界面、常用计算库和
示例模板均随包提供，运行内置示例无需联网。导出时可在菜单勾选「导出离线版」。

自己做模板有两种放法，都放在 examples/ 下，重启 Probatrix 后出现在模板列表里：
  1) 单文件：examples/我的模板.py
  2) 文件夹：examples/我的模板/template.py
     图片、数据表、报告片段等资源放同一个文件夹里（images/、data/、report.md），
     文件夹里的私有模块在 template.py 中写相对导入 from .materials import 表。
     文件夹名就是模板 id 前缀：examples/steel/template.py 里的 calc() 叫 steel.calc。
单文件模板旁边放的数据表可用普通 import 引用（import Hsteel）。

模板需要额外的库时，退出 Probatrix，在解压目录用包内 Python 安装（把「包名」换成
模板文档里的 PyPI 包名）：
  .\\python\\python.exe -m pip install 包名

工程请保存为 .pbproj 文件，重启后可重新打开。日志位于
%LOCALAPPDATA%\\io.github.afeygu.probatrix\\logs\\probatrix-desktop.log。
入门与界面操作见 docs/manual/{MANUAL_ENTRY}，写模板见 docs/manual/{MANUAL_GUIDE}。
""", encoding="utf-8")


def preflight(tag: str) -> None:
    """构建前置检查：挡住「同名不同内容」与「包里缺东西」两类事故。

    两类事故都真实发生过，且发生时没有任何提示：

    1. a16 被打过两次包（12-02 无表格支持、12-04 有表格支持），`release/`
       被 gitignore，脚本每次构建都是干净的，不知道这个版本号已发布过，
       最终靠人工加 commit 后缀区分——两份都叫 a16，谁新谁旧全靠记忆。
    2. a16-7d9dcc4 打包时 `examples/gzp.py` 还没提交，包里就没带上该模板，
       但这个包的前端是新的，于是「模板列表里找不到管桩」极难归因。

    因此要求：目标版本号未被占用（否则请升版），且工作区干净（否则包里
    会掺入未提交/半提交的内容）。跳过检查用 --force，仅用于本地试构建。
    """
    zip_path = RELEASE / f"probatrix-{tag}-windows-x64-portable.zip"
    if zip_path.exists() and not _force:
        raise SystemExit(
            f"版本 {tag} 的便携包已存在：{zip_path.name}\n"
            f"发布内容变了就升版本号（pyproject.toml），不要覆盖同名旧包——"
            f"两份内容不同的 {tag} 无法从文件名区分。\n"
            f"确实要重按同版本试构建，加 --force。"
        )
    if _force:
        return
    status = _git_status()
    if status is None:
        print("!! 警告：无法读取 git 状态（不是仓库或无 git），跳过工作区检查")
        return
    if status:
        lines = "\n".join(status[:20])
        more = f"\n… 另有 {len(status) - 20} 项" if len(status) > 20 else ""
        raise SystemExit(
            f"工作区不干净，包内容会与任何提交都对不上：\n{lines}{more}\n"
            f"提交后再打包（或加 --force 仅作本地试构建）。"
        )


def _git_status() -> list[str] | None:
    """`git status --porcelain` 的可变项；非仓库/无 git 返回 None。

    忽略 `?? .sisyph/` 这类已被 .gitignore 覆盖的条目——porcelain 本来就不列
    它们，这里无需额外过滤。
    """
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return [line for line in out.stdout.splitlines() if line.strip()]


def main() -> None:
    global _force
    if sys.platform != "win32":
        raise SystemExit("请在 Windows 上构建便携包。")
    tag = version()
    _force = "--force" in sys.argv[1:]
    preflight(tag)
    print(f"==> Probatrix Windows x64 便携版 {tag}（内置 Python {PY_VERSION}）")
    RELEASE.mkdir(exist_ok=True)
    zip_path = RELEASE / f"probatrix-{tag}-windows-x64-portable.zip"
    with TemporaryDirectory(prefix="probatrix-build-", dir=RELEASE) as tmp:
        work = Path(tmp)
        exe = build_desktop()
        whl = build_wheel(work / "wheel")
        app = work / "app"
        pydir = app / "python"
        print(f"==> 准备内置 Python {PY_VERSION}")
        fetch_embed_python(pydir, work / "python-embed.zip")
        pyexe = setup_python(pydir)
        print("==> 预装 Probatrix 及常用模板库")
        preinstall(pyexe, whl)
        trim_site_packages(pydir)
        verify_runtime(pyexe)
        assemble(app, exe, tag)
        print("==> 压缩 zip")
        archive = work / zip_path.name
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(app.rglob("*")):
                if path.is_file():
                    zf.write(path, path.relative_to(app).as_posix())
        archive.replace(zip_path)
    size_mb = zip_path.stat().st_size / 1024 / 1024
    print(f"\n完成：{zip_path}（{size_mb:.1f} MiB）")


if __name__ == "__main__":
    main()
