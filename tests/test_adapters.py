#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""1.1.0 适配器测试：CLI（memory_cli.py）与 MCP stdio（memory_mcp.py）。"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
CLI = SCRIPTS / "memory_cli.py"
MCP = SCRIPTS / "memory_mcp.py"
sys.path.insert(0, str(SCRIPTS))

import memory_mcp  # noqa: E402
from memory_adapter import error_payload, plugin_version  # noqa: E402


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def make_project(
    data: Path,
    name: str,
    *,
    workspace: str = "",
    aliases: list[str] | None = None,
    session_ids: list[str] | None = None,
    private: bool = False,
    archived: bool = False,
    updated_at: str = "2026-12-11T11:00:00Z",
) -> Path:
    project = data / "projects" / name
    groups = (
        [{"id": f"g-{name}", "name": name, "workspace": workspace}]
        if workspace
        else []
    )
    write_json(
        project / "project.json",
        {
            "version": 2,
            "name": name,
            "aliases": aliases or [],
            "private": private,
            "archived": archived,
            "groups": groups,
            "session_ids": session_ids or [],
            "updated_at": updated_at,
        },
    )
    write_json(
        project / "state.json",
        {
            "version": 2,
            "project": name,
            "updated_at": updated_at,
            "aliases": [],
            "groups": groups,
            "goal": f"{name} 的目标",
            "current_work": "当前进展",
            "pending_text": "",
            "pending_stale": False,
            "next_step": "",
            "problems": "",
            "concepts": "",
            "errors": "",
            "todos": [],
            "todo_items": [],
            "decisions": [],
            "decision_candidates": [],
            "files": [],
            "sessions": [],
        },
    )
    return project


def write_transcript(path: Path, workspace: str, text: str = "捕获一句话") -> Path:
    lines = [
        json.dumps(
            {"type": "custom-title", "customTitle": "适配器测试会话"},
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "type": "user",
                "origin": {"kind": "human"},
                "timestamp": "2026-12-15T10:00:00+08:00",
                "cwd": workspace,
                "message": {"content": text},
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "type": "assistant",
                "timestamp": "2026-12-15T10:01:00+08:00",
                "message": {"content": "收到。"},
            },
            ensure_ascii=False,
        ),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class AdapterFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self.data.mkdir()
        self.workspace = self.root / "work" / "测试项目"
        self.workspace.mkdir(parents=True)
        self.project = make_project(
            self.data,
            "测试项目",
            workspace=str(self.workspace),
            aliases=["测试"],
            session_ids=["sid-a"],
        )
        (self.project / "brief.md").write_text(
            "# 测试项目\n\n"
            "<!-- MANUAL:BEGIN -->\n"
            "原始手写 api_key=abcdefgh12345678\n"
            "<!-- MANUAL:END -->\n\n"
            "<!-- AUTO:BEGIN -->\n独特搜索词 quokka-77\n<!-- AUTO:END -->\n",
            encoding="utf-8",
        )
        (self.project / "handoff.md").write_text(
            "# 测试项目 · 接续卡片\n\n紧凑交接：适配器测试。\n", encoding="utf-8"
        )
        make_project(
            self.data,
            "私密项目",
            workspace=str(self.root / "work" / "私密"),
            session_ids=["sid-secret"],
            private=True,
        )
        self.private_workspace = self.root / "work" / "私密"
        self.private_workspace.mkdir(parents=True)
        self.transcript = write_transcript(
            self.root / "sid-cap.jsonl", str(self.workspace)
        )

    def tearDown(self):
        self.tmp.cleanup()

    def base_env(self, extra: dict | None = None) -> dict[str, str]:
        env = os.environ.copy()
        env.pop("MEMORY_BUTLER_MCP_WRITE", None)
        env.pop("MEMORY_BUTLER_DATA_DIR", None)
        env.update(
            {
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
                "MEMORY_BUTLER_ENGINE": str(SCRIPTS / "memory_engine.py"),
            }
        )
        if extra:
            env.update(extra)
        return env

    def run_cli(self, args: list[str], stdin_text: str | None = None, env=None):
        return subprocess.run(
            [sys.executable, "-B", str(CLI), *args],
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env or self.base_env(),
            cwd=str(ROOT),
            timeout=90,
        )

    def cli_json(self, args: list[str], stdin_text: str | None = None, expect: int = 0):
        proc = self.run_cli(args, stdin_text)
        self.assertEqual(proc.returncode, expect, proc.stdout + "\n" + proc.stderr)
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, proc.stdout)
        payload = json.loads(proc.stdout)
        self.assertIn("api_version", payload)
        return payload


class CliAdapterTest(AdapterFixture):
    def test_version_status_and_data_dir_forms(self):
        proc = self.run_cli(["--version"])
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), f"memory-butler {plugin_version()}")

        payload = self.cli_json(
            ["status", "--json", "--data-dir", str(self.data)]
        )
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "status")
        self.assertEqual(payload["counts"]["projects"], 2)
        self.assertEqual(payload["counts"]["visible"], 1)
        self.assertEqual(payload["counts"]["private"], 1)
        self.assertNotIn(str(self.data), proc.stdout)

        # --data-dir also works before the subcommand.
        before = self.cli_json(
            ["--data-dir", str(self.data), "status", "--json"]
        )
        self.assertEqual(before["counts"], payload["counts"])

        # Default text mode passes the engine's Chinese summary through.
        text = self.run_cli(["status", "--data-dir", str(self.data)])
        self.assertEqual(text.returncode, 0)
        self.assertIn("项目", text.stdout)
        self.assertNotIn('"api_version"', text.stdout)

    def test_read_commands(self):
        snapshot = self.cli_json(
            [
                "snapshot",
                "--json",
                "--project",
                "测试项目",
                "--data-dir",
                str(self.data),
            ]
        )
        self.assertEqual(snapshot["status"], "ready")
        self.assertEqual(snapshot["project"]["state"]["goal"], "测试项目 的目标")
        self.assertNotIn(str(self.data), json.dumps(snapshot, ensure_ascii=False))

        resolved = self.cli_json(
            [
                "resolve",
                "--json",
                "--cwd",
                str(self.workspace),
                "--data-dir",
                str(self.data),
            ]
        )
        self.assertEqual(resolved["match"]["project"], "测试项目")
        self.assertEqual(resolved["match"]["kind"], "cwd")

        prompt = self.cli_json(
            [
                "resolve",
                "--json",
                "--session",
                "sid-none",
                "--prompt-stdin",
                "--data-dir",
                str(self.data),
            ],
            stdin_text="继续测试项目看看",
        )
        self.assertEqual(prompt["prompt"]["kind"], "unique")
        self.assertEqual(prompt["prompt"]["hits"][0]["project"], "测试项目")

        handoff = self.cli_json(
            [
                "render-handoff",
                "--json",
                "--project",
                "测试项目",
                "--limit",
                "100",
                "--data-dir",
                str(self.data),
            ]
        )
        self.assertEqual(handoff["source"], "handoff")
        self.assertIn("适配器测试", handoff["body"])

    def test_search_readonly_never_writes_and_default_sync_builds(self):
        db = self.data / "memory.db"
        self.assertFalse(db.is_file())
        first = self.cli_json(
            [
                "search",
                "--query",
                "独特搜索词",
                "--json",
                "--readonly",
                "--data-dir",
                str(self.data),
            ]
        )
        self.assertTrue(first["ok"])
        self.assertEqual(first["hits"], [])
        self.assertTrue(any("只读模式" in item for item in first["warnings"]))
        self.assertFalse(db.is_file())

        built = self.cli_json(
            [
                "search",
                "--query",
                "独特搜索词",
                "--json",
                "--data-dir",
                str(self.data),
            ]
        )
        self.assertTrue(built["ok"])
        self.assertTrue(built["hits"])
        self.assertTrue(db.is_file())
        before = db.read_bytes()
        mtime = db.stat().st_mtime_ns

        cached = self.cli_json(
            [
                "search",
                "--query",
                "独特搜索词",
                "--json",
                "--readonly",
                "--data-dir",
                str(self.data),
            ]
        )
        self.assertTrue(cached["hits"])
        self.assertEqual(db.read_bytes(), before)
        self.assertEqual(db.stat().st_mtime_ns, mtime)
        self.assertFalse((self.data / "memory.db-wal").exists())

        conflict = self.cli_json(
            [
                "search",
                "--query",
                "词",
                "--json",
                "--readonly",
                "--rebuild",
                "--data-dir",
                str(self.data),
            ],
            expect=1,
        )
        self.assertFalse(conflict["ok"])
        self.assertEqual(conflict["error_code"], "invalid_args")

    def test_verify_defaults_to_no_write(self):
        state_path = self.project / "state.json"
        before = state_path.read_bytes()
        payload = self.cli_json(
            [
                "verify",
                "--project",
                "测试项目",
                "--cwd",
                str(self.workspace),
                "--json",
                "--data-dir",
                str(self.data),
            ]
        )
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "verify")
        self.assertEqual(state_path.read_bytes(), before)
        verification = payload.get("verification") or {}
        self.assertTrue(verification.get("workspaces"))
        for ws in verification.get("workspaces") or []:
            self.assertFalse(Path(ws.get("path", "")).is_absolute(), ws)
        for key in verification.get("file_baseline") or {}:
            self.assertFalse(Path(key).is_absolute(), key)
        raw = self.cli_json(
            [
                "verify",
                "--project",
                "测试项目",
                "--cwd",
                str(self.workspace),
                "--json",
                "--local-paths",
                "--data-dir",
                str(self.data),
            ]
        )
        self.assertTrue(raw["ok"])
        self.assertTrue(
            any(
                Path(ws.get("path", "")).is_absolute()
                for ws in (raw.get("verification") or {}).get("workspaces") or []
            )
        )

    def test_capture_requires_yes_and_reports_unchanged(self):
        refused = self.cli_json(
            [
                "capture",
                "--session",
                "sid-cap",
                "--project",
                "测试项目",
                "--transcript",
                str(self.transcript),
                "--json",
                "--data-dir",
                str(self.data),
            ],
            expect=1,
        )
        self.assertFalse(refused["ok"])
        self.assertEqual(refused["error_code"], "confirmation_required")
        self.assertFalse((self.project / "sessions" / "sid-cap.json").exists())

        text_refused = self.run_cli(
            [
                "capture",
                "--session",
                "sid-cap",
                "--project",
                "测试项目",
                "--transcript",
                str(self.transcript),
                "--data-dir",
                str(self.data),
            ]
        )
        self.assertEqual(text_refused.returncode, 1)
        self.assertEqual(text_refused.stdout, "")
        self.assertIn("--yes", text_refused.stderr)

        captured = self.cli_json(
            [
                "capture",
                "--session",
                "sid-cap",
                "--project",
                "测试项目",
                "--transcript",
                str(self.transcript),
                "--yes",
                "--json",
                "--data-dir",
                str(self.data),
            ]
        )
        self.assertTrue(captured["ok"])
        self.assertEqual(captured["status"], "captured")
        self.assertEqual(captured["project"], "测试项目")
        self.assertTrue((self.project / "sessions" / "sid-cap.json").is_file())

        unchanged = self.cli_json(
            [
                "capture",
                "--session",
                "sid-cap",
                "--project",
                "测试项目",
                "--transcript",
                str(self.transcript),
                "--yes",
                "--json",
                "--data-dir",
                str(self.data),
            ],
            expect=2,
        )
        self.assertTrue(unchanged["skipped"])
        self.assertEqual(unchanged["reason"], "unchanged")

    def test_manual_show_redaction_stdin_writes_and_errors(self):
        shown = self.cli_json(
            [
                "manual",
                "--project",
                "测试项目",
                "--show",
                "--json",
                "--data-dir",
                str(self.data),
            ]
        )
        self.assertTrue(shown["ok"])
        self.assertIn("abcdefgh12345678", shown["manual"])
        self.assertFalse(shown["redacted"])

        redacted = self.cli_json(
            [
                "manual",
                "--project",
                "测试项目",
                "--show",
                "--redacted",
                "--json",
                "--data-dir",
                str(self.data),
            ]
        )
        self.assertTrue(redacted["redacted"])
        self.assertNotIn("abcdefgh12345678", redacted["manual"])
        self.assertIn("[REDACTED]", redacted["manual"])

        refused = self.cli_json(
            [
                "manual",
                "--project",
                "测试项目",
                "--append=新内容",
                "--json",
                "--data-dir",
                str(self.data),
            ],
            expect=1,
        )
        self.assertEqual(refused["error_code"], "confirmation_required")

        appended = self.cli_json(
            [
                "manual",
                "--project",
                "测试项目",
                "--append",
                "--stdin",
                "--yes",
                "--json",
                "--data-dir",
                str(self.data),
            ],
            stdin_text="追加的一行",
        )
        self.assertTrue(appended["changed"])
        self.assertIn("追加的一行", appended["manual"])
        self.assertIn(
            "追加的一行",
            (self.project / "brief.md").read_text(encoding="utf-8"),
        )

        same = self.cli_json(
            [
                "manual",
                "--project",
                "测试项目",
                "--set",
                "--stdin",
                "--yes",
                "--json",
                "--data-dir",
                str(self.data),
            ],
            stdin_text=appended["manual"],
            expect=2,
        )
        self.assertTrue(same["skipped"])
        self.assertEqual(same["reason"], "unchanged")

        long_text = "长" * 12000
        long_result = self.cli_json(
            [
                "manual",
                "--project",
                "测试项目",
                "--set",
                "--stdin",
                "--yes",
                "--json",
                "--data-dir",
                str(self.data),
            ],
            stdin_text=long_text,
        )
        self.assertEqual(len(long_result["manual"]), 12000)

        cleared = self.cli_json(
            [
                "manual",
                "--project",
                "测试项目",
                "--clear",
                "--yes",
                "--json",
                "--data-dir",
                str(self.data),
            ]
        )
        self.assertTrue(cleared["is_default"])

        missing = self.cli_json(
            [
                "manual",
                "--project",
                "不存在",
                "--show",
                "--json",
                "--data-dir",
                str(self.data),
            ],
            expect=1,
        )
        self.assertEqual(missing["error_code"], "not_found")

    def test_cli_json_errors_for_bad_arguments_and_missing_engine(self):
        bad = self.cli_json(
            ["status", "--json", "--bogus", "--data-dir", str(self.data)],
            expect=1,
        )
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["error_code"], "invalid_args")

        missing_arg = self.cli_json(
            ["render-handoff", "--json", "--data-dir", str(self.data)],
            expect=1,
        )
        self.assertEqual(missing_arg["error_code"], "invalid_args")

        no_command = self.cli_json(["--json"], expect=1)
        self.assertEqual(no_command["error_code"], "invalid_args")

        env = self.base_env({"MEMORY_BUTLER_ENGINE": str(self.root / "missing.py")})
        proc = self.run_cli(["status", "--json"], env=env)
        self.assertEqual(proc.returncode, 1)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["error_code"], "engine_missing")


class McpSession:
    def __init__(self, env: dict[str, str]):
        self.proc = subprocess.Popen(
            [sys.executable, "-B", str(MCP)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
            cwd=str(ROOT),
        )
        self.lines: queue.Queue[str] = queue.Queue()
        self.stdout_lines: list[str] = []
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self.lines.put(line)

    def send(self, message) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def recv(self, timeout: float = 20.0) -> dict:
        line = self.lines.get(timeout=timeout)
        self.stdout_lines.append(line)
        return json.loads(line)

    def request(self, request_id, method: str, params=None) -> dict:
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        response = self.recv()
        self.assert_id = response.get("id")
        return response

    def notify(self, method: str, params=None) -> None:
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)

    def call(self, request_id, name: str, arguments: dict | None = None) -> dict:
        params = {"name": name}
        if arguments is not None:
            params["arguments"] = arguments
        response = self.request(request_id, "tools/call", params)
        self._assert_no_rpc_error(response)
        result = response["result"]
        return result

    def close(self) -> tuple[int, str]:
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        code = self.proc.wait(timeout=20)
        self.reader.join(timeout=5)
        stderr = self.proc.stderr.read() if self.proc.stderr else ""
        for stream in (self.proc.stdout, self.proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass
        return code, stderr

    @staticmethod
    def _assert_no_rpc_error(response: dict) -> None:
        if "error" in response:
            raise AssertionError(f"unexpected RPC error: {response}")


def tool_payload(result: dict) -> dict:
    text = result["content"][0]["text"]
    return json.loads(text)


class McpServerTest(AdapterFixture):
    def env(self, extra: dict | None = None) -> dict[str, str]:
        merged = {"MEMORY_BUTLER_DATA_DIR": str(self.data)}
        if extra:
            merged.update(extra)
        return self.base_env(merged)

    def open_session(self, extra: dict | None = None) -> McpSession:
        session = McpSession(self.env(extra))
        self.addCleanup(lambda: session.close() if session.proc.poll() is None else None)
        return session

    def initialize(self, session: McpSession, version: str = "2025-11-25") -> dict:
        response = session.request(
            1,
            "initialize",
            {
                "protocolVersion": version,
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        )
        self.assertNotIn("error", response)
        session.notify("notifications/initialized")
        return response

    def test_initialize_protocol_ping_and_discover(self):
        session = self.open_session()
        init = self.initialize(session)
        result = init["result"]
        self.assertEqual(result["protocolVersion"], "2025-11-25")
        self.assertEqual(result["serverInfo"]["name"], "memory-butler")
        self.assertEqual(result["serverInfo"]["version"], plugin_version())
        self.assertIn("tools", result["capabilities"])
        self.assertIn("instructions", result)

        # Version negotiation echoes a supported legacy version.
        again = session.request(
            2,
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        )
        self.assertEqual(again["result"]["protocolVersion"], "2025-06-18")
        unknown = session.request(
            3,
            "initialize",
            {
                "protocolVersion": "1999-01-01",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        )
        self.assertEqual(unknown["result"]["protocolVersion"], "2025-11-25")

        # The initialized notification produced no response; ping is next.
        pong = session.request(4, "ping")
        self.assertEqual(pong["id"], 4)
        self.assertEqual(pong["result"], {})

        discover = session.request(5, "server/discover", {})
        self.assertEqual(discover["error"]["code"], -32601)
        unknown_method = session.request(6, "does/not/exist", {})
        self.assertEqual(unknown_method["error"]["code"], -32601)

        code, stderr = session.close()
        self.assertEqual(code, 0)
        self.assertEqual(stderr.strip(), "")

    def test_tools_list_readonly_by_default(self):
        session = self.open_session()
        self.initialize(session)
        response = session.request(2, "tools/list", {})
        tools = response["result"]["tools"]
        names = {tool["name"] for tool in tools}
        self.assertEqual(
            names,
            {
                "memory_status",
                "memory_snapshot",
                "memory_resolve",
                "memory_search",
                "memory_render_handoff",
                "memory_manual_show",
                "memory_verify",
            },
        )
        for tool in tools:
            self.assertIn("title", tool)
            self.assertIn("description", tool)
            self.assertEqual(tool["inputSchema"]["type"], "object")
            annotations = tool["annotations"]
            self.assertTrue(annotations["readOnlyHint"])
            self.assertFalse(annotations["destructiveHint"])
            self.assertFalse(annotations["openWorldHint"])

        # Write tools are not even listed unless explicitly enabled.
        self.assertNotIn("memory_manual_write", names)
        self.assertNotIn("memory_capture", names)

    def test_readonly_tool_calls(self):
        session = self.open_session()
        self.initialize(session)

        status = session.call(2, "memory_status", {})
        self.assertFalse(status["isError"])
        status_payload = tool_payload(status)
        self.assertTrue(status_payload["ok"])
        self.assertEqual(status_payload["command"], "status")

        snapshot = session.call(3, "memory_snapshot", {"project": "测试项目"})
        snapshot_payload = tool_payload(snapshot)
        self.assertEqual(snapshot_payload["status"], "ready")
        self.assertEqual(snapshot_payload["project"]["name"], "测试项目")
        self.assertNotIn(str(self.data), json.dumps(snapshot_payload))

        resolved = session.call(
            4, "memory_resolve", {"cwd": str(self.workspace)}
        )
        self.assertEqual(tool_payload(resolved)["match"]["project"], "测试项目")

        by_prompt = session.call(
            5, "memory_resolve", {"prompt": "继续测试项目看看"}
        )
        prompt_payload = tool_payload(by_prompt)
        self.assertEqual(prompt_payload["prompt"]["kind"], "unique")
        self.assertEqual(
            prompt_payload["prompt"]["hits"][0]["project"], "测试项目"
        )

        empty_resolve = session.call(6, "memory_resolve", {})
        self.assertTrue(empty_resolve["isError"])
        self.assertEqual(tool_payload(empty_resolve)["error_code"], "invalid_args")

        handoff = session.call(
            7, "memory_render_handoff", {"project": "测试项目", "limit": 50}
        )
        handoff_payload = tool_payload(handoff)
        self.assertEqual(handoff_payload["source"], "handoff")
        self.assertLessEqual(len(handoff_payload["body"]), 51)

        shown = session.call(8, "memory_manual_show", {"project": "测试项目"})
        shown_payload = tool_payload(shown)
        self.assertTrue(shown_payload["redacted"])
        self.assertNotIn("abcdefgh12345678", shown_payload["manual"])
        self.assertIn("[REDACTED]", shown_payload["manual"])

        raw = session.call(
            9, "memory_manual_show", {"project": "测试项目", "redacted": False}
        )
        raw_payload = tool_payload(raw)
        self.assertFalse(raw_payload["redacted"])
        self.assertIn("abcdefgh12345678", raw_payload["manual"])

        verified = session.call(
            10,
            "memory_verify",
            {"project": "测试项目", "cwd": str(self.workspace)},
        )
        self.assertFalse(verified["isError"])
        verify_payload = tool_payload(verified)
        self.assertTrue(verify_payload["ok"])
        verification = verify_payload.get("verification") or {}
        for forbidden in (
            "workspaces",
            "files_checked",
            "files_missing",
            "files_changed",
            "file_baseline",
        ):
            self.assertNotIn(forbidden, verification)
        self.assertNotIn(str(self.workspace), json.dumps(verify_payload))

    def test_search_tool_is_strictly_readonly_and_uses_existing_index(self):
        session = self.open_session()
        self.initialize(session)
        db = self.data / "memory.db"
        self.assertFalse(db.is_file())
        first = session.call(2, "memory_search", {"query": "独特搜索词"})
        payload = tool_payload(first)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["hits"], [])
        self.assertTrue(any("只读模式" in item for item in payload["warnings"]))
        self.assertFalse(db.is_file())

        # Build the index through the normal CLI, then search read-only.
        built = self.run_cli(
            ["search", "--query", "独特搜索词", "--json", "--data-dir", str(self.data)]
        )
        self.assertEqual(built.returncode, 0, built.stderr)
        before = db.read_bytes()
        second = session.call(3, "memory_search", {"query": "独特搜索词"})
        second_payload = tool_payload(second)
        self.assertTrue(second_payload["hits"])
        self.assertEqual(db.read_bytes(), before)

        missing_query = session.request(
            4,
            "tools/call",
            {"name": "memory_search", "arguments": {"query": 123}},
        )
        self.assertEqual(missing_query["error"]["code"], -32602)

    def test_protocol_errors_and_bad_input(self):
        session = self.open_session()
        self.initialize(session)
        unknown_tool = session.request(
            2, "tools/call", {"name": "memory_nope", "arguments": {}}
        )
        self.assertEqual(unknown_tool["error"]["code"], -32602)

        missing_arg = session.request(
            3, "tools/call", {"name": "memory_render_handoff", "arguments": {}}
        )
        self.assertEqual(missing_arg["error"]["code"], -32602)

        extra_arg = session.request(
            4,
            "tools/call",
            {"name": "memory_status", "arguments": {"unexpected": True}},
        )
        self.assertEqual(extra_arg["error"]["code"], -32602)

        disabled_write = session.request(
            5,
            "tools/call",
            {
                "name": "memory_manual_write",
                "arguments": {"project": "测试项目", "action": "append", "confirm": True},
            },
        )
        self.assertEqual(disabled_write["error"]["code"], -32602)

        assert session.proc.stdin is not None
        session.proc.stdin.write("{broken json\n")
        session.proc.stdin.flush()
        parse_error = session.recv()
        self.assertEqual(parse_error["error"]["code"], -32700)
        self.assertIsNone(parse_error["id"])

        pong = session.request(6, "ping")
        self.assertEqual(pong["result"], {})

    def test_write_tools_require_env_and_confirm(self):
        session = self.open_session({"MEMORY_BUTLER_MCP_WRITE": "1"})
        self.initialize(session)
        response = session.request(2, "tools/list", {})
        tools = {tool["name"]: tool for tool in response["result"]["tools"]}
        self.assertIn("memory_manual_write", tools)
        self.assertIn("memory_capture", tools)
        self.assertFalse(tools["memory_manual_write"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["memory_manual_write"]["annotations"]["destructiveHint"])
        self.assertFalse(tools["memory_capture"]["annotations"]["readOnlyHint"])

        brief_path = self.project / "brief.md"
        before = brief_path.read_bytes()
        refused = session.call(
            3,
            "memory_manual_write",
            {"project": "测试项目", "action": "append", "text": "MCP 追加", "confirm": False},
        )
        self.assertTrue(refused["isError"])
        self.assertEqual(tool_payload(refused)["error_code"], "confirmation_required")
        self.assertEqual(brief_path.read_bytes(), before)

        missing_text = session.call(
            4,
            "memory_manual_write",
            {"project": "测试项目", "action": "append", "confirm": True},
        )
        self.assertTrue(missing_text["isError"])
        self.assertEqual(tool_payload(missing_text)["error_code"], "invalid_args")

        written = session.call(
            5,
            "memory_manual_write",
            {
                "project": "测试项目",
                "action": "append",
                "text": "MCP 追加内容",
                "confirm": True,
            },
        )
        self.assertFalse(written["isError"])
        written_payload = tool_payload(written)
        self.assertTrue(written_payload["changed"])
        self.assertIn("MCP 追加内容", written_payload["manual"])
        self.assertIn("MCP 追加内容", brief_path.read_text(encoding="utf-8"))

        clear_with_text = session.call(
            6,
            "memory_manual_write",
            {"project": "测试项目", "action": "clear", "text": "x", "confirm": True},
        )
        self.assertTrue(clear_with_text["isError"])
        self.assertEqual(tool_payload(clear_with_text)["error_code"], "invalid_args")

        capture_refused = session.call(
            7,
            "memory_capture",
            {
                "session_id": "sid-cap",
                "project": "测试项目",
                "transcript": str(self.transcript),
                "confirm": False,
            },
        )
        self.assertTrue(capture_refused["isError"])
        self.assertEqual(tool_payload(capture_refused)["error_code"], "confirmation_required")

        captured = session.call(
            8,
            "memory_capture",
            {
                "session_id": "sid-cap",
                "project": "测试项目",
                "transcript": str(self.transcript),
                "confirm": True,
            },
        )
        self.assertFalse(captured["isError"])
        capture_payload = tool_payload(captured)
        self.assertTrue(capture_payload["ok"])
        self.assertEqual(capture_payload["status"], "captured")
        self.assertTrue((self.project / "sessions" / "sid-cap.json").is_file())

        unchanged = session.call(
            9,
            "memory_capture",
            {
                "session_id": "sid-cap",
                "project": "测试项目",
                "transcript": str(self.transcript),
                "confirm": True,
            },
        )
        self.assertFalse(unchanged["isError"])
        unchanged_payload = tool_payload(unchanged)
        self.assertTrue(unchanged_payload["skipped"])
        self.assertEqual(unchanged_payload["reason"], "unchanged")

    def test_snapshot_tool_sanitizes_local_paths(self):
        state_path = self.project / "state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["goal"] = f"修改 {self.workspace}/src/main.py 里的逻辑"
        state["files"] = [
            {
                "path": str(self.workspace / "src" / "main.py"),
                "edits": 1,
                "sessions": 1,
            },
            {
                "path": str(self.root / "other" / "outside.py"),
                "edits": 1,
                "sessions": 1,
            },
            {"path": "src/relative.py", "edits": 1, "sessions": 1},
        ]
        write_json(state_path, state)
        session = self.open_session()
        self.initialize(session)
        result = session.call(2, "memory_snapshot", {"project": "测试项目"})
        self.assertFalse(result["isError"])
        payload = tool_payload(result)
        project_state = payload["project"]["state"]
        self.assertEqual(
            [item["path"] for item in project_state["files"]],
            ["src/main.py", "<外部>/outside.py", "src/relative.py"],
        )
        self.assertIn("src/main.py", project_state["goal"])
        text = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn(str(self.workspace), text)
        self.assertNotIn(str(self.root), text)

    def test_manual_show_tool_sanitizes_paths_and_uses_privacy_config(self):
        brief = self.project / "brief.md"
        manual_text = (
            f"张三 13800138000 ORD-123456 看 {self.workspace / 'src' / 'main.py'}"
            f" 和 {self.root / 'outside' / 'note.md'}"
        )
        brief.write_text(
            "# 测试项目\n\n<!-- MANUAL:BEGIN -->\n"
            + manual_text
            + "\n<!-- MANUAL:END -->\n",
            encoding="utf-8",
        )
        write_json(
            self.data / "config.json",
            {
                "version": 2,
                "privacy": {
                    "level": "personal",
                    "literals": ["张三"],
                    "patterns": [
                        {"pattern": r"ORD-\d+", "replacement": "[订单]"}
                    ],
                },
            },
        )
        session = self.open_session()
        self.initialize(session)
        result = session.call(2, "memory_manual_show", {"project": "测试项目"})
        self.assertFalse(result["isError"])
        payload = tool_payload(result)
        shown = payload["manual"]
        self.assertNotIn("张三", shown)
        self.assertNotIn("13800138000", shown)
        self.assertNotIn("ORD-123456", shown)
        self.assertIn("[订单]", shown)
        self.assertIn("src/main.py", shown)
        self.assertIn("<外部>/note.md", shown)
        text = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn(str(self.workspace), text)
        self.assertNotIn(str(self.root), text)

        raw = session.call(
            3, "memory_manual_show", {"project": "测试项目", "redacted": False}
        )
        self.assertFalse(raw["isError"])
        raw_text = json.dumps(tool_payload(raw), ensure_ascii=False)
        self.assertIn("张三", raw_text)
        self.assertNotIn(str(self.workspace), raw_text)
        self.assertIn("<外部>/note.md", raw_text)


    def test_module_helpers(self):
        payload = {
            "ok": True,
            "verification": {
                "schema": 1,
                "status": "verified",
                "label": "已验证",
                "checked_at": "x",
                "summary": "ok",
                "reasons": [],
                "git_dirty": True,
                "head_changed": True,
                "workspaces": [{"workspace": "D:/work/secret"}],
                "file_baseline": {"D:/work/secret/a": "hash"},
            },
        }
        cleaned = memory_mcp.sanitize_verify_payload(payload)
        self.assertNotIn("workspaces", cleaned["verification"])
        self.assertNotIn("file_baseline", cleaned["verification"])
        self.assertEqual(cleaned["verification"]["status"], "verified")
        self.assertTrue(cleaned["verification"]["git_dirty"])
        self.assertTrue(cleaned["verification"]["head_changed"])

        schema = memory_mcp.ALL_TOOLS[0]["inputSchema"]
        self.assertEqual(
            memory_mcp.validate_schema(schema, {"bad": 1}), "未知参数：bad"
        )
        self.assertTrue(
            memory_mcp.validate_schema(
                memory_mcp.ALL_TOOLS[3]["inputSchema"], {}
            ).startswith("缺少必填参数")
        )
        self.assertEqual(
            error_payload("x", "bad", "msg")["error_code"], "bad"
        )


if __name__ == "__main__":
    unittest.main()
