"""看门狗集成测试用的替身服务：不碰数据库和维护线程，只提供健康接口和「关掉监听」的开关。"""
import asyncio
import gc
import os

import uvicorn
from fastapi import FastAPI

app = FastAPI()


@app.get("/api/health")
async def health():
    return {"pid": os.getpid(), "loop": type(asyncio.get_running_loop()).__name__}


@app.post("/_test/drop-listener")
async def drop_listener():
    """模拟 11-06 的故障：关掉监听 socket，进程照常活着。"""
    closed = 0
    for obj in gc.get_objects():
        if isinstance(obj, uvicorn.Server):
            for srv in obj.servers:
                srv.close()
                closed += 1
    return {"closed": closed}
