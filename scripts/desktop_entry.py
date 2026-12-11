"""Windowed, local-machine-only entry for the existing AstraChat WebView2 shell.

Only this stdlib wrapper is frozen. The project, its credentials, its UI, and
its native Python environment stay on disk and are not imported at build time.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys

NATIVE_PYTHON = Path(".runtime/wechat-native/.venv/Scripts/pythonw.exe")
LAUNCHER = Path("scripts/astrbot_launcher.py")


class EntryError(RuntimeError):
    """An actionable entry error that must be visible in a windowed build."""


class EntryParser(argparse.ArgumentParser):
    def error(self, message):
        raise EntryError(f"启动参数有误：{message}\n请使用 --project-root 指定项目的绝对路径。")


def absolute_root(value: str | Path) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise EntryError(f"项目目录必须是绝对路径：{value}")
    return path.resolve()


def resolve_project_root(project_root: str | Path | None = None) -> Path:
    """Explicit target > embedded build target > source/executable location.

    A missing explicit/embedded target is an error, not permission to select a
    different deployment. In particular, never fall back to the caller's cwd.
    """
    if project_root is not None:
        return absolute_root(project_root)
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parents[1]

    bundle = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    metadata = bundle / "desktop-target.json"
    if metadata.exists():
        try:
            document = json.loads(metadata.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise EntryError("无法读取入口的构建目标，请重新构建或使用 --project-root。") from exc
        target = document.get("project_root") if isinstance(document, dict) else None
        if not isinstance(target, str) or not target.strip():
            raise EntryError("入口的构建目标无效，请重新构建或使用 --project-root。")
        return absolute_root(target)

    directory = Path(sys.executable).resolve().parent
    # Adjacent entry, adjacent project, or the normal project/dist/local-desktop layout.
    candidates = (directory, directory / "astrbot-roleplay", *tuple(directory.parents)[:2])
    for candidate in candidates:
        if (candidate / LAUNCHER).is_file():
            return candidate
    raise EntryError("找不到本机项目目录。请使用 --project-root 指定 D 盘项目的绝对路径。")


def build_launch_command(root: Path) -> list[str]:
    pythonw = root / NATIVE_PYTHON
    launcher = root / LAUNCHER
    missing = []
    if not launcher.is_file():
        missing.append(f"控制台入口：{launcher}")
    if not pythonw.is_file():
        missing.append(f"本机 Pythonw：{pythonw}")
    if missing:
        raise EntryError("缺少本机运行资源：\n" + "\n".join(missing)
                         + "\n\n请恢复对应文件或修正 --project-root；无需重新登录或删除账号数据。")
    return [str(pythonw), "-X", "utf8", str(launcher)]


def child_environment(root: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items()
           if key not in {"PYTHONHOME", "PYTHONPATH", "_MEIPASS2"} and not key.startswith("_PYI_")}
    env.update({
        "VIRTUAL_ENV": str((root / NATIVE_PYTHON).parent.parent),
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    return env


def reset_dll_search_path() -> None:
    # PyInstaller's bundled Python DLLs must not leak into the external pythonw.
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        reset = ctypes.windll.kernel32.SetDllDirectoryW
        reset.argtypes = [ctypes.c_wchar_p]
        reset.restype = ctypes.c_int
        if not reset(None):
            raise EntryError("无法恢复 Windows DLL 搜索路径，请关闭入口后重试。")


def show_message(message: str, *, error: bool = True) -> None:
    if sys.platform == "win32":
        message_box = ctypes.windll.user32.MessageBoxW
        message_box.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
        message_box.restype = ctypes.c_int
        message_box(None, message, "AstraChat", (0x10 if error else 0x40) | 0x10000)
    elif sys.stderr is not None:
        print(message, file=sys.stderr)


def launch_console(root: Path) -> int:
    command = build_launch_command(root)
    log_path = root / "dist/local-desktop/launcher.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    reset_dll_search_path()
    # Wait so import failures and other nonzero shell exits are not invisible.
    # CREATE_NO_WINDOW suppresses a console, not the WebView2 application window.
    with log_path.open("a", encoding="utf-8") as log:
        process = subprocess.Popen(
            command, cwd=str(root), shell=False,
            stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            env=child_environment(root),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        exit_code = process.wait()
    if exit_code:
        raise EntryError(f"控制台异常退出（退出码 {exit_code}）。\n"
                         f"请检查本机 Python、WebView2 及控制台资源。\n错误记录：{log_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        parser = EntryParser(prog="AstraChat", add_help=False, allow_abbrev=False)
        parser.add_argument("--project-root")
        parser.add_argument("-h", "--help", action="store_true")
        args = parser.parse_args(argv)
        if args.help:
            show_message("AstraChat 本机控制台入口\n\n"
                         "AstraChat.exe [--project-root 项目绝对路径]\n"
                         "默认使用构建时的 D 盘项目；不自动启动机器人或发送消息。", error=False)
            return 0
        if sys.platform != "win32":
            raise EntryError("此桌面入口仅支持当前 Windows 电脑。")
        return launch_console(resolve_project_root(args.project_root))
    except (EntryError, OSError, ValueError) as exc:
        show_message(f"无法打开 AstraChat。\n\n{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
