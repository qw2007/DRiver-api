# DRiver-api · Driver Platform

**plugins means functions** 是驱动库的设计原则。查数据库、整理课堂截图、给笔记做摘要，这些业务功能都由可插拔的插件提供。你可以为数据助手只启用 SQLite，也可以给网课笔记应用只启用 `pho_note`。一个插件可以提供多个有名称、参数和返回值的工具。

核心负责发现和执行工具、校验参数、检查权限、装卸插件。空配置启动时只有用于测试调用链的内置 `echo`。PostgreSQL 驱动、图片压缩和 MCP SDK 都是可选依赖，按用途安装即可。

| 想让应用做什么 | 启用什么 | 调用方能用什么 |
| --- | --- | --- |
| 查询本地 SQLite 库 | `sqlite` | `search_database` 支持按表读取、选列、等值筛选和分页 |
| 查询 PostgreSQL | `postgres` + `[postgres]` 依赖 | `search_postgres` 使用相同的查询参数 |
| 整理网课截图和笔记 | `pho_note` | `note_*` 工具管理笔记、图片、批注、版本、AI 和同步 |
| 接入自己的服务 | 注册远程插件 | 服务声明的工具进入同一份工具清单 |

[运行第一个工具](#运行第一个工具) · [SQLite 查询演示](#sqlite-查询演示) · [编写自己的插件](#编写自己的插件) · [连接-agent](#连接-agent) · [PhoNote 桌面应用](https://github.com/qw2007/PhoNote)

## 运行第一个工具

需要 Python 3.11 或以上版本。先克隆仓库，后续命令都从仓库根目录执行。

```shell
git clone https://github.com/qw2007/DRiver-api.git
cd DRiver-api
```

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m uvicorn driver_platform.main:app --host 127.0.0.1 --port 8000
```

**macOS 或 Linux**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m uvicorn driver_platform.main:app --host 127.0.0.1 --port 8000
```

保持服务运行。在浏览器打开本地的 [交互式 API 文档](http://127.0.0.1:8000/docs)，展开 `POST /v1/tools/execute`，点击 **Try it out**，填入下面的 JSON 并点击 **Execute**。也可以在第二个 PowerShell 终端运行同一请求。

```json
{"tool": "echo", "arguments": {"message": "hello", "times": 2}}
```

```powershell
$base = 'http://127.0.0.1:8000'
Invoke-RestMethod "$base/health"
(Invoke-RestMethod "$base/v1/tools").name
Invoke-RestMethod "$base/v1/tools/execute" -Method Post -ContentType 'application/json' -Body '{"tool": "echo", "arguments": {"message": "hello", "times": 2}}' | ConvertTo-Json -Depth 5
```

```json
{"tool": "echo", "contract_version": "1.0", "result": {"echo": "hello\nhello", "times": 2}}
```

`GET /v1/plugins` 列出已启用且对当前凭证可见的插件。`GET /v1/tools` 返回可调用的工具和各自的 `input_schema`、`output_schema`。调用其他工具时，沿用同一个执行地址，替换 `tool` 和 `arguments` 即可。

## SQLite 查询演示

仓库自带四条虚构的客户记录。下面先生成演示库、启用 SQLite 插件，再查出两家上海客户。先在服务终端按 **Ctrl+C** 停止上一步的服务。

**Windows PowerShell**

```powershell
.\.venv\Scripts\python.exe deploy/demo/seed_demo_db.py --path .venv/demo.db
$env:DRIVER_PLUGINS = 'sqlite'
$env:DRIVER_SQLITE_PATH = (Resolve-Path .venv/demo.db).Path
.\.venv\Scripts\python.exe -m uvicorn driver_platform.main:app --port 8000
```

**macOS 或 Linux**

```bash
.venv/bin/python deploy/demo/seed_demo_db.py --path .venv/demo.db
DRIVER_PLUGINS=sqlite DRIVER_SQLITE_PATH="$PWD/.venv/demo.db" \
  .venv/bin/python -m uvicorn driver_platform.main:app --port 8000
```

刷新 `GET /v1/plugins`，可以看到插件 `sqlite`。此时工具清单从 `echo` 增加到 `echo`、`search_database`。在交互式文档中向 `POST /v1/tools/execute` 提交下列请求。

```json
{
  "tool": "search_database",
  "arguments": {
    "table": "customers",
    "columns": ["name", "plan"],
    "filters": {"city": "上海"},
    "limit": 2
  }
}
```

```json
{
  "tool": "search_database",
  "contract_version": "1.0",
  "result": {
    "table": "customers",
    "columns": ["name", "plan"],
    "rows": [
      {"name": "Acme 制造", "plan": "pro"},
      {"name": "海纳咨询", "plan": "basic"}
    ],
    "row_count": 2,
    "total": 2,
    "truncated": false
  }
}
```

把 `limit` 改成 `1`，本页的 `row_count` 会变成 `1`，匹配总数 `total` 仍为 `2`。把 `offset` 设为 `1` 可以读第二页。SQLite 插件以只读模式打开已有文件。接入自己的数据库时，将 `DRIVER_SQLITE_PATH` 换成其路径，并替换请求中的表名和列名。

## 选择插件

下文安装可选依赖时，`python` 指快速开始创建的虚拟环境解释器。在 Windows 上可直接使用 `.\.venv\Scripts\python.exe`，在 macOS 或 Linux 上使用 `.venv/bin/python`。

`DRIVER_PLUGINS` 接受逗号分隔的本地插件 ID，例如 `sqlite,pho_note`。改变本地插件配置后重启进程，新工具清单即生效。

| 插件 | 必要配置 | 常用选项 |
| --- | --- | --- |
| `sqlite` | `DRIVER_SQLITE_PATH` 指向已有数据库文件 | 可直接使用 Python 标准库的 SQLite 驱动 |
| `postgres` | 在虚拟环境执行 `python -m pip install -e ".[postgres]"` 并设置 `DRIVER_POSTGRES_DSN` | 示例 DSN 为 `postgresql://user:password@localhost:5432/shop`。通过只读会话查询 |
| `pho_note` | 设置 `DRIVER_PLUGINS=pho_note` | `DRIVER_NOTES_DIR` 默认是用户目录下的 `PhoNote`。可选 `[images]` 依赖让入库截图压成 WebP |

**PhoNote 是这个机制的一种用法。** 桌面端接收网课截图，插件用 `note_add_capture` 收集图片、`note_compose` 把多张截图组成一篇笔记。课后可调用 `note_summarize` 整理内容，或用 `note_export` 导出。桌面端、热键和使用演示见 [PhoNote](https://github.com/qw2007/PhoNote)。

独立运行笔记插件时，开启 `DRIVER_NOTES_UI=1` 可访问 `/notes/api/tree` 和手机页面 `/notes/api/m`。数据保存在 `phonote.db` 与 `media/`。可选功能如下。

- **AI 整理**。默认 `DRIVER_NOTES_LLM=off`。设为 `manual` 可导出上下文供手动整理。设为 `openai` 或 `anthropic` 时需提供 `DRIVER_NOTES_LLM_API_KEY`，可用 `DRIVER_NOTES_LLM_MODEL` 指定模型。OpenAI 兼容服务可通过 `DRIVER_NOTES_LLM_BASE_URL` 指定地址。
- **备份与同步**。`note_backup` 会归档本地数据库和媒体。设置 `DRIVER_NOTES_WEBDAV_URL` 可启用 `note_sync_push`、`note_sync_pull`，账号密码分别用 `DRIVER_NOTES_WEBDAV_USER`、`DRIVER_NOTES_WEBDAV_PASSWORD`。同步按单主设备快照工作，本地有未推送改动时会拒绝拉取。
- **构建 Windows 桌面后端**。将两个仓库放在同一父目录，按 PhoNote 的 `backend/backend-lock.json` 检出对应的驱动库提交，以干净工作区构建。从驱动库根目录执行下列命令，生成的可执行文件与来源记录均在 PhoNote 的 `backend/bin/`。

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[build,images]"
$env:PHONOTE_PLATFORM = (Get-Location).Path
powershell -NoProfile -ExecutionPolicy Bypass -File ..\PhoNote\scripts\build-backend.ps1
```

### 管理课堂截图和搜索笔记

启用 `pho_note` 和 `DRIVER_NOTES_UI=1` 后，下面的路径都相对 `/notes/api`。读取需要 `notes_read`，写入需要 `notes_write`。

| 请求 | 客户端用法 |
| --- | --- |
| `GET /captures?unused_only=true&limit=60` | 最新截图在前，同一秒内按入库顺序倒排。继续读取时传 `before=上一页最后的capture_id`，新截图不会挤掉旧页。每页最多 200 张 |
| `POST /notes` | 提交 `{"title":"导数","capture_ids":["cap_a","cap_b"]}`。按传入顺序挂图，每篇最多 50 张，图片无效时取消整次创建 |
| `PUT /notes/{id}/images` | 先读笔记，再提交 `{"expected_capture_ids":["cap_a"],"capture_ids":["cap_a","cap_b"]}` 追加图片。原列表已变时返回 409。省略校验字段会整体替换配图 |
| `GET /notes?query=差商` | 匹配标题或正文，返回带上下文的 `snippet`。百分号和下划线按字面量匹配 |

### 记录一节课的时间轴

`pho_note` 0.6.0 把课堂时间轴、复习思路、批注和配图放在同一个笔记库内。每个库同一时刻只能有一节进行中或暂停的课堂。所有操作使用原有的 `notes_read` 和 `notes_write` 权限。

1. 对已有笔记执行 `POST /notes/{note_id}/lectures`，得到课堂 `id`。可通过 `GET /lectures/active` 找回尚未结束的课堂。
2. 每 20 秒调用 `POST /lectures/{id}/checkpoint` 保存进度。间隔超过 90 秒或系统时间回拨时，进度停在上次保存的位置。把末尾的 `checkpoint` 换成 `pause`、`resume`、`end` 可以暂停、继续、下课。
3. 对 `POST /lectures/{id}/events` 发送 `{"kind":"capture","capture_id":"cap_a"}` 关联已上传的截图，或发送 `{"kind":"question","label":"为什么 h 不能为 0？"}` 记录疑问。重点使用 `mark`。时间戳由服务端生成，单位是毫秒。图片超过笔记容量会返回 `attached: false`，仍能在时间轴查看。
4. `GET /notes/{note_id}/lectures` 按时间倒序列出历次课堂。用 `GET /lectures/{id}` 读取一节课的所有事件，包含上课期间这篇笔记新增的批注和 AI 回复。标记和疑问可用 `PATCH /lectures/{id}/events/{event_id}` 改写 `label`，疑问还可提交 `{"resolved":true}`。同路径 `DELETE` 可移除标记或疑问。

**固定提问时的板书。** 当课堂详情返回 `can_anchor_questions: true` 时，在开始输入时记下课堂已过的毫秒数和所选板书事件的 `id`。保存时可向 `POST /lectures/{id}/events` 提交以下内容。

```json
{
  "kind": "question",
  "label": "为什么可以先约去 h？",
  "anchor": { "offset_ms": 8000, "capture_event_id": "evt_abc" }
}
```

即使输入期间又收到新图，这条问题仍记在第 8 秒。所选事件须是本节课在该时刻或之前的板书。只记时间时将 `capture_event_id` 设为 `null`。省略 `anchor` 则沿用提交时刻与最新板书。暂停期间不能新增事件，继续上课后可用原位置重试。

在首页用 `GET /lectures/recap` 获取最近已结束的课堂摘要，包含课名、时长、板书数 `capture_count` 和未解决的疑问数 `pending_questions`。默认不返回事件正文。需要从首页直接复习时可加 `?include_question=true`，`question` 返回按时间排序的第一条待解疑问的 `id`、`offset_ms`、`label` 和 `capture_id`，没有待解疑问时为 `null`。没有已结束的课堂时整个响应为 `null`。

### 对照正文和板书复习

当 `GET /lectures/{id}` 返回 `can_review_passages: true` 时，创建课堂事件可同时附上 `passage`。它记录原始 Markdown 中的 UTF-16 偏移量 `offset`、不超过 256 个字符的原句 `quote` 和前后各不超过 64 字的 `prefix`、`suffix`。笔记改动后，客户端可借助上下文重新定位。请勿只按时间戳匹配事件，不同课堂的时间点可能相同。

课堂详情中每个事件的 `review` 包含 `revision`、`passage` 和 `thought`。尚未关联或补写过的事件返回 `null`。用 `PUT /lectures/{id}/events/{event_id}/review` 保存整条复习记录，下课后也可保存。

```json
{
  "expected_revision": 0,
  "passage": {"offset": 0, "quote": "先约分，再取极限。"},
  "thought": "先保留两个不同的点，才能计算割线的斜率。"
}
```

首次写入空记录时传 `0`，已有记录传上一次返回的 `revision`。收到 HTTP 409 时先保留用户草稿，再读取最新记录。解除关联时传 `passage: null` 并带上原思路。思路最多 20,000 字，不会改写笔记正文或生成正文版本。删除课堂事件会同时删除它的复习记录。旧笔记库首次打开时自动加表，数据库备份包含复习记录。

### 在自己的客户端接入笔记助手

启用 `pho_note` 和 `DRIVER_NOTES_UI=1` 后，可以通过 `/notes/api` 调用下列端点。在聊天和总结请求中显式传 `context`，模型只会收到本次指令、选中的文字和截图。只提问时传 `{"text":"","capture_ids":[]}`。已有客户端省略 `context` 时仍使用原来的笔记上下文。

| POST 路径（相对 `/notes/api`） | 请求示例 | 用途 |
| --- | --- | --- |
| `/ai/test` | `{}` | 分别发送一条合成文本请求和一张测试色卡，返回 `text`、`vision` 两项的 `ok`、`detail`。使用已配置模型，会消耗其调用额度 |
| `/notes/{id}/chat` | `{"message":"解释这个符号","context":{"text":"Δx","capture_ids":[]}}` | 在线提问。可从当前笔记的 `images` 中选择最多六个 `capture_id` |
| `/notes/{id}/web-context` | `{"instruction":"解释这个符号","context":{"text":"Δx","capture_ids":[]}}` | 在任意 AI 模式下生成可复制的 `copy_text` 和需要手动附上的 `images` |
| `/notes/{id}/replies/preview` | `{"reply":"Δx 表示自变量的增量。"}` | 预览普通 Markdown 或结构化回复，返回 `summary` 和 `edits` |
| `/notes/{id}/messages` | `{"body":"Δx 表示自变量的增量。"}` | 用户选择保留后，将回答存入该篇笔记的讨论区 |
| `/notes/{id}/apply` | `{"find":"","replace":"Δx 表示自变量的增量。","expected_body_md":""}` | 用户确认后追加或替换。把预览时的已保存正文放进 `expected_body_md`，正文已变会返回 409，客户端可刷新后再预览 |

网页上下文和回复预览需要 `notes_read` 权限，在线聊天、模型测试和写入操作需要 `notes_write`。截图和文字在用户选定服务并发送后才需要交给服务商。

## 编写自己的插件

**放在驱动库中运行**时，先定义工具的名称、输入与输出模型及 `async execute()`，再让插件的 `tools()` 返回这些工具。在本地插件目录的 `PLUGIN_FACTORIES` 中注册 ID 和工厂，随后即可用 `DRIVER_PLUGINS` 选择它。`setup()` 用于打开资源，`teardown()` 用于释放资源。插件实现版本与工具对外契约版本分别管理。可对照 [工具基类](src/driver_platform/tools/base.py)、[插件基类](src/driver_platform/plugins/base.py)、[SQLite 插件](src/driver_platform/plugins/sqlite.py) 和 [本地插件目录](src/driver_platform/plugins/catalog.py)。

**独立部署**时，自己的服务只需实现 `GET /manifest` 报告工具与参数，以及 `POST /execute` 执行请求。下面在本机演示动态注册与卸载。各终端都从仓库根目录开始，请先结束占用 8000 端口的上一个示例。参考实现和完整 HTTP 契约见 [远程回声服务](examples/remote_echo_service.py) 和 [远程插件协议](docs/stages/stage-6.md)。

**终端一**启动独立插件服务。

```powershell
.\.venv\Scripts\python.exe examples/remote_echo_service.py --port 9100
```

**终端二**启动驱动库。演示给管理和调用分别分配了一个仅在本机示例使用的密钥。

```powershell
$env:DRIVER_REMOTE_PLUGIN_ENABLED = '1'
$env:DRIVER_AUTH_MODE = 'required'
$env:DRIVER_API_KEYS = 'demo-admin:plugin_admin,demo-client:remote_echo'
.\.venv\Scripts\python.exe -m uvicorn driver_platform.main:app --port 8000
```

**终端三**注册、调用、卸载同一个插件。

```powershell
$base = 'http://127.0.0.1:8000/v1'
$admin = @{ 'X-API-Key' = 'demo-admin' }
$client = @{ 'X-API-Key' = 'demo-client' }
Invoke-RestMethod "$base/plugins/remote" -Method Post -Headers $admin -ContentType 'application/json' -Body '{"plugin_id":"echo_farm","base_url":"http://127.0.0.1:9100"}'
(Invoke-RestMethod "$base/tools" -Headers $client).name
Invoke-RestMethod "$base/tools/execute" -Method Post -Headers $client -ContentType 'application/json' -Body '{"tool":"remote_echo","arguments":{"message":"hello","times":2}}' | ConvertTo-Json -Depth 5
Invoke-RestMethod "$base/plugins/remote/echo_farm" -Method Delete -Headers $admin
ConvertTo-Json -InputObject (Invoke-RestMethod "$base/tools" -Headers $client)
```

调用结果的 `result.repeated` 为 `["hello","hello"]`。卸载后，调用凭证能看到的工具清单恢复为空。要在启动时装载远端，可设置 `DRIVER_REMOTE_PLUGINS=echo_farm=http://127.0.0.1:9100`，并先启动远程服务。

## 连接 Agent

| 入口 | 配置 | 用法 |
| --- | --- | --- |
| HTTP | 默认可用 | `GET /v1/tools` 发现工具，再通过 `POST /v1/tools/execute` 提交 `tool` 与 `arguments` |
| OpenAI 工具定义 | 设置 `DRIVER_PROTOCOLS=openai` 后重启 HTTP 服务 | `GET /v1/protocols/openai/tools` 返回可传给模型的 `tools`。客户端把模型选中的函数名与参数发回执行入口 |
| MCP stdio | 在虚拟环境中执行 `python -m pip install -e ".[mcp]"` | 让 MCP 客户端启动下列进程，自其工具列表中选用 `search_database` |

下面是接受 `mcpServers` JSON 配置的客户端示例。将两个路径替换为本机刚才创建的解释器和演示库的**绝对路径**。macOS 和 Linux 上的解释器路径是项目下的 `.venv/bin/python`。

```json
{
  "mcpServers": {
    "driver-platform": {
      "command": "C:/projects/DRiver-api/.venv/Scripts/python.exe",
      "args": ["-m", "driver_platform.protocols.mcp_server"],
      "env": {
        "DRIVER_PROTOCOLS": "mcp",
        "DRIVER_PLUGINS": "sqlite",
        "DRIVER_SQLITE_PATH": "C:/projects/DRiver-api/.venv/demo.db"
      }
    }
  }
}
```

### 凭证与权限

上面的快速开始绑定本机回环地址，默认关闭鉴权。启用鉴权时设置 `DRIVER_AUTH_MODE=required`，用 `DRIVER_API_KEYS` 定义哪些密钥能使用哪些工具。示例 `demo-read:echo|search_database` 允许两个工具，HTTP 客户端使用 `X-API-Key` 或 `Authorization: Bearer …`。给 MCP 子进程设置同一套鉴权配置，并用单数的 `DRIVER_API_KEY` 选择调用身份。

`/health` 始终公开。带作用域的密钥只能看到和调用相应工具。远程插件管理使用 `plugin_admin`，PhoNote 的 REST 读写分别使用 `notes_read` 和 `notes_write`。调用失败可先看响应中的 `error.code`。

| 状态码 | 检查什么 |
| --- | --- |
| 401 | 鉴权已开启，检查是否传入了有效密钥 |
| 403 | 密钥有效，检查其工具或管理作用域 |
| 404 | 检查工具是否已装载，或相应的可选接口是否已开启 |
| 422 | 对照工具的 `input_schema` 检查必填字段、类型和范围 |

## 部署与开发

- **Docker Compose**。运行 `docker compose up -d --build` 会启动平台（8000）、Prometheus（9090）和 Grafana（3000）。默认演示库与上文相同，带 `X-API-Key: read-key` 可运行同一条查询。Grafana 演示账号为 `admin`，默认密码为 `admin`。部署时在 `.env` 替换演示凭证。运行 `docker compose down` 会停止服务并保留数据卷。[环境样例](.env.example) · [Compose 配置](docker-compose.yml)
- **监控**。本地进程设 `DRIVER_METRICS_ENABLED=1` 后可抓取 `/metrics`。开启鉴权时再设 `DRIVER_METRICS_PROTECTED=1` 可保护此端点。`DRIVER_LOG_FORMAT=json` 输出结构化日志，`X-Request-ID` 可关联一次请求。[指标与看板](docs/stages/stage-5.md)
- **多副本**。Compose 叠加 `docker-compose.scale.yml` 可启用 nginx 网关。Kubernetes 使用 `kubectl apply -k deploy/k8s`，需先让集群能拉取 Deployment 指定的镜像，并配置 Secret。清单中的 SQLite 演示库为每副本本地数据。[滚动更新与限制](docs/stages/stage-8.md) · [Kubernetes 清单](deploy/k8s)
- **贡献代码**。在已激活的虚拟环境中执行以下检查。核心与插件的测试在 [tests](tests)，发布流程在 [CI 配置](.github/workflows/ci.yml)。

```shell
python -m pip install -e ".[dev]"
python -m ruff check .
python -m ruff format --check src tests deploy examples
python -m mypy
python -m pytest --cov=driver_platform --cov-report=term-missing --cov-fail-under=90
python -m bandit -r src -q
python -m pip_audit
```

### 设计与实现索引

| 阶段 | 设计文档 | 主要代码 |
| --- | --- | --- |
| 0–1 | [骨架与 CI](docs/stages/stage-0.md) · [工具契约与错误响应](docs/stages/stage-1.md) | [API](src/driver_platform/api) · [工具注册与执行](src/driver_platform/tools) |
| 2–3 | [插件生命周期](docs/stages/stage-2.md) · [MCP 与 OpenAI 工具定义](docs/stages/stage-3.md) | [插件](src/driver_platform/plugins) · [协议适配](src/driver_platform/protocols) |
| 4–6 | [作用域](docs/stages/stage-4.md) · [可观测性](docs/stages/stage-5.md) · [远程插件](docs/stages/stage-6.md) | [鉴权](src/driver_platform/security) · [日志与指标](src/driver_platform/observability) · [远程插件实现](src/driver_platform/plugins/remote.py) |
| 7–8 | [容器交付](docs/stages/stage-7.md) · [滚动更新与契约兼容](docs/stages/stage-8.md) | [部署示例](deploy) |

[项目任务书](docs/task-brief.md) · [环境与工具](docs/environment.md) · [维护交接](docs/handoff.md) · [变更记录](CHANGELOG.md) · [MIT 许可证](LICENSE)
