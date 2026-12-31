"""AstraChat: native WebView2 window for the local console."""
from __future__ import annotations
import json
import argparse
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.wechat_desktop_gui import WindowLease, DATA

URL = 'http://127.0.0.1:5178/'
APP_NAME = 'AstraChat'
APP_ID = 'AstraChat.Desktop.Console'
APP_ICON = ROOT / 'console-ui/public/astrchat-icon.ico'


def configure_window_icon(window):
    # before_show runs on the WinForms UI thread after the native form exists.
    # Setting Form.Icon supplies both WM_GETICON sizes and the taskbar image.
    from System.Drawing import Icon
    window.native.Icon = Icon(str(APP_ICON))


def request(path, data=None):
    req = urllib.request.Request(URL + path, data=json.dumps(data).encode() if data is not None else None,
                                 headers={'X-Console-Read': '1', 'X-Console-Write': '1', 'Content-Type': 'application/json'})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as response:
        return json.load(response)


def require_server_project(health):
    project = health.get('projectRoot')
    if not isinstance(project, str) or not project or Path(project).resolve() != ROOT:
        raise RuntimeError('console_server_project_mismatch')


def server_python():
    # The stdlib native venv is relocatable after pyvenv.cfg is repaired;
    # copied uv launchers can still embed the previous project's interpreter.
    python = ROOT / '.runtime/wechat-native/.venv/Scripts/pythonw.exe'
    if not python.is_file():
        raise RuntimeError('console_python_missing')
    return python


def ensure_server():
    try:
        health = request('__preview_health')
        if health.get('app') == 'mitsuha-console' and health.get('version', 0) >= 4:
            require_server_project(health)
            return
        if health.get('app') != 'mitsuha-console':
            raise RuntimeError('console_server_version_mismatch')
        status = request('api/launcher')
        if status.get('active') or status.get('needsCleanup'):
            raise RuntimeError('console_upgrade_requires_stopped_robot')
        upgrade_idle_server()
    except OSError:
        python = server_python()
        subprocess.Popen([str(python), '-X', 'utf8', str(ROOT / 'scripts/serve_console_preview.py')], cwd=ROOT,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    for _ in range(40):
        time.sleep(.25)
        try:
            health = request('__preview_health')
            if health.get('app') == 'mitsuha-console' and health.get('version', 0) >= 4:
                require_server_project(health)
                return
        except OSError:
            pass
    raise RuntimeError('console_server_unavailable')


def upgrade_idle_server():
    """Replace only this project's positively identified idle preview process."""
    if sys.platform != 'win32':
        raise RuntimeError('console_server_version_mismatch')
    script = str(ROOT / 'scripts/serve_console_preview.py').replace("'", "''")
    project = (str(ROOT) + os.sep).replace("'", "''")
    code = ("$listener = Get-NetTCPConnection -LocalPort 5178 -State Listen -ErrorAction Stop; "
            "$ids = @($listener.OwningProcess | Select-Object -Unique); "
            "if ($ids.Count -ne 1) { exit 2 }; "
            "$target = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $ids[0]); "
            f"$absolute = $target.CommandLine -like ('*' + '{script}' + '*'); "
            f"$projectPython = $target.ExecutablePath -and $target.ExecutablePath.StartsWith('{project}', [StringComparison]::OrdinalIgnoreCase); "
            r"""$relative = $projectPython -and $target.CommandLine -match '(?:^|[\s"])scripts[\\/]serve_console_preview\.py(?:[\s"]|$)'; """
            "if ($target.Name -notin @('python.exe','pythonw.exe') -or -not ($absolute -or $relative)) { exit 3 }; "
            "Stop-Process -Id $target.ProcessId -ErrorAction Stop")
    from scripts import start_wechat_desktop as startup
    # Prevent a concurrent start from acquiring an owner during the upgrade.
    try:
        with startup.single_bridge(DATA / 'desktop-start.lock'):
            result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', code],
                capture_output=True, timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except startup.BridgeError:
        raise RuntimeError('console_upgrade_requires_stopped_robot') from None
    if result.returncode:
        raise RuntimeError('console_server_version_mismatch')
    python = server_python()
    subprocess.Popen([str(python), '-X', 'utf8', str(ROOT / 'scripts/serve_console_preview.py')], cwd=ROOT,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


_STARTUP_ERRORS = {
    'console_server_project_mismatch': '当前控制台服务来自旧版本或其他项目目录。请先在原控制台停止机器人并关闭旧服务，再打开本目录的控制台。',
    'console_upgrade_requires_stopped_robot': '控制台更新已就绪。请先在原控制台手动停止机器人，再重新打开；当前服务未被关闭。',
    'console_python_missing': '缺少控制台所需的 Python 运行环境，请先按照说明安装本机依赖后重试。',
    'console_server_unavailable': '本机控制台服务启动失败或未能在预期时间内响应，请检查端口 5178 是否被占用并查看日志文件。',
    'console_server_version_mismatch': '检测到版本不匹配的控制台服务仍在运行，请先关闭旧服务后重新打开。',
}


def startup_error_message(code: str) -> str:
    return _STARTUP_ERRORS.get(code, f'控制台启动失败（{code or "unknown"}），请查看日志文件后重试。')


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--verify-hidden', action='store_true', help='Load WebView2 without showing a window or changing robot lifecycle')
    args = parser.parse_args(argv)
    DATA.mkdir(parents=True, exist_ok=True)
    if sys.stderr is None:
        log = (DATA / 'console-window.log').open('a', encoding='utf-8', buffering=1)
        sys.stdout = sys.stderr = log
    # The old Tk window may still be supervising an existing robot session.
    # Keep service ownership intact while allowing the new console to open.
    lease = None if args.verify_hidden else WindowLease('console-window')
    if lease is not None and not lease.acquire():
        return 0
    try:
        try:
            ensure_server()
        except RuntimeError as exc:
            if sys.platform == 'win32' and not args.verify_hidden:
                import ctypes
                ctypes.windll.user32.MessageBoxW(None, startup_error_message(str(exc)), APP_NAME, 0x40)
                return 1
            raise
        if sys.platform == 'win32':
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        import webview
        window = webview.create_window(APP_NAME, URL + '#/home', width=1280, height=860,
                                       min_size=(760, 540), background_color='#000000', text_select=True,
                                       hidden=args.verify_hidden)
        window.events.before_show += lambda: configure_window_icon(window)
        if args.verify_hidden:
            result = ROOT / 'reports/local-desktop/desktop-window-check.json'
            result.parent.mkdir(parents=True, exist_ok=True)
            def loaded_check():
                result.write_text(json.dumps({'loaded': True, 'engine': 'edgechromium', 'hidden': True,
                                               'title': window.title, 'appId': APP_ID,
                                               'iconSize': [window.native.Icon.Width, window.native.Icon.Height],
                                               'iconPath': str(APP_ICON),
                                               'url': URL + '#/home', 'checkedAt': time.time()}), encoding='utf-8')
                window.destroy()
            window.events.loaded += loaded_check
            webview.start(gui='edgechromium', private_mode=False, storage_path=str(DATA / 'console-webview-check'))
            return 0
        def attach_services():
            request('api/launcher', {'action': 'claim', 'ownerPid': os.getpid()})
        window.events.loaded += attach_services
        window_closed = threading.Event()

        def closing():
            window_closed.set()
            return True

        def watch():
            while not window_closed.wait(.4):
                show = lease.show_path
                if show.exists():
                    show.unlink(missing_ok=True)
                    window.restore()
                    window.show()
        window.events.closing += closing
        webview.start(watch, gui='edgechromium', private_mode=False, storage_path=str(DATA / 'console-webview'))
    finally:
        if lease is not None:
            lease.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
