#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Memory Butler CLI / MCP 适配器共用的引擎调用与 JSON 工具（仅标准库）。

适配器只通过 scripts/memory_engine.py 的 Core JSON 接口工作，不直接读写
档案文件，数据目录由 MEMORY_BUTLER_DATA_DIR / --data-dir 透传给引擎子进程。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

API_VERSION = 1
SCHEMA_VERSION = 1
SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_ENGINE = SCRIPT_DIR / "memory_engine.py"
DEFAULT_VERSION = "1.1.0"


def engine_path() -> Path:
    override = os.environ.get("MEMORY_BUTLER_ENGINE", "").strip()
    if override:
        return Path(override).expanduser()
    return DEFAULT_ENGINE


def plugin_version() -> str:
    manifest = SCRIPT_DIR.parent / ".claude-plugin" / "plugin.json"
    data = load_json_file(manifest)
    if isinstance(data, dict) and isinstance(data.get("version"), str):
        return data["version"].strip() or DEFAULT_VERSION
    return DEFAULT_VERSION


def load_json_file(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


@dataclass
class CoreResult:
    code: int
    stdout: str
    stderr: str
    data: dict | None
    kind: str = ""
    parse_error: str = ""


def child_env(data_dir: str = "") -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if data_dir:
        env["MEMORY_BUTLER_DATA_DIR"] = data_dir
    return env


def run_engine_raw(
    args: list[str],
    *,
    data_dir: str = "",
    stdin_text: str | None = None,
    timeout: float = 30.0,
) -> CoreResult:
    """Run memory_engine.py as a child process.

    The child never inherits the adapter's stdin (MCP speaks JSON-RPC there);
    pass stdin_text explicitly for --text-stdin / --prompt-stdin commands.
    """
    engine = engine_path()
    if not engine.is_file():
        return CoreResult(
            code=1,
            stdout="",
            stderr=f"找不到记忆引擎：{engine}",
            data=None,
            kind="engine_missing",
        )
    cmd = [sys.executable, "-B", str(engine), *args]
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "env": child_env(data_dir),
        "cwd": str(engine.parent.parent),
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if stdin_text is not None:
        kwargs["input"] = stdin_text
    else:
        kwargs["stdin"] = subprocess.DEVNULL
    try:
        proc = subprocess.run(cmd, **kwargs)
    except subprocess.TimeoutExpired:
        return CoreResult(
            code=1,
            stdout="",
            stderr=f"记忆引擎超时（{timeout:g} 秒）。",
            data=None,
            kind="timeout",
        )
    except OSError as exc:
        return CoreResult(
            code=1,
            stdout="",
            stderr=f"启动记忆引擎失败：{exc}",
            data=None,
            kind="spawn_error",
        )

    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    data = None
    parse_error = ""
    if "--json" in args:
        text = stdout.strip()
        if text:
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    data = parsed
                else:
                    parse_error = "引擎输出不是 JSON 对象。"
            except (ValueError, TypeError) as exc:
                parse_error = f"引擎输出无法解析为 JSON：{exc}"
        else:
            parse_error = "引擎没有返回 JSON。"
    return CoreResult(
        code=proc.returncode,
        stdout=stdout,
        stderr=stderr,
        data=data,
        kind="",
        parse_error=parse_error,
    )


def error_payload(
    command: str,
    error_code: str,
    error: str,
    *,
    skipped: bool = False,
    reason: str = "",
    warnings: list[str] | None = None,
) -> dict:
    payload = {
        "ok": False,
        "api_version": API_VERSION,
        "schema_version": SCHEMA_VERSION,
        "command": command,
        "error": error,
        "error_code": error_code,
        "skipped": bool(skipped),
    }
    if reason:
        payload["reason"] = reason
    payload["warnings"] = list(warnings or [])
    return payload


def emit_json(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def normalize_data_dir(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return str(Path(text).expanduser().resolve())
