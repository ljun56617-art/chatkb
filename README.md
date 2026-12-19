# ChatKB

给 AI 编程助手用的本地知识库，也就是它的「外挂记忆」。

Claude Code、Codex 这类工具每做完一段活，自己把「做了什么、为什么这么选、踩了什么坑、下一步干什么」写进来；下次你一开口，它先翻旧账，把相关的记录带进对话。你不用记得去存，也不用记得去查。

![改造前后](screenshots/before-after.jpg)

## 能做什么

- **AI 自己存**：`save_session.py` 一条命令写入一份项目总结，自动打标签、建全文索引和语义索引
- **AI 自己取**：两个 Claude Code hook。开新会话时注入当前项目最近的记录和没做完的事；你每说一句话，拿句子里的项目名、错误码去库里查，查到就带上，查不到就不出声
- **自己整理成 Wiki**：每条记录交给大模型编译成概念页、实体页，页面之间互相链接，同一个项目的多次记录汇到一页
- **换个说法也能找到**：中文全文检索 + bge-m3 语义检索，「表头对不上怎么办」能找到「银行流水解析表头列名差异」那条
- **网页工作台**：聊天式录入和问答、知识浏览器（时间线 / 标签 / 搜索 / 对话 / Wiki）、知识概览、浅色深色两套主题
- **无感常驻**：开机后台启动，没有窗口；端口意外断开会自动恢复

## 安装（Windows）

作者在 Windows 11 + Python 3.13 上使用。服务端是普通的 FastAPI，别的系统也能跑，只是 `.bat` / `.vbs` 脚本用不了。

1. 装依赖
   ```
   pip install -r requirements.txt
   ```
2. 复制配置：把 `config.example.yaml` 复制一份，改名 `config.yaml`
3. 填密钥：在项目根目录新建 `.env`，写一行
   ```
   DEEPSEEK_API_KEY=你的密钥
   ```
   对话和 Wiki 编译默认用 DeepSeek。也可以启动后在网页「模型设置」里填，或在 `config.yaml` 换成别家模型
4. 语义检索（建议装）：安装 [Ollama](https://ollama.com)，然后
   ```
   ollama pull bge-m3
   ```
   不装也能用：写入和关键词检索照常，只是「换个说法」找不到。之后再装上，后台会自动给已有记录补建语义索引，`config.yaml` 不用改
5. 启动：双击 `start-chatkb.bat` 打开桌面窗口；或命令行
   ```
   python -m uvicorn server.main:app --host 127.0.0.1 --port 8765
   ```
   然后浏览器打开 http://127.0.0.1:8765
6. 想开机自动在后台跑：双击 `安装开机自启.bat`；停止用 `停止ChatKB.bat`

**省事的装法**：把这个仓库地址发给 Claude Code 或 Codex，说一句「照 README 把 ChatKB 装好，并接上两个 hook」。

## 接上 Claude Code

**存**：在你的全局 `~/.claude/CLAUDE.md` 里加一段规矩，告诉它什么时候归档、怎么归档，例如：

```markdown
## ChatKB 自动归档
完成一个多步任务、做出一个选型决策、解决一个棘手 bug 后，把总结写进 ChatKB：
python <ChatKB 目录>/save_session.py --project <当前项目文件夹名> --title "<一句话标题>" --tags "<标签>" --type session
正文从标准输入传入，分「做了什么 / 关键决策 / 遗留与下一步」三节。
--type 可选 session、decision、milestone、postmortem。
```

**取**：在 `~/.claude/settings.json` 里登记两个 hook（把 `C:\\path\\to\\chatkb` 换成你的目录）。`PYTHONUTF8=1` 不能省，否则 Windows 上中文输出会乱码：

```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [{
          "type": "command",
          "shell": "powershell",
          "command": "$env:PYTHONUTF8 = '1'; python \"C:\\path\\to\\chatkb\\hooks\\chatkb-session-context.py\"",
          "timeout": 10
        }]
      }
    ],
    "UserPromptSubmit": [
      {
        "hooks": [{
          "type": "command",
          "shell": "powershell",
          "command": "$env:PYTHONUTF8 = '1'; python \"C:\\path\\to\\chatkb\\hooks\\chatkb-recall-hook.py\"",
          "timeout": 8
        }]
      }
    ]
  }
}
```

服务没开时两个 hook 什么都不输出，不影响正常使用。关掉自动召回：设环境变量 `CHATKB_RECALL=0`。

其他能跑命令的 AI 工具（Codex、Cursor 等）一样用 `save_session.py` 写入，用 `GET /api/search?q=关键词` 查询。完整接口见 http://127.0.0.1:8765/docs。

## 数据放在哪

全部在本机：`data/`（SQLite 数据库、向量索引、每日备份）、`raw/`（每条记录的原文镜像，只追加）、`wiki/`（编译出来的页面）。备份就复制这三个文件夹。

要注意的是：对话和 Wiki 编译会把相关内容发给你配置的大模型（默认 DeepSeek），不想外发的内容别存进来，或者在 `config.yaml` 里换成本机 Ollama 模型。

![深色模式](screenshots/dark.jpg)

## 测试

```
python -m pytest tests
```
