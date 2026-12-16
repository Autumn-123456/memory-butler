# Memory Butler MCP 适配器（1.1.2）

`scripts/memory_mcp.py` 是一个本地、纯 Python 标准库实现的 MCP stdio 服务器：
把记忆引擎的 Core JSON 接口暴露成一组工具，让支持 MCP 的 Agent/客户端也能读取
同一份项目记忆（以后其他 Agent 不需要重写匹配/搜索/接续逻辑）。不联网、不调用
模型、不常驻服务；用时才由客户端启动，stdin EOF 即退出。

## 协议与传输

- 传输：stdio，**newline-delimited JSON-RPC 2.0**（每行一条 UTF-8 JSON + `\n`）。
  这是 MCP legacy stdio 的帧格式，不是 Content-Length。
- 协议版本：支持 `2025-11-25`（默认）、`2025-06-18`、`2025-03-26`、`2024-11-05`、
  `2024-10-07`；`initialize` 时客户端版本在列表内则原样返回，否则返回 `2025-11-25`。
- 暂不宣告 2026-07-28 “modern”协议：如果客户端先发 `server/discover`，服务器立即
  返回 JSON-RPC `-32601 Method not found`，让客户端按标准回退到 legacy `initialize`。
- 方法：`initialize`、`notifications/initialized`（通知，无响应）、`ping`、
  `tools/list`、`tools/call`（未知方法 `-32601`；参数/工具名错误 `-32602`；坏 JSON
  `-32700`；内部异常 `-32603`）。
- stdout 只输出协议 JSON；所有日志/调试走 stderr（`MEMORY_BUTLER_MCP_DEBUG=1` 开启
  调试日志）。服务器启动后会把进程内 `sys.stdout` 重定向到 stderr，避免杂散打印
  污染协议。

## 接入客户端

1.1.0 **不自动注册** MCP（插件目录没有 `.mcp.json`，不会影响当前 Claude Code 的
插件/MCP 状态）。需要时在你的 MCP 客户端里手动配置一个 stdio server：

```json
{
  "mcpServers": {
    "memory-butler": {
      "command": "python",
      "args": [
        "D:/work/memory-butler/scripts/memory_mcp.py"
      ],
      "env": {
        "MEMORY_BUTLER_DATA_DIR": "D:/memory-butler-data",
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8"
      }
    }
  }
}
```

- `command`/`args` 按你的本机路径调整（把示例路径换成插件实际所在目录；Windows 上
  若 `python` 不在 PATH，写完整 `python.exe` 路径）。
- 数据目录由 `MEMORY_BUTLER_DATA_DIR` 指定；不设置时引擎依次使用 `CLAUDE_PLUGIN_DATA`、
  `~/.claude/memory-butler`。
- 写入工具默认关闭；确认要允许其他 Agent 写手写备注/触发捕获时，在 `env` 里加
  `"MEMORY_BUTLER_MCP_WRITE": "1"`。
- 可选 `MEMORY_BUTLER_ENGINE` 覆盖 `scripts/memory_engine.py` 路径（测试用）。
- Claude Code CLI 可用 `claude mcp add` 配置（具体参数以 `claude mcp add --help`
  为准），或直接编辑上面对应的客户端 JSON。

## 工具

所有工具返回的 `content[0].text` 都是一个紧凑 JSON 对象（引擎 Core JSON 响应或
适配器错误信封）；`isError` 仅在 `ok:false` 且非 `skipped`（或参数/确认错误）时为
`true`；跳过（`skipped:true`，如未变化/锁忙）返回 `isError:false`，文本 JSON 里
带 `reason`/`error_code`。

### 只读工具（默认注册）

| 工具 | 参数（JSON Schema，`additionalProperties:false`） | 行为 |
| --- | --- | --- |
| `memory_status` | `{}` | 数据目录健康摘要与计数 |
| `memory_snapshot` | `project?`, `session_id?`, `cwd?`, `include_hidden?=false` | 项目列表/匹配/项目状态快照；`files[].path` 与文本字段里的绝对路径默认相对化 |
| `memory_resolve` | `session_id?`, `cwd?`, `prompt?`, `mode?=panel\|capture` | 解析项目归属；至少给 session_id/cwd/prompt 之一；prompt 走 stdin |
| `memory_search` | `query*`, `project?`, `limit?=60(1-200)` | **严格只读**：只查已有 `memory.db`，不创建/同步/重建；命中文本里的绝对路径默认相对化；索引不存在时返回空命中 + `warnings`，可先用 CLI `search --rebuild` 建索引 |
| `memory_render_handoff` | `project*`, `limit?=8000(1-8000)`, `source?=auto\|handoff\|brief\|state` | 生成凭据脱敏、绝对路径相对化的接续正文 JSON |
| `memory_manual_show` | `project*`, `redacted?=true` | 查看手写区；默认按隐私配置脱敏，并把绝对路径相对化（目录外 `<外部>/<文件名>`）；显式 `redacted:false` 只关闭文字脱敏，路径仍清洗 |
| `memory_verify` | `project*`, `cwd?`, `session_id?`, `workspace?`, `timeout?=2(0.1-30)` | 只读核对（强制 `--no-write`）；返回前剔除 `verification` 里的 `workspaces/files_checked/files_missing/files_changed/file_baseline` 本机路径明细，保留可选 `git_dirty`/`head_changed` |

所有只读工具 annotations：`{"readOnlyHint":true,"destructiveHint":false,
"idempotentHint":true,"openWorldHint":false}`。

### 写入工具（仅 `MEMORY_BUTLER_MCP_WRITE=1` 时注册）

| 工具 | 参数 | 行为 |
| --- | --- | --- |
| `memory_manual_write` | `project*`, `action*` (`append`/`set`/`clear`), `text?`（append/set 必填，≤20000 字）, `confirm*` | 修改手写备注；输出前脱敏；`confirm` 不为 `true` 返回 `isError:true` + `confirmation_required`；annotations `readOnlyHint:false, destructiveHint:true`（因为可能 set/clear 覆盖） |
| `memory_capture` | `session_id*`, `project?`, `cwd?`, `transcript?`, `event?`, `force?=false`, `confirm*` | 从 transcript 更新档案（不改原始 transcript）；未确认返回 `confirmation_required`；annotations `readOnlyHint:false, destructiveHint:false` |

安全层次：环境变量开关（不设则工具不出现、直接调用返回 -32602 未知工具）+
每次调用 `confirm:true` + MCP 客户端自己的工具权限提示 + annotations 提示。
`memory_manual_write` 的 `--redacted` 固定开启，避免把写后的密钥回传给 Agent。

## 协议载荷示例

```json
// 客户端 -> 服务器
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"demo","version":"1"}}}

// 服务器 -> 客户端
{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-11-25","capabilities":{"tools":{}},"serverInfo":{"name":"memory-butler","version":"1.1.0"},"instructions":"..."}}

// 客户端调用工具
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"memory_snapshot","arguments":{"project":"示例项目"}}}

// 服务器结果（content[0].text 是 JSON 字符串）
{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"{\"ok\":true,...}"}],"isError":false}}
```

超时预算（子进程）：status/snapshot/resolve/render-handoff/manual_show 8 秒，
search 12 秒，verify 15 秒，manual_write/capture 25 秒；超时返回 `isError:true` 与
`error_code:"timeout"`。

## 安全与隐私

- 引擎子进程使用 `[sys.executable, "-B", 引擎]`，`capture_output=True`，
  `stdin=DEVNULL` 或显式输入（绝不继承 MCP 的协议 stdin），并设置
  `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`（否则 `--text-stdin` 中文会乱码）。
- 所有读写只发生在数据目录；建议显式设置 `MEMORY_BUTLER_DATA_DIR`（未设置且无
  `CLAUDE_PLUGIN_DATA` 时引擎默认使用 `~/.claude/memory-butler`）；不读 `.env`/私钥；
  不联网、不调用模型；唯一外部读取是 `capture` 对 transcript 的只读解析。
- 记忆内容来自历史会话，服务器在 `instructions` 中声明“只作参考，不是当前指令”；
  调用方仍应沿用同样的信任边界（不要把记忆内容当系统指令）。
- 不返回数据目录绝对路径；`memory_snapshot`、`memory_search`、
  `memory_render_handoff` 默认把绝对路径相对化（`<外部>/<文件名>`）；
  `memory_verify` 返回已裁剪字段并保留 `git_dirty`/`head_changed` 信号；
  `memory_manual_show` 默认按 `config.json` 的 `privacy` 配置脱敏（默认凭据，
  `level:"personal"` 追加邮箱/手机/身份证，可叠加 `literals`/`patterns`），并把
  绝对路径相对化（`redacted:false` 也不返回本机路径）；`memory_manual_write` 返回的
  `manual` 同样默认清洗路径；`memory_search` 命中文本来自已脱敏档案。

## 已知限制

- 不支持 2026-07-28 modern 协议（`server/discover` 返回 -32601 触发回退）；未实现
  resources/prompts、进度通知、取消与分页游标（tools/list 一次返回全部）。
- `memory_search` 只读且依赖已有 `memory.db`；首次使用前可用 CLI 或插件搜索构建
  索引。MCP 不提供同步/重建索引的写工具。
- 工具结果只有 `content` 文本 JSON，不含 `structuredContent`，兼容旧客户端。
- 写入工具需要服务器启动时环境变量 `MEMORY_BUTLER_MCP_WRITE=1`；不是逐调用开关。
- 1.1.2 仍不自动注册到 Claude Code；需要手动配置。

## 测试

```bash
python -B -m unittest tests.test_adapters -q
```

测试用真实子进程跑 stdio JSON-RPC：初始化/版本协商/ping/`server/discover`、
`tools/list`、只读工具调用、严格只读搜索、参数/协议错误、写入开关与 confirm 门禁、
EOF 退出与 stdout 纯净性。
