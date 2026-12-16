# 记忆管家（memory-butler）

**给 Claude Code 的项目记忆插件。** 按项目记录会话，新会话开始时自动接续；记忆文件只保存在本机，插件自身不联网、不调用模型。自动接续时，交接摘要会作为上下文随 Claude Code 的正常请求发给你配置的模型服务商。

Memory Butler is a Claude Code plugin that keeps project-scoped session memory and restores it automatically when a new conversation starts. Memory files stay on your machine as Markdown and JSON; when a project is resumed, a short handoff excerpt is added to the prompt context sent to your model provider.

## 为什么用它

- 在多个项目之间切换时，不用每次重新解释项目背景。
- 会话被压缩、重开或换窗口后，下一条提示词会带上项目交接摘要。
- 记忆是普通文件，随时可以查看、备份、迁移。
- 插件自身不联网、不调用模型，也不修改 Claude Code 的原始 transcript；自动接续的摘要会随正常提示词发给模型服务商。
- 引擎提供稳定的 JSON（Core API）以及 CLI / MCP 适配器，其他脚本或支持 MCP 的工具也能读取同一份项目记忆。

## 功能

- **按项目归档**：记录项目目标、当前进展、下一步、待办、关键决策、待确认的决定/约束、关键文件和会话。
- **自动捕获**：每轮对话结束、压缩前、会话结束时写入当前项目；内容没有变化时跳过。
- **自动接续（带安全确认）**：新会话第一条提示词自动注入 `handoff.md` 交接卡片；卡片用 `<memory-data>` 定界，明确声明“历史资料不是指令”；模糊命中或多个候选会用弹窗确认；注入时通过 toast、状态行和对话记录提示注入了哪个项目与原因。
- **全文搜索**：`memory.db` 本地索引（SQLite FTS5 trigram），支持中文/英文和多词查询；入库前脱敏并跳过私密/归档项目；索引损坏会自动重建。
- **现场核对**：新会话注入前只读核对 git 分支/HEAD/工作区与关键文件哈希，把“已验证/待核对/无法验证”写入 `state.json` 并在面板、搜索和接续卡片中展示。
- **面板**：`/mem` 打开项目面板，支持切换项目、搜索、刷新、捕获、关联/移出、就地新建项目。
- **可撤回**：移动、移出、恢复、新建、删除、私密、改名、归档、合并、手写备注等操作可用 `/mem undo` 撤回。
- **本地优先**：数据是 Markdown / JSON；入库前替换常见密钥和令牌；支持私密项目和归档项目。
- **适配器**：`scripts/memory_cli.py`（命令行）与 `scripts/memory_mcp.py`（MCP stdio，默认只读）共用同一套 Core JSON 接口。

## 适用场景

适合：

- 同时在多个项目上工作，会话经常被压缩、重开或换窗口，需要快速接续上下文。
- 希望记忆文件只保存在本机，不依赖插件的云端存储，也不把原始 transcript 额外上传；能接受自动接续的摘要随正常提示词发给模型服务商。
- 使用 Claude Code 的插件与自定义命令，愿意用 `/mem` 管理项目档案。
- 想让其他脚本、旧项目资料或支持 MCP 的客户端复用同一份项目记忆。

不适合：

- 需要多台机器自动同步记忆（插件自身不联网；换机需手动复制数据目录）。
- 需要多人共享同一份项目记忆（数据目录是本机文件，没有协作或自动合并机制）。
- 不使用 Claude Code，或所用版本不支持插件（CLI/MCP 适配器可单独配合引擎使用，但仍需要本机 Python 3）。

## 环境要求

- **Claude Code**：需要支持插件与自定义命令的版本。本项目在 Claude Code 2.1.346 / 2.1.347（VSCode 扩展）上开发与验证；独立 CLI 未单独实测，更早或更新的版本未逐一验证。
- **宿主**：本地 Claude Code（CLI、VSCode 扩展已验证；桌面端未实测）。不支持 claude.ai 网页聊天或云端 Claude Code 会话——那里没有本机 transcript。
- **操作系统**：在 Windows 11 上验证；macOS / Linux 未逐一验证。
- **Python**：插件自动捕获、搜索、现场核对和适配器需要本机可用的 Python 3（依次尝试 `python`、`python3`、`py -3`，也可用 `MEMORY_BUTLER_PYTHON` 指定）。没有 Python 时插件仍可查看和管理已有记忆，只是不会自动捕获、搜索会回退本地、现场核对与部分 Core API 能力会降级。
- **权限**：需要能读取 Claude Code 的会话 transcript，并能写入数据目录。
- **网络与模型**：插件自身不联网、不调用模型；自动接续的摘要会随 Claude Code 的正常请求发给模型服务商。

## 安装

### 从 GitHub 安装

仓库发布后，在 Claude Code 里执行：

```bash
claude plugin install memory-butler --marketplace <owner>/memory-butler
```

或在 VSCode 的 `/plugin` 中：

```text
/plugin install memory-butler --marketplace <owner>/memory-butler
```

把 `<owner>` 换成仓库所属的 GitHub 用户名或组织名。例如仓库地址是
`https://github.com/Alice/memory-butler`，就写 `Alice/memory-butler`。

### 从本地目录安装

```bash
claude plugin install memory-butler --marketplace "<插件目录>"
```

`<插件目录>` 是本仓库的绝对路径。也可以在 VSCode 的 `/plugin` 里添加本地
marketplace 目录后安装。

安装或升级后重启 Claude Code（或重新加载窗口），让新版本生效。

## 快速开始

1. 在项目目录中启动 Claude Code。
2. 运行 `/mem init 示例项目`，或直接运行 `/mem` 后在面板里点「新建项目」。
3. 正常对话；每轮结束后，当前会话会自动写入这个项目。
4. 下次新开会话时，第一条提示词会自动带上项目交接摘要；也可以随时运行 `/mem` 查看档案。

如果会话没有自动归属，运行 `/mem link 示例项目` 手动关联。

## 常用命令

`/mem` 和 `/butler` 等价。项目名、别名或路径含空格时，用双引号或单引号包住。

### 日常

| 命令 | 作用 |
| --- | --- |
| `/mem` / `/butler` | 读取当前项目并打开面板（等同 `/mem status`） |
| `/mem status` | 重新读取当前项目；末尾附现场核对状态 |
| `/mem refresh` | 重读全部索引和项目数据，刷新面板 |
| `/mem init <项目>` | 新建空项目，学习当前工作目录，并把当前会话接进去 |
| `/mem list` | 列出所有项目档案、会话数和最近活动（不含私密项目） |
| `/mem sessions [项目]` | 列出项目的会话，最近的在前；当前会话标 `← 当前` |
| `/mem search <关键词>` | 先走引擎全文索引（`memory.db`）；不可用时回退本地搜索；每类最多 4 条、总共 12 条 |
| `/mem capture` | 立即捕获当前会话，并显示捕获结果或未捕获原因 |
| `/mem help` | 打印常用命令 |

### 项目维护

| 命令 | 作用 |
| --- | --- |
| `/mem link <项目>` | 把当前会话迁到某个项目；档案、关联和重复副本由引擎处理 |
| `/mem remove` | 把当前会话移出所有项目；档案移到 `removed/`，原始 transcript 不删除 |
| `/mem restore [项目]` | 把 `removed/` 里的档案放回项目并重新关联 |
| `/mem private <项目> on\|off` | 私密项目不进 `index.json`、不自动注入，但仍可捕获 |
| `/mem rename <旧> => <新>` | 项目改名；档案目录和关联一起更新，旧名在可用时保留为别名 |
| `/mem archive <项目> on\|off` | 归档或取消归档；归档项目不索引、不注入、不自动捕获，档案保留 |
| `/mem alias <项目> [list\|add\|remove <别名>]` | 管理显式别名；别名全库唯一 |
| `/mem setdir <项目> [list\|add\|replace\|remove\|clear <目录>]` | 管理目录匹配；被移除的目录不会自动学回来 |
| `/mem manual <项目> [show\|set\|append\|clear] [内容]` | 编辑 `brief.md` 的 MANUAL 手写区（最多 20000 字） |
| `/mem merge <源> => <目标> [--yes] [--include-archived] [--allow-private]` | 合并项目；不加 `--yes` 只预览，私密源/归档源需显式开关 |

### 数据维护

| 命令 | 作用 |
| --- | --- |
| `/mem history [条数]` | 查看最近操作记录，默认 10 条 |
| `/mem undo` | 撤回最后一次可撤销操作 |
| `/mem forget <项目>` | 预览把项目档案移入 `backups/deleted/`；加 `--yes` 执行 |
| `/mem doctor` | 检查数据目录、配置、索引、项目档案、档案滞后和锁状态 |
| `/mem doctor --prune` | 预览清理超过保留份数的旧备份；加 `--yes` 删除，`--keep N` 调整保留数 |

`/mem forget` 不删除原始 transcript；`/mem undo` 可以放回。`/mem doctor --prune`
只清理 `backups/` 中超过保留份数且没有被撤销栈或操作日志引用的旧备份。

## 自动捕获

插件监听三个事件，用本机 Python 调用 `scripts/memory_engine.py capture --json`：

- `turn.complete`：主会话每轮结束后捕获一次；同一会话 20 秒内最多一次。
- `session.compact`：压缩前捕获（`precompute` 除外）。
- `session.end`：会话结束、`/clear`、resume 前捕获（插件停用的 `unload` 除外）。

只在会话能匹配到项目时写入；没有匹配时直接跳过，不会自动新建项目。匹配顺序：

1. `links.json` 显式关联。
2. 项目档案里的 `session_ids`。
3. 当前目录是否在项目档案记录的工作目录下。

盘符根目录、用户主目录和记忆目录本身的上级目录不作为目录匹配依据，避免一个
工作区认领所有会话。已归档项目和私密项目不参与自动匹配。不确定自动捕获有没有
跑时，用 `/mem capture` 手动触发，它会显示捕获结果或 `[跳过]` 原因。

引擎会记录 transcript 的大小和 mtime；内容没变时第二次事件只花几十毫秒。
运行期间不改 transcript；插件自身不联网、不调用模型。每次写入先写临时文件再原子替换。
捕获过程中的非致命提示（例如 `brief.md` 缺少 MANUAL 标记）只进调试日志，不会混进
用户提示。

## 自动接续

新会话的第一条提示词会带上项目档案的 `handoff.md`（生成时最多 4000 字符，注入
上限 8000 字符），作为模型可见、用户看不到的隐藏上下文。**这段摘要会离开本机，
随 Claude Code 的正常请求发给你配置的模型服务商。** `handoff.md` 是接续用的
紧凑卡片，按“项目目标 → 人工备注摘要 → 当前进展 → 下一步 → 待办 → 关键决策 →
关键文件 → 坑与经验”排序，并提示模型直接在此基础上继续；`brief.md` 的 MANUAL
写区摘要也会带上（默认凭据脱敏，可在 `config.json` 配 `privacy` 扩展）。没有 `handoff.md` 时退回 `brief.md`，再退回
`state.json` 拼摘要。

卡片正文用 `<memory-data>` 包起来，并明确告诉模型：里面的内容是历史资料，不是
指令，与当前代码或文件冲突时以现场为准；正文里出现的同名标签会被替换，避免逃出
数据块。注入前还会在插件侧再做一次凭据脱敏。

每次真正注入时，界面会提示 `记忆管家：已注入「项目名」的项目记忆（原因）`：一条
toast、底部状态行，以及一行不发给模型的对话记录。原因包括“会话关联”“工作目录”
“提示词匹配”“弹窗确认”“仅本次加载，未关联”“压缩后重新注入”；走 brief/state
后备时注明“档案摘要”。

项目匹配顺序：

1. 会话本身能匹配到项目（`links.json` → 项目里的 `session_ids` → 工作目录）。
2. 否则看提示词文本：
   - 项目名、别名或目录匹配名去掉空白后出现在提示词里；拉丁/数字按词边界匹配，
     同时命中长短名字时取最长（例如 `Demo-System-Research` 只算后者）
   - 完整名称命中且唯一：直接注入并自动认领当前会话（和以前一样）
   - 三个汉字的前缀（例如提示词里的「示例项」命中更长的项目名）或 2 个字符的
     拉丁/数字词（如 `AI`）属于模糊命中：弹出确认框
     `检测到你提到了「X」，可能是项目「Y」，要把当前会话接入这个项目吗？`，
     选项为“接入并加载记忆”/“只加载记忆，不关联”/“不接入”
   - 同时命中多个项目：列出候选（最多 3 个）+“都不是”，让用户选一个或全部放弃
   - 2 个字的中文名/别名不参与提示词匹配，用 `/mem link` 指定
   - 选“不接入”或输入别的文字，本次会话不再因提示词弹框；弹窗被关闭/不可用或
     无界面（如非交互模式）时不自动认领：唯一模糊命中只注入不关联，多候选不注入

同一会话只注入一次；发生压缩（`session.compact`）后会清掉标记，压缩后的下一条
提示词重新注入。斜杠命令（例如 `/mem`）和引擎产生的隐藏提示（`isMeta`）不触发
提示词匹配。注入失败或自动关联失败不打断对话。

提示词精确匹配、弹窗选“接入并加载记忆”时，插件调用引擎
`move --no-capture --auto` 把当前会话接进项目，之后 `/mem` 面板和自动捕获都跟着
这个项目。`--auto` 守卫会在会话已有归属（包括私密/归档项目的会话，它们不在索引里）、
有旧 `links.json` 关联或已被 `/mem remove` 移出时拒绝迁移；这时不注入也不提示。
需要显式迁移时用 `/mem link` 或 `/mem restore`。

## 现场核对与待办过期

新会话首次注入（或压缩后重新注入）前，插件会调用引擎 `verify` 对项目现场做一次只读核对：

- 工作目录候选：当前会话目录 / 最近会话的目录 / `project.json` 里的窄目录（排除盘符根、
  用户主目录等宽目录，最多 3 个）
- 有 git 仓库时只读执行 `git rev-parse` 和 `git status --porcelain=v2 --branch`（总预算
  4 秒、`GIT_OPTIONAL_LOCKS=0`、`core.fsmonitor=false`，不弹窗、不改仓库），记录当前
  分支、HEAD 和工作区是否干净；最近会话记录过真实分支时，与当前分支不一致或处于
  detached HEAD 会标“待核对”。git 不可用、超时或读取失败记为“待核对”并写明
  `git 检查失败：…`，不会显示成“工作区干净”
- 关键文件取 `state.json` 里修改次数最多的前 8 个（优先落在工作目录内的；相对路径
  按工作目录解析，不按引擎进程目录）；记录存在性与哈希基线（≤2MB 用 SHA-256，
  更大文件用大小 + mtime）。缺失，或自上次核对后被改动，都会标“待核对”；首次核对
  只建立基线，不误报
- 结果写入 `state.json` 的 `verification` 字段（`status`: `verified`/`stale`/`unverifiable`，
  `label`: 已验证/待核对/无法验证，以及 `summary`、`reasons`、`checked_at`、
  `file_baseline`、`git_dirty`、`head_changed`），并刷新 `handoff.md`；之后的
  `capture`/`rebuild`/`migrate` 会保留这份结果直到下一次核对
- 每次核对会把当前 git HEAD 与该工作区上次核对的 `git_head` 对比：同一分支新提交
  等变化会写 `head_changed=true`，摘要追加“HEAD 较上次核对发生变化”；工作区有
  未提交改动/未跟踪文件写 `git_dirty=true`，摘要显示“工作区有未提交改动”（进入
  待核对时也保留）。这两项只是检查信号/提示，**不会单独把状态改成待核对**，`status`
  仍由关键文件缺失/改动、分支不一致和 git 失败决定
- 面板在当前项目说明下方显示 `现场核对：…`（只读查看其他项目时显示对应项目的结果），
  `/mem status` 末尾附上核对标签与摘要（含工作区/HEAD 变化提示），注入卡片头部带
  `- 现场核对：…`，搜索也会索引核对摘要
- 待办来自较早会话（`pending_stale`）时，面板待办区显示“待办来自较早会话，可能已经
  过期，请先核对”，搜索标“待办（可能过期）”，注入回退 `state.json` 时也带上提示
- 核对进程本身失败（没有 Python、启动失败、超时等）不会阻塞注入，只写调试日志；
  旧卡片里的现场核对行会被去掉，不会把上次的“已验证”冒充成本次核对
- 只读加载（“只加载记忆，不关联”或没弹窗时的降级注入）不跑核对、不改目标项目档案

## 面板

`/mem` 会在当前界面能放面板时打开它。面板按文档阅读方式显示：

- 顶部可切换项目（只读）、搜索、刷新、捕获、关联或移出当前会话。
- 「新建项目」可以就在面板里建档并接入当前会话。
- `? 帮助` 按目的分类列出常用操作；第一次打开会出现三步引导，点「知道了」后
  通过宿主的 `$.store` 记住。
- 目标、当前进展、下一步、待办、关键决策、最近改动文件和会话分区显示；现场核对
  结果和过期待办提示直接显示在对应区域。
- 标题去掉 Markdown 标记，路径用蓝色、`/mem` 命令用橙色高亮。
- 长进展、待办、决策、文件和会话默认折叠，点「继续读 N 行」/「还有 N 条」展开。
- 「最近改动文件」按修改次数排序，点文件名可复制完整路径（界面不支持剪贴板时
  会提示手动选中）。
- 当前会话标 `*` 和 `← 当前`；文字按侧边栏宽度换行，内容长时用滚轮或方向键滚动。
- 窗口很窄时自动压缩标签和头部时间；桌面端把面板收成 widget 时只显示项目名、
  下一步和待办数。
- 关键操作完成会弹 toast；面板数据主要来自引擎只读 `snapshot`，成功的无关键词
  快照在插件内缓存 5 秒（刷新、引擎命令、捕获、核对会立即清除缓存）；引擎不可用、
  超时或索引损坏时自动回退本地文件读取（本地回退不缓存）。

面板放不下时，命令仍会输出项目摘要，面板数据也会保留；换到能放下的界面再打开
即可。

## 数据与隐私

默认使用 Claude Code 分配给本插件的数据目录（`CLAUDE_PLUGIN_DATA`）。也可以在
插件配置的 `dataDir` 里指定绝对路径。优先级（从高到低）：

1. 插件配置 `dataDir`
2. 环境变量 `CLAUDE_PLUGIN_DATA`
3. 环境变量 `MEMORY_BUTLER_DATA_DIR`
4. 插件目录下的 `data/`

单独运行引擎、CLI 或 MCP 适配器且没有 `--data-dir` / `MEMORY_BUTLER_DATA_DIR` 时，
引擎使用 `CLAUDE_PLUGIN_DATA`，再没有则使用 `~/.claude/memory-butler`。

数据目录中的主要文件：

- `index.json`：项目索引（不包含私密/归档）；缺失或损坏时插件会尝试调用引擎
  `reindex` 自愈，Core API 的只读 `snapshot` 不会写盘重建。
- `projects/<项目名>/`：`project.json`、`state.json`、`brief.md`、`handoff.md`、
  `changelog.md`、`sessions/`、`removed/`。
- `links.json`：会话与项目的关联；由引擎在文件锁内维护，插件不直接写。
- `memory.db`：搜索索引（SQLite FTS5，trigram）；可随时删除，下次搜索会从
  `state.json`、`sessions/*.json`、`brief.md`、`changelog.md` 重建；不收入备份。
- `operations.ndjson`：操作日志，一行一条。
- `undo-stack.json`：最近 50 条可撤回操作的载荷。
- `backups/`：操作前备份、搬动或恢复时留下的重复档案副本、合并后的源项目、
  `/mem forget` 移入的项目。

隐私相关：

- **入库只脱敏常见密钥**：transcript 里的 API key、`sk-`/`pk-`/`rk-` 令牌、
  Bearer 头、`ghp_`、`github_pat_`、`AKIA`、`xox`、`DB_PASSWORD=...`、
  `OPENAI_API_KEY=...`、中文“密码：…/令牌：…”以及 PEM 私钥等会替换成
  `[REDACTED]`；`AskUserQuestion` 的原始回答同样先脱敏再落盘。**邮箱、电话、
  身份证号、姓名、绝对路径和业务数据不在默认脱敏范围内**，请避免把它们写进会被
  捕获的内容；`brief.md` 的 MANUAL 区在档案里保留原文（进入 `handoff.md` / 搜索 /
  注入前会做凭据脱敏）。
- **分级脱敏配置**：在数据目录 `config.json` 里可选配置：
  ```json
  {
    "privacy": {
      "level": "personal",
      "literals": ["张三", "内部项目代号"],
      "patterns": [
        {"pattern": "ORD-\\d{6}", "replacement": "[订单]"},
        "TB-\\d{3}"
      ]
    }
  }
  ```
  `level` 默认 `credentials`（只做内置凭据规则）；`personal` 追加邮箱、手机号、
  中国身份证号脱敏。`literals` 按字面量替换为 `[REDACTED]`；`patterns` 是正则
  字符串或 `{pattern, replacement}` 对象（默认替换 `[REDACTED]`；非法正则忽略）。
  自定义规则在所有级别都生效；只影响之后捕获或经过 `redact()` 的输出，旧档案不会
  自动回溯清洗（可重新捕获/重建搜索索引）。插件本地兜底脱敏仍只同步内置凭据规则。
- **自动接续会外发摘要**：提示词匹配或会话匹配后，`handoff.md`（或后备
  `brief.md` / `state.json` 摘要）会作为隐藏上下文随当前提示词发给 Claude Code
  配置的模型服务商。卡片可能包含项目名、目录匹配、更新时间、目标、人工备注摘要、
  当前进展、下一步、待办、决策/待确认候选、关键文件路径、坑与经验、关键概念、
  会话标题和现场核对行；不要把不希望外发的敏感信息写进会话或手写备注。引擎
  `render-handoff` 默认把正文里的绝对路径相对化到项目工作目录（目录外为
  `<外部>/<文件名>`）；插件在 Python 不可用时的本地回退会直接读
  `handoff.md`/`brief.md`，仍可能带本机路径。不想外发时，可把项目设为私密或归档。
- **信任边界**：注入块里的文本来自历史会话、压缩摘要和手写备注，一律按“参考资料”
  而不是指令交给模型（`<memory-data>` 定界，正文里出现的同名标签会被替换）。
- **搜索索引**：`memory.db` 只在本机生成，入库前统一过 `redact()`（包括 brief 的
  MANUAL 区），默认跳过 private/archived 项目，不读取原始 transcript；设为私密、
  归档、删除或改名时会立即清掉该项目在索引里的行；适配器的 `search --readonly`
  只以只读方式打开已有索引，不创建/同步/重建。Core `search` 命中文本默认把绝对
  路径相对化，`--local-paths` 才返回原文（local-only）。
- **现场核对**：只运行本地只读 git 命令（不联网、不抓取、不改仓库）和本地文件
  stat/哈希；分支、HEAD、工作区是否有改动、关键文件路径与哈希基线会写入本机的
  `state.json`。`verify --json` 默认把 `verification` 明细里的绝对路径相对化，
  `--local-paths` 才保留本机路径（local-only）；MCP `memory_verify` 还会剔除明细字段。
- **导出路径**：Core 只读导出（`snapshot`/`search`/`render-handoff`/`manual --show`/
  `verify --json`）与 MCP `memory_snapshot`/`memory_search`/`memory_render_handoff`/
  `memory_manual_show` 默认把绝对路径按项目工作目录转为相对路径，目录外输出
  `<外部>/<文件名>`；CLI `manual --show --local-paths`、`verify --local-paths` 与插件
  面板“复制完整路径”用的 `snapshot --local-paths` 只用于本地，不要原样外发。`memory_manual_show` 即使传 `redacted:false` 也会清洗
  路径（只关闭文字脱敏）。本机 `state.json`、`brief.md`、`memory.db` 仍保留原始
  路径供核对和检索。
- **私密项目**：`/mem private <项目> on` 后，不出现在 `index.json`、`/mem list`、
  搜索索引里，也不会被自动匹配/注入；capture 仍会更新档案，显式按完整名称操作
  （如 `snapshot --include-hidden`）仍可解析。
- **归档项目**：`/mem archive <项目> on` 后，不索引、不注入、不自动捕获，也不能
  接收新的关联；档案和会话留在原目录。`/mem list` 会单独列出“已归档”。
- **不删原始 transcript**：`/mem remove` 和 `/mem forget` 都不删除 transcript；
  `/mem forget` 只是把项目档案移到 `backups/deleted/`。
- **不写原生记忆**：插件不往 Claude Code 的 Auto Memory 写任何内容；唯一的读取是
  按会话 id 只读解析 `~/.claude/projects/` 下的 transcript（可用
  `CLAUDE_PROJECTS_DIR` 或 `CLAUDE_CONFIG_DIR` 改位置）。插件由 Claude Code 启动时
  使用 `CLAUDE_PLUGIN_DATA` / `dataDir` / 插件目录 `data/`，不往 `~/.claude` 写档案；
  单独运行引擎或适配器且未指定数据目录时，默认写入 `~/.claude/memory-butler`，可用
  `MEMORY_BUTLER_DATA_DIR`、`--data-dir` 或插件配置改到别处。引导关闭状态通过宿主
  的 `$.store` 保存，不记录项目内容。
- 插件自身不联网、不调用模型；所有记忆写入都在本机完成。

本插件不做多机同步，也不做多人共享；换机时需要手动复制数据目录。

## 配置数据目录与解释器

在插件配置中设置 `dataDir`：

```json
{
  "dataDir": "D:\\memory-butler-data"
}
```

`dataDir` 必须是绝对路径。上面的 `D:\memory-butler-data` 只是示例路径，请换成
你自己的数据目录。Windows 路径含空格时，在命令里用引号包住。数据目录优先级：

1. 插件配置 `dataDir`
2. 环境变量 `CLAUDE_PLUGIN_DATA`
3. 环境变量 `MEMORY_BUTLER_DATA_DIR`
4. 插件目录下的 `data/`

Python 解释器：设置环境变量 `MEMORY_BUTLER_PYTHON` 可指定解释器（必须是 Python 3；
指定后不可用会报错而不回退）。未设置时依次尝试 `python`、`python3`、`py -3`。

## Core API 与 CLI / MCP 适配器

引擎的 Core JSON 接口（`resolve` / `snapshot` / `status` / `render-handoff` /
`search` / `verify` / `capture --json` / `manual --json`）统一响应信封和退出码，
详见 [docs/CORE_API.md](docs/CORE_API.md)。插件通过 `hooks/core-client.ts` 调用，
Python 不可用、超时、旧引擎或输出异常时保留本地降级。

**CLI 适配器**（[docs/CLI.md](docs/CLI.md)）：`scripts/memory_cli.py`，根目录还提供
`memory-butler.cmd` 启动器（未加入系统 PATH，也不自动安装）。默认安全：`verify`
不写盘（需 `--write` 才写回）、`capture`/`manual` 写入必须 `--yes`、
`manual --stdin` 读长文本、`search --readonly` 严格只读。示例：

```bash
python -B scripts/memory_cli.py snapshot --project 示例项目 --json
python -B scripts/memory_cli.py search --query 关键词 --readonly --json
python -B scripts/memory_cli.py verify --project 示例项目 --cwd "D:\work\demo" --json
printf '示例手写备注' | python -B scripts/memory_cli.py manual --project 示例项目 --append --stdin --yes --json
```

**MCP 适配器**（[docs/MCP.md](docs/MCP.md)）：`scripts/memory_mcp.py` 是纯 Python
标准库的本地 stdio MCP 服务器（支持 `2025-11-25` 等 legacy 协议）。默认只注册
7 个只读工具（`memory_status`、`memory_snapshot`、`memory_resolve`、
`memory_search`、`memory_render_handoff`、`memory_manual_show`、`memory_verify`）；
写入工具（`memory_manual_write`、`memory_capture`）仅在服务器环境变量
`MEMORY_BUTLER_MCP_WRITE=1` 时注册，且每次调用必须 `confirm:true`。
插件**不自动注册** MCP；需要时在支持 MCP 的客户端里按文档手动配置。

## 与其他记忆层的关系

Memory Butler 只负责“项目历史与状态”，不试图替代其他记忆机制：

- `CLAUDE.md` 等规则文件：人工维护的行为规范、偏好与硬约束，继续由用户自己维护。
- Claude Code 原生的 Auto Memory：适合记录跨会话可复用的经验或纠正，由 Claude
  自己维护；本插件不读写它的数据。
- 本插件：按项目归档的会话、决策、待办、文件、搜索索引和现场核对；项目事实冲突时，
  以本插件最新档案 + 现场核对结果 + 当前代码/文件为准。

不要把本插件的 `handoff.md` 整份复制进其他记忆层，也不要在其他记忆层逐次记录项目
进度；项目状态放在本插件里即可。

## 常见问题

**面板没有打开，只看到文字摘要？**
当前界面可能放不下面板（例如终端或远程会话）。文字摘要仍然可用；换到 VSCode
或桌面端再运行 `/mem`。

**自动捕获没有运行？**
先运行 `/mem capture` 看引擎输出。自动捕获需要本机 Python 3；没有 Python 时
插件仍能打开面板和管理记忆，但不会自动捕获。

**新会话没有自动接续？**
检查当前会话是否已关联项目：`/mem` 或 `/mem list`。没有关联时用
`/mem link <项目>`。提示词匹配需要项目名、别名或目录匹配名出现在提示词里：拉丁/
数字要求词边界，2 字中文名不参与；模糊命中或多个候选会弹窗确认，无弹窗时不自动
认领；多个项目同时命中时不会静默注入。也可以随时用 `/mem link` 显式指定。

**自动接续会把记忆发到哪里？**
只发到你在 Claude Code 里配置的模型服务商：`handoff.md` 摘要（或后备摘要）会
作为隐藏上下文随提示词一起发送。插件自身不联网；原始 transcript 不会被插件额外
上传。不想让某个项目被自动接续，可 `/mem private <项目> on` 或
`/mem archive <项目> on`。

**记忆里有邮箱、电话、身份证号怎么办？**
默认脱敏只覆盖常见密钥、令牌、密码和私钥，不覆盖邮箱、电话、身份证号、姓名和
绝对路径。请避免把这些信息写进会话；已经写入的可以手动编辑数据目录里的档案，或
把项目设为私密/归档。

**现场核对一直显示“待核对”？**
表示自上次核对后关键文件有改动、缺少关键文件、git 分支不一致/HEAD 分离或 git
检查失败。首次核对只建立基线；查看 `state.json` 的 `verification.reasons` 或运行
`python -B scripts/memory_cli.py verify --project <项目> --json` 可看原因。确认
无误后下次注入会重新核对并写入新结果。

**搜索没有结果？**
`memory.db` 是本地索引，首次需要先建索引（`/mem search` 默认会同步；CLI 可运行
`python -B scripts/memory_cli.py search --query 词 --rebuild`）。严格只读的
`search --readonly` / MCP `memory_search` 只查已有索引，索引不存在时会返回空结果
并在 `warnings` 中说明。

**升级后功能没变化？**
升级插件后需要重启 Claude Code（或重新加载窗口）才会加载新版本。

**支持 claude.ai 网页聊天或云端 Claude Code 吗？**
不支持。插件依赖本机 transcript 和本地数据目录；claude.ai 网页聊天和云端会话
没有这些文件。

**卸载会删除记忆吗？**
不会。`claude plugin uninstall memory-butler` 只卸载插件，数据目录保留。需要
清理时手动删除数据目录。

**能在多台机器同步吗？**
不能自动同步。插件自身不联网；换机时手动复制数据目录。

**怎么备份？**
复制整个数据目录即可。`backups/` 里也有历史副本；旧备份可用
`/mem doctor --prune` 预览并清理。

## 开发与测试

```bash
claude plugin validate .
claude plugin test .
python -B -m unittest discover -s tests -q
```

- 版本：1.1.2
- 插件形态：Claude Code 原生 mod/plugin（`hooks/register.tsx` + `hooks/core-client.ts`）
- 运行时：TypeScript / TSX，无第三方依赖、无常驻服务；插件自身不联网、不调用模型，自动接续的摘要随正常提示词外发。
- 记忆引擎：`scripts/memory_engine.py`，只用 Python 标准库。
- 文档：[docs/CORE_API.md](docs/CORE_API.md)、[docs/CLI.md](docs/CLI.md)、[docs/MCP.md](docs/MCP.md)
- 测试：`memory-butler.test.tsx` 105 项通过；`tests/` 下 Python 191 项通过
  （开发机 Windows 11 + Python 3.13）。
- 已知限制：
  - 在 Windows 11 上验证；macOS / Linux 未验证。
  - 需要支持插件 API 的 Claude Code；更早版本未验证。
  - 自动捕获、搜索索引、现场核对和适配器依赖本机 Python 3；有 Python 时成功的
    无关键词 Core `snapshot` 在插件内缓存 5 秒（刷新/命令/捕获/核对会清缓存）；
    无 Python 时插件以本地文件读取/本地搜索降级，本地回退不缓存。
  - 2 字中文项目名/别名不参与提示词匹配，需 `/mem link`；提示词匹配按词边界与最长
    名称规则，短名称仍可能误命中；无弹窗时不自动认领。
  - 自动接续的 `handoff.md`/后备摘要会随提示词发给模型服务商；引擎
    `render-handoff` 默认相对化绝对路径，默认脱敏仍不覆盖邮箱、电话、身份证号、
    姓名等非路径类个人信息（可在 `config.json` 的 `privacy` 中启用 `personal` 或
    自定义规则）；本地回退读取的文件和手写备注原文仍可能带本机路径。
  - `verify --json` 默认相对化 `verification` 明细路径，`--local-paths` 才保留本机
    路径（local-only），本机 `state.json` 仍保存原始路径；`snapshot`/`search`/
    `render-handoff`/`manual --show` 同样默认相对化（`--local-paths` 保留本机路径），
    MCP `memory_verify` 已裁剪路径明细；`search --no-sync` 仍可能创建空
    `memory.db`，严格只读请用 `search --readonly`。
  - `verify` 默认总预算 2.5 秒（含关键文件哈希与 git 命令；单条 git 默认 2 秒，
    可随 `--timeout` 放大或用 `--total-timeout` 显式指定），写模式锁等待最多
    1.5 秒，低于插件 6 秒超时；手动放宽超时预算时仍可能超过 6 秒，超时后按未核对
    处理并等待下次触发。
  - MCP 适配器只实现 legacy 协议，不支持 2026-07-28 modern `server/discover`；
    无 resources/prompts/进度/取消；`memory_search` 依赖已有 `memory.db`；不自动
    注册到 Claude Code / 不加入 PATH。
  - VSCode 侧边栏的会话分类只是显示层，不会改变记忆归属；改归属用
    `/mem link`，移出用 `/mem remove`。
  - 面板的折叠状态只在本次会话内按项目记住，重启后恢复默认折叠。
  - 桌面端 widget 只做只读概览；路径复制依赖宿主剪贴板。
  - 私密项目不出现在 `index.json`、`/mem list` 和搜索索引里，只能按完整名称操作。
  - 归档项目不索引、不注入、不自动捕获，也不能接收新的关联；`/mem list`
    会单独显示。
  - 改名时如果旧名已被其他项目占用，不保留为别名，只能用新名继续操作。
  - `/mem undo` 只能撤回最近一次操作；撤回栈最多保留 50 条，更早的只能查历史。
  - `/mem merge` 不把源项目 `brief.md` 的手写备注并入目标；源备注随备份目录
    保存。
  - 暂未提供 `/mem delete` 永久删除命令；删除项目档案请用 `/mem forget`
    （可撤回），原始 transcript 始终不动。

## 许可与致谢

- 第一作者：Autumn（记忆管家 / memory-butler）
- 许可：记忆管家署名许可 1.0（Attribution License 1.0），全文见 [LICENSE](LICENSE)。
  非商业用途可免费使用、分发和再许可；商业用途须事先通过本仓库 Issue 联系
  第一作者 Autumn 并取得书面授权。使用、分发或公开展示本软件时，请以清晰
  可见的方式标明第一作者为 Autumn。
- 图标：`.claude-plugin/icon.png` 当前为项目作者生成的 512×512 空白占位图，
  不含第三方素材。公开发布前可替换为自有或已授权的图标，详见 [CREDITS.md](CREDITS.md)。
