# Memory Butler CLI 适配器（1.1.2）

`scripts/memory_cli.py` 是对 `scripts/memory_engine.py` Core JSON 接口的薄封装：
提供稳定命令名、默认安全选项、`--json` 透传和 `--data-dir` 环境隔离。只用 Python
标准库，不引入依赖、不直接读写档案文件、不联网；实际工作全部由引擎完成。

## 启动方式

在插件根目录直接运行（推荐先 `cd <插件目录>`）：

```bash
python -B scripts/memory_cli.py status
python -B scripts/memory_cli.py snapshot --project 示例项目 --json
```

或使用根目录的 Windows 启动器（按 `MEMORY_BUTLER_PYTHON` → `python` → `py -3`
顺序找解释器；未加入系统 PATH，需要时自行在终端里调用完整路径）：

```bat
"<插件目录>\memory-butler.cmd" status
```

通用选项：

- `--data-dir <目录>`：可放在子命令前或后任意位置；适配器把它转成子进程环境变量
  `MEMORY_BUTLER_DATA_DIR`（引擎本身没有 `--data-dir` 参数）。不传时沿用环境变量或
  引擎默认目录（设置了 `CLAUDE_PLUGIN_DATA` 时用它，否则 `~/.claude/memory-butler`）。
- `--version`：输出 `memory-butler 1.1.0`。
- `--json`：放在各子命令上，透传引擎 Core JSON（stdout 只有一个 JSON 对象）。
- 解释器：`sys.executable`（即你启动 `memory_cli.py` 的 Python 3）；可用环境变量
  `MEMORY_BUTLER_ENGINE` 覆盖引擎脚本路径（测试/开发用）。

## 命令

| 命令 | 参数 | 说明与安全默认值 |
| --- | --- | --- |
| `status` | `[--json]` | 只读健康摘要与计数 |
| `snapshot` | `[--session S] [--cwd D] [--project P] [--include-hidden] [--local-paths] [--json]` | 只读快照；默认把绝对路径相对化，`--local-paths` 保留本机路径（local-only） |
| `resolve` | `[--session S] [--cwd D] [--prompt T \| --prompt-stdin] [--mode panel\|capture] [--json]` | 只读解析项目归属；至少给 session/cwd/prompt 之一 |
| `render-handoff` | `--project P [--limit N] [--source auto\|handoff\|brief\|state] [--local-paths] [--json]` | 只读生成注入正文（凭据脱敏 + 路径相对化） |
| `search` | `--query Q [--project P] [--limit N] [--no-sync] [--rebuild] [--readonly] [--local-paths] [--quiet] [--json]` | `--readonly` 严格只读，不创建/同步/重建 `memory.db`；命中文本默认相对化路径 |
| `verify` | `--project P [--cwd D] [--session S] [--workspace W] [--timeout 2] [--local-paths] [--write] [--json]` | **默认加 `--no-write`**，只核对不写 `state.json`/`handoff.md`；只有显式 `--write` 才写盘；JSON 默认清洗路径，`--local-paths` 保留本机路径 |
| `capture` | `--session S [--project P] [--cwd D] [--transcript F] [--event E] [--force] --yes [--json]` | 写入项目档案；**没有 `--yes` 直接拒绝**（`confirmation_required`） |
| `manual` | `--project P (--show \| --set [T] \| --append [T] \| --clear) [--stdin] [--redacted] [--local-paths] --yes [--json]` | show 只读；set/append/clear **必须带 `--yes`**；`--stdin` 从标准输入读正文；show 默认清洗绝对路径，`--local-paths` 保留本机路径（local-only） |

说明：

- `manual` 的 `--set`/`--append` 可写 `--set=文本`、`--append 文本`，或省略文本并配合
  `--stdin`：`printf '追加内容' | memory-butler manual --project P --append --stdin --yes --json`。
- `manual --show` 默认返回手写区原文（本地编辑需要），并把绝对路径相对化到项目
  工作目录（目录外 `<外部>/<文件名>`）；需要本机原路径加 `--local-paths`（仅本地）。
  给其他程序/展示用途时加 `--redacted`（按 `config.json` 的 `privacy` 配置脱敏，
  默认凭据替换为 `[REDACTED]`）。
- `resolve --prompt-stdin` 从适配器的 stdin 读取提示词后作为引擎 stdin 传入。
- `search --readonly` 与 `--rebuild` 互斥，同时给会返回 `invalid_args`；`--readonly`
  不写 `memory.db`，索引不存在时返回空命中并在 `warnings` 说明（可先跑一次普通
  `search --rebuild` 建索引）。
- 其余非 Core 命令（`init`/`link`/`list`/`doctor`/`rename` 等）不在 1.1.0 CLI 适配器
  里，继续使用插件命令或引擎文本 CLI。

## 输出、错误与退出码

- 默认模式：直接透传引擎的中文输出（stdout/stderr 与退出码 0/1/2）。
- `--json`：stdout 只输出一个 Core JSON 对象（与 `docs/CORE_API.md` 信封信封一致），
  退出码沿用引擎的 0/1/2。
- 适配器自身拦截的错误：
  - `--json` 模式：输出 `{"ok":false,"api_version":1,...,"error_code":...}` 到 stdout，
    退出 1；`error_code` 包括 `confirmation_required`、`invalid_args`、`timeout`、
    `engine_missing`、`spawn_error`、`invalid_json`。
  - 文本模式：错误写到 stderr 并退出 1（例如未带 `--yes`）。
- JSON 模式参数解析错误（缺必填参数、未知参数）也输出 JSON `invalid_args` 退出 1，
  不打印 argparse usage 到 stdout。
- 子进程不会继承适配器的 stdin；只有 `--stdin` / `--prompt-stdin` 才读取标准输入。

## 例子

```bash
# 只读查看当前目录对应哪个项目
python -B scripts/memory_cli.py resolve --cwd "D:\work\demo" --json

# 查看项目状态快照（不写任何文件）
python -B scripts/memory_cli.py snapshot --project 示例项目 --json

# 严格只读搜索已有索引
python -B scripts/memory_cli.py search --query 记忆 --readonly --json

# 默认只核对不写盘；确认要写回再加 --write
python -B scripts/memory_cli.py verify --project 示例项目 --cwd "D:\work\demo" --json

# 追加手写备注（长文本走 stdin，必须 --yes）
printf '示例手写备注' | python -B scripts/memory_cli.py manual \
  --project 示例项目 --append --stdin --yes --json
```

## 安全边界

- 所有写入只发生在数据目录内，命令本身不读 `.env`/私钥，不联网、不调用模型。
- `verify` 默认只读；默认总预算 2.5 秒（随 `--timeout` ×1.25 放大）、写锁等待 1.5 秒；`verify --json` 默认把 `verification` 里的本机路径相对化，本地调试需要完整路径时加 `--local-paths`（local-only）；`capture`/`manual` 写入必须显式 `--yes`。
- 唯一的外部读取是 `capture` 对 transcript 的只读解析（`--transcript` 显式指定，或由
  引擎按 `CLAUDE_PROJECTS_DIR` / `CLAUDE_CONFIG_DIR/projects` / `~/.claude/projects`
  查找）。
- `--readonly` 搜索不创建/同步/重建索引；`snapshot`/`search`/`render-handoff` 默认
  把绝对路径相对化到项目工作目录或 `<外部>/<文件名>`；`--local-paths` 可保留本机
  绝对路径（仅本地使用，注意不要外发）。

## 测试

```bash
python -B -m unittest tests.test_adapters -q
```

覆盖：CLI 参数/输出/退出码、`--data-dir`、`--readonly` 不写索引、`verify` 默认
不写盘、`capture`/`manual` 的 `--yes` 门禁、`--stdin` 长文本、JSON 错误信封。
