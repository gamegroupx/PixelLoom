#!/usr/bin/env python3
"""PixelLoom 安装器（跨平台，只用标准库）。

    python install.py                 在项目目录创建 .venv 并安装依赖（推荐）
    python install.py --check         只体检，不安装
    python install.py --system        装进当前解释器（适合已激活的 conda / venv 环境）
    python install.py --env PATH      装进指定的既有环境目录

装完之后：
    python install.py 会告诉你下一步怎么启动；也可以直接双击 start 脚本。
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path
from typing import NoReturn

ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"
MIN_PYTHON = (3, 10)


def fail(message: str) -> NoReturn:
    print(f"\n✘ {message}", file=sys.stderr)
    raise SystemExit(1)


def version_help(current: str = "", extra: str = "") -> str:
    cur = f"当前是 Python {current}。" if current else ""
    lines = [
        f"PixelLoom 需要 Python 3.10 或更高版本。{cur}",
        "请先安装 Python 3.10+：",
        "  macOS / Windows：从 https://www.python.org/downloads/ 下载 Python 3.11 或更新版本安装",
        "    （Windows 安装时勾选 “Add python.exe to PATH”）",
        "  macOS 也可以用 Homebrew：brew install python@3.12",
        "装好后用新版本重新运行本脚本（python install.py）；如果机器上已有较新的 Python，也可以用它直接运行。",
    ]
    if extra:
        lines.append(extra)
    return "\n".join(lines)


def py_version(python: Path) -> tuple[int, int] | None:
    try:
        out = subprocess.run(
            [str(python), "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        major, minor = out.split(".")
        return int(major), int(minor)
    except Exception:  # noqa: BLE001
        return None


def _ver_text(ver: tuple[int, int] | None) -> str:
    return f"{ver[0]}.{ver[1]}" if ver else "未知"


def venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def run(cmd: list[str], **kwargs) -> None:
    print("→ " + " ".join(str(c) for c in cmd))
    subprocess.run(cmd, check=True, **kwargs)


def ensure_venv(venv_dir: Path) -> Path:
    python = venv_python(venv_dir)
    if python.exists():
        ver = py_version(python)
        if ver is not None and ver >= MIN_PYTHON:
            print(f"复用已有环境：{venv_dir}")
            return python
        print(f"已有环境 {venv_dir} 使用的是 Python {_ver_text(ver)}，低于 3.10，删除后重新创建…")
        shutil.rmtree(venv_dir, ignore_errors=True)
    print(f"创建虚拟环境：{venv_dir}")
    venv.EnvBuilder(with_pip=True, clear=False).create(str(venv_dir))
    if not python.exists():
        fail("虚拟环境创建失败，没找到解释器")
    ver = py_version(python)
    if ver is None or ver < MIN_PYTHON:
        fail(version_help(_ver_text(ver)))
    return python


def check_python(python: Path) -> bool:
    version = ""
    try:
        version = subprocess.run(
            [str(python), "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        ok = tuple(int(x) for x in version.split(".")) >= MIN_PYTHON
    except Exception:  # noqa: BLE001
        ok = False
    try:
        deps = subprocess.run(
            [str(python), "-c", "import fastapi, uvicorn, numpy, PIL"],
            capture_output=True,
        ).returncode == 0
    except Exception:  # noqa: BLE001
        deps = False
    print(f"Python {version or '?'}：{'✔' if ok else '✘ 需要 3.10+'}；运行依赖：{'✔' if deps else '✘ 未安装'}")
    return ok and deps


def install_deps(python: Path) -> None:
    run([str(python), "-m", "pip", "install", "--upgrade", "pip"])
    run([str(python), "-m", "pip", "install", "-r", str(REQUIREMENTS)])
    run([str(python), "-m", "pip", "install", "-e", str(ROOT)])


def main() -> int:
    parser = argparse.ArgumentParser(description="安装 PixelLoom 运行环境")
    parser.add_argument("--check", action="store_true", help="只检查运行环境，不安装")
    parser.add_argument("--system", action="store_true", help="安装到当前 Python 解释器")
    parser.add_argument("--env", default="", help="安装到指定的既有环境目录")
    args = parser.parse_args()

    if args.env:
        target_python = venv_python(Path(args.env).expanduser().resolve())
        if not target_python.exists():
            fail(f"找不到环境解释器：{target_python}")
    elif args.system:
        target_python = Path(sys.executable)
    else:
        target_python = venv_python(VENV_DIR)

    if args.check:
        if not args.system and not args.env and not target_python.exists():
            target_python = Path(sys.executable)
        return 0 if check_python(target_python) else 1

    if not args.system and not args.env:
        sys_ver = py_version(Path(sys.executable))
        if sys_ver is None or sys_ver < MIN_PYTHON:
            fail(version_help(_ver_text(sys_ver)))
        target_python = ensure_venv(VENV_DIR)
    elif args.env or args.system:
        ver = py_version(target_python)
        if ver is None or ver < MIN_PYTHON:
            extra = f"目标解释器：{target_python}"
            fail(version_help(_ver_text(ver), extra))

    install_deps(target_python)

    print("\n✔ 安装完成")
    print("下一步：")
    print(f"  {target_python} -m pixelloom serve --open    # 启动本地服务（浏览器会自动打开）")
    print(f"  {target_python} -m pixelloom mcp            # 启动 MCP Server（stdio）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
