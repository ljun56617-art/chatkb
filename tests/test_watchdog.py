"""看门狗：判定逻辑、健康探测分类、Selector 循环扛 WinError 64、单实例锁、端口断开后自动重启（集成）。"""
import asyncio
import http.server
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from unittest import mock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from server import watchdog  # noqa: E402
from server.watchdog import DOWN, OK, UNRESPONSIVE, HealthTracker, WatchdogSettings  # noqa: E402


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _pid_alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, errors="replace").stdout  # tasklist 输出是 GBK
    return str(pid) in out


class HealthTrackerTests(unittest.TestCase):
    def setUp(self):
        self.s = WatchdogSettings(down_limit=3, unresponsive_limit=10, startup_grace=180)
        self.t = HealthTracker(self.s, now=0)

    def test_failures_during_startup_grace_do_not_count(self):
        for i in range(20):
            self.assertIsNone(self.t.record(DOWN, now=i))
        self.assertEqual(self.t.down, 0)

    def test_after_grace_three_downs_restart(self):
        self.assertIsNone(self.t.record(DOWN, now=200))
        self.assertIsNone(self.t.record(DOWN, now=230))
        self.assertIn("端口连不上", self.t.record(DOWN, now=260))

    def test_once_healthy_grace_no_longer_applies(self):
        self.t.record(OK, now=1)
        self.t.record(DOWN, now=2)
        self.t.record(DOWN, now=3)
        self.assertIsNotNone(self.t.record(DOWN, now=4))

    def test_ok_resets_counters(self):
        self.t.record(OK, now=1)
        self.t.record(DOWN, now=2)
        self.t.record(DOWN, now=3)
        self.t.record(OK, now=4)
        self.assertIsNone(self.t.record(DOWN, now=5))

    def test_unresponsive_is_tolerated_longer_than_down(self):
        self.t.record(OK, now=1)
        for i in range(9):
            self.assertIsNone(self.t.record(UNRESPONSIVE, now=2 + i))
        self.assertIn("无响应", self.t.record(UNRESPONSIVE, now=20))

    def test_reset_starts_new_grace(self):
        self.t.record(OK, now=1)
        self.t.reset(now=100)
        for i in range(5):
            self.assertIsNone(self.t.record(DOWN, now=101 + i))


class _Handler(http.server.BaseHTTPRequestHandler):
    status = 200

    def do_GET(self):
        if self.path == "/hang":
            time.sleep(3)
        self.send_response(500 if self.path == "/err" else 200)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


class ProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def test_ok(self):
        self.assertEqual(watchdog.probe_health(self.base + "/api/health", 5), OK)

    def test_closed_port_is_down(self):
        self.assertEqual(watchdog.probe_health(f"http://127.0.0.1:{_free_port()}/api/health", 5), DOWN)

    def test_http_500_is_unresponsive(self):
        self.assertEqual(watchdog.probe_health(self.base + "/err", 5), UNRESPONSIVE)

    def test_timeout_is_unresponsive(self):
        self.assertEqual(watchdog.probe_health(self.base + "/hang", 0.5), UNRESPONSIVE)

    def test_malformed_response_is_unresponsive_not_exception(self):
        """端口上是个不讲 HTTP 的东西：http.client 抛 BadStatusLine，不能冒出去把看门狗弄死。"""
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen()

        def serve_once():
            conn, _ = srv.accept()
            conn.recv(1024)
            conn.sendall(b"hello\r\n\r\n")
            conn.close()

        threading.Thread(target=serve_once, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{srv.getsockname()[1]}/api/health"
            self.assertEqual(watchdog.probe_health(url, 5), UNRESPONSIVE)
        finally:
            srv.close()


class WatchdogLoopTests(unittest.TestCase):
    """不起真进程：用假的 Popen 验证退避和自身容错。"""

    class _FakeChild:
        _next_pid = 1000

        def __init__(self, *args, **kwargs):
            WatchdogLoopTests._FakeChild._next_pid += 1
            self.pid = self._next_pid
            self.code = None

        def poll(self):
            return self.code

    def setUp(self):
        self.logs: list[str] = []
        self.sleeps: list[float] = []
        self.patches = [
            mock.patch.object(watchdog.subprocess, "Popen", self._FakeChild),
            mock.patch.object(watchdog.time, "sleep", self.sleeps.append),
        ]
        for p in self.patches:
            p.start()
        self.dog = watchdog.Watchdog(["x"], "127.0.0.1", 1, log=self.logs.append,
                                     settings=WatchdogSettings(backoff_base=5, backoff_max=300, stable_after=600))

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_short_lived_child_keeps_doubling_backoff_even_if_probes_were_ok(self):
        self.dog.spawn()
        with mock.patch.object(watchdog, "probe_health", return_value=OK):
            for _ in range(5):
                self.dog.step()          # 探通一次……
                self.dog.child.code = 1  # ……然后很快退出
                self.dog.step()
        self.assertEqual(self.sleeps, [5, 10, 20, 40, 80])

    def test_child_that_lived_long_resets_backoff(self):
        self.dog.spawn()
        self.dog.backoff = 160
        self.dog.spawned_at -= 601
        self.dog.child.code = 1
        self.dog.step()
        self.assertEqual(self.sleeps, [5])

    def test_errors_inside_step_are_logged_once_and_do_not_escape(self):
        self.dog.spawn()
        with mock.patch.object(watchdog, "probe_health", side_effect=RuntimeError("boom")):
            for _ in range(5):
                self.dog._guarded(self.dog.step)
        self.assertEqual(sum("boom" in line for line in self.logs), 1, self.logs)

    def test_spawn_failure_is_retried(self):
        with mock.patch.object(watchdog.subprocess, "Popen", side_effect=OSError("no exe")):
            self.dog._guarded(self.dog.spawn)
        self.assertIsNone(self.dog.child)
        self.dog._guarded(self.dog.step)  # Popen 恢复正常后下一轮拉起
        self.assertIsNotNone(self.dog.child)


class _FlakySocket(socket.socket):
    """第一次 accept 抛 WinError 64（11-06 日志里的那个错误），之后正常。"""
    raised = False

    def accept(self):
        if not _FlakySocket.raised:
            _FlakySocket.raised = True
            raise OSError(22, "指定的网络名不再可用。", None, 64)
        return super().accept()


class SelectorLoopTests(unittest.TestCase):
    def test_listener_survives_accept_winerror_64(self):
        async def main():
            loop = asyncio.get_running_loop()
            loop.set_exception_handler(lambda loop, ctx: None)  # 默认处理器会往 stderr 打一条，这里静音
            sock = _FlakySocket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            sock.setblocking(False)

            async def handle(reader, writer):
                writer.write(b"hi")
                await writer.drain()
                writer.close()

            server = await asyncio.start_server(handle, sock=sock)
            port = sock.getsockname()[1]
            replies = []
            for _ in range(2):  # 第一个连接撞上 accept 错误，第二个必须照常连上
                try:
                    r, w = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), 3)
                    replies.append(await asyncio.wait_for(r.read(2), 3))
                    w.close()
                except (OSError, asyncio.TimeoutError):
                    replies.append(None)
            listening = server.is_serving() and sock.fileno() != -1
            server.close()
            return replies, listening

        replies, listening = asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)
        self.assertTrue(_FlakySocket.raised)
        self.assertTrue(listening, "监听 socket 不应因 accept 错误被关掉")
        self.assertIn(b"hi", replies)


class LockTests(unittest.TestCase):
    def test_second_instance_cannot_lock(self):
        path = os.path.join(tempfile.mkdtemp(prefix="chatkb-lock-"), "service.lock")
        first = watchdog.acquire_single_instance_lock(path)
        self.assertIsNotNone(first)
        try:
            self.assertIsNone(watchdog.acquire_single_instance_lock(path))
        finally:
            first.close()
        again = watchdog.acquire_single_instance_lock(path)
        self.assertIsNotNone(again)
        again.close()


def _child_cmd(port: int) -> list[str]:
    code = (
        "from server import watchdog; "
        "watchdog.exit_when_parent_gone(watchdog.log_line); "
        f"watchdog.serve_child('tests.fake_service_app:app', '127.0.0.1', {port})"
    )
    return [sys.executable, "-c", code]


def _get_json(url: str, method: str = "GET") -> dict:
    import json
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(urllib.request.Request(url, method=method), timeout=5) as resp:
        return json.loads(resp.read())


def _wait_until(cond, timeout: float, interval: float = 0.2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(interval)
    return False


class WatchdogIntegrationTests(unittest.TestCase):
    """真起子进程：关掉它的监听，看门狗要在几秒内发现并换一个新进程。"""

    def setUp(self):
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.logs: list[str] = []
        settings = WatchdogSettings(probe_interval=0.3, probe_timeout=5, down_limit=3,
                                    unresponsive_limit=10, startup_grace=30, backoff_base=0.5)
        self.dog = watchdog.Watchdog(_child_cmd(self.port), "127.0.0.1", self.port,
                                     settings=settings, cwd=PROJECT_ROOT, log=self.logs.append)

    def tearDown(self):
        self.dog.kill_child()

    def _step_until(self, cond, timeout: float) -> bool:
        def tick():
            time.sleep(self.dog.settings.probe_interval)
            self.dog.step()
            return cond()
        return _wait_until(tick, timeout, interval=0)

    def _healthy(self) -> bool:
        return watchdog.probe_health(self.base + "/api/health", 5) == OK

    def test_restarts_after_listener_dropped(self):
        self.dog.spawn()
        self.assertTrue(self._step_until(self._healthy, 30), "子进程没起来")
        first = _get_json(self.base + "/api/health")
        self.assertEqual(first["loop"], "_WindowsSelectorEventLoop" if sys.platform == "win32" else first["loop"])
        old_pid = self.dog.child.pid
        self.assertEqual(first["pid"], old_pid)

        self.assertEqual(_get_json(self.base + "/_test/drop-listener", "POST")["closed"], 1)
        # Windows 连本机关闭端口要重试约 2 秒才报拒绝，超时给足 5 秒
        self.assertTrue(_wait_until(lambda: watchdog.probe_health(self.base + "/api/health", 5) == DOWN, 15))
        self.assertTrue(_pid_alive(old_pid), "模拟的故障应当是进程活着、监听没了")

        self.assertTrue(self._step_until(lambda: self.dog.child.pid != old_pid and self._healthy(), 60),
                        f"看门狗没有恢复服务，日志: {self.logs}")
        self.assertEqual(_get_json(self.base + "/api/health")["pid"], self.dog.child.pid)
        self.assertFalse(_pid_alive(old_pid), "旧进程要被杀掉，不能两份并存")
        self.assertTrue(any("检测到端口连不上" in line for line in self.logs), self.logs)

        # 恢复之后再看几轮：服务正常时不能误杀，也不能每轮都写日志
        n_logs, pid = len(self.logs), self.dog.child.pid
        for _ in range(10):
            time.sleep(self.dog.settings.probe_interval)
            self.dog.step()
        self.assertEqual(self.dog.child.pid, pid)
        self.assertLessEqual(len(self.logs) - n_logs, 1, self.logs[n_logs:])  # 最多一条「已恢复」

    def test_restarts_after_child_exits(self):
        self.dog.spawn()
        self.assertTrue(self._step_until(self._healthy, 30))
        old_pid = self.dog.child.pid
        self.dog.child.kill()
        self.dog.child.wait()
        self.assertTrue(self._step_until(lambda: self.dog.child.pid != old_pid and self._healthy(), 30), self.logs)
        self.assertTrue(any("exited" in line for line in self.logs))



class ParentWatchTests(unittest.TestCase):
    """子进程跟随父进程退出。"""

    def _env(self, parent_pid: int | None) -> dict:
        env = {k: v for k, v in os.environ.items() if k != watchdog.PARENT_PID_ENV}
        if parent_pid is not None:
            env[watchdog.PARENT_PID_ENV] = str(parent_pid)
        return env

    def test_child_exits_when_parent_dies(self):
        fake_parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        code = ("import time; from server import watchdog; "
                "watchdog.exit_when_parent_gone(print); time.sleep(30); print('still alive')")
        child = subprocess.Popen([sys.executable, "-c", code], cwd=PROJECT_ROOT, env=self._env(fake_parent.pid),
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
        try:
            time.sleep(2)
            self.assertIsNone(child.poll(), "父进程还在时子进程不能退")
            fake_parent.kill()
            child.wait(timeout=10)
            self.assertNotIn("still alive", child.stdout.read())
        finally:
            fake_parent.kill()
            child.kill()

    def test_child_started_by_hand_does_not_exit(self):
        code = ("import time; from server import watchdog; "
                "watchdog.exit_when_parent_gone(print); time.sleep(1.5); print('alive')")
        out = subprocess.run([sys.executable, "-c", code], cwd=PROJECT_ROOT, env=self._env(None),
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30).stdout
        self.assertIn("alive", out)

    def test_parent_watch_does_not_block_dll_imports(self):
        """11-07 上线踩到：父进程监视线程在跑时，主线程加载 numpy DLL 不能挂死（真服务经 chromadb 导入 numpy）。"""
        code = ("from server import watchdog; watchdog.exit_when_parent_gone(print); "
                "import numpy; print('numpy ok')")
        out = subprocess.run([sys.executable, "-c", code], cwd=PROJECT_ROOT, env=self._env(os.getpid()),
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60).stdout
        self.assertIn("numpy ok", out)


if __name__ == "__main__":
    unittest.main()
