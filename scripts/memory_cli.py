#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Memory Butler CLI 适配器（纯标准库）。

对 scripts/memory_engine.py 的 Core JSON 接口做薄封装，提供稳定的命令名、
默认安全选项（verify 默认不写盘，capture/manual 写入需要 --yes）与 --json
透传。不引入第三方依赖，不读写档案文件，不联网。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from memory_adapter import (  # noqa: E402
    emit_json,
    error_payload,
    normalize_data_dir,
    plugin_version,
    run_engine_raw,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_SKIP = 2

TIMEOUTS = {
    "status": 5.0,
    "snapshot": 5.0,
    "resolve": 5.0,
    "render-handoff": 5.0,
    "search": 15.0,
    "verify": 15.0,
    "capture": 25.0,
    "manual": 25.0,
}


def _reconfigure_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


class CliParser(argparse.ArgumentParser):
    json_errors = False
    command_name = ""

    def error(self, message):
        if self.json_errors:
            emit_json(
                error_payload(
                    self.command_name or "memory-butler",
                    "invalid_args",
                    str(message),
                )
            )
            raise SystemExit(EXIT_ERROR)
        super().error(message)


def _add_json(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="输出 Core JSON")


def build_parser() -> CliParser:
    parser = CliParser(prog="memory-butler", description="记忆管家命令行适配器")
    parser.add_argument(
        "--version",
        action="store_true",
        help="显示版本号",
    )
    sub = parser.add_subparsers(dest="command")

    p_status = sub.add_parser("status", help="只读数据目录健康摘要")
    _add_json(p_status)

    p_snapshot = sub.add_parser("snapshot", help="只读项目/索引/匹配快照")
    p_snapshot.add_argument("--session", default="", help="当前会话 id")
    p_snapshot.add_argument("--cwd", default="", help="当前工作目录")
    p_snapshot.add_argument("--project", default="", help="指定项目")
    p_snapshot.add_argument(
        "--include-hidden", action="store_true", help="包含私密/归档项目"
    )
    p_snapshot.add_argument(
        "--local-paths", action="store_true", help="保留本机绝对路径（默认对外脱敏）"
    )
    _add_json(p_snapshot)

    p_resolve = sub.add_parser("resolve", help="只读解析会话/目录/提示词对应的项目")
    p_resolve.add_argument("--session", default="", help="会话 id")
    p_resolve.add_argument("--cwd", default="", help="会话工作目录")
    p_resolve.add_argument("--prompt", default="", help="用户提示词")
    p_resolve.add_argument("--prompt-stdin", action="store_true", help="从 stdin 读提示词")
    p_resolve.add_argument("--mode", choices=("panel", "capture"), default="panel")
    _add_json(p_resolve)

    p_render = sub.add_parser("render-handoff", help="只读生成可注入的接续内容")
    p_render.add_argument("--project", required=True, help="项目名")
    p_render.add_argument("--limit", type=int, default=8000, help="最大字符数（上限 8000）")
    p_render.add_argument(
        "--source", choices=("auto", "handoff", "brief", "state"), default="auto"
    )
    p_render.add_argument(
        "--local-paths", action="store_true", help="保留正文里的本机绝对路径（仅本地）"
    )
    _add_json(p_render)

    p_search = sub.add_parser("search", help="搜索项目档案与会话")
    p_search.add_argument("--query", required=True, help="关键词，多个词用空格分隔")
    p_search.add_argument("--project", default="", help="只搜某个项目")
    p_search.add_argument("--limit", type=int, default=60, help="最多返回几条")
    p_search.add_argument("--no-sync", action="store_true", help="不刷新搜索索引")
    p_search.add_argument("--rebuild", action="store_true", help="重建搜索索引")
    p_search.add_argument(
        "--readonly", action="store_true", help="严格只读：不创建/同步/重建索引"
    )
    p_search.add_argument(
        "--local-paths", action="store_true", help="保留命中文本里的本机绝对路径（仅本地）"
    )
    p_search.add_argument("--quiet", action="store_true", help="不打印提示")
    _add_json(p_search)

    p_verify = sub.add_parser("verify", help="核对项目现场（默认只读，不写盘）")
    p_verify.add_argument("--project", required=True, help="项目名")
    p_verify.add_argument("--cwd", default="", help="当前会话工作目录")
    p_verify.add_argument("--session", default="", help="当前会话 id")
    p_verify.add_argument("--workspace", default="", help="显式指定要核对的工作目录")
    p_verify.add_argument("--timeout", type=float, default=2.0, help="单条 git 命令超时秒数")
    p_verify.add_argument(
        "--local-paths", action="store_true", help="保留 verification 里的本机绝对路径（默认脱敏）"
    )
    p_verify.add_argument(
        "--write", action="store_true", help="写回 state.json 与 handoff.md（默认不写）"
    )
    _add_json(p_verify)

    p_capture = sub.add_parser("capture", help="从 transcript 更新项目档案（需要 --yes）")
    p_capture.add_argument("--session", required=True, help="会话 id")
    p_capture.add_argument("--project", default="", help="项目名；省略自动匹配")
    p_capture.add_argument("--cwd", default="", help="会话工作目录")
    p_capture.add_argument("--transcript", default="", help="直接指定 transcript 路径")
    p_capture.add_argument("--event", default="", help="触发事件")
    p_capture.add_argument("--force", action="store_true", help="transcript 未变也重写")
    p_capture.add_argument("--yes", action="store_true", help="确认写入项目档案")
    _add_json(p_capture)

    p_manual = sub.add_parser("manual", help="查看或修改项目手写备注")
    p_manual.add_argument("--project", required=True, help="项目名")
    group = p_manual.add_mutually_exclusive_group()
    group.add_argument("--show", action="store_true", help="查看手写备注（默认）")
    group.add_argument(
        "--set", nargs="?", const="", default=None, help="替换全部手写备注"
    )
    group.add_argument(
        "--append", nargs="?", const="", default=None, help="追加手写备注"
    )
    group.add_argument("--clear", action="store_true", help="清空手写备注")
    p_manual.add_argument(
        "--stdin", dest="use_stdin", action="store_true", help="从 stdin 读取 --set/--append 正文"
    )
    p_manual.add_argument("--redacted", action="store_true", help="输出前脱敏")
    p_manual.add_argument(
        "--local-paths", action="store_true", help="show 时保留本机绝对路径（默认对外脱敏）"
    )
    p_manual.add_argument("--yes", action="store_true", help="确认写入 brief.md")
    _add_json(p_manual)

    return parser


def _extract_global(argv: list[str]) -> tuple[list[str], str]:
    rest: list[str] = []
    data_dir = ""
    index = 0
    while index < len(argv):
        item = argv[index]
        if item == "--data-dir":
            if index + 1 >= len(argv):
                raise ValueError("缺少 --data-dir 的值。")
            data_dir = argv[index + 1]
            index += 2
            continue
        if item.startswith("--data-dir="):
            data_dir = item.split("=", 1)[1]
            index += 1
            continue
        rest.append(item)
        index += 1
    return rest, data_dir


def _emit_adapter_error(
    command: str, json_mode: bool, code: str, message: str, exit_code: int = EXIT_ERROR
) -> int:
    if json_mode:
        emit_json(error_payload(command or "memory-butler", code, message))
    else:
        print(f"[失败] {message}", file=sys.stderr)
    return exit_code


def _engine_args(
    args: argparse.Namespace, stdin_value: str | None
) -> tuple[list[str] | None, str | None, int]:
    """Return (engine_argv, stdin_text, error_code); engine_argv None = error."""
    command = args.command
    json_flag = ["--json"] if getattr(args, "json", False) else []
    if command == "status":
        return ["status", *json_flag], None, 0
    if command == "snapshot":
        out = ["snapshot", *json_flag]
        if args.session:
            out += ["--session", args.session]
        if args.cwd:
            out += ["--cwd", args.cwd]
        if args.project:
            out += ["--project", args.project]
        if args.include_hidden:
            out += ["--include-hidden"]
        if args.local_paths:
            out += ["--local-paths"]
        return out, None, 0
    if command == "resolve":
        out = ["resolve", "--mode", args.mode, *json_flag]
        if args.session:
            out += ["--session", args.session]
        if args.cwd:
            out += ["--cwd", args.cwd]
        if args.prompt_stdin:
            if args.prompt:
                return None, None, 1
            out += ["--prompt-stdin"]
        elif args.prompt:
            out += ["--prompt", args.prompt]
        return out, stdin_value, 0
    if command == "render-handoff":
        out = [
            "render-handoff",
            "--project",
            args.project,
            "--limit",
            str(args.limit),
            "--source",
            args.source,
            *json_flag,
        ]
        if args.local_paths:
            out.append("--local-paths")
        return out, None, 0
    if command == "search":
        out = [
            "search",
            "--query",
            args.query,
            "--limit",
            str(args.limit),
            *json_flag,
        ]
        if args.project:
            out += ["--project", args.project]
        if args.no_sync:
            out += ["--no-sync"]
        if args.rebuild:
            out += ["--rebuild"]
        if args.readonly:
            out += ["--readonly"]
        if args.quiet:
            out += ["--quiet"]
        if args.local_paths:
            out += ["--local-paths"]
        return out, None, 0
    if command == "verify":
        out = ["verify", "--project", args.project, "--timeout", str(args.timeout)]
        if args.cwd:
            out += ["--cwd", args.cwd]
        if args.session:
            out += ["--session", args.session]
        if args.workspace:
            out += ["--workspace", args.workspace]
        if args.local_paths:
            out += ["--local-paths"]
        out += ["--no-write"] if not args.write else []
        out += json_flag
        return out, None, 0
    if command == "capture":
        out = ["capture", "--session", args.session]
        if args.project:
            out += ["--project", args.project]
        if args.cwd:
            out += ["--cwd", args.cwd]
        if args.transcript:
            out += ["--transcript", args.transcript]
        if args.event:
            out += ["--event", args.event]
        if args.force:
            out += ["--force"]
        out += json_flag
        return out, None, 0
    if command == "manual":
        action = (
            "set"
            if args.set is not None
            else "append"
            if args.append is not None
            else "clear"
            if args.clear
            else "show"
        )
        out = ["manual", "--project", args.project]
        if action == "show":
            out.append("--show")
        elif action == "clear":
            out.append("--clear")
        elif action == "set":
            out.append("--set" if args.use_stdin else f"--set={args.set}")
        else:
            out.append("--append" if args.use_stdin else f"--append={args.append}")
        if action in ("set", "append") and args.use_stdin:
            out.append("--text-stdin")
        if args.redacted:
            out.append("--redacted")
        if args.local_paths:
            out.append("--local-paths")
        out += json_flag
        return out, stdin_value, 0
    return None, None, 1


def main(argv: list[str] | None = None) -> int:
    _reconfigure_streams()
    raw = list(sys.argv[1:] if argv is None else argv)
    json_requested = "--json" in raw
    try:
        rest, data_dir_raw = _extract_global(raw)
    except ValueError as exc:
        return _emit_adapter_error(
            "", json_requested, "invalid_args", str(exc)
        )
    data_dir = normalize_data_dir(data_dir_raw)

    parser = build_parser()
    CliParser.json_errors = json_requested
    CliParser.command_name = next(
        (item for item in rest if not item.startswith("-")), ""
    )
    try:
        args = parser.parse_args(rest)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_ERROR

    if getattr(args, "version", False):
        print(f"memory-butler {plugin_version()}")
        return EXIT_OK
    if not args.command:
        if json_requested:
            return _emit_adapter_error(
                "", True, "invalid_args", "缺少子命令。"
            )
        parser.print_help()
        return EXIT_ERROR

    command = args.command
    json_mode = bool(getattr(args, "json", False))
    stdin_text: str | None = None

    # Adapter-level safety gates and stdin handling.
    if command == "resolve" and args.prompt_stdin:
        if args.prompt:
            return _emit_adapter_error(
                command, json_mode, "invalid_args", "--prompt 与 --prompt-stdin 只能二选一。"
            )
        stdin_text = sys.stdin.read()
    if command == "capture" and not args.yes:
        return _emit_adapter_error(
            command,
            json_mode,
            "confirmation_required",
            "写入操作需要 --yes 确认。",
        )
    if command == "manual":
        action = (
            "set"
            if args.set is not None
            else "append"
            if args.append is not None
            else "clear"
            if args.clear
            else "show"
        )
        if action != "show" and not args.yes:
            return _emit_adapter_error(
                command,
                json_mode,
                "confirmation_required",
                "修改手写备注需要 --yes 确认。",
            )
        if args.use_stdin:
            if action not in ("set", "append"):
                return _emit_adapter_error(
                    command,
                    json_mode,
                    "invalid_args",
                    "--stdin 只能配合 --set 或 --append 使用。",
                )
            explicit = args.set if action == "set" else args.append
            if explicit:
                return _emit_adapter_error(
                    command,
                    json_mode,
                    "invalid_args",
                    "使用 --stdin 时不要再传 --set/--append 的文本。",
                )
            stdin_text = sys.stdin.read()

    engine_argv, pass_stdin, arg_code = _engine_args(args, stdin_text)
    if engine_argv is None:
        message = "参数无效。"
        if command == "resolve" and args.prompt and args.prompt_stdin:
            message = "--prompt 与 --prompt-stdin 只能二选一。"
        return _emit_adapter_error(command, json_mode, "invalid_args", message)
    if arg_code:
        return arg_code

    result = run_engine_raw(
        engine_argv,
        data_dir=data_dir,
        stdin_text=pass_stdin,
        timeout=TIMEOUTS.get(command, 30.0),
    )

    if json_mode:
        if result.data is None:
            if result.kind == "timeout":
                code = "timeout"
            elif result.kind == "engine_missing":
                code = "engine_missing"
            elif result.kind == "spawn_error":
                code = "spawn_error"
            else:
                code = "invalid_json"
            message = (
                result.stderr.strip()
                or result.parse_error
                or result.stdout.strip()
                or "引擎执行失败。"
            )
            return _emit_adapter_error(command, True, code, message)
        sys.stdout.write(
            result.stdout if result.stdout.endswith("\n") else result.stdout + "\n"
        )
        sys.stdout.flush()
        return result.code

    if result.kind in ("timeout", "engine_missing", "spawn_error"):
        message = result.stderr.strip() or "引擎执行失败。"
        return _emit_adapter_error(command, False, result.kind, message)
    if result.stdout:
        sys.stdout.write(result.stdout)
        if not result.stdout.endswith("\n"):
            sys.stdout.write("\n")
    if result.stderr:
        sys.stderr.write(result.stderr)
    return result.code


if __name__ == "__main__":
    raise SystemExit(main())
