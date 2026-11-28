# DataBoard 投资助手

基于 DeepSeek、LangChain 和 Python 的个人 A 股投资助手，提供行情、持仓与交易、自选、新闻、基本面分析、风险监控、知识库、收益追踪、板块轮动和策略回测。

## 当前代码状态

**2026-11-29 核对：当前工作区存在旧入口与新增重构模块并存的情况，尚不能按完整桌面重构版本使用。**

| 项目 | 当前工作区行为 | 重构目标 |
| --- | --- | --- |
| 启动 | [desktop.py](./desktop.py) 打开独立窗口，同时启动本地 Flask 服务 | 统一桌面入口，原生 IPC，无 HTTP 监听 |
| 主入口 | [main.py](./main.py) 默认进入命令行，仍保留 Web 和定时任务参数 | 默认打开桌面窗口 |
| 数据 | 当前业务模块主要读写项目目录 | 使用系统用户数据目录，支持旧数据迁移 |
| 分层 | 新增领域、服务和基础设施模块，但旧接口未全面接入 | 窗口/接口 → 应用服务 → 领域规则与基础设施 |
| 性能 | 旧工具注册仍为集中导入 | 按需导入、缓存和连接复用、有界并发 |
| 构建 | 双平台配置与工作流已存在 | 完成入口整合、测试和目标平台验收后发布 |

以下安装和启动说明以当前代码为准。新增模块、历史性能数据及验证范围单独列出，不代表当前入口已启用全部优化。

## 功能

- 实时行情、大盘概况、自选和热门标的。
- 交易记录、持仓成本、止盈止损与风险信号。
- 新闻聚合、持仓相关新闻及 AI 影响分析。
- 个股与基金基本面、估值和来源资料。
- AI 对话、投资笔记和研报知识库。
- 收益快照、收益曲线、板块轮动、仓位计算与策略回测。
- 盘前概览、投资日报和消息推送。

## 安装与打开

推荐使用 Python 3.12，并在项目目录建立虚拟环境。

### macOS

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./start.command
```

以后可在 Finder 双击 [start.command](./start.command)。如缺少执行权限，运行 `chmod +x start.command`。该脚本使用项目虚拟环境并启动 [desktop.py](./desktop.py)。

### Windows

在命令提示符中运行：

```bat
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe desktop.py
```

Windows 桌面渲染需要可用的 WebView2 Runtime。当前 [start.bat](./start.bat) 使用 PATH 中的 `python`，且包含终止占用 5000 端口进程的旧逻辑；建议先使用上面的虚拟环境直启命令。[start.vbs](./start.vbs) 只是隐藏命令窗口并调用该批处理文件。

### 当前入口差异

- `python desktop.py`：打开桌面窗口，内部仍使用本地 HTTP 服务；macOS 默认端口 5001，Windows 默认端口 5000。
- `python main.py`：命令行对话，不是桌面入口。
- `python main.py --report`：生成日报。
- `python main.py --monitor`：检查持仓风险。
- `python main.py --schedule`：运行定时任务。

旧 Web 参数也仍保留在代码中。“彻底移除浏览器访问”需要恢复或完成桌面桥接与业务入口的整合，不能仅通过修改文档实现。

## API Key、持仓和数据

当前桌面窗口右上角的「DeepSeek 接入」可以验证并保存 API Key；当前业务接口将其写入项目根目录的 `.env`。也可复制 [.env.example](./.env.example) 后配置：

```env
DEEPSEEK_API_KEY=你的密钥
BARK_URL=
SERVERCHAN_KEY=
WECHAT_WEBHOOK=
```

持仓、自选、交易、聊天及知识库等个人数据不应提交到 Git。当前业务主要使用项目中的 `portfolio.json`、`watchlist.json`、`trades.json`、`chat_history.json` 和 `data/`。建议通过软件操作持仓和交易，避免手工修改导致账本与持仓不一致。

新增的 [app_paths.py](./app_paths.py) 已实现以下用户数据目录及一次性旧数据复制逻辑，但当前旧启动入口未调用该初始化流程：

| 系统 | 重构模块使用的数据目录 |
| --- | --- |
| macOS | `~/Library/Application Support/DataBoard/` |
| Windows | `%LOCALAPPDATA%\DataBoard\` |

该模块支持 `DATABOARD_DATA_DIR` 自定义目录，迁移时不覆盖目标已有文件。**不要在当前混合版本中假定业务数据已自动迁移，或仅设置该变量就能隔离所有旧业务读写。**

## 定时任务与推送

当前桌面入口启动风控监控；完整的盘前概览、快照与日报任务需要另行运行 `python main.py --schedule`。按北京时间及 A 股交易日历执行，日历不可用时跳过自动任务。

| 时间 | 任务 |
| --- | --- |
| 交易日 09:20 | 盘前市场概览 |
| 交易日 09:30–11:30、13:00–15:00，每 30 分钟 | 风险检查 |
| 交易日 15:10 | 持仓收益快照 |
| 交易日 17:00 | 每日投资简报 |

桌面风控使用 `BARK_URL`；调度任务支持 `SERVERCHAN_KEY` 或 `WECHAT_WEBHOOK`。配置变更后重启相关进程。

## 架构与优化模块

| 层次 | 代码 | 职责 |
| --- | --- | --- |
| 桌面适配 | [desktop_bridge.py](./desktop_bridge.py)、[desktop.js](./web/static/desktop.js) | 原生 IPC、界面资源内嵌、请求排队 |
| 接口 | [web/app.py](./web/app.py)、[web/news.py](./web/news.py) | 参数接收、响应和新闻路由；旧主接口尚未全面接入新分层 |
| 应用服务 | [services/](./services/) | 新闻聚合、AI 实例管理、风控及通知 |
| 领域规则 | [domain/ledger.py](./domain/ledger.py) | 独立于网络、文件和 Flask 的账本校验、持仓与收益计算 |
| 基础设施 | [infrastructure/](./infrastructure/) | TTL 缓存、连接池、原子 JSON 存储和桌面协议标记 |
| 数据与分析 | [tools/](./tools/)、[agents/](./agents/)、[knowledge/](./knowledge/) | 行情、分析工具、AI 与知识库 |
| 生命周期 | [desktop.py](./desktop.py)、[scheduler.py](./scheduler.py) | 窗口和后台任务 |

新增基础设施支持：

- 有容量上限、使用单调时钟过期的 LRU 缓存。
- 默认最多 8 个 HTTP 会话，独占借用，避免跨线程同时操作同一 Session。
- JSON 文件版本检查、返回独立数据副本及临时文件原子替换。
- 桌面请求最多 6 个同时执行、64 个排队；已取消的待执行请求不会提交给 Python。已经运行的请求仍依赖自身超时结束。
- 分离 AI 初始化锁与数据写锁，以及按下一交易时段等待的风控服务。

这些组件需要由运行入口与业务调用链接入才能产生效果；文件存在本身不等于已启用。

## 双平台构建

已有 [DataBoard.spec](./DataBoard.spec)、[requirements-build.txt](./requirements-build.txt) 和 [构建工作流](./.github/workflows/desktop.yml)。工作流支持手动触发或 `v*` 标签触发，在 macOS / Windows 分别构建，并运行 Python 与 JavaScript 测试。

**当前构建入口仍是命令行版 `main.py`，而构建配置使用无控制台模式，不能将当前产物视为可用的桌面发行版。** 应先完成入口整合及测试，再执行：

```sh
python -m pip install -r requirements-build.txt
python -m PyInstaller --noconfirm DataBoard.spec
```

配置目标产物为 macOS 的 `dist/DataBoard.app` 和 Windows 的 `dist/DataBoard/DataBoard.exe`。Windows 分发需保留整个产物目录。构建需在目标系统上进行；macOS 架构跟随 Python 的架构。配置未包含开发者签名与 macOS 公证。

## 自测与性能记录

### 上一轮重构版本的验证记录

上一轮会话中，完整重构代码曾通过以下验证：

- 28 项 Python 测试：桌面桥接、缓存并发与容量、连接池、数据迁移、交易生命周期、失败回滚、知识库初始化、监控和调度等。
- JavaScript 请求队列测试：并发上限、排队取消、响应返回及恢复。
- macOS 原生 WKWebView 测试：临时空数据、模拟离线网络下，界面加载、IPC 与 5 个页签切换通过，未捕获 JavaScript 错误，未启动 HTTP 服务。

当时本机 Python 3.12、5 次独立进程导入接口和调度模块的中位值：

| 指标 | 优化前 | 优化后 |
| --- | ---: | ---: |
| 导入耗时 | 224 ms | 91 ms |
| 导入 CPU 时间 | 223 ms | 91 ms |
| 进程峰值 RSS | 77.3 MiB | 49.7 MiB |

这些是**历史重构版本的模块导入基准**，不代表完整 GUI 启动时间、在线请求速度，也不能套用于当前混合代码状态。Windows GUI、真实行情供应商、付费 AI 和签名安装包未在该轮验证。

### 当前复测条件

本次仅同步文档，未重新运行业务测试。现有测试依赖重构后的数据隔离和接口约定；当前旧业务仍读取项目数据，因此不要直接对真实持仓目录执行整套测试或原生窗口自测。

完成入口与业务整合后，或在不含真实数据和密钥的独立副本中，可运行：

```sh
python -m unittest discover -s tests -v
node tests/test_desktop_queue.cjs
python tests/benchmark_startup.py
# 需要可用的本机图形桌面
python tests/smoke_desktop.py
```

测试文件位于 [tests/](./tests/)。Node.js 仅用于前端测试，应用运行本身不需要 Node.js。
