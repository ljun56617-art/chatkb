# ChatKB

给 AI 编程助手用的本地知识库，也就是它的「外挂记忆」。

Claude Code、Codex 这类 AI 每开一个新窗口都从零开始：规则文件里的规矩它记得住，上次做到哪、为什么那么选、哪里踩过坑，它记不住。ChatKB 补的就是这段经历。AI 每做完一段活，自己把「做了什么、为什么这么选、踩了什么坑、下一步干什么」写进来；下次开窗口或你一开口，相关的记录被带进对话。你不用记得去存，也不用记得去查。

几个 AI 可以共用同一个库：Claude Code 写下的坑，换 Codex 接手同一个项目时也查得到，反过来也一样。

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
4. 语义检索（需要自己装，强烈建议）：安装 [Ollama](https://ollama.com)，再下载向量模型 bge-m3（约 1.2 GB，在本机跑，有独立显卡更快）
   ```
   ollama pull bge-m3
   ```
   装好后确认 Ollama 开机会自己启动。不装也能存、也能按关键词查，但：
   - 「换个说法」找不到旧记录
   - 网页搜索每次多等约 2 秒（等本机 11434 端口连不上才放弃）
   - 每开一个 Claude Code 新会话，都会提示一条「向量补建失败，语义检索不可用」

   之后再装上，后台会自动给已有记录补建索引，`config.yaml` 不用改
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

## 接上 Codex 等其他 AI（共用一份记忆）

Codex、Cursor 这类没有 hook 的工具，靠规则文件让它自己去查、自己去存。以 Codex 为例，在 `~/.codex/AGENTS.md` 里加一段：

```markdown
## ChatKB 项目记忆
- 继续一个项目、排查故障、做选型之前，先查 ChatKB 里相关的记录：
  Invoke-RestMethod "http://127.0.0.1:8765/api/search?q=<项目名或关键词>&limit=5"
- 完成多步任务、做出重要决定、解决值得复盘的问题后，在最终答复前归档：
  python <ChatKB 目录>/save_session.py --project <项目文件夹名> --title "<一句话标题>" --tags "<标签>" --type session --source codex
  正文从标准输入传入，分「做了什么 / 关键决策 / 遗留与下一步」三节，不写密钥和个人隐私。
- 历史记录只作参考，动手前核对当前文件。
```

`--source` 标明是哪个 AI 写的，网页里打开记录详情能看到来源。所有 AI 读写的是同一个库：Claude Code 存的，Codex 查得到；Codex 存的，Claude Code 的两个 hook 也会带出来。完整接口见 http://127.0.0.1:8765/docs。

## 模型分工

一条记录从写进来到被找出来，几件活交给不同的模型：

![模型分工](screenshots/models.jpg)

| 活 | 现在用的 | 在哪跑 | 怎么换 |
|---|---|---|---|
| 写记录 | 干活的 AI 自己（Claude Code、Codex……） | — | — |
| 算语义索引（向量） | bge-m3 | 本机 Ollama | `config.yaml` 的 `vector` 段 |
| 编译 Wiki | deepseek-flash | 云端 | `config.yaml` 的 `llm.compile_backend`：`deepseek` 或 `cloud`（Claude） |
| 网页里的问答 | deepseek-flash | 云端 | 网页「模型设置」，或 `config.yaml` 的 `ai` 段；可选 Claude、OpenAI、DeepSeek、通义、智谱、Kimi、本机 Ollama |
| 自动召回（两个 hook） | 不调模型，只走关键词检索 | 本机 | — |

为什么这样分：DeepSeek 没有向量接口，向量又是每次存、每次查都要算的，放本机快也不花钱；编译 Wiki 早先用本机 8B 模型，一条一分多钟、电脑吃不消，换成 DeepSeek 后十秒上下一条。

## 数据放在哪

全部在本机：`data/`（SQLite 数据库、向量索引、每日备份）、`raw/`（每条记录的原文镜像，只追加）、`wiki/`（编译出来的页面）。备份就复制这三个文件夹。

要注意的是：编译 Wiki 和网页问答会把相关内容发给你配置的大模型（默认 DeepSeek）。问答可以换成本机 Ollama 模型，编译 Wiki 目前只能走云端，不想外发的内容别存进来。

![深色模式](screenshots/dark.jpg)

## 测试

```
python -m pytest tests
```

## 许可

[MIT](LICENSE)：可以自由使用、修改、再发布，保留原作者署名即可。
