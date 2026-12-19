"""
ChatKB 服务看门狗 — 父进程守着 uvicorn 子进程，端口断了自动重启。

为什么需要它（2026-11-06 事故）：
- Windows 默认的 Proactor 事件循环在 accept 碰到 `WinError 64 指定的网络名不再可用`
  （网络切换、VPN、睡眠唤醒常见）时会把监听 socket 关掉，进程却不退出：
  维护线程照常跑，8765 上没人监听，save_session.py 只能降级直写。
- 两层防护：
  1. 子进程用 Selector 事件循环跑 uvicorn。它碰到同样的 accept 错误只记一条日志，
     不关监听（见 asyncio.selector_events._accept_connection）。这是根上避开。
  2. 父进程定时探 /api/health，连不上就杀掉子进程重开。这是兜底，防的是 Selector
     也扛不住的未知情况（事件循环卡死、子进程崩溃）。

为什么是父子进程而不是同进程重开 uvicorn：维护线程在 FastAPI lifespan 里拉起，
整进程重开才能保证它只有一份；父进程不 import server.main，自己不跑维护线程。

子进程怎么跟着父进程退：父进程把自己的 pid 经环境变量交给子进程，子进程开个线程
等父进程句柄结束就退出，不会留下没人管的孤儿进程。
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import IO, Callable

HEALTH_PATH = "/api/health"
PARENT_PID_ENV = "CHATKB_WATCHDOG_PID"   # 父进程把自己的 pid 放这里交给子进程

# 探测结果
OK = "ok"
DOWN = "down"                  # 连不上 / 被重置：端口上没人监听，就是 11-06 的那种
UNRESPONSIVE = "unresponsive"  # 连上了但超时或返回 5xx：进程在、但忙或卡住


@dataclass(frozen=True)
class WatchdogSettings:
    probe_interval: float = 30      # 每隔多久探一次
    probe_timeout: float = 10       # 单次探测超时
    down_limit: int = 3             # 连续几次「连不上」就重启：3 × 30s ≈ 1.5 分钟
    unresponsive_limit: int = 10    # 连续几次「不回话」才重启：10 × 30s ≈ 5 分钟，服务忙时不误杀
    startup_grace: float = 180      # 子进程起来后、第一次探通之前，这段时间内探不通不算数（建库、备份、加载依赖）
    backoff_base: float = 5         # 子进程自己退出后，第一次等多久再拉起
    backoff_max: float = 300        # 反复退出时等待翻倍，封顶 5 分钟，免得日志刷屏
    stable_after: float = 600       # 子进程活过这么久再退出，才算偶发、退避从头算；活不到就继续翻倍


# ---------------------------------------------------------------- 探测与判定


def probe_health(url: str, timeout: float) -> str:
    """探一次健康接口，返回 OK / DOWN / UNRESPONSIVE。"""
    # 不走系统代理：本机装了 VPN，代理设置不该影响 127.0.0.1 的探测
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            return OK if resp.status == 200 else UNRESPONSIVE
    except urllib.error.HTTPError:          # 服务在，返回了 4xx/5xx
        return UNRESPONSIVE
    except OSError as e:                    # URLError、超时、连接错误都是 OSError 的子类
        root = e.reason if isinstance(e, urllib.error.URLError) else e
        # 拒绝 / 重置 / 中断 = 没人监听；超时等其他情况按「不回话」宽容处理
        return DOWN if isinstance(root, ConnectionError) else UNRESPONSIVE
    except Exception:                       # 响应格式不对（http.client.BadStatusLine 等）：有东西在回话，但不对劲
        return UNRESPONSIVE


class HealthTracker:
    """记录自上次探通以来的失败次数，判断要不要重启。不碰进程，便于单测。"""

    def __init__(self, settings: WatchdogSettings, now: float):
        self.settings = settings
        self.reset(now)

    def reset(self, now: float):
        """新子进程起来时调用。"""
        self.started_at = now
        self.healthy_once = False
        self.down = 0
        self.unresponsive = 0

    def record(self, result: str, now: float) -> str | None:
        """记一次探测结果；需要重启时返回原因，否则返回 None。"""
        if result == OK:
            self.healthy_once = True
            self.down = self.unresponsive = 0
            return None
        if not self.healthy_once and now - self.started_at < self.settings.startup_grace:
            return None
        if result == DOWN:
            self.down += 1
        else:
            self.unresponsive += 1
        if self.down >= self.settings.down_limit:
            return f"端口连不上（连续 {self.down} 次）"
        if self.unresponsive >= self.settings.unresponsive_limit:
            return f"服务无响应（连续 {self.unresponsive} 次）"
        return None


# ---------------------------------------------------------------- 单实例锁


def acquire_single_instance_lock(path: str) -> IO | None:
    """拿到锁返回文件对象（调用方要一直握着），已有看门狗在跑返回 None。进程退出时系统自动释放。"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fp = open(path, "a+")
    try:
        if sys.platform == "win32":
            import msvcrt
            fp.seek(0)
            msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fp.close()
        return None
    return fp


def is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


# ---------------------------------------------------------------- 子进程


def _wait_for_process_exit(pid: int):
    """阻塞到 pid 对应的进程结束（已经不在了就立刻返回）。"""
    if sys.platform == "win32":
        import _winapi
        synchronize = 0x00100000
        try:
            handle = _winapi.OpenProcess(synchronize, False, pid)
        except OSError:
            return
        try:
            _winapi.WaitForSingleObject(handle, _winapi.INFINITE)
        finally:
            _winapi.CloseHandle(handle)
    else:
        while os.getppid() == pid:
            time.sleep(5)


def exit_when_parent_gone(log: Callable[[str], None]):
    """父进程（看门狗）没了就退出本进程。没有 PARENT_PID_ENV（手动直接起子进程）时什么也不做。

    不用「读 stdin 管道等 EOF」的办法：一个线程阻塞读 stdin 管道时，主线程加载 numpy 的
    DLL 会卡在查询标准句柄上，整个进程挂死（2026-11-07 上线时踩到）。
    """
    pid = os.environ.get(PARENT_PID_ENV)
    if not pid:
        return

    def wait():
        _wait_for_process_exit(int(pid))
        log("[Watchdog] parent process gone, service process exiting")
        os._exit(0)

    threading.Thread(target=wait, name="chatkb-parent-watch", daemon=True).start()


def serve_child(app: str | object, host: str, port: int, log_level: str = "warning"):
    """子进程入口：用 Selector 事件循环跑 uvicorn（Proactor 碰到 WinError 64 会关掉监听）。"""
    import asyncio
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level=log_level))
    # 只给 uvicorn 这一个循环用 Selector；维护线程里 asyncio.run 的编译循环不受影响
    asyncio.run(server.serve(), loop_factory=asyncio.SelectorEventLoop)


# ---------------------------------------------------------------- 父进程


def log_line(msg: str):
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


class Watchdog:
    def __init__(self, child_cmd: list[str], host: str, port: int,
                 settings: WatchdogSettings = WatchdogSettings(),
                 cwd: str | None = None, log: Callable[[str], None] = log_line):
        self.child_cmd = child_cmd
        self.url = f"http://{host}:{port}{HEALTH_PATH}"
        self.settings = settings
        self.cwd = cwd
        self.log = log
        self.child: subprocess.Popen | None = None
        self.tracker = HealthTracker(settings, time.monotonic())
        self.backoff = settings.backoff_base
        self.spawned_at = 0.0
        self.restarted_for: str | None = None   # 上一次因探测失败重启的原因，恢复后记一笔再清掉
        self.last_error: str | None = None      # 看门狗自身出错时同样的错只记一次，不刷屏

    def spawn(self):
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self.child = subprocess.Popen(
            self.child_cmd, cwd=self.cwd, env={**os.environ, PARENT_PID_ENV: str(os.getpid())},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
        self.spawned_at = time.monotonic()
        self.tracker.reset(self.spawned_at)
        self.log(f"[Watchdog] service process started, pid={self.child.pid}")

    def _respawn_after_backoff(self, why: str):
        """子进程退了（或压根没起来）：活得够久就从头退避，否则等待翻倍，再拉起。"""
        if self.child and time.monotonic() - self.spawned_at >= self.settings.stable_after:
            self.backoff = self.settings.backoff_base
        self.log(f"[Watchdog] {why}, restarting in {self.backoff:.0f}s")
        time.sleep(self.backoff)
        self.backoff = min(self.backoff * 2, self.settings.backoff_max)
        self.spawn()

    def kill_child(self):
        if self.child and self.child.poll() is None:
            self.child.kill()
            try:
                self.child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.log(f"[Watchdog] pid={self.child.pid} did not exit within 15s after kill")

    def step(self):
        """看一轮：子进程退了就按退避拉起，否则探一次健康并按判定重启。"""
        if self.child is None:  # 上一次 spawn 就失败了
            self._respawn_after_backoff("service process not running")
            return
        code = self.child.poll()
        if code is not None:
            self._respawn_after_backoff(f"service process pid={self.child.pid} exited (code {code})")
            return

        result = probe_health(self.url, self.settings.probe_timeout)
        reason = self.tracker.record(result, time.monotonic())
        if result == OK:
            if self.restarted_for:
                self.log(f"[Watchdog] service healthy again after restart (pid={self.child.pid})")
                self.restarted_for = None
        if reason:
            self.log(f"[Watchdog] 检测到{reason}，重启服务进程 pid={self.child.pid}")
            self.kill_child()
            self.restarted_for = reason
            self.spawn()

    def _guarded(self, fn: Callable[[], None]):
        """看门狗自己不能死：任何异常记一条（同样的错只记一次），下一轮接着来。"""
        try:
            fn()
            self.last_error = None
        except Exception as e:
            msg = f"{e!r}"[:300]
            if msg != self.last_error:
                self.log(f"[Watchdog] error: {msg}")
                self.last_error = msg

    def run_forever(self):
        self._guarded(self.spawn)
        try:
            while True:
                time.sleep(self.settings.probe_interval)
                self._guarded(self.step)
        finally:
            self.kill_child()
