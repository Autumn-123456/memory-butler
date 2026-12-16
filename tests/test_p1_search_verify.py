#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1 回归测试：全文搜索索引与项目现场核对。"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ENGINE = Path(__file__).resolve().parents[1] / "scripts" / "memory_engine.py"
spec = importlib.util.spec_from_file_location("memory_engine", ENGINE)
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)


def entry(**kwargs) -> str:
    return json.dumps(kwargs, ensure_ascii=False)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def make_project(
    data: Path,
    name: str,
    *,
    workspace: str = "",
    session_ids: list[str] | None = None,
    private: bool = False,
    archived: bool = False,
    files: list[dict] | None = None,
    todos: list[str] | None = None,
    pending_stale: bool = False,
) -> Path:
    project = data / "projects" / name
    ids = session_ids or []
    groups = (
        [{"id": f"g-{name}", "name": name, "workspace": workspace}]
        if workspace
        else []
    )
    doc = {
        "version": 2,
        "name": name,
        "aliases": [],
        "private": private,
        "groups": groups,
        "session_ids": ids,
        "updated_at": "2026-12-11T11:00:00Z",
    }
    if archived:
        doc["archived"] = True
        doc["archived_at"] = "2026-12-12T11:00:00Z"
    write_json(project / "project.json", doc)
    state = {
        "version": 2,
        "project": name,
        "updated_at": "2026-12-11T11:00:00Z",
        "aliases": [],
        "groups": groups,
        "goal": f"{name} 的目标",
        "current_work": "",
        "pending_text": "",
        "pending_stale": pending_stale,
        "next_step": "",
        "problems": "",
        "concepts": "",
        "errors": "",
        "todos": todos or [],
        "todo_items": [],
        "decisions": [],
        "decision_candidates": [],
        "files": files or [],
        "sessions": [],
    }
    write_json(project / "state.json", state)
    return project


def write_session(project: Path, session: dict) -> Path:
    path = project / "sessions" / f"{session['session_id']}.json"
    write_json(path, session)
    return path


class SearchP1Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self._old_data = engine.DATA_DIR
        engine.DATA_DIR = self.data
        self.workspace = self.root / "work" / "搜索项目"
        self.workspace.mkdir(parents=True)
        self.project = make_project(
            self.data,
            "搜索项目",
            workspace=str(self.workspace),
            session_ids=["sid-search-1"],
            files=[{"path": str(self.workspace / "main.py"), "edits": 3, "sessions": 1}],
            todos=["更新示例启动脚本"],
            pending_stale=True,
        )
        self.session = {
            "session_id": "sid-search-1",
            "title": "搜索会话标题",
            "last_at": "2026-12-11T10:30:00Z",
            "cwd": str(self.workspace),
            "git_branch": "main",
            "human_turns": [
                {
                    "at": "2026-12-11T10:10:00Z",
                    "text": "我们讨论了把路径统一成小写盘符的方案，完成度 100% 的检查",
                }
            ],
            "last_assistant": "助手确认了 SQLite 方案",
            "compact": {
                "sections": {
                    "5": {"text": "排查了小写盘符问题并修复。"},
                    "7": {"text": "- 更新示例启动脚本"},
                }
            },
        }
        self.session_file = write_session(self.project, self.session)
        state = json.loads((self.project / "state.json").read_text(encoding="utf-8"))
        state["problems"] = "排查了小写盘符问题并修复。"
        write_json(self.project / "state.json", state)
        doc = json.loads((self.project / "project.json").read_text(encoding="utf-8"))
        doc["aliases"] = ["别名项目"]
        write_json(self.project / "project.json", doc)
        brief = self.project / "brief.md"
        brief.write_text(
            "# 搜索项目\n\n<!-- MANUAL:BEGIN -->\n手工备注里的秘密 api_key=abcdefgh12345678\n"
            "<!-- MANUAL:END -->\n\n<!-- AUTO:BEGIN -->\n正文保持原样。\n",
            encoding="utf-8",
        )
        private = make_project(
            self.data, "私密项目", workspace=str(self.root / "private"), private=True
        )
        write_session(
            private,
            {
                "session_id": "sid-private",
                "title": "私密会话",
                "last_at": "2026-12-11T10:00:00Z",
                "human_turns": [{"at": "", "text": "私密关键词Z 不应出现"}],
                "last_assistant": "",
                "compact": None,
            },
        )
        archived = make_project(
            self.data, "归档项目", workspace=str(self.root / "archived"), archived=True
        )
        write_session(
            archived,
            {
                "session_id": "sid-archived",
                "title": "归档会话",
                "last_at": "2026-12-11T10:00:00Z",
                "human_turns": [{"at": "", "text": "归档关键词Z 不应出现"}],
                "last_assistant": "",
                "compact": None,
            },
        )

    def tearDown(self):
        engine.DATA_DIR = self._old_data
        self.tmp.cleanup()

    def test_search_finds_turns_compact_and_short_chinese(self):
        result = engine.search_memory("小写盘符")
        self.assertTrue(result["ok"])
        texts = [hit["text"] for hit in result["hits"]]
        self.assertTrue(any("用户发言：" in text for text in texts))
        self.assertTrue(any("会话摘要：" in text for text in texts))
        self.assertTrue(
            any(hit["kind"] == "archive" and "问题与解决：" in hit["text"] for hit in result["hits"])
        )
        # 2-char Han terms use the LIKE fallback rather than trigram MATCH.
        short = engine.search_memory("启动")
        self.assertTrue(short["hits"])
        self.assertTrue(
            any("待办（可能过期）：" in hit["text"] for hit in short["hits"])
        )
        # Multi-term query mixes trigram and LIKE terms.
        mixed = engine.search_memory("SQLite 方案")
        self.assertTrue(any("助手回复：" in hit["text"] for hit in mixed["hits"]))
        # Literal % and quotes do not crash or wildcard-match everything.
        percent = engine.search_memory("%")
        self.assertTrue(percent["hits"])
        self.assertTrue(all("%" in hit["text"] or "100%" in hit["text"] for hit in percent["hits"]))
        self.assertTrue(engine.search_memory('"').get("ok"))
        project_hits = engine.search_memory("搜索项目")
        self.assertEqual(project_hits["hits"][0]["kind"], "project")
        self.assertIn("搜索项目", project_hits["hits"][0]["text"])
        alias_hits = engine.search_memory("小写盘符", project="别名项目")
        self.assertTrue(alias_hits["hits"])
        self.assertTrue(all(hit["project"] == "搜索项目" for hit in alias_hits["hits"]))

    def test_short_term_does_not_pull_unrelated_rows_by_project_title(self):
        project = make_project(self.data, "学习", workspace=str(self.root / "learn"))
        state = json.loads((project / "state.json").read_text(encoding="utf-8"))
        state["goal"] = "完全不相关的目标内容"
        state["todos"] = ["无关待办甲"]
        write_json(project / "state.json", state)
        result = engine.search_memory("学习")
        self.assertTrue(
            any(hit["kind"] == "project" and hit["project"] == "学习" for hit in result["hits"])
        )
        self.assertFalse(
            any("不相关" in hit["text"] or "无关待办" in hit["text"] for hit in result["hits"])
        )

    def test_marking_private_purges_search_rows(self):
        engine.search_memory("小写盘符")
        conn = sqlite3.connect(str(engine.search_db_path()))
        try:
            before = conn.execute(
                "SELECT count(*) FROM documents WHERE project = ?", ("搜索项目",)
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertGreater(before, 0)
        code = engine.set_project_private("搜索项目", True, quiet=True, record=False)
        self.assertEqual(code, engine.EXIT_OK)
        conn = sqlite3.connect(str(engine.search_db_path()))
        try:
            after = conn.execute(
                "SELECT count(*) FROM documents WHERE project = ?", ("搜索项目",)
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(after, 0)
        self.assertEqual(engine.search_memory("小写盘符", sync=False)["hits"], [])

    def test_search_skips_hidden_projects_and_redacts_before_indexing(self):
        for query in ("私密关键词Z", "归档项目", "归档关键词Z"):
            self.assertEqual(engine.search_memory(query)["hits"], [])
        # The secret in the MANUAL block is redacted before it reaches memory.db.
        self.assertEqual(engine.search_memory("abcdefgh12345678")["hits"], [])
        self.assertTrue(engine.search_memory("手工备注里的秘密")["hits"])
        conn = sqlite3.connect(str(engine.search_db_path()))
        try:
            raw = "\n".join(row[0] for row in conn.execute("SELECT text FROM documents"))
        finally:
            conn.close()
        self.assertNotIn("abcdefgh12345678", raw)
        self.assertIn("[REDACTED]", raw)

    def test_index_updates_incrementally_and_recovers_from_corruption(self):
        first = engine.search_memory("小写盘符")
        self.assertTrue(first["hits"])
        before = len(engine.search_memory("小写盘符", limit=200)["hits"])
        # Repeated search does not duplicate rows.
        self.assertEqual(len(engine.search_memory("小写盘符", limit=200)["hits"]), before)

        self.session["human_turns"][0]["text"] = "替换后的独特关键词 zebra-42"
        write_session(self.project, self.session)
        updated = engine.search_memory("zebra-42")
        self.assertTrue(updated["hits"])
        self.assertFalse(engine.search_memory("小写盘符 方案")["hits"])

        # A corrupted database is rebuilt from the JSON/Markdown files.
        engine.search_db_path().write_bytes(b"not a sqlite database")
        rebuilt = engine.search_memory("zebra-42")
        self.assertTrue(rebuilt["hits"])
        self.assertTrue(engine.search_db_path().is_file())

    def test_cli_search_json_shape_and_empty_query(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = engine.main(["search", "--query", "小写盘符", "--json"])
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["hits"])
        self.assertTrue(
            {"kind", "project", "text"} <= set(payload["hits"][0].keys())
        )

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = engine.main(["search", "--query", "   ", "--json"])
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["hits"], [])

    def test_capture_refreshes_existing_search_index(self):
        self.assertTrue(engine.search_memory("初始内容")["ok"])
        transcript = self.root / "sid-cap-search.jsonl"
        transcript.write_text(
            "\n".join(
                [
                    entry(type="custom-title", customTitle="捕获搜索会话"),
                    entry(
                        type="user",
                        origin={"kind": "human"},
                        timestamp="2026-12-12T10:00:00+08:00",
                        cwd=str(self.workspace),
                        message={"content": "捕获后的独特短语 quokka-77"},
                    ),
                    entry(
                        type="assistant",
                        timestamp="2026-12-12T10:01:00+08:00",
                        message={"content": "收到。"},
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        code = engine.capture_session(
            "sid-cap-search",
            project_name="搜索项目",
            transcript_path=str(transcript),
            quiet=True,
        )
        self.assertEqual(code, engine.EXIT_OK)
        hits = engine.search_memory("quokka-77")["hits"]
        self.assertTrue(hits)
        self.assertTrue(any("用户发言：" in hit["text"] for hit in hits))

    def test_parse_transcript_ignores_head_branch(self):
        transcript = self.root / "branch.jsonl"
        transcript.write_text(
            "\n".join(
                [
                    entry(type="user", origin={"kind": "human"}, timestamp="2026-12-12T10:00:00+08:00", gitBranch="main", message={"content": "hi"}),
                    entry(type="assistant", timestamp="2026-12-12T10:01:00+08:00", gitBranch="HEAD", message={"content": "ok"}),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        parsed = engine.parse_transcript(transcript)
        self.assertEqual(parsed["git_branch"], "main")


def git_available() -> bool:
    return shutil.which("git") is not None


def git_run(repo: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.autocrlf=false",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )


def init_git_repo(repo: Path, branch: str = "main") -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "init", "-b", branch, str(repo)],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    (repo / "main.py").write_text("print('v1')\n", encoding="utf-8", newline="\n")
    git_run(repo, "add", "main.py")
    git_run(repo, "commit", "-m", "init")


class VerifyP1Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self._old_data = engine.DATA_DIR
        engine.DATA_DIR = self.data
        self.sid = "sid-verify-1"

    def tearDown(self):
        engine.DATA_DIR = self._old_data
        self.tmp.cleanup()

    def make_verify_project(self, name: str = "核对项目", workspace: Path | None = None):
        workspace = workspace or (self.root / "repo")
        project = make_project(
            self.data,
            name,
            workspace=str(workspace),
            session_ids=[self.sid],
            files=[{"path": str(workspace / "main.py"), "edits": 4, "sessions": 1}],
        )
        write_session(
            project,
            {
                "session_id": self.sid,
                "title": "核对会话",
                "last_at": "2026-12-12T10:00:00Z",
                "cwd": str(workspace),
                "workspace": str(workspace),
                "git_branch": "main",
                "files": {str(workspace / "main.py"): 4},
            },
        )
        return project, workspace

    @unittest.skipUnless(git_available(), "git is not installed")
    def test_verify_clean_repo_then_changed_file(self):
        project, repo = self.make_verify_project()
        init_git_repo(repo, "main")
        engine.rebuild_project(project)
        code = engine.verify_project(
            "核对项目", cwd=str(repo), session_id=self.sid, quiet=True
        )
        self.assertEqual(code, engine.EXIT_OK)
        state = json.loads((project / "state.json").read_text(encoding="utf-8"))
        verification = state["verification"]
        self.assertEqual(verification["status"], "verified")
        self.assertEqual(verification["label"], "已验证")
        self.assertIn("main", verification["summary"])
        self.assertIn("关键文件 1/1 存在", verification["summary"])
        handoff = (project / "handoff.md").read_text(encoding="utf-8")
        self.assertIn("现场核对：已验证", handoff)
        # verify only rewrites handoff.md; brief.md picks the line up on the next rebuild.
        engine.rebuild_project(project)
        state = json.loads((project / "state.json").read_text(encoding="utf-8"))
        self.assertIn("verification", state)

        # A changed key file is flagged against the stored baseline.
        (repo / "main.py").write_text("print('v2')\n", encoding="utf-8", newline="\n")
        code = engine.verify_project(
            "核对项目", cwd=str(repo), session_id=self.sid, quiet=True
        )
        self.assertEqual(code, engine.EXIT_OK)
        state = json.loads((project / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["verification"]["status"], "stale")
        self.assertEqual(state["verification"]["label"], "待核对")
        self.assertTrue(
            any("自上次核对后关键文件有改动" in reason for reason in state["verification"]["reasons"])
        )
        handoff = (project / "handoff.md").read_text(encoding="utf-8")
        self.assertIn("现场核对：待核对", handoff)

    @unittest.skipUnless(git_available(), "git is not installed")
    def test_verify_detects_branch_mismatch_and_missing_file(self):
        project, repo = self.make_verify_project()
        init_git_repo(repo, "main")
        session_path = project / "sessions" / f"{self.sid}.json"
        session = json.loads(session_path.read_text(encoding="utf-8"))
        session["git_branch"] = "feature-x"
        write_json(session_path, session)
        state = json.loads((project / "state.json").read_text(encoding="utf-8"))
        state["files"].append({"path": str(repo / "missing.py"), "edits": 9, "sessions": 1})
        write_json(project / "state.json", state)

        code = engine.verify_project(
            "核对项目", cwd=str(repo), session_id=self.sid, quiet=True
        )
        self.assertEqual(code, engine.EXIT_OK)
        result = json.loads((project / "state.json").read_text(encoding="utf-8"))["verification"]
        self.assertEqual(result["status"], "stale")
        reasons = "；".join(result["reasons"])
        self.assertIn("当前分支 main 与最近会话记录的 feature-x 不一致", reasons)
        self.assertIn("关键文件不存在", reasons)

    def test_verify_resolves_relative_key_files_against_workspace(self):
        plain = self.root / "relproj"
        (plain / "src").mkdir(parents=True)
        (plain / "src" / "main.py").write_text("x = 1\n", encoding="utf-8", newline="\n")
        project, _workspace = self.make_verify_project("相对路径项目", workspace=plain)
        state = json.loads((project / "state.json").read_text(encoding="utf-8"))
        state["files"] = [{"path": "src/main.py", "edits": 2, "sessions": 1}]
        write_json(project / "state.json", state)
        session_path = project / "sessions" / f"{self.sid}.json"
        session = json.loads(session_path.read_text(encoding="utf-8"))
        session["git_branch"] = ""
        write_json(session_path, session)

        code = engine.verify_project(
            "相对路径项目", cwd=str(plain), session_id=self.sid, quiet=True
        )
        self.assertEqual(code, engine.EXIT_OK)
        verification = json.loads((project / "state.json").read_text(encoding="utf-8"))["verification"]
        self.assertEqual(verification["status"], "verified")
        self.assertEqual(verification["files_missing"], [])
        self.assertIn("关键文件 1/1 存在", verification["summary"])

    def test_verify_reports_git_failure_instead_of_clean(self):
        plain = self.root / "gitfail"
        plain.mkdir()
        (plain / "main.py").write_text("x = 1\n", encoding="utf-8", newline="\n")
        project, _workspace = self.make_verify_project("失败项目", workspace=plain)

        def fake_git(workspace, args, timeout=engine.VERIFY_GIT_TIMEOUT):
            if args[0] == "rev-parse":
                return "true", ""
            if args[0] == "status":
                return None, "git 命令超时"
            return None, "unexpected"

        with mock.patch.object(engine, "_run_git", fake_git):
            code = engine.verify_project(
                "失败项目", cwd=str(plain), session_id=self.sid, quiet=True
            )
        self.assertEqual(code, engine.EXIT_OK)
        verification = json.loads((project / "state.json").read_text(encoding="utf-8"))["verification"]
        self.assertEqual(verification["status"], "stale")
        reasons = "；".join(verification["reasons"])
        self.assertIn("git 检查失败", reasons)
        self.assertNotIn("工作区干净", verification["summary"])

    def test_verify_does_not_recreate_removed_project(self):
        plain = self.root / "vanish"
        plain.mkdir()
        (plain / "main.py").write_text("x = 1\n", encoding="utf-8", newline="\n")
        project, _workspace = self.make_verify_project("消失项目", workspace=plain)
        original = engine.build_verification

        def fake_build(*args, **kwargs):
            record = original(*args, **kwargs)
            shutil.rmtree(project)
            return record

        with mock.patch.object(engine, "build_verification", fake_build):
            code = engine.verify_project(
                "消失项目", cwd=str(plain), session_id=self.sid, quiet=True
            )
        self.assertEqual(code, engine.EXIT_SKIP)
        self.assertFalse(project.exists())

    def test_verify_unverifiable_and_non_git_with_files(self):
        empty_dir = self.root / "plain"
        empty_dir.mkdir()
        project, _workspace = self.make_verify_project("纯文件项目", workspace=empty_dir)
        state = json.loads((project / "state.json").read_text(encoding="utf-8"))
        state["files"] = []
        write_json(project / "state.json", state)
        session_path = project / "sessions" / f"{self.sid}.json"
        session = json.loads(session_path.read_text(encoding="utf-8"))
        session["git_branch"] = ""
        write_json(session_path, session)

        code = engine.verify_project(
            "纯文件项目", cwd=str(empty_dir), session_id=self.sid, quiet=True
        )
        self.assertEqual(code, engine.EXIT_OK)
        verification = json.loads((project / "state.json").read_text(encoding="utf-8"))["verification"]
        self.assertEqual(verification["status"], "unverifiable")
        self.assertEqual(verification["label"], "无法验证")
        self.assertTrue(verification["reasons"])

        # A non-git directory with an existing key file still verifies files.
        (empty_dir / "main.py").write_text("x = 1\n", encoding="utf-8", newline="\n")
        state = json.loads((project / "state.json").read_text(encoding="utf-8"))
        state["files"] = [{"path": str(empty_dir / "main.py"), "edits": 2, "sessions": 1}]
        write_json(project / "state.json", state)
        code = engine.verify_project(
            "纯文件项目", cwd=str(empty_dir), session_id=self.sid, quiet=True
        )
        self.assertEqual(code, engine.EXIT_OK)
        verification = json.loads((project / "state.json").read_text(encoding="utf-8"))["verification"]
        self.assertEqual(verification["status"], "verified")
        self.assertIn("关键文件 1/1 存在", verification["summary"])

    def test_verification_survives_rebuild_capture_and_reindex(self):
        plain = self.root / "plain2"
        plain.mkdir()
        (plain / "main.py").write_text("x = 2\n", encoding="utf-8", newline="\n")
        project, _ = self.make_verify_project("保留项目", workspace=plain)
        engine.rebuild_project(project)
        engine.verify_project("保留项目", cwd=str(plain), session_id=self.sid, quiet=True)
        state = json.loads((project / "state.json").read_text(encoding="utf-8"))
        self.assertIn("verification", state)

        engine.rebuild_project(project)
        state = json.loads((project / "state.json").read_text(encoding="utf-8"))
        self.assertIn("verification", state)
        self.assertIn("现场核对", (project / "handoff.md").read_text(encoding="utf-8"))
        self.assertIn("现场核对", (project / "brief.md").read_text(encoding="utf-8"))

        transcript = self.root / f"{self.sid}.jsonl"
        transcript.write_text(
            "\n".join(
                [
                    entry(type="custom-title", customTitle="核对会话"),
                    entry(
                        type="user",
                        origin={"kind": "human"},
                        timestamp="2026-12-12T10:00:00+08:00",
                        cwd=str(plain),
                        message={"content": "继续"},
                    ),
                    entry(
                        type="assistant",
                        timestamp="2026-12-12T10:01:00+08:00",
                        message={"content": "好的"},
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        code = engine.capture_session(
            self.sid,
            project_name="保留项目",
            transcript_path=str(transcript),
            quiet=True,
        )
        self.assertEqual(code, engine.EXIT_OK)
        state = json.loads((project / "state.json").read_text(encoding="utf-8"))
        self.assertIn("verification", state)
        self.assertIn("现场核对", (project / "handoff.md").read_text(encoding="utf-8"))

        engine.reindex_projects()
        self.assertIn("现场核对", (project / "handoff.md").read_text(encoding="utf-8"))

    @unittest.skipUnless(git_available(), "git is not installed")
    def test_verify_cli_json_and_no_write(self):
        project, repo = self.make_verify_project()
        init_git_repo(repo, "main")
        state_before = (project / "state.json").read_text(encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = engine.main(
                [
                    "verify",
                    "--project",
                    "核对项目",
                    "--cwd",
                    str(repo),
                    "--session",
                    self.sid,
                    "--json",
                    "--no-write",
                    "--quiet",
                ]
            )
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["verification"]["status"], "verified")
        self.assertEqual((project / "state.json").read_text(encoding="utf-8"), state_before)

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = engine.main(
                [
                    "verify",
                    "--project",
                    "核对项目",
                    "--cwd",
                    str(repo),
                    "--session",
                    self.sid,
                    "--json",
                    "--quiet",
                ]
            )
        self.assertEqual(code, engine.EXIT_OK)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["ok"])
        self.assertIn("verification", json.loads((project / "state.json").read_text(encoding="utf-8")))

    @unittest.skipUnless(git_available(), "git is not installed")
    def test_verify_tracks_previous_head_and_keeps_dirty_visible(self):
        project, repo = self.make_verify_project()
        init_git_repo(repo, "main")
        engine.rebuild_project(project)

        def current():
            return json.loads((project / "state.json").read_text(encoding="utf-8"))[
                "verification"
            ]

        engine.verify_project(
            "核对项目", cwd=str(repo), session_id=self.sid, quiet=True
        )
        first = current()
        self.assertEqual(first["status"], "verified")
        self.assertFalse(first["head_changed"])
        self.assertFalse(first["git_dirty"])
        first_head = first["workspaces"][0]["git_head"]
        self.assertTrue(first_head)

        # A new commit that does not touch key files changes HEAD only.
        (repo / "notes.txt").write_text("v1\n", encoding="utf-8", newline="\n")
        git_run(repo, "add", "notes.txt")
        git_run(repo, "commit", "-m", "notes")
        engine.verify_project(
            "核对项目", cwd=str(repo), session_id=self.sid, quiet=True
        )
        second = current()
        self.assertEqual(second["status"], "verified")
        self.assertTrue(second["head_changed"])
        self.assertTrue(second["workspaces"][0]["head_changed"])
        self.assertEqual(
            second["workspaces"][0]["previous_git_head"], first_head
        )
        self.assertIn("HEAD 较上次核对发生变化", second["summary"])

        # Same HEAD again clears the notice.
        engine.verify_project(
            "核对项目", cwd=str(repo), session_id=self.sid, quiet=True
        )
        third = current()
        self.assertEqual(third["status"], "verified")
        self.assertFalse(third["head_changed"])
        self.assertNotIn("HEAD 较上次核对发生变化", third["summary"])

        # Dirty workspace stays verified but is structured and shown in summary.
        (repo / "untracked.txt").write_text("x\n", encoding="utf-8", newline="\n")
        engine.verify_project(
            "核对项目", cwd=str(repo), session_id=self.sid, quiet=True
        )
        dirty = current()
        self.assertEqual(dirty["status"], "verified")
        self.assertTrue(dirty["git_dirty"])
        self.assertIn("工作区有未提交改动", dirty["summary"])

        # When stale, dirty status is still visible in the summary.
        (repo / "main.py").write_text("print('v2')\n", encoding="utf-8", newline="\n")
        engine.verify_project(
            "核对项目", cwd=str(repo), session_id=self.sid, quiet=True
        )
        stale = current()
        self.assertEqual(stale["status"], "stale")
        self.assertTrue(stale["git_dirty"])
        self.assertIn("工作区有未提交改动", stale["summary"])
        self.assertTrue(
            any("自上次核对后关键文件有改动" in reason for reason in stale["reasons"])
        )


    @unittest.skipUnless(git_available(), "git is not installed")
    def test_verify_json_sanitizes_paths_by_default_with_local_opt_in(self):
        project, repo = self.make_verify_project()
        init_git_repo(repo, "main")
        engine.rebuild_project(project)

        def run(extra):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = engine.main(
                    [
                        "verify",
                        "--project",
                        "核对项目",
                        "--cwd",
                        str(repo),
                        "--session",
                        self.sid,
                        "--json",
                        "--no-write",
                        "--quiet",
                        *extra,
                    ]
                )
            self.assertEqual(code, engine.EXIT_OK, out.getvalue())
            return json.loads(out.getvalue())["verification"]

        clean = run([])
        text = json.dumps(clean, ensure_ascii=False)
        self.assertNotIn(str(self.root), text)
        self.assertNotIn(str(repo), text)
        self.assertTrue(clean["workspaces"])
        self.assertTrue(
            all(not Path(item["path"]).is_absolute() for item in clean["workspaces"])
        )
        for key in clean.get("file_baseline") or {}:
            self.assertFalse(Path(key).is_absolute(), key)
        for key in ("files_missing", "files_changed"):
            for item in clean.get(key) or []:
                self.assertFalse(Path(item).is_absolute(), item)

        raw = run(["--local-paths"])
        self.assertIn(str(repo), [item["path"] for item in raw["workspaces"]])
        self.assertTrue(
            any(Path(item["path"]).is_absolute() for item in raw["workspaces"])
        )

    def test_verify_budget_shared_across_git_commands_and_workspaces(self):
        ws1 = self.root / "budget-a"
        ws2 = self.root / "budget-b"
        ws1.mkdir()
        ws2.mkdir()
        calls = []
        clock = {"now": 100.0}
        orig_run = engine._run_git
        orig_mono = engine.time.monotonic
        orig_select = engine.select_verify_workspaces

        def fake_mono():
            return clock["now"]

        def fake_run(workspace, args, timeout=2.0):
            calls.append((args, timeout))
            clock["now"] += 1.3
            if args and args[0] == "rev-parse":
                return "true", ""
            return "# branch.head main\n# branch.oid abcdef1\n", ""

        engine.time.monotonic = fake_mono
        engine._run_git = fake_run
        engine.select_verify_workspaces = lambda *a, **k: [
            {"path": str(ws1), "source": "test"},
            {"path": str(ws2), "source": "test"},
        ]
        try:
            record = engine.build_verification(
                self.root,
                {},
                {"verification": {}},
                [],
                timeout=1.5,
                total_timeout=2.5,
            )
        finally:
            engine._run_git = orig_run
            engine.time.monotonic = orig_mono
            engine.select_verify_workspaces = orig_select
        self.assertEqual(len(calls), 2)
        self.assertLess(calls[1][1], 1.0)
        self.assertTrue(record["workspaces"][0]["is_git"])
        self.assertFalse(record["workspaces"][1]["is_git"])
        self.assertEqual(record["workspaces"][1]["git_error"], "核对超时")
        self.assertEqual(record["status"], "stale")



if __name__ == "__main__":
    unittest.main()
