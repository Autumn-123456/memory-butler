# Memory Butler Core API（1.1.2）

记忆引擎 `scripts/memory_engine.py` 的稳定 JSON 接口契约，供插件以及
CLI / MCP / 其他 Agent 适配器共用。1.0.0 抽出了核心 JSON 契约；1.1.0 增加
CLI 适配器（`docs/CLI.md`）与 MCP stdio 适配器（`docs/MCP.md`）、`search --readonly`，
并把插件剩余路径（面板快照、捕获、手写备注）也切到 Core API。面板 UI、宿主
hooks、权限、弹窗与 `<memory-data>` 定界仍留在插件侧。

## 1. 范围与非目标

1.0.0/1.1.0 提供 JSON 的 7 组核心接口（8 个子命令）：

| 命令 | 用途 | 写文件 | 取捕获锁 |
| --- | --- | --- | --- |
| `resolve` | 把会话 id / 工作目录 / 提示词解析成项目（面板或捕获语义） | 否 | 否 |
| `snapshot` | 只读导出项目列表、索引/关联状态、匹配结果和一个项目的状态 | 否 | 否 |
| `status` | 只读数据目录健康摘要与计数 | 否 | 否 |
| `render-handoff` | 只读生成可注入正文（handoff → brief → state 回退） | 否 | 否 |
| `search` | 全文搜索（FTS5 `memory.db`） | 默认同步 `memory.db` | 否 |
| `verify` | 核对 git 分支/HEAD/工作区与关键文件 | 默认写 `state.json`/`handoff.md` | 写模式取 |
| `capture` | 从 transcript 更新项目档案 | 是（项目档案、索引、搜索库） | 是 |
| `manual` | 查看/修改 `brief.md` 的 MANUAL 手写区 | set/append/clear 写 | 写模式取 |

1.0.0/1.1.0 明确不为以下命令提供 JSON（继续走现有中文文本 CLI）：
`backup`、`migrate`、`move`、`remove`、`restore`、`history`、`undo`、`list`、
`show`、`sessions`、`init`、`reindex`、`doctor`、`private`、`alias`、`setdir`、
`merge`、`rename`、`archive`、`unarchive`、`forget`。需要时再按需追加，不在 1.x
一次性承诺整个 CLI。

CLI / MCP 适配器见：

- [CLI.md](CLI.md)：薄命令行适配器（默认安全选项、`--data-dir`、`--json`、`--yes` 门禁）
- [MCP.md](MCP.md)：MCP stdio 服务器（默认只读工具、写入工具需环境变量与 confirm）

非目标：无常驻服务、不联网、不调用模型、不提供向量检索或 LLM 提取。

## 2. 版本模型

| 层 | 值 | 说明 |
| --- | --- | --- |
| 发布版本（semver） | `1.1.0` | `.claude-plugin/plugin.json` 的 `version` |
| 接口版本 `api_version` | `1` | 命令语义、字段含义、错误码发生破坏性变化才升 |
| 响应结构 `schema_version` | `1` | 兼容地新增可选字段不升；只有破坏结构才升 |
| 数据版本 | `state`/`project`/`index`/`config` = `2`；`links` = `1`；`undo-stack` = `1`；`verification.schema` = `1`；`memory.db` `user_version` = `2` | 1.1.0 不改数据版本，不新增必填字段 |

兼容规则：

- 读方必须忽略未知字段；写方只在现有对象里追加可选字段。
- 1.0.0/1.1.0 接受缺少 `version` 或缺 0.9.1+ 新字段（`problems`、`decision_candidates`、
  `todo_items`、`verification`、`decisions.source/status/session`、`pending_stale`）
  的旧文件；`index.json` 接受 v1/v2；`memory.db` 版本不符或损坏会在搜索时重建。
- `state.json` 是派生文件：除 `verification` 由 `carry_previous_verification` 保留
  外，未知字段在重建时不会保真。`project.json`、`links.json`、`sessions/*.json` 是
  权威数据。
- `links.json` 损坏时只报告（`links.error` / 非空 `links_error`），不覆盖。
- 损坏的 `project.json` 在 `snapshot.index.broken_projects` 中列出，不进入匹配和
  `snapshot.projects`。

## 3. 调用约定

- 解释器：Python 3（标准库，无第三方依赖）。插件按 `MEMORY_BUTLER_PYTHON` →
  `python` → `python3` → `py -3` 探测；每个候选探测超时 5 秒，仅接受 Python 3。
- 数据目录：引擎命令本身没有 `--data-dir`；由环境变量 `MEMORY_BUTLER_DATA_DIR` 决定，
  未设置时先看 `CLAUDE_PLUGIN_DATA`，再未设置默认 `~/.claude/memory-butler`。
  插件另支持 `userConfig.dataDir`，解析顺序为 `userConfig.dataDir` >
  `CLAUDE_PLUGIN_DATA` > `MEMORY_BUTLER_DATA_DIR` > 插件目录下的 `data/`；
  插件调用引擎时会把这个结果注入 `MEMORY_BUTLER_DATA_DIR`。CLI 适配器的
  `--data-dir` 也会设置 `MEMORY_BUTLER_DATA_DIR`。
- 编码：JSON 以 UTF-8 输出（`ensure_ascii=False`）；调用方应设置
  `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8` 并按 UTF-8 解码 stdout/stderr。
- `--json`：放在子命令参数任意位置（须出现在 argv 中）。JSON 模式下 stdout 只输出
  **一个** JSON 对象，末尾一个换行；诊断信息只进 JSON 的 `warnings` 或 stderr。
  Python 侧中文文本日志在 JSON 模式下不写 stdout。
- 结果可能是多行 pretty JSON 吗？不会：单行紧凑 JSON，便于调用方 `JSON.parse`。
- Windows 命令行上限约 32k 字符。长文本参数请用 `manual --set/--append --text-stdin`
  或 `resolve --prompt-stdin` 从 stdin 传入；其余 `--set=`/`--append=` 短文本仍可用。

## 4. 信封、退出码与错误码

所有 Core JSON 响应顶层包含：

```json
{
  "ok": true,
  "api_version": 1,
  "schema_version": 1,
  "command": "resolve"
}
```

失败/跳过响应保留旧字段并追加：

```json
{
  "ok": false,
  "api_version": 1,
  "schema_version": 1,
  "command": "capture",
  "error": "另一个捕获正在进行，请稍后重试。",
  "error_code": "busy",
  "skipped": true,
  "reason": "lock_busy",
  "warnings": []
}
```

- `ok`：命令是否完成并得到确定结果。空结果（搜索无命中、解析无匹配、空数据目录）
  也算 `ok: true`。
- `skipped: true`：未执行（预览、未变化、锁忙、归属守卫、已归档等），不代表失败。
- `warnings: []`：非致命提示（如 `links.json` 损坏、`brief.md` 缺 MANUAL 标记）；
  捕获时 MANUAL 警告不会再写 stdout。
- `error`：人类可读中文消息；`error_code`：稳定机器码；`reason`：跳过/失败细因。

### 退出码

| 退出码 | 含义 |
| --- | --- |
| `0` | 完成且结果确定（含空结果、无匹配、无命中） |
| `1` | 失败（含所有 JSON 模式的参数错误、找不到项目、数据错误） |
| `2` | 跳过/未变化/锁忙/守卫拒绝（JSON 中带 `skipped: true` 与 `reason`/`error_code`） |

注意：

- 旧文本命令保留 argparse 默认行为：参数错误打印 usage 到 stderr 并退出 `2`。
- JSON 模式下 `--json` 在 argv 中时，argparse 参数错误（缺必填参数、非法 choice、
  未知参数）改为输出 `error_code: "invalid_args"` 的 JSON 并以 `1` 退出，stdout
  无 usage 文本，命令名取 argv 中第一个非 `-` 开头的参数。
- 调用方不要只看退出码判定跳过：退出码 `2` 且 stdout 无 JSON 时应视为无效/旧引擎
  参数错误，按 `invalid_json` 降级。

### error_code 常用值

| error_code | 出现位置 | 说明 |
| --- | --- | --- |
| `invalid_args` | 全部 | 参数缺失/非法、空内容、`--text-stdin` 用法错误 |
| `not_found` | `snapshot` `render-handoff` `manual` `verify` | 找不到项目 |
| `ambiguous` | `snapshot` `render-handoff` `manual` | 名称同时匹配多个项目 |
| `busy` | `capture` `verify` `manual` | 锁忙（`reason: "lock_busy"`） |
| `unchanged` | `capture` `manual` | 没有变化（`reason: "unchanged"`） |
| `no_session` / `transcript_missing` / `transcript_unreadable` | `capture` | 跳过原因 |
| `project_not_found` / `unowned` / `archived` | `capture` | 跳过原因 |
| `project_gone` / `project_renamed` | `verify` | 已删除/改名跳过 |
| `too_long` / `invalid_marker` | `manual` | 手写内容超长或包含 MANUAL 标记 |
| `missing_state` / `verify_failed` | `verify` | 缺 `state.json` 或核对失败 |
| `search_failed` | `search` | 搜索异常 |
| `internal` / `io_error` | `capture` / `manual` | 内部或 IO 异常 |

## 5. 命令契约

### 5.1 `resolve`

只读解析，不取锁、不解析 transcript、不写任何文件。

参数：

- `--session <id>`：会话 id
- `--cwd <dir>`：工作目录
- `--prompt <text>` 或 `--prompt-stdin`：提示词（二选一，用于面板模式的项目名匹配）
- `--mode panel|capture`（默认 `panel`）
- `--json`

至少提供 `--session`、`--cwd`、`--prompt` 之一，否则 `invalid_args`、退出 1。

模式语义：

- `panel`（插件面板/注入语义）：跳过 `private` 与 `archived` 项目、损坏的
  `project.json`；`removed/<session>.json` 阻断 link / session_ids / cwd 三条路径。
  顺序：
  1. `links.json` 的 `links[session]` 按项目名/别名/组名/目录名精确或唯一部分名解析；
     找不到 → `match.kind="link"`、`missing_name=<链接里的项目名>`、`project=""`；
     命中但该项目有本会话的 `removed/` 标记 → 视为陈旧关联，继续后两步。
  2. 项目 `session_ids` 含该会话 → `kind="session"`；多个取 `last_active` 最新者
     （来自 `state.json` 最近会话 `last_at`，缺省 `project.json.updated_at`）。
  3. 工作目录命中项目 `groups[].workspace` 之一（最长目录优先，平手取
     `last_active` 最新）；宽目录（盘符根、`C:/Users/<用户>`、数据目录自身及其
     祖先目录）不算。
  4. 以上都无匹配且给了 prompt → 对可见、非 removed 项目做提示词匹配。
- `capture`（捕获归属语义）：允许 `private` 项目解析（`hidden=true`），跳过
  `archived`；`removed/` 只阻断工作目录匹配，不阻断 link/session_ids；不评估 prompt。

提示词匹配规则（与 `hooks/project-match.ts` 相同，已同步移植到 Python）：

- 归一化：去掉所有空白并转小写；关键词取项目名、别名、组名、目录名，去重后长度
  ≥ 2 才参与。
- 纯中文关键词至少 3 字；含拉丁/数字的关键词至少 2 字，拉丁词要求词边界
  （连字符 `-`/下划线 `_` 只有另一侧不是字母数字时才算边界）。
- 2 个字符的拉丁/数字关键词记 `tier="fuzzy"`（需确认）；完整关键词命中记
  `"exact"`；更长关键词的前 3 个连续汉字在提示词中出现记 `"fuzzy"`。
- 每个项目取 `rank` 最高（exact 3 > 短拉丁 2 > 汉字前缀 1）、再取最长的一个命中；
  若该命中区间完全被另一个项目的更长命中包含，则丢弃；剩 1 个为 `unique`，
  多个为 `ambiguous`，0 个为 `none`。2 字中文名不参与提示词匹配。

成功响应（`exit 0`）：

```json
{
  "ok": true, "api_version": 1, "schema_version": 1, "command": "resolve",
  "session_id": "sid-1", "cwd": "D:/work/alpha", "mode": "panel",
  "match": {
    "kind": "cwd", "project": "甲项目", "path": "projects/甲项目",
    "hidden": false, "private": false, "archived": false, "missing_name": ""
  },
  "prompt": {
    "kind": "unique",
    "hits": [
      {"project": "甲项目", "tier": "exact", "keyword": "甲项目",
       "matched": "甲项目", "length": 3, "start": 2, "end": 5}
    ]
  },
  "candidates": ["甲项目"],
  "removed_in": [],
  "links_error": "",
  "warnings": []
}
```

- `match.kind`：`link` | `session` | `cwd` | `none`。`project` 为空表示未匹配；
  `path` 为相对数据目录的 `projects/<目录名>`。
- `prompt`：仅在给了 prompt 且没有真实匹配（含 `linked-missing`）时计算，否则
  `{"kind":"none","hits":[]}`；`hits[].project` 是项目名，`candidates` 是命中项目名列表。
- 无匹配是正常结果：`ok: true`、`match.kind="none"`、退出 0。

### 5.2 `snapshot`

纯只读：不写 `index.json`/`handoff.md`/`memory.db`，不跑 `verify`/git，不读
transcript，不取锁。

参数：

- `--session <id>`、`--cwd <dir>`：用于计算 `match` 与默认选中的项目
- `--project <名称>`：显式选择项目（精确名/别名/组名/目录名；唯一部分名也接受）
- `--include-hidden`：项目列表和 `--project` 选择包含 private/archived 项目
- `--local-paths`：保留本机绝对路径（默认对外输出会相对化；local-only）
- `--json`

选择顺序：`--project` > `match.project`；否则按无匹配处理。项目名为
`linked-missing`（关联指向不存在的项目）时 `project` 为 `null`，状态
`"linked-missing"`。`--project` 找不到/歧义返回 `ok:false`、`error_code`
`not_found` / `ambiguous`、退出 1。

成功响应（`exit 0`）：

```json
{
  "ok": true, "api_version": 1, "schema_version": 1, "command": "snapshot",
  "status": "ready",
  "index": {"exists": true, "ok": true, "updated_at": "2026-12-11T11:00:00Z",
            "projects": 2, "broken_projects": []},
  "projects": [
    {"name": "甲项目", "aliases": ["甲"], "sessions": 1,
     "last_active": "2026-12-11T11:00:00Z", "path": "projects/甲项目",
     "private": false, "archived": false, "last_capture_at": ""}
  ],
  "links": {"ok": true, "error": ""},
  "match": {"kind": "session", "project": "甲项目", "path": "projects/甲项目",
            "hidden": false, "private": false, "archived": false, "missing_name": ""},
  "removed_in": [],
  "project": {
    "name": "甲项目", "path": "projects/甲项目",
    "meta": {"name": "甲项目", "aliases": ["甲"], "private": false, "archived": false,
             "created_at": "", "updated_at": "2026-12-11T11:00:00Z",
             "last_capture_at": "", "last_capture_event": "", "sessions": 1},
    "state": {
      "project": "甲项目", "updated_at": "2026-12-11T11:00:00Z",
      "goal": "甲项目的目标", "current_work": "", "next_step": "",
      "pending_text": "", "pending_stale": false, "todos": [], "todo_items": [],
      "decisions": [], "decision_candidates": [], "files": [],
      "sessions": [{"session_id": "sid-a", "title": "", "last_at": "2026-12-11T10:00:00Z",
                    "human_turns": 2}]
    },
    "state_error": "",
    "files": {"project": true, "state": true, "brief": false, "handoff": false}
  },
  "warnings": []
}
```

`status` 取值：

| 值 | 含义 |
| --- | --- |
| `ready` | 选中项目的 `state.json` 可读 |
| `project-missing` | 选中项目缺 `state.json`（`project.state=null`） |
| `error` | 选中项目 `state.json` 解析失败（`project.state_error` 有原因） |
| `linked-missing` | `links.json` 指向不存在的项目 |
| `no-match` | 有项目但没有任何匹配 |
| `empty` | 数据目录里没有可见项目 |

隐私裁剪：默认（未加 `--local-paths`）会把 `project.state` 中的绝对路径替换为相对路径：
`files[].path` 按项目工作目录（来自 `project.groups[].workspace` 与
`state.sessions[].workspace/cwd`）输出为相对路径，目录外路径输出为
`<外部>/<文件名>`；任务文本字段（目标、进展、待办、决策、会话标题等）里出现的
绝对路径也会按同样规则替换，相对路径保持不变。`--local-paths` 保留本机绝对路径
（local-only；插件面板为了“复制完整路径”会显式使用它）。

`snapshot` 不返回数据目录绝对路径、`workspace`/`cwd`/`transcript` 路径、
`state.groups`、`verification` 的 `workspaces`/`file_baseline`/`files_checked` 等
本机路径明细；`state` 只投影任务字段（`sessions` 去掉 `workspace`/`cwd`/
`transcript`/`counts`；`verification` 只保留 `status/label/checked_at/summary/reasons`
及可选的 `git_dirty`/`head_changed`）。

### 5.3 `status`

纯只读健康摘要，不创建/修改任何文件。

参数：`--json`（无必填参数）。

响应：

```json
{
  "ok": true, "api_version": 1, "schema_version": 1, "command": "status",
  "data_version": 2, "search_schema_version": 2,
  "counts": {"projects": 4, "visible": 2, "private": 1, "archived": 1, "sessions": 4},
  "index": {"exists": false, "ok": false, "updated_at": "", "projects": 0,
            "broken_projects": []},
  "links": {"exists": false, "ok": true, "error": ""},
  "search": {"exists": false, "schema_version": 2},
  "lock": {"present": false, "owner": null},
  "warnings": []
}
```

- `counts.projects` 统计所有可读的 `project.json`；`visible` 为非 private 非 archived；
  `sessions` 为项目 `session_ids` 去重后的总数。
- `index.ok` 表示 `index.json` 存在且是 JSON 对象；`index.exists=false` 不算错误。
- `lock.present` 只表示锁文件存在，不代表当前被锁（互斥由系统文件锁实现）；
  `owner` 读取自锁文件元数据 `{pid, created_at}`。

### 5.4 `render-handoff`

只读生成注入正文，不写文件、不取锁、不修改 `handoff.md`。

参数：

- `--project <名称>`（必填，按完整名/别名/组名/目录名解析，必须唯一）
- `--limit <n>`（默认 8000，上限 8000，超过按 8000 处理；<1 为 `invalid_args`）
- `--source auto|handoff|brief|state`（默认 `auto`）
- `--local-paths`：保留正文里的本机绝对路径（默认相对化；local-only）
- `--json`

行为：

- `auto` 顺序：`handoff.md`（trim 后非空）→ `brief.md` → `state.json` 摘要；
  显式 `--source` 只读该来源。
- 所有来源的正文都会过引擎 `redact()`（凭据脱敏）和 `sanitize_export_text()`
  （默认把绝对路径相对化到项目工作目录或 `<外部>/<文件名>`）后再按 `limit` 截断，
  超长时追加 `…` 并置 `truncated=true`；加 `--local-paths` 才保留原始路径（local-only）。
- 正文里的 `/mem` 命令、`https://` URL 和相对路径不会被误改。
- state 摘要格式与插件旧回退一致：`## 现场核对`、`## 项目目标`、`## 当前进展`、
  `## 可选下一步`、`## 待办（可能已过期，先核对）`、`## 关键决策`。
- 没有可注入内容时 `ok:true`、`source:"none"`、`body:""`（不是错误）。
- 引擎不负责 `<memory-data>` 定界、信任声明、8000 上限外的二次脱敏；这些仍由
  插件注入层完成（纵深防御）。

响应：

```json
{
  "ok": true, "api_version": 1, "schema_version": 1, "command": "render-handoff",
  "project": "甲项目", "path": "projects/甲项目",
  "source": "handoff", "body": "# 甲项目 · 接续卡片\n...",
  "chars": 123, "truncated": false, "limit": 8000,
  "files": {"handoff": true, "brief": true, "state": true},
  "verification": {"status": "verified", "label": "已验证",
                   "checked_at": "2026-12-11T12:00:00Z", "summary": "工作区干净", "reasons": []},
  "warnings": []
}
```

找不到项目 / 歧义 / 参数错误：`ok:false`、`not_found` / `ambiguous` /
`invalid_args`、退出 1。

### 5.5 `search`

在 0.9.2 的形状上只追加信封字段，旧键保持不变；1.1.0 新增 `--readonly`：

参数：`--query <text>`（必填）、`--project <名称|别名|目录匹配名>`、`--limit <n>`
（默认 60，最大 200）、`--json`、`--quiet`、`--no-sync`、`--rebuild`、`--readonly`、
`--local-paths`。`--readonly` 与 `--rebuild` 互斥（同时给返回 `invalid_args`）。

响应：

```json
{
  "ok": true, "api_version": 1, "schema_version": 1, "command": "search",
  "query": "接续", "hits": [
    {"kind": "project", "project": "甲项目", "source": "brief.md", "text": "..."}
  ], "total": 1
}
```

- `hits[].kind`：`project` | `session` | `archive`；`text` 已做凭据脱敏，且默认把
  绝对路径相对化到项目工作目录或 `<外部>/<文件名>`（`--local-paths` 才返回原文，
  local-only）。搜索索引内部和本地检索仍保留原始路径；相对路径查询不受影响。
- 空查询/无命中：`ok:true`、`hits:[]`、`total:0`、退出 0。
- 异常：`ok:false`、`error_code:"search_failed"`、`hits:[]`、`total:0`、退出 1。
- 副作用：默认 `sync` 会创建/同步 `memory.db`（仅数据目录内）；`--rebuild` 强制
  重建检索库；`--no-sync` 不刷新索引行，但当前实现仍会打开/初始化数据库文件
  （缺失时创建空库）。**严格只读请用 `--readonly`**：不创建/同步/重建索引，以
  SQLite 只读 URI 打开已有 `memory.db`（`busy_timeout=1000`）；索引不存在时返回
  `ok:true`、`hits:[]`、`total:0` 并带 `warnings:["搜索索引不存在（只读模式）"]`；
  索引损坏或版本不符时返回 `search_failed`（不自动修复）。MCP 的 `memory_search`
  固定使用 `--readonly`。
- `--project` 只返回该项目的行，且排除 private/archived；不传时按可见项目过滤。

### 5.6 `verify`

在 0.9.2 的形状上追加信封字段并补齐跳过分支：

参数：`--project <名称>`（必填）、`--cwd <dir>`、`--session <id>`、
`--workspace <dir>`、`--timeout <秒>`（单条 git 命令超时，默认 2）、
`--total-timeout <秒>`（总预算，默认至少 2.5 或单命令超时 × 1.25）、
`--local-paths`（保留 verification 里的本机绝对路径；默认脱敏）、`--json`、
`--quiet`、`--no-write`。

响应（成功，`exit 0`）：

```json
{
  "ok": true, "api_version": 1, "schema_version": 1, "command": "verify",
  "project": "甲项目", "status": "verified", "label": "已验证",
  "summary": "repo：main · 工作区干净",
  "verification": {
    "schema": 1, "status": "verified", "label": "已验证",
    "checked_at": "2026-12-11T12:00:00Z", "summary": "...", "reasons": [],
    "git_dirty": false, "head_changed": false,
    "workspaces": [{"workspace": "D:/work/alpha", "git_head": "abc1234",
                    "head_changed": false, "...": "本机路径明细"}],
    "files_checked": [], "files_missing": [], "files_changed": [], "file_baseline": {}
  }
}
```

- `verification` 对应 `state.json` 的记录；`--json` 输出默认脱敏：`workspaces[].path`
  转为工作目录名，`files_missing`/`files_changed`/`file_baseline` 里的路径相对化到
  项目工作目录（目录外 `<外部>/<文件名>`），`summary`/`reasons` 等文本里的绝对路径
  也会替换；只有显式加 `--local-paths` 才返回本机绝对路径（local-only）。本机
  `state.json` 仍保存原始绝对路径供后续核对。MCP `memory_verify` 还会额外剔除
  `workspaces`/`files_*`/`file_baseline` 明细字段，只保留 `status`/`label`/`summary`/
  `reasons`/`checked_at` 及可选 `git_dirty`/`head_changed`。
- `git_dirty`（任一 git 工作区有未提交改动/未跟踪文件）和 `head_changed`（当前 HEAD
  与该工作区上一次核对记录的 `workspaces[].git_head` 不同；首次无记录不算变化）
  是结构化检查信号，**不改变三态 `status`**：工作区脏或 HEAD 变化只作为提示出现在
  `summary`（“工作区有未提交改动”“HEAD 较上次核对发生变化”）与对应字段，
  `verified` 仍表示没有关键文件缺失/改动、分支不一致或 git 失败。每个工作区记录
  `head_changed`，有上次记录时还带 `previous_git_head`。
- git 失败/超时、关键文件缺失或改动、分支不一致、detached HEAD（有记录分支时）
  记为 `status:"stale"`（待核对），仍然是 `ok:true`、退出 0；非 git 目录不报错。
  进入 `stale` 时 `summary` 也会附上工作区有未提交改动/HEAD 变化提示。
- 非 git 核对（模拟/损坏/无工作目录）结果可能是 `"unverifiable"`（无法验证）。
- 写模式（默认，未加 `--no-write`）取捕获锁（等待最多 1.5 秒），在锁内复验项目仍
  存在且未改名后写 `state.json` 并重生成 `handoff.md`；**不重写 `brief.md`**。
- 跳过（锁忙 / 项目被删除 / 改名）：`ok:false`、`skipped:true`、`reason` +
  `error_code`、退出 2；缺项目/缺 state/异常：`ok:false`、退出 1。
- 预算：默认总预算 `max(2.5, --timeout × 1.25)` 秒，关键文件哈希、git 命令和多个
  工作区共用同一个截止时间（`git_snapshot` 内按剩余预算递减，不再每条命令各算一次）；
  `--total-timeout` 可显式覆盖。写模式另取捕获锁等待最多 1.5 秒；默认配置最坏耗时
  低于插件 6 秒适配器超时（放宽超时参数时见 §10）。

### 5.7 `capture`

从 transcript（只读）更新项目档案并同步索引/搜索库。JSON 模式隐含静默：
旧中文 `[跳过]/[警告]/[完成]/[失败]` 不写 stdout，警告进 `warnings`。

参数：`--session <id>`（必填）、`--project <名称>`（省略则按捕获归属解析）、
`--cwd <dir>`、`--transcript <路径>`（省略则在 `CLAUDE_PROJECTS_DIR` /
`CLAUDE_CONFIG_DIR/projects` / `~/.claude/projects` 里按会话 id 查找）、
`--event <名称>`、`--force`、`--quiet`、`--json`。

成功响应（`exit 0`）：

```json
{
  "ok": true, "api_version": 1, "schema_version": 1, "command": "capture",
  "status": "captured", "skipped": false, "reason": "",
  "project": "甲项目", "path": "projects/甲项目",
  "session_id": "sid-cap", "event": "turn.complete",
  "sessions": 1, "human_turns": 1, "updated_at": "2026-12-15T10:00:00+08:00",
  "warnings": []
}
```

跳过响应（`exit 2`，`ok:false`、`skipped:true`、`status:"skipped"`，带
`reason` / `error_code` / `error`，以及已解析出的 `project`/`path` 若已知）：

| reason | error_code | 触发 |
| --- | --- | --- |
| `no_session` | `no_session` | `--session` 为空 |
| `transcript_missing` | `transcript_missing` | 找不到 transcript 文件 |
| `lock_busy` | `busy` | 另一个捕获持锁超过 3 秒 |
| `transcript_unreadable` | `io_error` | `stat` transcript 失败 |
| `project_not_found` | `project_not_found` | 显式 `--project` 不存在 |
| `unowned` | `unowned` | 自动归属未匹配任何项目 |
| `archived` | `archived` | 项目已归档（不自动捕获） |
| `unchanged` | `unchanged` | transcript 大小与 mtime 未变（可用 `--force`） |

内部异常（`exit 1`）：`ok:false`、`skipped:false`、`error_code:"internal"`、
`error` 为「更新项目档案失败：…」。

语义要点：

- 允许捕获到 private 项目（private 只是不索引/不注入/不自动匹配）；archived 拒绝。
- 写 `project.json`、`state.json`、`brief.md`（仅在 MANUAL 可读时）、`handoff.md`、
  `changelog.md`、`sessions/<sid>.json`、`index.json`；若 `memory.db` 已存在会
  best-effort 同步搜索索引。
- 单写锁 `.capture.lock`，最多等待 3 秒，非重入。

### 5.8 `manual`

查看/修改 `brief.md` 的 MANUAL 手写区，保留 undo 记录。

参数：`--project <名称>`（必填）；互斥动作 `--show`（默认）、`--set [文本]`、
`--append [文本]`、`--clear`；`--text-stdin`（从 stdin 读正文，只能与 `--set`/
`--append` 搭配，且不显式传文本）；`--redacted`（输出前按 `redact()` 的隐私配置
脱敏）；`--local-paths`（show 时保留本机绝对路径；默认相对化）；
`--json`。`--set/--append` 的值可写成 `--set=文本` 或 `--set 文本`。
找不到项目/歧义：`not_found` / `ambiguous`，退出 1。

show 响应（`exit 0`，只读）：

```json
{
  "ok": true, "api_version": 1, "schema_version": 1, "command": "manual",
  "project": "甲项目", "action": "show",
  "manual": "手写内容原文", "is_default": false,
  "redacted": false, "changed": false,
  "path": "projects/甲项目/brief.md", "warnings": []
}
```

- show 的 `manual` 默认返回未做文字脱敏的原文（本地编辑需要），但默认会把绝对路径
  相对化到项目工作目录（目录外 `<外部>/<文件名>`）；`--local-paths` 才保留本机
  绝对路径（local-only）。`--redacted` 按 `redact()` 的隐私配置脱敏（默认凭据；
  `privacy.level:"personal"` 追加邮箱/手机/身份证；叠加 `literals`/`patterns`）。
  写响应的 `manual` 同样默认清洗路径；`redacted` 字段只反映是否做了文字脱敏。
- `is_default:true` 表示当前为空或仍是内置默认占位提示。
- 写响应（set/append/clear，`exit 0`）：结构相同，`changed:true`，`manual` 为新值。

跳过响应（`exit 2`）：`ok:false`、`skipped:true`、`changed:false`，`reason` 为
`lock_busy`（`error_code:"busy"`）或 `unchanged`（`error_code:"unchanged"`）。
校验错误（空内容 `invalid_args`、超长 `too_long`、含 MANUAL 标记
`invalid_marker`）退出 1。写操作在锁内执行并记录 `operations.ndjson` 与
`undo-stack.json`（可 `/mem undo`）；成功后调用 `rebuild_project` 重建档案和
handoff，不会把警告写进 JSON stdout。

### 5.9 空结果 / 跳过 / 失败对照

| 情形 | ok | skipped | 退出码 | 示例 |
| --- | --- | --- | --- | --- |
| 搜索无命中 / 空查询 | true | 否 | 0 | `search` → `hits: []` |
| 解析无匹配 | true | 否 | 0 | `resolve` → `match.kind:"none"` |
| 空数据目录 | true | 否 | 0 | `snapshot` → `status:"empty"` |
| 渲染无内容 | true | 否 | 0 | `render-handoff` → `source:"none"` |
| 捕获未变化/未归属/锁忙/归档 | false | true | 2 | `reason:"unchanged"` 等 |
| 核对锁忙/项目丢失 | false | true | 2 | `reason:"lock_busy"` |
| 手写备注无变化/锁忙 | false | true | 2 | `reason:"unchanged"` |
| 参数非法（JSON 模式） | false | 否 | 1 | `error_code:"invalid_args"` |
| 找不到项目/歧义 | false | 否 | 1 | `error_code:"not_found"/"ambiguous"` |
| 内部异常 | false | 否 | 1 | `error_code:"internal"/"io_error"` |

## 6. 数据模式与兼容

- `projects/<项目名>/project.json`：权威元数据；`version` 2，字段 `name`、
  `aliases`、`groups[]`（`id`/`name`/`workspace`/`source`/`learned_at`）、
  `session_ids`、`private`、`archived`/`archived_at`/`archived_links`、
  `workspace_optouts`、`created_at`、`updated_at`、`last_capture_at`/
  `last_capture_event`。
- `projects/<项目名>/state.json`：派生状态；`version` 2，含 `goal`、
  `current_work`、`next_step`、`pending_text`、`pending_stale`、`concepts`、
  `errors`、`problems`、`todos`、`todo_items`、`decisions`（可带 `source`/
  `status`/`session`）、`decision_candidates`、`files`、`sessions`、`aliases`、
  `updated_at`、`verification`（可缺省）。历史文件可缺可选字段。
- `projects/<项目名>/sessions/<sid>.json`：权威会话档案，`version` 2，含
  `session_id`、`title`、`human_turns`、`last_assistant`、`compact`、`todos`、
  `files`、`counts`、`capture.{event,captured_at,transcript_size,transcript_mtime_ns}`、
  `removed` 标记由 `removed/<sid>.json` 表达。
- `brief.md` / `handoff.md` / `changelog.md`：派生 Markdown；`brief.md` 的
  `<!-- MANUAL:BEGIN -->`/`<!-- MANUAL:END -->` 之间是用户手写区。`handoff.md`
  生成上限 4000 字；`render-handoff` 返回上限 8000 字。
- `index.json`：派生索引（私有/归档不进入）；缺失或损坏不会阻塞只读 API，
  `snapshot.index` 报告状态。
- `links.json`：权威会话-项目关联，`version` 1；损坏只报告、不覆盖。
- `verification`：`schema: 1`，字段 `status`（`verified`/`stale`/`unverifiable`）、
  `label`、`checked_at`、`summary`、`reasons[]`、`workspaces[]`、
  `files_checked[]`、`files_missing[]`、`files_changed[]`、`file_baseline`；可选
  `git_dirty`、`head_changed`（以及 `workspaces[].head_changed`、
  `workspaces[].previous_git_head`）为增量字段，旧记录缺失时按未知处理。
- `config.json`：`version` 2；`operations.ndjson`、`undo-stack.json`（version 1）；
  旧版数据目录（若存在）仅只读存档，不参与新档案生成。
- `memory.db`：派生搜索库；`user_version=2`；表 `documents(project, kind, source,
  session_id, title, at, text)`（trigram FTS5）与 `meta`。版本不符/损坏会自动重建。
- `state.json` 重建只保留 `verification`，其它未知字段不承诺保真。

## 7. 安全与隐私边界

- 所有写操作只发生在数据目录内（`projects/`、`index.json`、`links.json`、
  `operations.ndjson`、`undo-stack.json`、`memory.db`、`.capture.lock`、`backups/`）。
- 唯一外部读取：以只读方式读取会话 transcript；查找优先级
  `CLAUDE_PROJECTS_DIR` > `CLAUDE_CONFIG_DIR/projects` > `~/.claude/projects`。
  **插件由 Claude Code 启动时不写入 `~/.claude`**（只读 transcript 例外；插件自身
  配置与插件缓存由 Claude Code 管理）。单独运行引擎/适配器且未指定数据目录时，默认
  写入 `~/.claude/memory-butler`，可用 `MEMORY_BUTLER_DATA_DIR` 或 `--data-dir`
  改到别处。
- 唯一子进程：`verify` 调用只读加固的 `git rev-parse` / `git status`
  （清除 `GIT_DIR`/`GIT_WORK_TREE`/`GIT_INDEX_FILE`，`GIT_OPTIONAL_LOCKS=0`，
  `GIT_TERMINAL_PROMPT=0`，`LC_ALL=C`，Windows `CREATE_NO_WINDOW`）。
- 不联网、不调用模型、无常驻服务；不自动翻转 `private`/`archived` 标志。
- private 语义：不出现在索引/搜索/面板自动匹配；`capture` 仍可更新其档案；
  显式按完整名称操作（`snapshot --include-hidden`、`verify`、`render-handoff`、
  `manual`）仍可解析。
- 脱敏：`redact()` 默认覆盖 `sk-/pk-/rk-`、`ghp_`、`github_pat_`、`AKIA`、`xox`、
  `Bearer`、`KEY=value`、中文密码/令牌、PEM 私钥等，并在入库、搜索索引、注入正文
  （`render-handoff`）、`manual --redacted` 等路径执行。数据目录 `config.json`
  的可选 `privacy` 字段可分级扩展：
  `{"level":"credentials|personal","literals":["敏感词"],"patterns":[{"pattern":"ORD-\d+","replacement":"[订单]"}]}`。
  `level` 默认 `credentials`；`personal` 追加邮箱、手机号、中国身份证号。`literals`
  按字面量替换为 `[REDACTED]`；`patterns` 接受正则字符串或 `{pattern, replacement}`
  对象（默认 `[REDACTED]`；非法正则忽略）。自定义规则在所有级别叠加；配置只影响
  之后捕获或经过 `redact()` 的输出，旧档案不会自动回溯清洗（需重新捕获/重建索引）。
  插件本地兜底脱敏仍只同步内置凭据规则。
- 路径暴露面：Core 只读导出默认做路径相对化——`snapshot`（`project.state` 的
  `files[].path` 及任务文本字段）、`search`（命中 `text`）和 `render-handoff`
  （正文）都会把绝对路径按项目工作目录转为相对路径，工作目录外输出
  `<外部>/<文件名>`；`manual --show` 正文也默认如此；加 `--local-paths` 才返回
  本机绝对路径（local-only，插件面板为复制完整路径会显式使用 `snapshot --local-paths`）。
  `status`/`resolve`/`manual` 的 `path` 均为相对路径；`verify --json` 的
  `verification` 也默认把 `workspaces`/`files_*`/`file_baseline` 路径相对化
  （`--local-paths` 才保留本机路径，local-only）；本机 `state.json` 仍保存原始路径与
  `transcript`/`workspace` 明细（原有本机数据格式，未变）。`snapshot`/`render-handoff` 不返回数据目录绝对
  路径、`workspace`/`cwd`/`transcript` 明细。
- 不修改原始 transcript，不删除 `backups/` 之外的数据。

## 8. 锁、并发与一致性

- 单写锁：数据目录 `.capture.lock`，OS 字节范围锁，最多等待 3 秒，非重入；
  `capture`、`verify`（写模式）、`manual`（set/append/clear）获取；其他命令不取锁。
- JSON 调用方不得嵌套调用会取锁的命令（外层持锁时内层等 3 秒后以 `busy` 跳过）。
- 只读 API（`resolve`/`snapshot`/`status`/`render-handoff`/`manual show`）不加锁；
  多文件快照不是事务性的，capture 进行中可能读到 `index.json`、`state.json`、
  `handoff.md` 的不同代际；调用方如需强一致请自行重试或串行化。
- `memory.db` 是独立并发域（SQLite `busy_timeout` 5 秒）；搜索超时 4 秒可能短于
  busy 等待，最坏情况下插件会降级本地搜索。
- 读 API 在捕获期间遇到临时缺失文件会以 `project-missing` / `status` 警告表达，
  不会自动修复或写盘；需要修复索引请用文本命令 `reindex`。

## 9. 性能预算与降级矩阵

| 操作 | 插件调用超时 | 说明 |
| --- | --- | --- |
| `resolve` | 1.5 s | 首次提示词注入前调用；超时/缺 Python/旧引擎回退本地匹配 |
| `render-handoff` | 2 s | 注入正文；失败回退本地读取 `handoff.md`/`brief.md`/`state.json` |
| `snapshot` | 2 s | 面板主加载（无搜索关键词时）优先调用；失败/超时回退本地读文件 |
| `search` | 4 s | 失败回退本地搜索；主动 `/mem search` 同样走该路径 |
| `verify` | 6 s | 默认总预算 2.5 s（单条 git 2 s、可随 `--timeout` ×1.25 放大）；写模式锁等待 1.5 s |
| `capture` | 10 s | 自动捕获事件；session.end 仅 800 ms 预算时可能来不及（既有行为） |
| `manual`（插件） | 20 s | `/mem manual` 走 `manual --json`，正文经 `stdin` 传入 |
| 其他 session ops | 20 s | move/remove/restore/init/rename/archive/alias/setdir/forget 等文本命令 |
| `merge` | 60 s | 文本命令 |
| `reindex` | 8 s | 文本命令；插件在索引缺失时自动调用（本地回退路径） |
| 解释器探测 | 每候选 5 s | 每个插件进程只探测一次；`MEMORY_BUTLER_PYTHON` 必须为 Python 3 |

Python 不可用/超时/非法 JSON/输出截断/`api_version` 不兼容时必须降级：
`search` → 本地 `buildSearch`；`verify` → 视为未核对（去掉旧“现场核对”声明）；
`resolve` → 本地 `matchProject` + `matchPromptProjects`；`render-handoff` → 本地
文件三级回退；`snapshot` → 本地 `loadIndex`/`matchProject`/`buildSearch`；
`capture`/`manual` → 旧中文文本输出逻辑。`search`/`verify` 兼容 0.9.x 缺
`api_version` 的响应；新 API 必须带 `api_version: 1`，否则按 `unsupported` 降级。

## 10. 插件侧职责与迁移状态（1.1.0）

已通过 `hooks/core-client.ts` 调用 Core API（带上述降级）：

- `resolve` → 提示词注入前的 link/session/cwd + 提示词匹配（`hooks/register.tsx`
  `resolvePromptWithEngine`）；超过 6000 字的提示词为规避 Windows argv 上限回退本地。
- `render-handoff` → 注入正文（`buildInjection` 先调引擎，再本地兜底）。
- `search` → 引擎优先，本地兜底（0.9.2 已迁）。
- `verify` → 引擎优先，失败静默降级（0.9.2 已迁）。
- `snapshot` → 1.1.0 起面板无关键词的 `loadSnapshot` 优先走引擎只读快照（index
  损坏、`broken_projects` 非空、缺 Python/超时/不兼容版本时回退本地文件路径）；
  `index.json` 缺失时映射为 `no-index`，不再为了面板展示触发 `reindex` 写盘。
  带搜索关键词的面板加载仍走本地索引 + `searchWithEngine` 路径。
- `capture --json` → 1.1.0 起 `runCapture` 解析结构化结果（`status`/`reason`/
  `warnings`/`project`/`sessions`/`human_turns`），警告只进 debug 日志，不再进
  用户提示；旧文本输出继续兼容。
- `manual --json` → 1.1.0 起 `/mem manual` 的 show/set/append/clear 走 JSON，
  set/append 正文经宿主 `$.process.run` 的 `stdin` 传入（`--text-stdin`），
  长度上限与 Windows argv 限制解耦；跳过/失败按 `skipped`/error 区分且不刷新面板。
  `status`（`status --json`）仍未在插件 UI 中使用。

1.1.0 有意留在插件侧（TS）：

- 宿主 hooks 与面板 UI/状态（`$.ui`、atom、widget、导览、折叠状态、toast/状态行）；
- `$.ui.ask` 采纳弹窗与选项映射、`project-match.ts` 纯函数（作为本地兜底与弹窗选项）；
- `<memory-data>` 包裹与标签转义、注入期二次脱敏、8000 截断、`stripStaleVerification`；
- 本地文件读取（`loadIndex`/`loadSnapshot`/`buildSearch`）作为 Python 不可用、
  超时、旧引擎、索引损坏或 `project.json` 损坏时的兜底；
- 解释器/数据目录解析（`MEMORY_BUTLER_PYTHON`、`dataDir`、`MEMORY_BUTLER_DATA_DIR`）；
- 供人阅读的中文文本命令（`/mem list`、`doctor`、`init`、`move`、`rename` 等）。

外部适配器（1.1.0 新增）：

- CLI：`scripts/memory_cli.py` + 根目录 `memory-butler.cmd`，见 `docs/CLI.md`；
  默认 `verify` 不写盘，`capture` 与 `manual` 写入必须 `--yes`，`--json` 透传。
- MCP：`scripts/memory_mcp.py` 纯标准库 stdio 服务器，见 `docs/MCP.md`；默认只注册
  7 个只读工具，写入工具只在 `MEMORY_BUTLER_MCP_WRITE=1` 时注册并要求
  `confirm:true`；不自动注册到 Claude Code。

已知限制：

- 仅 7 组核心接口有 JSON；其余命令仍是中文文本 CLI。
- `verify` 默认总预算 2.5 s（含关键文件哈希与 git 命令，可随 `--timeout` 放大或
  用 `--total-timeout` 指定）+ 写锁等待最多 1.5 s，默认低于插件 6 s 超时；手动
  放宽预算时仍可能超过插件超时，超时后按未核对处理并等待下次触发。
- `search --no-sync` 仍可能创建空的 `memory.db`；严格只读请用 `search --readonly`
  或 `snapshot`。
- `snapshot` 不返回搜索结果（请单独调 `search`），且多文件读取非事务一致。
- `verify --json` 默认脱敏路径，但本机 `state.json` 的 `verification` 仍保存原始
  绝对路径（核对/哈希基线需要，local-only）；本地调试需要本机路径时显式加
  `--local-paths`，跨机/展示不要带该选项。MCP `memory_verify` 仍额外剔除路径明细。
- 提示词匹配的 `start/end/length` 用 Unicode 码点计数；对 BMP 字符（项目名、
  汉字、拉丁字母、数字）与 JS UTF-16 计数一致，含非 BMP 字符（emoji 等）时定位
  偏移可能不同，但项目名/关键词本身不受影响。
- JSON 模式参数错误退出 `1`；文本模式 argparse 参数错误仍退出 `2`（旧行为）。
- 1.1.0 仍不提供跨 Agent 通用协议 `MEMORY_PROTOCOL.md`（后续步骤）。
- 插件对成功的无关键词 Core `snapshot` 缓存 5 秒（按数据目录 + 会话 + 工作目录），
  `/mem refresh`、引擎命令、捕获、核对和面板刷新立即清缓存；本地回退快照不缓存，
  外部直接改数据文件最多延迟 5 秒。解释器探测在最坏情况（无 Python）可能拖慢会话
  启动，之后本进程缓存失败。
- 面板带搜索关键词的加载仍是本地索引路径；`/mem list`、`doctor` 等中文文本命令
  未迁移到 JSON；`status --json` 未在插件 UI 使用。
- MCP 适配器只实现 legacy 协议（不支持 2026-07-28 modern `server/discover`），
  没有 resources/prompts/进度/取消；`memory_search` 依赖已有 `memory.db`。

## 11. 测试

- Python：`python -B -m unittest discover -s tests -q` → 191 项通过，其中
  `tests/test_core_api.py` 26 项覆盖 `resolve`/`snapshot`/`status`/
  `render-handoff`/`capture`/`manual`/`search`/`verify` 信封、退出码、
  stdout 纯净、锁忙、跳过原因、只读零写入、隐私裁剪与提示词匹配规则；
  `tests/test_adapters.py` 14 项覆盖 CLI 与 MCP 适配器（含 `--readonly` 严格只读、
  `verify` 默认不写、`--yes`/`confirm` 门禁、`--stdin` 长文本、协议错误与 stdout 纯净）。
- 插件：`claude plugin test .` → 105 项通过，覆盖 CoreClient 解码/参数构造、
  `resolve`/`render-handoff` 驱动注入、`snapshot` 驱动面板（含降级与 `--local-paths`）、
  `capture --json`、`manual --json` + stdin、`api_version` 不兼容回退本地。
- 路径脱敏、隐私配置与 verify 预算回归：`tests/test_core_api.py` 覆盖
  `sanitize_export_path`/`sanitize_export_text`、snapshot/search/render-handoff/
  manual show 默认路径脱敏与 `--local-paths`、`privacy` 等级/字面量/正则；
  `tests/test_p1_search_verify.py` 覆盖上次 HEAD 对比、dirty 在 verified/stale 的
  可见性以及 verify 跨 git 命令/工作区的共享超时预算；`tests/test_adapters.py`
  覆盖 MCP snapshot/manual_show 路径脱敏、隐私配置与 verify 字段投影。
- 发布前检查：`claude plugin validate . --profile directory` 通过；在临时数据副本上
  运行只读 API 并核对文件哈希/mtime 不变。
