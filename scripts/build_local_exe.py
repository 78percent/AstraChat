"""Build a local-only Windows entry; never execute the resulting application.

All build dependencies, caches, temporary files and deliverables are isolated
under <project>/dist/local-desktop. No runtime environment is modified.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

if __package__:
    from .desktop_entry import EntryError, absolute_root, build_launch_command
else:
    from desktop_entry import EntryError, absolute_root, build_launch_command

PYINSTALLER_VERSION = "6.22.3"


def build_environment(output: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items()
           if key not in {"PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "_MEIPASS2"}
           and not key.startswith("_PYI_")}
    temporary = output / "_build/tmp"
    cache = output / "_build/pyinstaller-cache"
    temporary.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    env.update({
        "TEMP": str(temporary), "TMP": str(temporary),
        "PYINSTALLER_CONFIG_DIR": str(cache),
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
    })
    return env


def pyinstaller_command(root: Path, python: Path, metadata: Path) -> list[str]:
    output = root / "dist/local-desktop"
    command = [
        str(python), "-B", "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--windowed", "--noupx",
        "--name", "AstraChat",
        "--distpath", str(output),
        "--workpath", str(output / "_build/work"),
        "--specpath", str(output / "_build/spec"),
        "--add-data", f"{metadata}:.",
    ]
    icon = root / "console-ui/public/astrchat-icon.ico"
    if icon.is_file():
        command.extend(["--icon", str(icon)])
    command.append(str(root / "scripts/desktop_entry.py"))
    return command


def sha256(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def build(root: Path) -> Path:
    if sys.platform != "win32":
        raise EntryError("请在当前 Windows 电脑构建本机 EXE。")
    build_launch_command(root)  # Validate paths only: do not import/run the launcher.
    entry = root / "scripts/desktop_entry.py"
    if not entry.is_file():
        raise EntryError(f"缺少待构建入口：{entry}")
    output = root / "dist/local-desktop"
    environment = build_environment(output)
    venv = output / "_build/venv"
    python = venv / "Scripts/python.exe"
    if not python.is_file():
        subprocess.run(
            [sys._base_executable, "-B", "-m", "venv", str(venv)],
            cwd=output, env=environment, check=True,
        )
    subprocess.run([
        str(python), "-B", "-m", "pip", "--isolated", "--disable-pip-version-check",
        "--no-input", "--no-cache-dir", "install", "--index-url", "https://pypi.org/simple",
        "--only-binary=:all:", "--no-compile", f"PyInstaller=={PYINSTALLER_VERSION}",
    ], cwd=output, env=environment, check=True)
    metadata = output / "_build/desktop-target.json"
    metadata.write_text(json.dumps({"project_root": str(root)}, ensure_ascii=False) + "\n", encoding="utf-8")
    subprocess.run(pyinstaller_command(root, python, metadata), cwd=output, env=environment, check=True)
    executable = output / "AstraChat.exe"
    digest = sha256(executable)
    (output / "AstraChat.exe.sha256").write_text(f"{digest}  AstraChat.exe\n", encoding="ascii")
    packages = subprocess.run(
        [str(python), "-B", "-m", "pip", "--isolated", "--disable-pip-version-check", "freeze", "--all"],
        cwd=output, env=environment, check=True, capture_output=True, text=True, encoding="utf-8",
    ).stdout
    (output / "_build/installed-build-packages.txt").write_text(packages, encoding="utf-8")
    receipt = {
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "project_root": str(root), "executable": str(executable),
        "sha256": digest, "size_bytes": executable.stat().st_size,
        "builder": f"PyInstaller {PYINSTALLER_VERSION}", "python": sys.version,
        "entry_sha256": sha256(entry),
        "build_script_sha256": sha256(Path(__file__)),
        "launcher_command": build_launch_command(root),
        "exe_launched_by_build": False,
        "live_acceptance": "Pending parent UI/runtime integration; no robot or messaging verification.",
    }
    (output / "build-info.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Built: {executable}\nSHA256: {digest}\nEXE not launched.")
    return executable


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", help="Absolute local deployment path; defaults to this script's project.")
    args = parser.parse_args(argv)
    try:
        root = absolute_root(args.project_root) if args.project_root is not None else Path(__file__).resolve().parents[1]
        build(root)
    except (EntryError, OSError, subprocess.CalledProcessError) as exc:
        print(f"Build failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
