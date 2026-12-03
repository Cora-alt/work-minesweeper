"""Work Minesweeper 原生桌面软件入口（PyWebView 独立窗口 + 独立子进程 Streamlit 服务）。"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

from minesweeper.user_settings import (
    ensure_user_workspace_initialized,
    get_bundle_root,
    is_frozen_app,
)


def _pick_free_port(preferred: int = 8501) -> int:
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return int(s.getsockname()[1])
            except OSError:
                continue
    return preferred


def _wait_for_health(port: int, proc: subprocess.Popen[bytes], timeout_sec: float = 30.0) -> bool:
    deadline = time.time() + timeout_sec
    url = f"http://127.0.0.1:{port}/_stcore/health"
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def _resolve_web_app_path() -> Path:
    bundle = get_bundle_root()
    candidates = [
        bundle / "src" / "minesweeper" / "web_app.py",
        bundle / "minesweeper" / "web_app.py",
        Path(__file__).resolve().parent / "web_app.py",
    ]
    for p in candidates:
        if p.exists():
            return p
    raise FileNotFoundError(f"无法定位 web_app.py，已检查：{candidates}")


def _run_streamlit_server_main(port: int) -> None:
    """在独立子进程的主线程中运行 Streamlit，彻底避免非主线程注册 signal 报错。"""
    ensure_user_workspace_initialized()
    app_path = _resolve_web_app_path()
    os.environ["STREAMLIT_SERVER_HEADLESS"] = "true"
    os.environ["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] = "false"
    os.environ["STREAMLIT_GLOBAL_DEVELOPMENT_MODE"] = "false"

    from streamlit.web import cli as stcli

    sys.argv = [
        "streamlit",
        "run",
        str(app_path),
        "--server.address",
        "127.0.0.1",
        "--server.port",
        str(port),
        "--server.headless",
        "true",
        "--browser.gatherUsageStats",
        "false",
        "--global.developmentMode",
        "false",
    ]
    stcli.main(standalone_mode=False)


def _spawn_server_subprocess(port: int) -> subprocess.Popen[bytes]:
    if is_frozen_app():
        cmd = [sys.executable, "--server-only", "--port", str(port)]
    else:
        cmd = [sys.executable, "-m", "minesweeper.desktop", "--server-only", "--port", str(port)]

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        creationflags=creationflags,
    )


def _terminate_server(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        else:
            proc.terminate()
            proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--server-only", action="store_true")
    parser.add_argument("--port", type=int, default=8501)
    args, _ = parser.parse_known_args()

    if args.server_only:
        _run_streamlit_server_main(args.port)
        return

    ensure_user_workspace_initialized()
    port = _pick_free_port(args.port)
    url = f"http://127.0.0.1:{port}"
    server_proc = _spawn_server_subprocess(port)

    if not _wait_for_health(port, server_proc, timeout_sec=30.0):
        _terminate_server(server_proc)
        print(f"[ERROR] 本地服务未能在 30 秒内就绪: {url}", file=sys.stderr)
        sys.exit(1)

    try:
        import webview

        webview.create_window(
            title="轻小说 / 漫画 / 动漫扫雷助手 · Work Minesweeper",
            url=url,
            width=1360,
            height=880,
            min_size=(1024, 680),
        )
        webview.start()
    except ImportError:
        webbrowser.open(url)
        try:
            server_proc.wait()
        except KeyboardInterrupt:
            pass
    finally:
        _terminate_server(server_proc)


if __name__ == "__main__":
    main()
