"""
ChatKB 桌面启动器 — 使用 pywebview 在原生窗口中运行
支持 PyInstaller 打包为 exe

工作流程：
  1. 检测 127.0.0.1:8765 是否已有服务（通常由 service.pyw 后台启动）
  2. 已有 → 跳过 uvicorn，直接弹窗连过去
  3. 未有 → 自己起一个 uvicorn 后台线程，再弹窗
"""
import os
import socket
import sys
import threading
import time

import uvicorn
import webview

# PyInstaller 打包后，资源文件在 _MEIPASS 临时目录中
if getattr(sys, "frozen", False):
    BASE_DIR = sys._MEIPASS
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# 切换工作目录，让 FastAPI 能找到 web/ 和 config.yaml
os.chdir(BASE_DIR)

# 数据目录放在 exe 旁边（不放临时目录，否则数据会丢）
if getattr(sys, "frozen", False):
    DATA_DIR = os.path.join(os.path.dirname(sys.executable), "data")
else:
    DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)
os.environ["CHATKB_DATA_DIR"] = DATA_DIR

# 服务配置
HOST = "127.0.0.1"
PORT = 8765
URL = f"http://{HOST}:{PORT}"


def start_server():
    """后台启动 FastAPI 服务"""
    from server.main import app  # noqa: F811 — 直接 import，PyInstaller 可追踪
    uvicorn.run(
        app,
        host=HOST,
        port=PORT,
        log_level="warning",
    )


def wait_for_server(timeout: float = 30.0):
    """等待服务就绪"""
    import urllib.request
    start = time.time()
    while time.time() - start < timeout:
        try:
            urllib.request.urlopen(f"{URL}/api/stats", timeout=1)
            return True
        except Exception:
            time.sleep(0.3)
    return False


def is_service_already_running() -> bool:
    """探测端口是否已被占用 —— 已被占用说明 service.pyw 或别的实例在跑"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((HOST, PORT)) == 0


def main():
    # 已有后台服务（如 service.pyw 开机自启）就直接复用，不再重复启动 uvicorn
    if not is_service_already_running():
        server_thread = threading.Thread(target=start_server, daemon=True)
        server_thread.start()

        if not wait_for_server():
            print("Error: Server failed to start", file=sys.stderr)
            sys.exit(1)

    # 创建桌面窗口
    window = webview.create_window(
        title="ChatKB — 对话式知识库",
        url=URL,
        width=1100,
        height=750,
        min_size=(800, 500),
    )
    webview.start()


if __name__ == "__main__":
    main()
