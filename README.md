# 记忆管家（memory-butler）

**给 Claude Code 的项目记忆插件。** 按项目记录会话，新会话开始时自动接续；记忆文件只保存在本机，插件自身不联网、不调用模型。自动接续时，交接摘要会作为上下文随 Claude Code 的正常请求发给你配置的模型服务商。

Memory Butler is a Claude Code plugin that keeps project-scoped session memory and restores it automatically when a new conversation starts. Memory files stay on your machine as Markdown and JSON; when a project is resumed, a short handoff excerpt is added to the prompt context sent to your model provider.

## 为什么用它

- 在多个项目之间切换时，不用每次重新解释项目背景。
- 会话被压缩、重开或换窗口后，下一条提示词会带上项目交接摘要。
- 记忆是普通文件，随时可以查看、备份、迁移。
- 插件自身不联网、不调用模型，也不修改 Claude Code 的原始 transcript；自动接续的摘要会随正常提示词发给模型服务商。

## 功能

- **按项目归档**：记录项目目标、当前进展、下一步、待办、关键决策、关键文件和会话。
- **自动捕获**：每轮对话结束、压缩前、会话结束时写入当前项目。
- **自动接续**：新会话第一条提示词自动注入 `handoff.md` 交接卡片；摘要会作为隐藏上下文随提示词发给模型服务商。
- **面板**：`/mem` 打开项目面板，支持切换项目、搜索、刷新、捕获、关联/移出。
- **可撤回**：移动、移出、恢复、新建、删除、私密、改名、归档、合并等操作可用 `/mem undo` 撤回。
- **本地优先**：数据是 Markdown / JSON；入库前替换常见密钥和令牌；支持私密项目和归档项目。

## 适用场景

适合：

- 同时在多个项目上工作，会话经常被压缩、重开或换窗口，需要快速接续上下文。
- 希望记忆文件只保存在本机，不依赖插件的云端存储，也不把原始 transcript 额外上传；能接受自动接续的摘要随正常提示词发给模型服务商。
- 使用 Claude Code 的插件与自定义命令，愿意用 `/mem` 管理项目档案。

不适合：

- 需要多台机器自动同步记忆（插件自身不联网；换机需手动复制数据目录）。
- 需要多人共享同一份项目记忆（数据目录是本机文件，没有协作或自动合并机制）。
- 不使用 Claude Code，或所用版本不支持插件。

## 环境要求

- **Claude Code**：需要支持插件与自定义命令的版本。本项目在 Claude Code 2.1.346（VSCode 扩展）上开发和验证；独立 CLI 未单独实测，更早或更新的版本未验证。
- **宿主**：本地 Claude Code（CLI、VSCode 扩展已验证；桌面端未实测）。不支持 claude.ai 网页聊天或云端 Claude Code 会话——那里没有本机 transcript。
- **操作系统**：在 Windows 11 上验证；macOS / Linux 未验证。
- **Python**：自动捕获需要本机可用的 Python 3（依次尝试 `python`、`python3`、`py -3`）。没有 Python 时插件仍可查看和管理已有记忆，只是不会自动捕获。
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
| `/mem status` | 重新读取当前项目 |
| `/mem refresh` | 重读全部索引和项目数据，刷新面板 |
| `/mem init <项目>` | 新建空项目，学习当前工作目录，并把当前会话接进去 |
| `/mem list` | 列出所有项目档案、会话数和最近活动 |
| `/mem sessions [项目]` | 列出项目的会话，最近的在前；当前会话标 `← 当前` |
| `/mem search <关键词>` | 搜索项目名、别名、目标、待办、决策、会话标题和 `brief.md` |
| `/mem capture` | 立即捕获当前会话，并显示引擎输出 |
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
| `/mem manual <项目> [show\|set\|append\|clear] [内容]` | 编辑 `brief.md` 的 MANUAL 手写区 |
| `/mem merge <源> => <目标> [--yes]` | 合并项目；不加 `--yes` 只预览 |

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

插件监听三个事件，用本机 Python 调用 `scripts/memory_engine.py capture`：

- `turn.complete`：主会话每轮结束后捕获一次；同一会话 20 秒内最多一次。
- `session.compact`：压缩前捕获（`precompute` 除外）。
- `session.end`：会话结束、`/clear`、resume 前捕获（插件停用的 `unload` 除外）。

只在会话能匹配到项目时写入；没有匹配时直接跳过，不会自动新建项目。匹配顺序：

1. `links.json` 显式关联。
2. 项目档案里的 `session_ids`。
3. 当前目录是否在项目档案记录的工作目录下。

盘符根目录、用户主目录和记忆目录本身的上级目录不作为目录匹配依据，避免一个
工作区认领所有会话。已归档项目和私密项目不参与自动匹配。不确定自动捕获有没有
跑时，用 `/mem capture` 手动触发，它会显示 `[完成]` 或 `[跳过]` 的原因。

引擎会记录 transcript 的大小和 mtime；内容没变时第二次事件只花几十毫秒。
运行期间不改 transcript；插件自身不联网、不调用模型。每次写入先写临时文件再原子替换。

## 自动接续

新会话的第一条提示词会带上项目档案的 `handoff.md`（最多 8000 字符），作为模型
可见、用户看不到的隐藏上下文。**这段摘要会离开本机，随 Claude Code 的正常请求
发给你配置的模型服务商；注入块还包含记忆档案的绝对路径。** `handoff.md` 按
“目标 → 当前进展 → 下一步 → 待办 → 决策 → 关键文件 → 坑与经验”排序，并提示
模型直接在此基础上继续。没有 `handoff.md` 时退回 `brief.md`，再退回 `state.json`
拼摘要。

项目匹配顺序：

1. 会话本身能匹配到项目（`links.json` → 项目里的 `session_ids` → 工作目录）。
2. 否则看提示词文本：项目名、别名或项目档案里记录的目录名去掉空格后出现在
   提示词里。英文/数字至少 2 个字符，中文至少 3 个字符；这是子串匹配，不是
   整词匹配，短名称可能误命中，建议用足够独特的项目名。

同一会话只注入一次；发生压缩（`session.compact`）后会清掉标记，压缩后的下一条
提示词重新注入。多个项目同时命中时不注入，避免认错，用 `/mem link` 指定即可。
斜杠命令（例如 `/mem`）不注入。注入失败只写调试日志，不打断对话；自动关联
失败也不会打断对话，但当前版本即使关联失败，仍会注入交接摘要。

提示词匹配成功时，插件调用引擎把当前会话接进项目，之后 `/mem` 面板和自动捕获都
跟着这个项目。这条自动认领只发生在会话还没有归属时；已经有项目档案的会话，请用
`/mem link` 显式迁移。已被 `/mem remove` 移出的会话不会被提示词重新认领，必须
显式 `/mem restore` 或 `/mem link`。如果不希望某个项目被提示词自动接续，可
`/mem private <项目> on` 或 `/mem archive <项目> on`。

## 面板

`/mem` 会在当前界面能放面板时打开它。面板按文档阅读方式显示：

- 顶部可切换项目（只读）、搜索、刷新、捕获、关联或移出当前会话。
- 「新建项目」可以就在面板里建档并接入当前会话。
- `? 帮助` 按目的列出常用操作；第一次打开会出现三步引导。
- 目标、当前进展、下一步、待办、关键决策、最近改动文件和会话分区显示。
- 标题去掉 Markdown 标记，路径用蓝色、`/mem` 命令用橙色高亮。
- 长进展、待办、决策、文件和会话默认折叠，点「继续读 N 行」/「还有 N 条」展开。
- 「最近改动文件」按修改次数排序，点文件名可复制完整路径。
- 当前会话标 `*` 和 `← 当前`；文字按侧边栏宽度换行，内容长时用滚轮或方向键滚动。
- 窗口很窄时自动压缩标签和头部时间；桌面端把面板收成 widget 时只显示项目名、
  下一步和待办数。

面板放不下时，命令仍会输出项目摘要，面板数据也会保留；换到能放下的界面再打开
即可。

## 数据与隐私

默认使用 Claude Code 分配给本插件的数据目录（`CLAUDE_PLUGIN_DATA`）。也可以在
插件配置的 `dataDir` 里指定绝对路径，插件和引擎都会使用它。单独运行引擎时，
默认目录是 `~/.claude/memory-butler`。

数据目录中的主要文件：

- `index.json`：项目索引；缺失或损坏时插件会调用引擎的 `reindex` 自愈。
- `projects/<项目名>/`：`project.json`、`state.json`、`brief.md`、`handoff.md`、
  `changelog.md`、`sessions/`、`removed/`。
- `links.json`：会话与项目的关联；由引擎在文件锁内维护，插件不直接写。
- `operations.ndjson`：操作日志，一行一条。
- `undo-stack.json`：最近 50 条可撤回操作的载荷。
- `backups/`：操作前备份、搬动或恢复时留下的重复档案副本、合并后的源项目、
  `/mem forget` 移入的项目。

隐私相关：

- **入库只脱敏常见密钥**：transcript 里的 API key、`sk-`/`pk-`/`rk-` 令牌、
  Bearer 头、`DB_PASSWORD=...`、`OPENAI_API_KEY=...`、中文“密码：…/令牌：…”
  等会替换成 `[REDACTED]`；`AskUserQuestion` 的原始回答同样先脱敏再落盘。
  邮箱、电话、身份证号、姓名、绝对路径和业务数据不在默认脱敏范围内，请避免
  把它们写进会被捕获的内容。
- **自动接续会外发摘要**：提示词匹配或会话匹配后，`handoff.md` 摘要（最多
  8000 字符）和档案绝对路径会加入当前提示词的隐藏上下文，随 Claude Code 的
  正常请求发给你配置的模型服务商。插件自身不额外联网，但这段摘要不再只留在
  本机。不想外发时，可把项目设为私密或归档。
- **私密项目**：`/mem private <项目> on` 后，该项目不出现在 `index.json` 和
  `/mem list`，也不会被自动注入；capture 仍会更新档案。
- **归档项目**：`/mem archive <项目> on` 后，不索引、不注入、不自动捕获；档案和
  会话留在原目录。
- **宿主快照**：面板还会把项目名、工作目录、关键文件路径和搜索命中存进
  Claude Code 宿主的 `$.state`；具体存放位置由宿主管理，不在上面的数据目录里。
- **不删原始 transcript**：`/mem remove` 和 `/mem forget` 都不删除 transcript；
  `/mem forget` 只是把项目档案移到 `backups/deleted/`。
- 插件自身不联网、不调用模型；所有记忆写入都在本机完成。

本插件不做多机同步，也不做多人共享；换机时需要手动复制数据目录。

## 配置数据目录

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

## 常见问题

**面板没有打开，只看到文字摘要？**
当前界面可能放不下面板（例如终端或远程会话）。文字摘要仍然可用；换到 VSCode
或桌面端再运行 `/mem`。

**自动捕获没有运行？**
先运行 `/mem capture` 看引擎输出。自动捕获需要本机 Python 3；没有 Python 时
插件仍能打开面板和管理记忆，但不会自动捕获。

**新会话没有自动接续？**
检查当前会话是否已关联项目：`/mem` 或 `/mem list`。没有关联时用
`/mem link <项目>`。提示词匹配需要项目名、别名或项目档案里记录的目录名出现在
提示词里；这是子串匹配，英文/数字至少 2 个字符，中文至少 3 个字符，短名称可能
误命中。目录匹配用于会话归属。多个项目同时命中时不会注入。

**自动接续会把记忆发到哪里？**
只发到你在 Claude Code 里配置的模型服务商：`handoff.md` 摘要和档案绝对路径会
作为隐藏上下文随提示词一起发送。插件自身不联网；原始 transcript 不会被插件
额外上传。不想让某个项目被自动接续，可 `/mem private <项目> on` 或
`/mem archive <项目> on`。

**记忆里有邮箱、电话、身份证号怎么办？**
默认脱敏只覆盖常见密钥、令牌和密码，不覆盖邮箱、电话、身份证号、姓名和绝对
路径。请避免把这些信息写进会话；已经写入的可以手动编辑数据目录里的档案，或
把项目设为私密/归档。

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

- 版本：0.9.0
- 插件形态：Claude Code 原生 mod/plugin（`hooks/register.tsx`）
- 运行时：TypeScript / TSX，无第三方依赖、无常驻服务；插件自身不联网、不调用模型，自动接续的摘要随正常提示词外发。
- 记忆引擎：`scripts/memory_engine.py`，只用 Python 标准库。
- 测试：`memory-butler.test.tsx` 76 项通过；`tests/` 下 Python 102 项通过
  （开发机 Windows 11 + Python 3.13）。
- 已知限制：
  - 在 Windows 11 上验证；macOS / Linux 未验证。
  - 需要支持插件 API 的 Claude Code；更早版本未验证。
  - 自动捕获依赖本机 Python 3。
  - 提示词匹配是子串匹配，项目档案里记录的目录名也参与；短名称可能误命中。
  - 自动关联失败时仍会注入交接摘要，只写调试日志。
  - 自动接续的 `handoff.md` 摘要和档案绝对路径会随提示词发给模型服务商。
  - 默认脱敏只覆盖常见密钥/令牌/密码，不覆盖邮箱、电话、身份证号、姓名和绝对路径。
  - VSCode 侧边栏的会话分类只是显示层，不会改变记忆归属；改归属用
    `/mem link`，移出用 `/mem remove`。
  - 面板的折叠状态只在本次会话内按项目记住，重启后恢复默认折叠。
  - 桌面端 widget 只做只读概览；路径复制依赖宿主剪贴板。
  - 私密项目不出现在 `index.json` 和 `/mem list`，只能按完整名称操作。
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
