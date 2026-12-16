#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""1.0.0 Core 接口契约测试：resolve / snapshot / status / render-handoff / capture / manual。"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ENGINE = Path(__file__).resolve().parents[1] / "scripts" / "memory_engine.py"
spec = importlib.util.spec_from_file_location("memory_engine", ENGINE)
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def run_main(args: list[str], stdin_text: str | None = None):
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        if stdin_text is not None:
            with mock.patch.object(engine.sys, "stdin", io.StringIO(stdin_text)):
                code = engine.main(args)
        else:
            code = engine.main(args)
    return code, out.getvalue(), err.getvalue()


def run_main_exit(args: list[str]):
    out = io.StringIO()
    err = io.StringIO()
    code = None
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            engine.main(args)
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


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
    state_extra: dict | None = None,
    doc_extra: dict | None = None,
) -> Path:
    project = data / "projects" / name
    groups = (
        [{"id": f"g-{name}", "name": name, "workspace": workspace}]
        if workspace
        else []
    )
    doc = {
        "version": 2,
        "name": name,
        "aliases": aliases or [],
        "private": private,
        "groups": groups,
        "session_ids": session_ids or [],
        "updated_at": updated_at,
    }
    if archived:
        doc["archived"] = True
    if doc_extra:
        doc.update(doc_extra)
    write_json(project / "project.json", doc)
    state = {
        "version": 2,
        "project": name,
        "updated_at": updated_at,
        "aliases": [],
        "groups": groups,
        "goal": f"{name} 的目标",
        "current_work": "",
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
    }
    if state_extra:
        state.update(state_extra)
    write_json(project / "state.json", state)
    return project


def write_transcript(path: Path, workspace: Path, text: str = "测试内容") -> Path:
    lines = [
        json.dumps(
            {"type": "custom-title", "customTitle": "测试会话"}, ensure_ascii=False
        ),
        json.dumps(
            {
                "type": "user",
                "origin": {"kind": "human"},
                "timestamp": "2026-12-12T10:00:00+08:00",
                "cwd": str(workspace),
                "message": {"content": text},
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "type": "assistant",
                "timestamp": "2026-12-12T10:01:00+08:00",
                "message": {"content": "收到。"},
            },
            ensure_ascii=False,
        ),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def snapshot_tree(root: Path) -> dict[str, bytes]:
    if not root.exists():
        return {}
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class PromptMatchCoreTest(unittest.TestCase):
    ENTRIES = [
        {"name": "Demo-System", "keywords": ["demo-system"]},
        {"name": "Demo-System-Research", "keywords": ["demo-system-research"]},
        {"name": "AI", "keywords": ["ai"]},
        {"name": "示例项目助手", "keywords": ["示例项目助手", "示例"]},
    ]

    def test_matches_like_the_plugin_rules(self):
        research = engine.match_prompt_projects(
            self.ENTRIES, "看看 Demo-System-Research 的进度"
        )
        self.assertEqual(research["kind"], "unique")
        self.assertEqual(research["hits"][0]["name"], "Demo-System-Research")
        self.assertEqual(research["hits"][0]["tier"], "exact")

        short = engine.match_prompt_projects(self.ENTRIES, "Demo-System 的进度")
        self.assertEqual(short["kind"], "unique")
        self.assertEqual(short["hits"][0]["name"], "Demo-System")

        self.assertEqual(
            engine.match_prompt_projects(self.ENTRIES, "please explain this")["kind"],
            "none",
        )
        ai = engine.match_prompt_projects(self.ENTRIES, "AI 项目怎么跑")
        self.assertEqual(ai["kind"], "unique")
        self.assertEqual(ai["hits"][0]["name"], "AI")
        self.assertEqual(ai["hits"][0]["tier"], "fuzzy")

        prefix = engine.match_prompt_projects(self.ENTRIES, "继续示例项目")
        self.assertEqual(prefix["kind"], "unique")
        self.assertEqual(prefix["hits"][0]["name"], "示例项目助手")
        self.assertEqual(prefix["hits"][0]["tier"], "fuzzy")
        self.assertEqual(prefix["hits"][0]["matched"], "示例项")

        # Two-character Han aliases stay out of prompt matching.
        self.assertEqual(
            engine.match_prompt_projects(self.ENTRIES, "继续示例看看")["kind"], "none"
        )

    def test_ambiguous_and_word_boundaries(self):
        entries = self.ENTRIES[:2]
        both = engine.match_prompt_projects(
            entries, "对比 Demo-System 和 Demo-System-Research"
        )
        self.assertEqual(both["kind"], "ambiguous")
        self.assertEqual(
            sorted(hit["name"] for hit in both["hits"]),
            ["Demo-System", "Demo-System-Research"],
        )
        only_short = entries[:1]
        self.assertEqual(
            engine.match_prompt_projects(
                only_short, "Demo-System-Research 的进度"
            )["kind"],
            "none",
        )
        hyphen_ok = engine.match_prompt_projects(entries[:1], "AI-项目")
        self.assertEqual(hyphen_ok["kind"], "none")

    def test_blank_prompt_is_none(self):
        self.assertEqual(
            engine.match_prompt_projects(self.ENTRIES, "  \n\t "), {"kind": "none", "hits": []}
        )


class CoreApiBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self.data.mkdir(parents=True)
        self._old_data = engine.DATA_DIR
        self._old_projects = engine.CLAUDE_PROJECTS
        engine.DATA_DIR = self.data
        engine.CLAUDE_PROJECTS = self.root / "claude-projects"
        self.ws = self.root / "work"
        self.alpha = self.ws / "alpha"
        self.beta = self.ws / "beta"
        self.secret = self.ws / "secret"
        self.old = self.ws / "old"
        for directory in (self.alpha, self.beta, self.secret, self.old):
            directory.mkdir(parents=True)
        self.project_a = make_project(
            self.data,
            "甲项目",
            workspace=str(self.alpha),
            aliases=["甲"],
            session_ids=["sid-a"],
            updated_at="2026-12-11T11:00:00Z",
        )
        self.project_b = make_project(
            self.data,
            "乙项目",
            workspace=str(self.beta),
            aliases=["乙"],
            session_ids=["sid-b"],
            updated_at="2026-12-10T11:00:00Z",
        )
        self.project_secret = make_project(
            self.data,
            "私密项目",
            workspace=str(self.secret),
            session_ids=["sid-secret"],
            private=True,
            updated_at="2026-12-12T11:00:00Z",
        )
        self.project_old = make_project(
            self.data,
            "归档项目",
            workspace=str(self.old),
            session_ids=["sid-old"],
            archived=True,
            updated_at="2026-12-12T12:00:00Z",
        )

    def tearDown(self):
        engine.DATA_DIR = self._old_data
        engine.CLAUDE_PROJECTS = self._old_projects
        self.tmp.cleanup()

    def write_links(self, links: dict) -> None:
        write_json(self.data / "links.json", {"version": 1, "links": links})

    def resolve(self, args: list[str]) -> dict:
        code, out, _err = run_main(["resolve", "--json", *args])
        self.assertEqual(code, engine.EXIT_OK, out)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["api_version"], 1)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["command"], "resolve")
        return payload


class ResolveCoreTest(CoreApiBase):
    def test_panel_link_session_and_cwd(self):
        self.write_links({"sid-x": {"project": "甲"}})
        linked = self.resolve(["--session", "sid-x", "--cwd", str(self.beta)])
        self.assertEqual(linked["match"]["kind"], "link")
        self.assertEqual(linked["match"]["project"], "甲项目")
        self.assertEqual(linked["match"]["path"], "projects/甲项目")

        by_session = self.resolve(["--session", "sid-b", "--cwd", str(self.alpha)])
        self.assertEqual(by_session["match"]["kind"], "session")
        self.assertEqual(by_session["match"]["project"], "乙项目")

        by_cwd = self.resolve(["--session", "sid-none", "--cwd", str(self.alpha)])
        self.assertEqual(by_cwd["match"]["kind"], "cwd")
        self.assertEqual(by_cwd["match"]["project"], "甲项目")

        broad = self.resolve(["--session", "sid-none", "--cwd", str(self.ws)])
        self.assertEqual(broad["match"]["kind"], "none")
        self.assertEqual(broad["match"]["project"], "")

    def test_linked_missing_and_stale_removed(self):
        self.write_links({"sid-x": {"project": "不存在的项目"}})
        missing = self.resolve(
            ["--session", "sid-x", "--cwd", str(self.alpha), "--prompt", "继续甲项目"]
        )
        self.assertEqual(missing["match"]["kind"], "link")
        self.assertEqual(missing["match"]["missing_name"], "不存在的项目")
        self.assertEqual(missing["match"]["project"], "")
        self.assertEqual(missing["prompt"]["kind"], "unique")
        self.assertEqual(missing["prompt"]["hits"][0]["project"], "甲项目")

        # A removed/ marker blocks link, session and cwd in panel mode.
        write_json(self.project_a / "removed" / "sid-a.json", {})
        self.write_links({"sid-a": {"project": "甲项目"}})
        removed = self.resolve(["--session", "sid-a", "--cwd", str(self.alpha)])
        self.assertEqual(removed["match"]["kind"], "none")
        self.assertIn("甲项目", removed["removed_in"])

    def test_private_and_archived_hidden_in_panel(self):
        hidden = self.resolve(["--session", "sid-secret", "--cwd", str(self.secret)])
        self.assertEqual(hidden["match"]["kind"], "none")
        archived = self.resolve(["--session", "sid-old", "--cwd", str(self.old)])
        self.assertEqual(archived["match"]["kind"], "none")

    def test_capture_mode_allows_private_blocks_archived(self):
        private = self.resolve(
            ["--mode", "capture", "--session", "sid-secret", "--cwd", str(self.secret)]
        )
        self.assertEqual(private["match"]["kind"], "session")
        self.assertEqual(private["match"]["project"], "私密项目")
        self.assertTrue(private["match"]["private"])
        self.assertTrue(private["match"]["hidden"])

        archived = self.resolve(
            ["--mode", "capture", "--session", "sid-old", "--cwd", str(self.old)]
        )
        self.assertEqual(archived["match"]["kind"], "none")

        # Capture-side removed/ only blocks workspace matching, not a session id.
        write_json(self.project_a / "removed" / "sid-other.json", {})
        by_id = self.resolve(["--mode", "capture", "--session", "sid-a"])
        self.assertEqual(by_id["match"]["kind"], "session")
        by_cwd = self.resolve(
            ["--mode", "capture", "--session", "sid-other", "--cwd", str(self.alpha)]
        )
        self.assertEqual(by_cwd["match"]["kind"], "none")

    def test_session_tie_and_longest_workspace(self):
        newer = make_project(
            self.data,
            "丙项目",
            session_ids=["sid-shared"],
            updated_at="2026-12-15T11:00:00Z",
        )
        older = make_project(
            self.data,
            "丁项目",
            session_ids=["sid-shared"],
            updated_at="2026-12-01T11:00:00Z",
        )
        picked = self.resolve(["--session", "sid-shared"])
        self.assertEqual(picked["match"]["project"], "丙项目")

        narrow = self.ws / "alpha" / "sub"
        make_project(
            self.data,
            "窄项目",
            workspace=str(narrow),
            updated_at="2026-12-01T11:00:00Z",
        )
        nested = self.resolve(["--session", "sid-none", "--cwd", str(narrow / "deep")])
        self.assertEqual(nested["match"]["project"], "窄项目")
        self.assertTrue(newer.is_dir() and older.is_dir())

    def test_prompt_matching_and_stdin(self):
        exact = self.resolve(["--session", "sid-none", "--prompt", "继续甲项目"])
        self.assertEqual(exact["match"]["kind"], "none")
        self.assertEqual(exact["prompt"]["kind"], "unique")
        self.assertEqual(exact["prompt"]["hits"][0]["project"], "甲项目")
        self.assertEqual(exact["prompt"]["hits"][0]["tier"], "exact")

        ambiguous = self.resolve(
            ["--session", "sid-none", "--prompt", "对比甲项目和乙项目"]
        )
        self.assertEqual(ambiguous["prompt"]["kind"], "ambiguous")
        self.assertEqual(
            sorted(hit["project"] for hit in ambiguous["prompt"]["hits"]),
            ["乙项目", "甲项目"],
        )

        stdin = self.resolve(["--session", "sid-none", "--prompt-stdin"])
        self.assertEqual(stdin["prompt"]["kind"], "none")

        code, out, _err = run_main(
            ["resolve", "--json", "--prompt-stdin"],
            stdin_text="继续甲项目看看",
        )
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out)
        self.assertEqual(payload["prompt"]["hits"][0]["project"], "甲项目")

    def test_invalid_arguments_return_json_errors(self):
        code, out, _err = run_main(["resolve", "--json"])
        self.assertEqual(code, engine.EXIT_ERROR)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error_code"], "invalid_args")
        self.assertEqual(payload["command"], "resolve")

        code, out, err = run_main_exit(["resolve", "--json", "--mode", "bogus"])
        self.assertEqual(code, engine.EXIT_ERROR)
        payload = json.loads(out)
        self.assertEqual(payload["error_code"], "invalid_args")
        self.assertEqual(payload["command"], "resolve")
        self.assertNotIn("usage:", out)
        self.assertEqual(err, "")


class SnapshotStatusTest(CoreApiBase):
    def test_snapshot_ready_is_read_only_and_sanitized(self):
        state = json.loads((self.project_a / "state.json").read_text(encoding="utf-8"))
        state["todos"] = ["写测试"]
        state["decisions"] = [{"question": "Q", "answer": "A"}]
        state["verification"] = {
            "schema": 1,
            "status": "verified",
            "label": "已验证",
            "checked_at": "2026-12-11T12:00:00Z",
            "summary": "工作区干净",
            "reasons": [],
            "workspaces": [
                {
                    "workspace": str(self.alpha),
                    "files_checked": [str(self.alpha / "main.py")],
                }
            ],
            "file_baseline": {str(self.alpha / "main.py"): "abc"},
        }
        state["sessions"] = [
            {
                "session_id": "sid-a",
                "title": "会话",
                "workspace": str(self.alpha),
                "cwd": str(self.alpha),
                "transcript": str(self.root / "claude-projects" / "sid-a.jsonl"),
                "last_at": "2026-12-11T10:00:00Z",
                "human_turns": 2,
            }
        ]
        write_json(self.project_a / "state.json", state)
        before = snapshot_tree(self.data)
        code, out, _err = run_main(
            ["snapshot", "--json", "--session", "sid-a", "--cwd", str(self.alpha)]
        )
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "snapshot")
        self.assertEqual(payload["status"], "ready")
        self.assertEqual(payload["match"]["project"], "甲项目")
        self.assertEqual(payload["project"]["name"], "甲项目")
        self.assertEqual(payload["project"]["state"]["todos"], ["写测试"])
        self.assertEqual(
            payload["project"]["state"]["verification"]["summary"], "工作区干净"
        )
        names = sorted(item["name"] for item in payload["projects"])
        self.assertEqual(names, ["乙项目", "甲项目"])
        self.assertFalse((self.data / "memory.db").exists())
        self.assertEqual(snapshot_tree(self.data), before)
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn(str(self.data), serialized)
        self.assertNotIn(str(self.alpha), serialized)
        self.assertNotIn("transcript", serialized)
        for item in payload["projects"]:
            self.assertEqual(item["private"], False)
            self.assertEqual(item["archived"], False)

    def test_snapshot_project_selection_and_hidden(self):
        code, out, _err = run_main(["snapshot", "--json", "--project", "乙项目"])
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "ready")
        self.assertEqual(payload["project"]["name"], "乙项目")

        code, out, _err = run_main(["snapshot", "--json", "--project", "私密项目"])
        self.assertEqual(code, engine.EXIT_ERROR)
        payload = json.loads(out)
        self.assertEqual(payload["error_code"], "not_found")

        code, out, _err = run_main(
            ["snapshot", "--json", "--project", "私密项目", "--include-hidden"]
        )
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out)
        self.assertEqual(payload["project"]["name"], "私密项目")
        self.assertTrue(payload["project"]["meta"]["private"])
        hidden_names = sorted(item["name"] for item in payload["projects"])
        self.assertEqual(hidden_names, ["乙项目", "归档项目", "甲项目", "私密项目"])

        code, out, _err = run_main(["snapshot", "--json", "--project", "项目"])
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertEqual(json.loads(out)["error_code"], "ambiguous")

    def test_snapshot_states(self):
        self.write_links({"sid-missing": {"project": "没有这个项目"}})
        code, out, _err = run_main(["snapshot", "--json", "--session", "sid-missing"])
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "linked-missing")
        self.assertIsNone(payload["project"])
        self.assertEqual(payload["match"]["missing_name"], "没有这个项目")

        code, out, _err = run_main(
            ["snapshot", "--json", "--session", "sid-x", "--cwd", str(self.ws)]
        )
        self.assertEqual(json.loads(out)["status"], "no-match")

        (self.project_b / "state.json").unlink()
        code, out, _err = run_main(["snapshot", "--json", "--project", "乙项目"])
        payload = json.loads(out)
        self.assertEqual(payload["status"], "project-missing")
        self.assertIsNone(payload["project"]["state"])
        self.assertIn("state.json", payload["project"]["state_error"])

        write_json(self.project_b / "state.json", None)
        (self.project_b / "state.json").write_text("{broken", encoding="utf-8")
        code, out, _err = run_main(["snapshot", "--json", "--project", "乙项目"])
        payload = json.loads(out)
        self.assertEqual(payload["status"], "error")
        self.assertIn("state.json", payload["project"]["state_error"])

        broken = self.data / "projects" / "坏项目"
        broken.mkdir(parents=True)
        (broken / "project.json").write_text("{broken", encoding="utf-8")
        code, out, _err = run_main(["snapshot", "--json", "--project", "甲项目"])
        payload = json.loads(out)
        self.assertEqual(payload["index"]["broken_projects"], ["坏项目"])

        empty_data = self.root / "empty-data"
        empty_data.mkdir()
        engine.DATA_DIR = empty_data
        code, out, _err = run_main(["snapshot", "--json"])
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "empty")
        self.assertEqual(payload["projects"], [])

    def test_status_counts_and_read_only(self):
        before = snapshot_tree(self.data)
        code, out, _err = run_main(["status", "--json"])
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "status")
        self.assertEqual(payload["data_version"], 2)
        self.assertEqual(payload["search_schema_version"], 2)
        self.assertEqual(
            payload["counts"],
            {"projects": 4, "visible": 2, "private": 1, "archived": 1, "sessions": 4},
        )
        self.assertFalse(payload["index"]["exists"])
        self.assertFalse(payload["links"]["exists"])
        self.assertTrue(payload["links"]["ok"])
        self.assertFalse(payload["lock"]["present"])
        self.assertEqual(snapshot_tree(self.data), before)
        self.assertNotIn(str(self.data), out)


class RenderHandoffTest(CoreApiBase):
    def render(self, args: list[str]):
        code, out, _err = run_main(["render-handoff", "--json", *args])
        self.assertEqual(len([line for line in out.splitlines() if line.strip()]), 1)
        return code, json.loads(out)

    def test_handoff_then_brief_fallback_and_redaction(self):
        (self.project_a / "handoff.md").write_text(
            "# 接续卡片\n\napi_key=abcdefgh12345678\nsk-abcdefghijklmn\n",
            encoding="utf-8",
        )
        (self.project_a / "brief.md").write_text("完整档案正文\n", encoding="utf-8")
        code, payload = self.render(["--project", "甲项目"])
        self.assertEqual(code, engine.EXIT_OK)
        self.assertEqual(payload["source"], "handoff")
        self.assertIn("[REDACTED]", payload["body"])
        self.assertNotIn("abcdefgh12345678", payload["body"])
        self.assertNotIn("sk-abcdefghijklmn", payload["body"])
        self.assertIn("接续卡片", payload["body"])
        self.assertNotIn("完整档案正文", payload["body"])

        (self.project_a / "handoff.md").unlink()
        code, payload = self.render(["--project", "甲项目"])
        self.assertEqual(payload["source"], "brief")
        self.assertIn("完整档案正文", payload["body"])
        self.assertFalse(payload["truncated"])
        self.assertEqual(payload["path"], "projects/甲项目")
        self.assertNotIn(str(self.data), json.dumps(payload, ensure_ascii=False))

    def test_state_fallback_and_partial_state(self):
        state = json.loads((self.project_a / "state.json").read_text(encoding="utf-8"))
        state.update(
            {
                "goal": "目标文本",
                "current_work": "当前进展",
                "next_step": "下一步",
                "todos": ["待办一", "待办二"],
                "pending_stale": True,
                "decisions": [{"question": "先做什么", "answer": "先写测试"}],
                "verification": {
                    "status": "stale",
                    "label": "待核对",
                    "checked_at": "2026-12-11T12:00:00Z",
                    "summary": "关键文件有改动",
                    "reasons": ["关键文件有改动"],
                },
            }
        )
        write_json(self.project_a / "state.json", state)
        code, payload = self.render(["--project", "甲项目"])
        self.assertEqual(code, engine.EXIT_OK)
        self.assertEqual(payload["source"], "state")
        body = payload["body"]
        for expected in (
            "## 现场核对",
            "待核对：关键文件有改动",
            "## 项目目标\n目标文本",
            "## 当前进展\n当前进展",
            "## 可选下一步\n下一步",
            "## 待办（可能已过期，先核对）",
            "- 待办一",
            "## 关键决策",
            "- 先做什么 → 先写测试",
        ):
            self.assertIn(expected, body)

        code, payload = self.render(["--project", "甲项目", "--source", "handoff"])
        self.assertEqual(code, engine.EXIT_OK)
        self.assertEqual(payload["source"], "none")
        self.assertEqual(payload["body"], "")

    def test_limit_clamp_and_empty(self):
        (self.project_a / "handoff.md").write_text("长" * 100, encoding="utf-8")
        code, payload = self.render(["--project", "甲项目", "--limit", "10"])
        self.assertEqual(payload["body"], "长" * 10 + "…")
        self.assertTrue(payload["truncated"])
        self.assertEqual(payload["limit"], 10)

        code, payload = self.render(["--project", "甲项目", "--limit", "99999"])
        self.assertEqual(payload["limit"], 8000)
        self.assertFalse(payload["truncated"])

        code, payload = self.render(["--project", "乙项目"])
        self.assertEqual(code, engine.EXIT_OK)
        self.assertEqual(payload["source"], "state")
        self.assertIn("乙项目 的目标", payload["body"])

        empty_project = make_project(
            self.data, "空项目", state_extra={"goal": ""}
        )
        self.assertTrue(empty_project.is_dir())
        code, payload = self.render(["--project", "空项目"])
        self.assertEqual(code, engine.EXIT_OK)
        self.assertEqual(payload["source"], "none")
        self.assertEqual(payload["body"], "")

    def test_errors(self):
        code, payload = self.render(["--project", "不存在"])
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error_code"], "not_found")

        make_project(self.data, "撞一", aliases=["撞名"])
        make_project(self.data, "撞二", aliases=["撞名"])
        code, payload = self.render(["--project", "撞名"])
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertEqual(payload["error_code"], "ambiguous")

        code, out, _err = run_main_exit(["render-handoff", "--json"])
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertEqual(json.loads(out)["error_code"], "invalid_args")


class CaptureJsonTest(CoreApiBase):
    def setUp(self):
        super().setUp()
        self.transcript = write_transcript(
            self.root / "sid-cap.jsonl", self.alpha, "捕获一句话"
        )

    def test_capture_success_emits_single_json_and_updates_archive(self):
        code, out, _err = run_main(
            [
                "capture",
                "--session",
                "sid-cap",
                "--project",
                "甲项目",
                "--transcript",
                str(self.transcript),
                "--event",
                "turn.complete",
                "--json",
            ]
        )
        self.assertEqual(code, engine.EXIT_OK)
        lines = [line for line in out.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["status"], "captured")
        self.assertFalse(payload["skipped"])
        self.assertEqual(payload["project"], "甲项目")
        self.assertEqual(payload["path"], "projects/甲项目")
        self.assertEqual(payload["session_id"], "sid-cap")
        self.assertEqual(payload["sessions"], 1)
        self.assertEqual(payload["human_turns"], 1)
        self.assertNotIn("[完成]", out)
        self.assertTrue((self.project_a / "sessions" / "sid-cap.json").is_file())
        self.assertTrue((self.data / "index.json").is_file())

        code, out, _err = run_main(
            [
                "capture",
                "--session",
                "sid-cap",
                "--project",
                "甲项目",
                "--transcript",
                str(self.transcript),
                "--json",
            ]
        )
        self.assertEqual(code, engine.EXIT_SKIP)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertTrue(payload["skipped"])
        self.assertEqual(payload["reason"], "unchanged")
        self.assertEqual(payload["error_code"], "unchanged")
        self.assertEqual(payload["status"], "skipped")

    def test_capture_skip_reasons(self):
        code, out, _err = run_main(["capture", "--session", "", "--json"])
        self.assertEqual(code, engine.EXIT_SKIP)
        self.assertEqual(json.loads(out)["reason"], "no_session")

        code, out, _err = run_main(
            ["capture", "--session", "sid-x", "--transcript", str(self.root / "nope.jsonl"), "--json"]
        )
        self.assertEqual(code, engine.EXIT_SKIP)
        self.assertEqual(json.loads(out)["reason"], "transcript_missing")

        code, out, _err = run_main(
            [
                "capture",
                "--session",
                "sid-cap",
                "--project",
                "不存在",
                "--transcript",
                str(self.transcript),
                "--json",
            ]
        )
        self.assertEqual(code, engine.EXIT_SKIP)
        self.assertEqual(json.loads(out)["reason"], "project_not_found")

        code, out, _err = run_main(
            [
                "capture",
                "--session",
                "sid-cap",
                "--cwd",
                str(self.ws),
                "--transcript",
                str(self.transcript),
                "--json",
            ]
        )
        self.assertEqual(code, engine.EXIT_SKIP)
        self.assertEqual(json.loads(out)["reason"], "unowned")

        code, out, _err = run_main(
            [
                "capture",
                "--session",
                "sid-cap",
                "--project",
                "归档项目",
                "--transcript",
                str(self.transcript),
                "--json",
            ]
        )
        self.assertEqual(code, engine.EXIT_SKIP)
        self.assertEqual(json.loads(out)["reason"], "archived")

        with mock.patch.object(engine, "acquire_capture_lock", return_value=None):
            code, out, _err = run_main(
                [
                    "capture",
                    "--session",
                    "sid-cap",
                    "--project",
                    "甲项目",
                    "--transcript",
                    str(self.transcript),
                    "--json",
                ]
            )
        self.assertEqual(code, engine.EXIT_SKIP)
        payload = json.loads(out)
        self.assertEqual(payload["reason"], "lock_busy")
        self.assertEqual(payload["error_code"], "busy")

    def test_capture_warnings_stay_in_json_and_errors_are_json(self):
        (self.project_b / "brief.md").write_text("没有标记的旧文件\n", encoding="utf-8")
        code, out, _err = run_main(
            [
                "capture",
                "--session",
                "sid-cap",
                "--project",
                "乙项目",
                "--transcript",
                str(self.transcript),
                "--json",
            ]
        )
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out)
        self.assertTrue(any("MANUAL" in item for item in payload["warnings"]))
        self.assertEqual(
            (self.project_b / "brief.md").read_text(encoding="utf-8"), "没有标记的旧文件\n"
        )
        self.assertNotIn("[警告]", out)

        with mock.patch.object(
            engine, "parse_transcript", side_effect=RuntimeError("boom")
        ):
            code, out, _err = run_main(
                [
                    "capture",
                    "--session",
                    "sid-cap",
                    "--project",
                    "甲项目",
                    "--transcript",
                    str(self.transcript),
                    "--json",
                ]
            )
        self.assertEqual(code, engine.EXIT_ERROR)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["skipped"])
        self.assertEqual(payload["error_code"], "internal")
        self.assertIn("boom", payload["error"])


class ManualJsonTest(CoreApiBase):
    def manual(self, args: list[str], stdin_text: str | None = None):
        code, out, _err = run_main(["manual", *args], stdin_text=stdin_text)
        self.assertEqual(len([line for line in out.splitlines() if line.strip()]), 1)
        return code, json.loads(out)

    def test_show_set_append_clear_and_undo(self):
        code, payload = self.manual(["--project", "甲项目", "--json"])
        self.assertEqual(code, engine.EXIT_OK)
        self.assertEqual(payload["action"], "show")
        self.assertTrue(payload["is_default"])
        self.assertFalse(payload["changed"])
        self.assertEqual(payload["path"], "projects/甲项目/brief.md")

        code, payload = self.manual(
            ["--project", "甲项目", "--set=第一条约束", "--json"]
        )
        self.assertEqual(code, engine.EXIT_OK)
        self.assertTrue(payload["changed"])
        self.assertEqual(payload["manual"], "第一条约束")
        self.assertIn("第一条约束", (self.project_a / "brief.md").read_text(encoding="utf-8"))
        self.assertEqual(len(engine.load_undo_stack()), 1)

        code, payload = self.manual(
            ["--project", "甲项目", "--set=第一条约束", "--json"]
        )
        self.assertEqual(code, engine.EXIT_SKIP)
        self.assertTrue(payload["skipped"])
        self.assertEqual(payload["reason"], "unchanged")
        self.assertEqual(payload["error_code"], "unchanged")
        self.assertFalse(payload["changed"])

        code, payload = self.manual(
            ["--project", "甲项目", "--append", "--text-stdin", "--json"],
            stdin_text="第二条约束\n",
        )
        self.assertEqual(code, engine.EXIT_OK)
        self.assertEqual(payload["manual"], "第一条约束\n\n第二条约束")

        code, payload = self.manual(
            ["--project", "甲项目", "--show", "--json"]
        )
        self.assertEqual(payload["manual"], "第一条约束\n\n第二条约束")

        code, payload = self.manual(["--project", "甲项目", "--clear", "--json"])
        self.assertEqual(code, engine.EXIT_OK)
        self.assertTrue(payload["is_default"])
        self.assertTrue(payload["changed"])

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = engine.undo_last()
        self.assertEqual(code, engine.EXIT_OK, out.getvalue())

    def test_redacted_show_and_long_stdin(self):
        secret = "sk-abcdefghijklmn"
        code, payload = self.manual(
            [f"--project", "甲项目", f"--set={secret}", "--json"]
        )
        self.assertEqual(code, engine.EXIT_OK)
        self.assertEqual(payload["manual"], secret)
        code, payload = self.manual(["--project", "甲项目", "--show", "--redacted", "--json"])
        self.assertTrue(payload["redacted"])
        self.assertNotIn(secret, payload["manual"])
        self.assertIn("[REDACTED]", payload["manual"])

        long_text = "长" * 12000
        code, payload = self.manual(
            ["--project", "甲项目", "--set", "--text-stdin", "--json"],
            stdin_text=long_text,
        )
        self.assertEqual(code, engine.EXIT_OK)
        self.assertEqual(len(payload["manual"]), 12000)

        # Text mode keeps its old human-readable output.
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = engine.main(["manual", "--project", "甲项目", "--show"])
        self.assertEqual(code, engine.EXIT_OK)
        self.assertIn("手写备注", out.getvalue())
        self.assertIn("brief.md", out.getvalue())

    def test_manual_errors_and_lock_busy(self):
        code, payload = self.manual(["--project", "甲项目", "--set=", "--json"])
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertEqual(payload["error_code"], "invalid_args")

        code, payload = self.manual(
            ["--project", "甲项目", "--set=坏 <!-- MANUAL:END --> 标记", "--json"]
        )
        self.assertEqual(payload["error_code"], "invalid_marker")

        code, payload = self.manual(
            [
                "--project",
                "甲项目",
                "--set=" + ("长" * (engine.MAX_MANUAL_CHARS + 1)),
                "--json",
            ]
        )
        self.assertEqual(payload["error_code"], "too_long")

        code, payload = self.manual(["--project", "不存在", "--show", "--json"])
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertEqual(payload["error_code"], "not_found")

        code, payload = self.manual(
            ["--project", "甲项目", "--show", "--text-stdin", "--json"],
            stdin_text="x",
        )
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertEqual(payload["error_code"], "invalid_args")

        with mock.patch.object(engine, "acquire_capture_lock", return_value=None):
            code, payload = self.manual(
                ["--project", "甲项目", "--set=内容", "--json"]
            )
        self.assertEqual(code, engine.EXIT_SKIP)
        self.assertTrue(payload["skipped"])
        self.assertEqual(payload["error_code"], "busy")


class SearchVerifyEnvelopeTest(CoreApiBase):
    def test_search_json_has_envelope(self):
        code, out, _err = run_main(["search", "--query", "目标", "--json"])
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["api_version"], 1)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["command"], "search")
        self.assertTrue(any(hit["project"] == "甲项目" for hit in payload["hits"]))

        with mock.patch.object(
            engine, "search_memory", side_effect=RuntimeError("search broken")
        ):
            code, out, _err = run_main(["search", "--query", "x", "--json"])
        self.assertEqual(code, engine.EXIT_ERROR)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error_code"], "search_failed")
        self.assertEqual(payload["hits"], [])
        self.assertEqual(payload["total"], 0)

    def test_verify_json_has_envelope_and_skip_errors(self):
        code, out, _err = run_main(
            ["verify", "--project", "不存在", "--json"]
        )
        self.assertEqual(code, engine.EXIT_ERROR)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error_code"], "not_found")
        self.assertEqual(payload["command"], "verify")

        code, out, _err = run_main(
            [
                "verify",
                "--project",
                "甲项目",
                "--json",
                "--quiet",
                "--no-write",
            ]
        )
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["api_version"], 1)
        self.assertEqual(payload["command"], "verify")
        self.assertIn("verification", payload)

        with mock.patch.object(engine, "acquire_capture_lock", return_value=None):
            code, out, _err = run_main(
                ["verify", "--project", "甲项目", "--json", "--quiet"]
            )
        self.assertEqual(code, engine.EXIT_SKIP)
        payload = json.loads(out)
        self.assertTrue(payload["skipped"])
        self.assertEqual(payload["error_code"], "busy")


class ExportPathSanitizeTest(unittest.TestCase):
    def test_path_and_text_sanitizer_rules(self):
        roots = [r"D:\work\demo", "/home/user/project"]
        self.assertEqual(
            engine.sanitize_export_path(r"D:\work\demo\src\main.py", roots),
            "src/main.py",
        )
        self.assertEqual(
            engine.sanitize_export_path(r"d:\work\demo\src\main.py", roots),
            "src/main.py",
        )
        self.assertEqual(
            engine.sanitize_export_path(r"D:\other\secret\x.py", roots),
            "<外部>/x.py",
        )
        self.assertEqual(
            engine.sanitize_export_path(r"D:\work\demo2\x.py", roots),
            "<外部>/x.py",
        )
        self.assertEqual(
            engine.sanitize_export_path("/home/user/project/a/b.py", roots),
            "a/b.py",
        )
        self.assertEqual(
            engine.sanitize_export_path("/home/user/other/app.py", roots),
            "<外部>/app.py",
        )
        self.assertEqual(engine.sanitize_export_path("src/main.py", roots), "src/main.py")
        self.assertEqual(
            engine.sanitize_export_path(r"\\server\share\a.py", roots),
            "<外部>/a.py",
        )
        text = engine.sanitize_export_text(
            r"改了 D:\work\demo\src\main.py，然后 /mem doctor，"
            r"链接 https://example.com/a/b.py，详见 /home/user/project/app.py",
            roots,
        )
        self.assertIn("src/main.py", text)
        self.assertIn("/mem doctor", text)
        self.assertIn("https://example.com/a/b.py", text)
        self.assertIn("app.py", text)
        self.assertNotIn("D:\\work", text)
        self.assertNotIn("/home/user/project", text)


class CoreExportSanitizeTest(CoreApiBase):
    def test_snapshot_sanitizes_paths_by_default_with_local_opt_in(self):
        state = json.loads(
            (self.project_a / "state.json").read_text(encoding="utf-8")
        )
        state["goal"] = f"修改 {self.alpha}/src/main.py 里的逻辑"
        state["files"] = [
            {"path": str(self.alpha / "src" / "main.py"), "edits": 2, "sessions": 1},
            {
                "path": str(self.root / "other" / "outside.py"),
                "edits": 1,
                "sessions": 1,
            },
            {"path": "src/relative.py", "edits": 1, "sessions": 1},
        ]
        state["verification"] = {
            "status": "verified",
            "label": "已验证",
            "checked_at": "2026-12-15T10:00:00+08:00",
            "summary": "main · 工作区干净 · HEAD 较上次核对发生变化",
            "reasons": [],
            "git_dirty": False,
            "head_changed": True,
        }
        write_json(self.project_a / "state.json", state)

        code, out, _err = run_main(
            ["snapshot", "--json", "--session", "sid-a", "--cwd", str(self.alpha)]
        )
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out)
        project = payload["project"]
        paths = [item["path"] for item in project["state"]["files"]]
        self.assertEqual(paths, ["src/main.py", "<外部>/outside.py", "src/relative.py"])
        self.assertIn("src/main.py", project["state"]["goal"])
        self.assertNotIn(str(self.root), out)
        self.assertNotIn(str(self.alpha), out)
        self.assertTrue(project["state"]["verification"]["head_changed"])
        self.assertFalse(project["state"]["verification"]["git_dirty"])

        code, out, _err = run_main(
            ["snapshot", "--json", "--local-paths", "--project", "甲项目"]
        )
        self.assertEqual(code, engine.EXIT_OK)
        local = json.loads(out)
        self.assertEqual(
            local["project"]["state"]["files"][0]["path"],
            str(self.alpha / "src" / "main.py"),
        )
        self.assertIn(str(self.alpha), local["project"]["state"]["goal"])

    def test_render_handoff_sanitizes_paths_by_default(self):
        (self.project_a / "handoff.md").write_text(
            "# 接续卡片\n\n"
            f"- 文件：{self.alpha / 'src' / 'main.py'}\n"
            f"- 外部：{self.root / 'other' / 'outside.py'}\n"
            "- 命令：/mem doctor\n",
            encoding="utf-8",
        )
        code, out, _err = run_main(
            ["render-handoff", "--json", "--project", "甲项目"]
        )
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out)
        body = payload["body"]
        self.assertIn("src/main.py", body)
        self.assertIn("<外部>/outside.py", body)
        self.assertIn("/mem doctor", body)
        self.assertNotIn(str(self.root), body)
        self.assertNotIn(str(self.alpha), body)

        code, out, _err = run_main(
            ["render-handoff", "--json", "--local-paths", "--project", "甲项目"]
        )
        self.assertEqual(code, engine.EXIT_OK)
        local_body = json.loads(out)["body"]
        self.assertIn(str(self.alpha / "src" / "main.py"), local_body)

    def test_search_hits_sanitize_paths_by_default(self):
        (self.project_a / "brief.md").write_text(
            "# 甲项目\n\n"
            f"独特路径词见 {self.alpha / 'src' / 'main.py'} 和 "
            f"{self.root / 'other' / 'outside.py'}\n",
            encoding="utf-8",
        )
        code, out, _err = run_main(
            ["search", "--query", "独特路径词", "--json", "--rebuild"]
        )
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out)
        hits = payload["hits"]
        self.assertTrue(hits)
        text = "\n".join(hit["text"] for hit in hits)
        # Search snippets may cut a long path before the file name; the key
        # guarantee is that no absolute path/root leaks externally.
        self.assertIn("<外部>", text)
        self.assertNotIn(str(self.root), text)
        self.assertNotIn(str(self.alpha), text)

        code, out, _err = run_main(
            ["search", "--query", "独特路径词", "--json", "--no-sync", "--local-paths"]
        )
        self.assertEqual(code, engine.EXIT_OK)
        raw_text = "\n".join(hit["text"] for hit in json.loads(out)["hits"])
        self.assertIn("C:\\", raw_text)
        self.assertNotIn("<外部>", raw_text)


class PrivacyConfigTest(CoreApiBase):
    def write_privacy(self, privacy: dict) -> None:
        write_json(self.data / "config.json", {"version": engine.VERSION, "privacy": privacy})
        engine._REDACT_RULES_CACHE["key"] = None
        engine._REDACT_RULES_CACHE["rules"] = None

    def test_levels_literals_and_patterns(self):
        self.assertIn("alice@example.com", engine.redact("联系 alice@example.com"))
        token = "sk-abcdefghijklmn"
        self.assertNotIn(token, engine.redact(f"key {token}"))

        self.write_privacy(
            {
                "level": "personal",
                "literals": ["张三", "项目代号北辰"],
                "patterns": [
                    {"pattern": r"ORD-\d{6}", "replacement": "[订单]"},
                    r"TB-\d{3}",
                    {"pattern": "(", "replacement": "bad"},
                ],
            }
        )
        text = (
            "张三 alice@example.com 13800138000 110105199001021234 "
            f"项目代号北辰 ORD-123456 TB-789 {token}"
        )
        out = engine.redact(text)
        for secret in (
            "张三",
            "alice@example.com",
            "13800138000",
            "110105199001021234",
            "项目代号北辰",
            "ORD-123456",
            "TB-789",
            token,
        ):
            self.assertNotIn(secret, out)
        self.assertIn("[订单]", out)

        self.write_privacy({"level": "unknown", "literals": ["张三"], "patterns": []})
        fallback = engine.redact("张三 alice@example.com")
        self.assertNotIn("张三", fallback)
        self.assertIn("alice@example.com", fallback)

    def test_privacy_config_applies_to_manual_show(self):
        self.write_privacy(
            {
                "level": "personal",
                "literals": ["机密暗号"],
                "patterns": [{"pattern": r"ORD-\d+", "replacement": "[订单]"}],
            }
        )
        engine.write_manual(
            self.project_a / "brief.md", "机密暗号 13800138000 ORD-9988"
        )
        code, out, _err = run_main(
            ["manual", "--project", "甲项目", "--show", "--redacted", "--json"]
        )
        self.assertEqual(code, engine.EXIT_OK)
        shown = json.loads(out)["manual"]
        self.assertNotIn("机密暗号", shown)
        self.assertNotIn("13800138000", shown)
        self.assertNotIn("ORD-9988", shown)
        self.assertIn("[订单]", shown)


class ManualPathSanitizeTest(CoreApiBase):
    def test_manual_show_sanitizes_paths_by_default_with_local_opt_in(self):
        engine.write_manual(
            self.project_a / "brief.md",
            f"看 {self.alpha / 'src' / 'main.py'}，外部 "
            f"{self.root / 'other' / 'notes.md'}，命令 /mem status，"
            "链接 https://example.com/a/b.py",
        )
        code, out, _err = run_main(
            ["manual", "--project", "甲项目", "--show", "--redacted", "--json"]
        )
        self.assertEqual(code, engine.EXIT_OK)
        shown = json.loads(out)["manual"]
        self.assertIn("src/main.py", shown)
        self.assertIn("<外部>/notes.md", shown)
        self.assertNotIn(str(self.alpha), shown)
        self.assertNotIn(str(self.root), shown)
        self.assertIn("/mem status", shown)
        self.assertIn("https://example.com/a/b.py", shown)

        code, out, _err = run_main(
            [
                "manual",
                "--project",
                "甲项目",
                "--show",
                "--json",
                "--local-paths",
            ]
        )
        self.assertEqual(code, engine.EXIT_OK)
        local = json.loads(out)["manual"]
        self.assertIn(str(self.alpha / "src" / "main.py"), local)





if __name__ == "__main__":
    unittest.main()
