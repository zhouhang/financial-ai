"""自启本机 Chrome 并暴露仅绑 127.0.0.1 的 CDP 端口,供 Playwright connect_over_cdp 接管。

阶段1:不再由 Playwright 直接 launch Chrome,而是 browser-agent 以普通本机程序方式启动
Google Chrome(持久化 user-data-dir + --remote-debugging-port 仅绑 127.0.0.1),再让
Playwright attach。这样浏览器进程特征更接近普通用户启动,且 CDP 不对外暴露。
"""
from __future__ import annotations

import logging
import os
import platform
import signal
import shlex
import shutil
import socket
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_MAC_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
_WIN_CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]
_LINUX_CHROME_CANDIDATES = ["google-chrome", "google-chrome-stable", "chrome", "chromium", "chromium-browser"]


def resolve_chrome_binary(channel: str = "chrome") -> str:
    """定位本机 Chrome 可执行文件;env BROWSER_AGENT_CHROME_BINARY 优先。"""
    override = os.getenv("BROWSER_AGENT_CHROME_BINARY", "").strip()
    if override:
        return override
    system = platform.system()
    if system == "Darwin":
        return _MAC_CHROME
    if system == "Windows":
        for path in _WIN_CHROME_CANDIDATES:
            if os.path.exists(path):
                return path
        return _WIN_CHROME_CANDIDATES[0]
    for name in _LINUX_CHROME_CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    return "google-chrome"


def pick_free_port() -> int:
    """取一个本机空闲端口(绑 127.0.0.1:0 后释放)。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def build_chrome_args(
    *,
    binary: str,
    user_data_dir: str,
    port: int,
    headless: bool,
    window_width: int = 0,
    window_height: int = 0,
    window_x: int = 0,
    window_y: int = 0,
) -> list[str]:
    """拼启动参数:仅绑 127.0.0.1 的 CDP 端口 + 持久化 profile + 默认 headed。"""
    args = [
        binary,
        f"--user-data-dir={user_data_dir}",
        f"--remote-debugging-port={port}",
        "--remote-debugging-address=127.0.0.1",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
    ]
    if headless:
        args.append("--headless=new")
    elif window_width > 0 and window_height > 0:
        args.extend(
            [
                f"--window-size={window_width},{window_height}",
                f"--window-position={max(0, window_x)},{max(0, window_y)}",
            ]
        )
    return args


def _normalize_path(path: str) -> str:
    return os.path.abspath(os.path.expanduser(path))


def _split_command_line(command: str) -> list[str]:
    """按命令行来源拆参数:Windows 命令行含反斜杠路径,posix 模式的 shlex 会把
    反斜杠当转义吃掉,导致 user-data-dir 永远匹配不上;含反斜杠时改用非 posix
    拆分并剥掉包裹引号。"""
    try:
        if "\\" in command:
            return [arg.strip('"') for arg in shlex.split(command, posix=False)]
        return shlex.split(command)
    except ValueError:
        return command.split()


def _argv_contains_profile(argv: list[str], user_data_dir: str) -> bool:
    expected = _normalize_path(user_data_dir)
    for index, arg in enumerate(argv):
        if arg.startswith("--user-data-dir="):
            return _normalize_path(arg.split("=", 1)[1]) == expected
        if arg == "--user-data-dir" and index + 1 < len(argv):
            return _normalize_path(argv[index + 1]) == expected
    return False


def _argv_has_remote_debugging(argv: list[str]) -> bool:
    return any(
        arg == "--remote-debugging-port" or arg.startswith("--remote-debugging-port=")
        for arg in argv
    )


def _list_processes_posix() -> list[tuple[int, str]]:
    result = subprocess.run(
        ["ps", "-axo", "pid=,command="],
        check=False,
        text=True,
        capture_output=True,
    )
    pairs: list[tuple[int, str]] = []
    for line in result.stdout.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        pid_text, _, command = stripped.partition(" ")
        try:
            pairs.append((int(pid_text), command))
        except ValueError:
            continue
    return pairs


def _list_processes_windows() -> list[tuple[int, str]]:
    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" "
            "| Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress",
        ],
        check=False,
        text=True,
        capture_output=True,
    )
    raw = (result.stdout or "").strip()
    if not raw:
        return []
    import json

    data = json.loads(raw)
    if isinstance(data, dict):
        data = [data]
    pairs: list[tuple[int, str]] = []
    for item in data:
        try:
            pairs.append((int(item.get("ProcessId") or 0), str(item.get("CommandLine") or "")))
        except (TypeError, ValueError):
            continue
    return pairs


def _match_profile_chrome_processes(
    pairs: list[tuple[int, str]],
    *,
    user_data_dir: str,
    current_pid: int,
) -> list[int]:
    pids: list[int] = []
    for pid, command in pairs:
        if pid == current_pid or not command or "chrome" not in command.lower():
            continue
        argv = _split_command_line(command)
        if _argv_has_remote_debugging(argv) and _argv_contains_profile(argv, user_data_dir):
            pids.append(pid)
    return pids


def _final_kill_signal() -> int:
    """Windows 没有 SIGKILL;退回 SIGTERM(Python 在 Windows 上映射为 TerminateProcess)。"""
    return getattr(signal, "SIGKILL", signal.SIGTERM)


def find_profile_chrome_processes(user_data_dir: str) -> list[int]:
    """查找同一采集 profile 的 Chrome 主进程。

    只匹配带 ``--remote-debugging-port`` 的采集专用 Chrome,避免误伤用户普通 Chrome。
    """
    try:
        pairs = _list_processes_windows() if os.name == "nt" else _list_processes_posix()
    except Exception:
        logger.exception("failed to list chrome processes before launch")
        return []
    return _match_profile_chrome_processes(pairs, user_data_dir=user_data_dir, current_pid=os.getpid())


def terminate_existing_profile_chrome(user_data_dir: str, *, wait_seconds: float = 5.0) -> list[int]:
    """结束同一 profile 的残留采集 Chrome,释放 profile 锁和旧 CDP 端口。"""
    pids = find_profile_chrome_processes(user_data_dir)
    if not pids:
        return []
    logger.warning(
        "terminating existing chrome processes for profile: user_data_dir=%s pids=%s",
        user_data_dir,
        pids,
    )
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except Exception:
            logger.exception("failed to terminate existing chrome process: pid=%s", pid)

    deadline = time.time() + max(0.1, wait_seconds)
    remaining = set(pids)
    while remaining and time.time() < deadline:
        for pid in list(remaining):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                remaining.discard(pid)
            except Exception:
                remaining.discard(pid)
        if remaining:
            time.sleep(0.2)

    for pid in sorted(remaining):
        try:
            os.kill(pid, _final_kill_signal())
        except ProcessLookupError:
            pass
        except Exception:
            logger.exception("failed to kill existing chrome process: pid=%s", pid)
    return pids


@dataclass
class ChromeProcess:
    process: subprocess.Popen
    port: int
    user_data_dir: str
    _terminate_lock: threading.Lock = field(
        default_factory=threading.Lock,
        init=False,
        repr=False,
    )

    @property
    def cdp_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def terminate(self) -> None:
        with self._terminate_lock:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self.process.kill()


def wait_for_cdp(
    port: int,
    *,
    timeout_seconds: float = 20.0,
    cancel_event: Any = None,
) -> bool:
    """轮询 /json/version 直到 CDP 就绪。"""
    deadline = time.time() + timeout_seconds
    url = f"http://127.0.0.1:{port}/json/version"
    while time.time() < deadline:
        if bool(cancel_event is not None and cancel_event.is_set()):
            return False
        try:
            resp = httpx.get(url, timeout=2.0, trust_env=False)
            if resp.status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    return False


def launch_chrome(
    *,
    user_data_dir: str,
    headless: bool,
    channel: str = "chrome",
    timezone_id: str = "",
    window_width: int = 0,
    window_height: int = 0,
    window_x: int = 0,
    window_y: int = 0,
    cdp_ready_timeout_seconds: float = 20.0,
    cancel_event: Any = None,
) -> ChromeProcess:
    """启动本机 Chrome 并等待 CDP 就绪,返回句柄。就绪失败则终止并抛错。"""
    binary = resolve_chrome_binary(channel)
    port = pick_free_port()
    args = build_chrome_args(
        binary=binary,
        user_data_dir=user_data_dir,
        port=port,
        headless=headless,
        window_width=window_width,
        window_height=window_height,
        window_x=window_x,
        window_y=window_y,
    )
    proc_env = dict(os.environ)
    if timezone_id:
        proc_env["TZ"] = timezone_id
    terminate_existing_profile_chrome(user_data_dir)
    logger.info(
        "launching chrome: binary=%s port=%s user_data_dir=%s headless=%s "
        "window=%sx%s+%s+%s",
        binary,
        port,
        user_data_dir,
        headless,
        window_width,
        window_height,
        window_x,
        window_y,
    )
    process = subprocess.Popen(args, env=proc_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    handle = ChromeProcess(process=process, port=port, user_data_dir=user_data_dir)
    if not wait_for_cdp(
        port,
        timeout_seconds=cdp_ready_timeout_seconds,
        cancel_event=cancel_event,
    ):
        handle.terminate()
        raise RuntimeError(f"Chrome CDP 未在超时内就绪 (port={port})")
    return handle
