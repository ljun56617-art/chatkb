"""
ChatKB 后台服务 — 无窗口启动 FastAPI/uvicorn，带看门狗

用途：开机自启入口。仅启动后端服务，不弹任何窗口、不占用控制台。
需要 UI 时运行 desktop.py，它会检测此服务并复用，直接弹窗。

两个进程（2026-11-07 起，原因见 server/watchdog.py）：
- 父进程 `service.pyw`：看门狗，每 30 秒探一次 /api/health，端口断了就重启子进程
- 子进程 `service.pyw --child`：真正跑 uvicorn 和维护线程；父进程一死它跟着退
停止服务要两个都杀，用 停止ChatKB.bat。

文件名以 .pyw 结尾，Windows 上双击会用 pythonw.exe 静默运行（无黑色控制台窗口）。
"""
import os
import sys

# PyInstaller 打包后的资源目录
if getattr(sys, "frozen", False):
    BASE_DIR = sys._MEIPASS
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

os.chdir(BASE_DIR)

# 数据目录与 desktop.py 保持一致
if getattr(sys, "frozen", False):
    DATA_DIR = os.path.join(os.path.dirname(sys.executable), "data")
else:
    DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)
os.environ["CHATKB_DATA_DIR"] = DATA_DIR

# pythonw.exe 通过快捷方式 / ShellExecute 启动时 stdout/stderr 句柄无效，
# 任何写入会导致进程立刻崩溃。先把它们重定向到日志文件，再 import uvicorn 等依赖。
LOG_PATH = os.path.join(DATA_DIR, "service.log")
try:
    _log_fp = open(LOG_PATH, "a", buffering=1, encoding="utf-8")
    sys.stdout = _log_fp
    sys.stderr = _log_fp
except Exception:
    sys.stdout = open(os.devnull, "w")
    sys.stderr = sys.stdout

from server import watchdog  # noqa: E402

HOST = "127.0.0.1"
PORT = 8765
CHILD_FLAG = "--child"
LOCK_PATH = os.path.join(DATA_DIR, "service.lock")


def child_main():
    """子进程：跑 uvicorn + FastAPI（维护线程在 lifespan 里拉起）。"""
    watchdog.exit_when_parent_gone(watchdog.log_line)
    from server.main import app  # 延迟导入，便于 PyInstaller 追踪
    watchdog.serve_child(app, HOST, PORT)


def parent_main():
    """父进程（开机自启入口）：只管看门狗，不 import server.main。"""
    lock = watchdog.acquire_single_instance_lock(LOCK_PATH)
    if lock is None:
        sys.exit(0)  # 已有看门狗在跑
    if watchdog.is_port_in_use(HOST, PORT):
        # 端口被别的实例占着（desktop.py 自己起的，或旧版服务），静默退出
        sys.exit(0)

    if getattr(sys, "frozen", False):
        child_cmd = [sys.executable, CHILD_FLAG]
    else:
        child_cmd = [sys.executable, os.path.abspath(__file__), CHILD_FLAG]
    watchdog.Watchdog(child_cmd, HOST, PORT, cwd=BASE_DIR).run_forever()


if __name__ == "__main__":
    if CHILD_FLAG in sys.argv[1:]:
        child_main()
    else:
        parent_main()
