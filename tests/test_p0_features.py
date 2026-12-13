#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P0 回归测试：退出码、锁、索引自愈、目录学习、隐私与首跑命令。"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[1] / "scripts" / "memory_engine.py"
spec = importlib.util.spec_from_file_location("memory_engine", ENGINE)
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)


def entry(**kwargs):
    return json.dumps(kwargs, ensure_ascii=False)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def make_project(
    data: Path,
    name: str,
    session_ids: list[str] | None = None,
    private: bool = False,
    last_at: str = "2026-01-02T10:00:00+08:00",
) -> Path:
    project = data / "projects" / name
    ids = session_ids or []
    write_json(
        project / "project.json",
        {
            "version": 2,
            "name": name,
            "aliases": [],
            "private": private,
            "groups": [
                {
                    "id": f"group-{name}",
                    "name": name,
                    "workspace": rf"D:\work\{name}",
                }
            ],
            "session_ids": ids,
            "updated_at": last_at,
        },
    )
    sessions = []
    for sid in ids:
        sessions.append(
            {
                "session_id": sid,
                "title": f"{name} 会话",
                "last_at": last_at,
                "counts": {"human": 1, "assistant": 1, "tool_use": {}},
                "human_turns": [],
                "asks": [],
                "files": {},
            }
        )
        write_json(project / "sessions" / f"{sid}.json", sessions[-1])
    write_json(
        project / "state.json",
        {
            "project": name,
            "aliases": [],
            "groups": [],
            "goal": f"{name} 的目标",
            "current_work": "",
            "pending_text": "",
            "next_step": "",
            "todos": [],
            "decisions": [],
            "files": [],
            "sessions": sessions,
            "updated_at": last_at,
        },
    )
    return project


class TempDataTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name) / "data"
        self._old_data = engine.DATA_DIR
        engine.DATA_DIR = self.data

    def tearDown(self):
        engine.DATA_DIR = self._old_data
        self.tmp.cleanup()


class CompactNoiseTest(unittest.TestCase):
    def test_strips_resume_instructions_and_transcript_paths(self):
        text = (
            "1. **Primary Request and Intent**\n"
            "把项目接续做稳。\n"
            "If you need specific details from before compaction, read the transcript: "
            r"C:\Users\Sample\.claude\projects\demo\abc.jsonl" "\n"
            "Continue the conversation from where it left off without asking.\n"
            "This session is being continued from a previous conversation.\n"
        )
        compact = engine.parse_compact(text)
        body = compact["sections"]["1"]["text"]
        self.assertIn("把项目接续做稳", body)
        self.assertNotIn("If you need specific details", body)
        self.assertNotIn("Continue the conversation", body)
        self.assertNotIn(".jsonl", body)
        self.assertNotIn("This session is being continued", body)

    def test_tidy_block_cleans_state_text_before_rendering(self):
        text = (
            "正在补测试。\n"
            "Continue the conversation from where it left off without asking.\n"
            r"详见 C:\Users\Sample\.claude\projects\demo\abc.jsonl"
        )
        cleaned = engine.tidy_block(text, 500)
        self.assertIn("正在补测试", cleaned)
        self.assertNotIn("Continue the conversation", cleaned)
        self.assertNotIn(".jsonl", cleaned)


class StateFreshnessTest(unittest.TestCase):
    def old_session(self) -> dict:
        return {
            "session_id": "old",
            "first_at": "2026-01-01T10:00:00+08:00",
            "last_at": "2026-01-01T10:00:00+08:00",
            "human_turns": [{"text": "第一问"}, {"text": "第二问"}],
            "last_assistant": "旧回答",
            "todos": [],
            "compact": {
                "sections": {
                    "1": {"text": "长期目标：把项目接续做稳。"},
                    "7": {"text": "- 旧待办"},
                    "8": {"text": "旧进展"},
                    "9": {"text": "旧下一步"},
                }
            },
        }

    def new_session(self) -> dict:
        return {
            "session_id": "new",
            "first_at": "2026-01-02T10:00:00+08:00",
            "last_at": "2026-01-02T10:00:00+08:00",
            "human_turns": [{"text": "新问题"}],
            "last_assistant": "新进展：刚跑完测试。",
            "todos": [{"content": "新待办：补文档", "status": "pending"}],
            "compact": None,
        }

    def test_newest_live_session_wins_current_work_and_todos(self):
        state = engine.build_state("测试", [], [self.new_session(), self.old_session()])
        self.assertEqual(state["goal"], "长期目标：把项目接续做稳。")
        self.assertIn("新进展", state["current_work"])
        self.assertEqual(state["todos"], ["新待办：补文档"])
        self.assertFalse(state["pending_stale"])
        self.assertEqual(state["next_step"], "")

    def test_next_step_is_dropped_when_it_repeats_pending(self):
        session = self.new_session()
        session["compact"] = {
            "sections": {
                "7": {"text": "- 完成测试"},
                "9": {"text": "完成测试"},
            }
        }
        state = engine.build_state("测试", [], [session])
        self.assertEqual(state["todos"], ["完成测试"])
        self.assertEqual(state["next_step"], "")

    def test_handoff_is_readable_and_bounded(self):
        state = engine.build_state("测试", [], [self.new_session(), self.old_session()])
        card = engine.render_handoff("测试", [], [self.new_session(), self.old_session()], state)
        self.assertTrue(card.startswith("# 测试 · 接续卡片"))
        self.assertIn("长期目标", card)
        self.assertIn("新进展", card)
        self.assertLessEqual(len(card), engine.MAX_HANDOFF_CHARS + 100)


class CaptureP0Test(TempDataTest):
    SID = "cap-p0-0000-0000-0000-000000000000"

    def setUp(self):
        super().setUp()
        self.project = make_project(
            self.data,
            "演示项目",
            session_ids=[self.SID],
            last_at="2026-01-01T10:00:00+08:00",
        )
        self.transcript = Path(self.tmp.name) / f"{self.SID}.jsonl"
        self.transcript.write_text(
            "\n".join(
                [
                    entry(type="custom-title", customTitle="演示会话"),
                    entry(
                        type="user",
                        origin={"kind": "human"},
                        timestamp="2026-01-02T10:00:00+08:00",
                        cwd=r"D:\work\demo",
                        message={"content": "把演示项目跑起来"},
                    ),
                    entry(
                        type="assistant",
                        timestamp="2026-01-02T10:01:00+08:00",
                        message={"content": "已经跑起来了。"},
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )

    def test_unchanged_transcript_returns_skip_code(self):
        first = engine.capture_session(
            self.SID,
            project_name="演示项目",
            transcript_path=str(self.transcript),
            quiet=True,
        )
        self.assertEqual(first, engine.EXIT_OK)
        second = engine.capture_session(
            self.SID,
            project_name="演示项目",
            transcript_path=str(self.transcript),
            quiet=True,
        )
        self.assertEqual(second, engine.EXIT_SKIP)

    def test_unknown_project_returns_skip_code(self):
        code = engine.capture_session(
            self.SID,
            project_name="不存在的项目",
            transcript_path=str(self.transcript),
            quiet=True,
        )
        self.assertEqual(code, engine.EXIT_SKIP)

    def test_capture_learns_the_narrow_workspace(self):
        workspace = r"D:\work\demo-new"
        code = engine.capture_session(
            self.SID,
            project_name="演示项目",
            cwd=workspace,
            transcript_path=str(self.transcript),
            quiet=True,
        )
        self.assertEqual(code, engine.EXIT_OK)
        doc = json.loads(
            (self.project / "project.json").read_text(encoding="utf-8")
        )
        workspaces = {
            str(group.get("workspace")) for group in doc.get("groups") or []
        }
        self.assertIn(engine.normalize_file_path(workspace), workspaces)
        self.assertTrue(all(group.get("id") for group in doc["groups"]))

    def test_answer_raw_is_redacted(self):
        ask_id = "ask-p0"
        path = Path(self.tmp.name) / "ask.jsonl"
        path.write_text(
            "\n".join(
                [
                    entry(
                        type="assistant",
                        timestamp="2026-01-02T10:00:00+08:00",
                        message={
                            "content": [
                                {
                                    "type": "tool_use",
                                    "id": ask_id,
                                    "name": "AskUserQuestion",
                                    "input": {
                                        "questions": [{"question": "用哪个 key？"}]
                                    },
                                }
                            ]
                        },
                    ),
                    entry(
                        type="user",
                        timestamp="2026-01-02T10:01:00+08:00",
                        message={
                            "content": [
                                {
                                    "type": "tool_result",
                                    "tool_use_id": ask_id,
                                    "content": "api_key=abcdefgh12345678",
                                }
                            ]
                        },
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        record = engine.parse_transcript(path)
        answer = record["asks"][0]["answer_raw"]
        self.assertNotIn("abcdefgh12345678", answer)
        self.assertIn("[REDACTED]", answer)


class IndexP0Test(TempDataTest):
    def test_update_index_heals_a_shrunken_index(self):
        project_a = make_project(self.data, "项目甲", ["sid-a"])
        project_b = make_project(self.data, "项目乙", ["sid-b"])
        write_json(self.data / "index.json", {"version": 2, "projects": []})

        state = json.loads((project_b / "state.json").read_text(encoding="utf-8"))
        engine.update_index("项目乙", state, project_b)

        index = json.loads((self.data / "index.json").read_text(encoding="utf-8"))
        self.assertEqual({item["name"] for item in index["projects"]}, {"项目甲", "项目乙"})
        self.assertTrue(project_a.is_dir())

    def test_reindex_refuses_when_any_project_json_is_broken(self):
        make_project(self.data, "正常项目", ["sid-ok"])
        broken = self.data / "projects" / "损坏项目"
        broken.mkdir(parents=True)
        (broken / "project.json").write_text("{not json", encoding="utf-8")

        code = engine.reindex_projects()
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertFalse((self.data / "index.json").exists())

    def test_reindex_refreshes_handoff_cards(self):
        project = make_project(self.data, "正常项目", ["sid-ok"])
        self.assertFalse((project / "handoff.md").exists())

        code = engine.reindex_projects()
        self.assertEqual(code, engine.EXIT_OK)
        handoff = (project / "handoff.md").read_text(encoding="utf-8")
        self.assertIn("正常项目 · 接续卡片", handoff)
        self.assertIn("正常项目 的目标", handoff)

    def test_private_project_is_not_indexed(self):
        project = make_project(self.data, "私密项目", ["sid-secret"], private=True)
        state = json.loads((project / "state.json").read_text(encoding="utf-8"))
        engine.update_index("私密项目", state, project)

        index = json.loads((self.data / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["projects"], [])
        # Capture still resolves the private project by id; only injection is off.
        found = engine.resolve_capture_project("sid-secret", "")
        self.assertIsNotNone(found)
        self.assertEqual(found[1]["name"], "私密项目")


class SessionsP1Test(TempDataTest):
    def test_sessions_are_newest_first_and_mark_the_current_one(self):
        project = make_project(
            self.data, "会话项目", ["sid-old", "sid-new"], last_at="2026-01-01T10:00:00+08:00"
        )
        old = json.loads(
            (project / "sessions" / "sid-old.json").read_text(encoding="utf-8")
        )
        old.update({"title": "旧会话", "last_at": "2026-01-01T10:00:00+08:00"})
        write_json(project / "sessions" / "sid-old.json", old)

        new = json.loads(
            (project / "sessions" / "sid-new.json").read_text(encoding="utf-8")
        )
        new.update({"title": "新会话", "last_at": "2026-01-02T10:00:00+08:00"})
        write_json(project / "sessions" / "sid-new.json", new)

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.list_sessions("会话项目", current="sid-new")

        self.assertEqual(code, engine.EXIT_OK)
        text = output.getvalue()
        self.assertIn("会话 2 个", text)
        self.assertLess(text.index("新会话"), text.index("旧会话"))
        current_line = next(line for line in text.splitlines() if "新会话" in line)
        self.assertIn("← 当前", current_line)

    def test_unknown_project_returns_error(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.list_sessions("没有这个项目")
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertIn("没有找到项目", output.getvalue())


class LifecycleP0Test(TempDataTest):
    def test_init_creates_project_then_refuses_duplicate(self):
        code = engine.init_project("新项目", cwd=r"D:\work\new")
        self.assertEqual(code, engine.EXIT_OK)
        project = self.data / "projects" / "新项目"
        self.assertTrue((project / "project.json").is_file())
        self.assertTrue((project / "handoff.md").is_file())
        doc = json.loads((project / "project.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["groups"][0]["workspace"], r"d:\work\new")

        again = engine.init_project("新项目", cwd=r"D:\work\new")
        self.assertEqual(again, engine.EXIT_SKIP)

    def test_forget_previews_then_deletes_with_yes(self):
        project = make_project(self.data, "待删项目", ["sid-del"])
        write_json(
            self.data / "links.json",
            {"version": 1, "links": {"sid-del": {"project": "待删项目"}}},
        )

        preview = engine.forget_project("待删项目", yes=False)
        self.assertEqual(preview, engine.EXIT_SKIP)
        self.assertTrue(project.is_dir())

        code = engine.forget_project("待删项目", yes=True)
        self.assertEqual(code, engine.EXIT_OK)
        self.assertFalse(project.exists())
        links = json.loads(
            (self.data / "links.json").read_text(encoding="utf-8")
        )
        self.assertNotIn("sid-del", links["links"])


class LockTest(TempDataTest):
    def test_lock_has_owner_metadata_and_excludes_a_second_holder(self):
        first = engine.acquire_capture_lock()
        self.assertIsNotNone(first)
        try:
            self.assertIsNone(engine.acquire_capture_lock())
        finally:
            engine.release_capture_lock(first)

        # Windows keeps a locked byte unreadable, so inspect the metadata after release.
        owner = json.loads(
            (self.data / engine.CAPTURE_LOCK_NAME).read_text(encoding="utf-8")
        )
        self.assertEqual(owner["pid"], __import__("os").getpid())
        self.assertTrue(owner["token"])

        second = engine.acquire_capture_lock()
        self.assertIsNotNone(second)
        engine.release_capture_lock(second)


class MembershipP0Test(TempDataTest):
    SID = "mov-p0-0000-0000-0000-000000000000"

    def setUp(self):
        super().setUp()
        self.old_project = make_project(self.data, "旧项目", [self.SID])
        self.new_project = make_project(self.data, "新项目", [])
        write_json(
            self.data / "links.json",
            {"version": 1, "links": {self.SID: {"project": "旧项目"}}},
        )
        transcripts = Path(self.tmp.name) / "transcripts" / "demo"
        transcripts.mkdir(parents=True)
        self.transcript = transcripts / f"{self.SID}.jsonl"
        self.transcript.write_text(
            "\n".join(
                [
                    entry(type="custom-title", customTitle="移动会话"),
                    entry(
                        type="user",
                        origin={"kind": "human"},
                        timestamp="2026-01-02T10:00:00+08:00",
                        cwd=r"D:\work\demo",
                        message={"content": "移一下"},
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        self._old_projects = engine.CLAUDE_PROJECTS
        engine.CLAUDE_PROJECTS = Path(self.tmp.name) / "transcripts"

    def tearDown(self):
        engine.CLAUDE_PROJECTS = self._old_projects
        super().tearDown()

    def test_same_project_relink_clears_removed_marker(self):
        self.assertEqual(
            engine.remove_session(self.SID, quiet=True), engine.EXIT_OK
        )
        self.assertTrue(
            (self.old_project / "removed" / f"{self.SID}.json").is_file()
        )

        code = engine.move_session(self.SID, "旧项目", quiet=True)
        self.assertEqual(code, engine.EXIT_OK)
        self.assertFalse(
            (self.old_project / "removed" / f"{self.SID}.json").exists()
        )
        self.assertTrue(
            (self.old_project / "sessions" / f"{self.SID}.json").is_file()
        )

    def test_remove_unknown_session_returns_skip(self):
        code = engine.remove_session("nobody-0000", quiet=True)
        self.assertEqual(code, engine.EXIT_SKIP)

    def test_move_to_unknown_project_keeps_the_link(self):
        code = engine.move_session(self.SID, "不存在的项目", quiet=True)
        self.assertEqual(code, engine.EXIT_ERROR)
        links = json.loads(
            (self.data / "links.json").read_text(encoding="utf-8")
        )
        self.assertEqual(links["links"][self.SID]["project"], "旧项目")


class HistoryUndoP1Test(TempDataTest):
    SID = "sid-history-0001"

    def setUp(self):
        super().setUp()
        self.first = make_project(self.data, "甲项目", [self.SID])
        self.second = make_project(self.data, "乙项目")
        write_json(
            self.data / "links.json",
            {
                "version": 1,
                "links": {self.SID: {"project": "甲项目", "at": "2026-01-01T09:00:00+08:00"}},
            },
        )
        self._old_projects = engine.CLAUDE_PROJECTS
        engine.CLAUDE_PROJECTS = Path(self.tmp.name) / "transcripts"

    def tearDown(self):
        engine.CLAUDE_PROJECTS = self._old_projects
        super().tearDown()

    def read_links(self):
        return json.loads((self.data / "links.json").read_text(encoding="utf-8"))[
            "links"
        ]

    def test_move_records_history_and_undo_moves_it_back(self):
        self.assertEqual(
            engine.move_session(self.SID, "乙项目", quiet=True, no_capture=True),
            engine.EXIT_OK,
        )
        self.assertTrue((self.second / "sessions" / f"{self.SID}.json").is_file())
        self.assertEqual(self.read_links()[self.SID]["project"], "乙项目")

        self.assertEqual(engine.undo_last(), engine.EXIT_OK)

        self.assertTrue((self.first / "sessions" / f"{self.SID}.json").is_file())
        self.assertFalse((self.second / "sessions" / f"{self.SID}.json").exists())
        link = self.read_links()[self.SID]
        self.assertEqual(link["project"], "甲项目")
        self.assertEqual(link["at"], "2026-01-01T09:00:00+08:00")
        self.assertEqual(engine.load_undo_stack(), [])

        lines = (self.data / "operations.ndjson").read_text(encoding="utf-8").splitlines()
        actions = [json.loads(line)["action"] for line in lines]
        self.assertEqual(actions, ["move", "undo"])

    def test_remove_then_undo_restores_the_archive_and_link(self):
        self.assertEqual(engine.remove_session(self.SID, quiet=True), engine.EXIT_OK)
        self.assertTrue((self.first / "removed" / f"{self.SID}.json").is_file())

        self.assertEqual(engine.undo_last(), engine.EXIT_OK)

        self.assertTrue((self.first / "sessions" / f"{self.SID}.json").is_file())
        self.assertFalse((self.first / "removed" / f"{self.SID}.json").exists())
        self.assertEqual(self.read_links()[self.SID]["project"], "甲项目")

    def test_forget_keeps_a_backup_and_undo_restores_it(self):
        self.assertEqual(engine.forget_project("甲项目", yes=True), engine.EXIT_OK)
        self.assertFalse(self.first.exists())
        deleted = list((self.data / "backups" / "deleted").glob("*甲项目"))
        self.assertEqual(len(deleted), 1)
        self.assertNotIn(self.SID, self.read_links())

        self.assertEqual(engine.undo_last(), engine.EXIT_OK)

        restored = self.data / "projects" / "甲项目"
        self.assertTrue((restored / "project.json").is_file())
        self.assertEqual(self.read_links()[self.SID]["project"], "甲项目")
        index = json.loads((self.data / "index.json").read_text(encoding="utf-8"))
        self.assertIn("甲项目", [item["name"] for item in index["projects"]])

    def test_history_shows_newest_first_and_marks_undoable(self):
        engine.record_operation("move", "第一条", {"session_id": "a"})
        engine.record_operation("remove", "第二条", {"session_id": "b"})
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            engine.show_history(5)
        text = output.getvalue()
        self.assertIn("共 2 条，可撤回 2 条", text)
        self.assertLess(text.index("第二条"), text.index("第一条"))
        self.assertIn("[可撤回]", text)

    def test_init_undo_removes_the_new_project(self):
        self.assertEqual(engine.init_project("新项目"), engine.EXIT_OK)
        project = self.data / "projects" / "新项目"
        self.assertTrue((project / "project.json").is_file())

        self.assertEqual(engine.undo_last(), engine.EXIT_OK)

        self.assertFalse(project.exists())
        deleted = list((self.data / "backups" / "deleted").glob("*新项目"))
        self.assertEqual(len(deleted), 1)

    def test_init_undo_refuses_a_recreated_project(self):
        self.assertEqual(engine.init_project("新项目"), engine.EXIT_OK)
        project = self.data / "projects" / "新项目"
        doc = json.loads((project / "project.json").read_text(encoding="utf-8"))
        doc["created_at"] = "2026-12-12T23:00:00+08:00"
        write_json(project / "project.json", doc)

        self.assertEqual(engine.undo_last(), engine.EXIT_ERROR)

        self.assertTrue((project / "project.json").is_file())
        self.assertEqual(len(engine.load_undo_stack()), 1)

    def test_private_undo_restores_the_previous_flag(self):
        self.assertEqual(
            engine.set_project_private("甲项目", True), engine.EXIT_OK
        )
        doc = json.loads((self.first / "project.json").read_text(encoding="utf-8"))
        self.assertTrue(doc["private"])

        self.assertEqual(engine.undo_last(), engine.EXIT_OK)

        doc = json.loads((self.first / "project.json").read_text(encoding="utf-8"))
        self.assertFalse(doc["private"])

    def test_undo_with_an_empty_stack_skips(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.undo_last()
        self.assertEqual(code, engine.EXIT_SKIP)
        self.assertIn("没有可撤回的操作", output.getvalue())


class RenameArchiveP1Test(TempDataTest):
    SID = "sid-rename-0001"

    def setUp(self):
        super().setUp()
        self.first = make_project(self.data, "甲项目", [self.SID])
        self.second = make_project(self.data, "乙项目")
        write_json(
            self.data / "links.json",
            {
                "version": 1,
                "links": {
                    self.SID: {
                        "project": "甲项目",
                        "at": "2026-01-01T09:00:00+08:00",
                    }
                },
            },
        )
        self._old_projects = engine.CLAUDE_PROJECTS
        engine.CLAUDE_PROJECTS = Path(self.tmp.name) / "transcripts"

    def tearDown(self):
        engine.CLAUDE_PROJECTS = self._old_projects
        super().tearDown()

    def read_json(self, path: Path):
        return json.loads(path.read_text(encoding="utf-8"))

    def read_links(self):
        return self.read_json(self.data / "links.json")["links"]

    def project_names(self):
        names, _broken = engine.collect_index_entries()
        return [item["name"] for item in names]

    def test_rename_moves_the_folder_and_keeps_the_old_name(self):
        self.assertEqual(
            engine.rename_project("甲项目", "丙项目", quiet=True), engine.EXIT_OK
        )

        renamed = self.data / "projects" / "丙项目"
        self.assertTrue((renamed / "project.json").is_file())
        self.assertFalse(self.first.exists())
        doc = self.read_json(renamed / "project.json")
        self.assertEqual(doc["name"], "丙项目")
        self.assertIn("甲项目", doc["aliases"])
        self.assertEqual(self.read_links()[self.SID]["project"], "丙项目")
        self.assertEqual(set(self.project_names()), {"丙项目", "乙项目"})
        self.assertEqual(
            engine.find_project_doc("甲项目")[1]["name"], "丙项目"
        )

    def test_rename_accepts_an_alias_as_the_old_name(self):
        doc = self.read_json(self.first / "project.json")
        doc["aliases"] = ["甲"]
        write_json(self.first / "project.json", doc)

        self.assertEqual(
            engine.rename_project("甲", "丙项目", quiet=True), engine.EXIT_OK
        )

        new_doc = self.read_json(self.data / "projects" / "丙项目" / "project.json")
        self.assertEqual(new_doc["name"], "丙项目")
        self.assertIn("甲", new_doc["aliases"])
        self.assertIn("甲项目", new_doc["aliases"])
        self.assertEqual(self.read_links()[self.SID]["project"], "丙项目")

    def test_rename_refuses_a_name_already_in_use(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.rename_project("甲项目", "乙项目")
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertIn("已被项目", output.getvalue())
        self.assertTrue((self.first / "project.json").is_file())
        self.assertEqual(self.read_links()[self.SID]["project"], "甲项目")

    def test_rename_refuses_an_invalid_windows_name(self):
        self.assertEqual(
            engine.rename_project("甲项目", "CON", quiet=True), engine.EXIT_ERROR
        )
        self.assertTrue((self.first / "project.json").is_file())

    def test_rename_to_the_same_name_skips(self):
        self.assertEqual(
            engine.rename_project("甲项目", "甲项目", quiet=True), engine.EXIT_SKIP
        )
        self.assertTrue((self.first / "project.json").is_file())

    def test_rename_undo_restores_name_folder_and_links(self):
        self.assertEqual(
            engine.rename_project("甲项目", "丙项目", quiet=True), engine.EXIT_OK
        )
        self.assertEqual(engine.undo_last(), engine.EXIT_OK)

        self.assertTrue((self.first / "project.json").is_file())
        self.assertFalse((self.data / "projects" / "丙项目").exists())
        doc = self.read_json(self.first / "project.json")
        self.assertEqual(doc["name"], "甲项目")
        self.assertEqual(doc["aliases"], [])
        self.assertEqual(self.read_links()[self.SID]["project"], "甲项目")
        self.assertEqual(set(self.project_names()), {"甲项目", "乙项目"})

    def test_archive_hides_the_project_and_parks_its_links(self):
        self.assertEqual(
            engine.set_project_archived("甲项目", True, quiet=True), engine.EXIT_OK
        )

        doc = self.read_json(self.first / "project.json")
        self.assertTrue(doc["archived"])
        self.assertIn(self.SID, doc["archived_links"])
        self.assertTrue((self.first / "sessions" / f"{self.SID}.json").is_file())
        self.assertNotIn(self.SID, self.read_links())
        self.assertEqual(self.project_names(), ["乙项目"])

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            engine.list_projects()
        text = output.getvalue()
        self.assertIn("已归档", text)
        self.assertIn("甲项目", text)
        self.assertIn("乙项目", text)

    def test_archived_project_refuses_new_sessions(self):
        self.assertEqual(
            engine.set_project_archived("甲项目", True, quiet=True), engine.EXIT_OK
        )

        self.assertEqual(
            engine.move_session(
                "sid-new", "甲项目", quiet=True, no_capture=True
            ),
            engine.EXIT_ERROR,
        )
        write_json(self.first / "removed" / "sid-old.json", {"session_id": "sid-old"})
        self.assertEqual(
            engine.restore_session("sid-old", "甲项目", quiet=True), engine.EXIT_SKIP
        )

    def test_unarchive_restores_links_and_index(self):
        self.assertEqual(
            engine.set_project_archived("甲项目", True, quiet=True), engine.EXIT_OK
        )
        self.assertEqual(
            engine.set_project_archived("甲项目", False, quiet=True), engine.EXIT_OK
        )

        doc = self.read_json(self.first / "project.json")
        self.assertNotIn("archived", doc)
        self.assertNotIn("archived_links", doc)
        self.assertEqual(self.read_links()[self.SID]["project"], "甲项目")
        self.assertIn("甲项目", self.project_names())

    def test_unarchive_skips_sessions_that_left_the_project(self):
        self.assertEqual(
            engine.set_project_archived("甲项目", True, quiet=True), engine.EXIT_OK
        )
        doc = self.read_json(self.first / "project.json")
        doc["session_ids"] = ["other-sid"]
        write_json(self.first / "project.json", doc)

        self.assertEqual(
            engine.set_project_archived("甲项目", False, quiet=True), engine.EXIT_OK
        )

        self.assertNotIn(self.SID, self.read_links())
        self.assertNotIn("archived_links", self.read_json(self.first / "project.json"))

    def test_archive_twice_skips(self):
        self.assertEqual(
            engine.set_project_archived("甲项目", True, quiet=True), engine.EXIT_OK
        )
        self.assertEqual(
            engine.set_project_archived("甲项目", True, quiet=True), engine.EXIT_SKIP
        )

    def test_archive_undo_restores_the_previous_state(self):
        self.assertEqual(
            engine.set_project_archived("甲项目", True, quiet=True), engine.EXIT_OK
        )
        self.assertEqual(engine.undo_last(), engine.EXIT_OK)

        doc = self.read_json(self.first / "project.json")
        self.assertNotIn("archived", doc)
        self.assertEqual(self.read_links()[self.SID]["project"], "甲项目")
        self.assertIn("甲项目", self.project_names())

    def test_archive_refuses_a_broken_links_file(self):
        (self.data / "links.json").write_text(
            json.dumps({"version": 1, "links": []}), encoding="utf-8"
        )

        self.assertEqual(
            engine.set_project_archived("甲项目", True, quiet=True), engine.EXIT_ERROR
        )

        doc = self.read_json(self.first / "project.json")
        self.assertFalse(doc.get("archived"))
        self.assertEqual(
            self.read_json(self.data / "links.json")["links"], []
        )

    def test_renaming_an_archived_project_updates_its_parked_links(self):
        self.assertEqual(
            engine.set_project_archived("甲项目", True, quiet=True), engine.EXIT_OK
        )
        self.assertEqual(
            engine.rename_project("甲项目", "丙项目", quiet=True), engine.EXIT_OK
        )

        renamed = self.data / "projects" / "丙项目"
        doc = self.read_json(renamed / "project.json")
        self.assertEqual(doc["name"], "丙项目")
        self.assertEqual(doc["archived_links"][self.SID]["project"], "丙项目")

        self.assertEqual(
            engine.set_project_archived("丙项目", False, quiet=True), engine.EXIT_OK
        )
        self.assertEqual(self.read_links()[self.SID]["project"], "丙项目")

    def test_doctor_reports_links_to_archived_and_missing_projects(self):
        self.assertEqual(
            engine.set_project_archived("甲项目", True, quiet=True), engine.EXIT_OK
        )
        links = self.read_links()
        links["sid-missing"] = {"project": "不存在的项目"}
        links["sid-archived"] = {"project": "甲项目"}
        write_json(self.data / "links.json", {"version": 1, "links": links})

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.doctor()

        text = output.getvalue()
        self.assertEqual(code, engine.EXIT_OK)
        self.assertIn("指向已归档项目", text)
        self.assertIn("指向不存在的项目", text)
        self.assertIn("已归档", text)


class AliasSetdirP1Test(TempDataTest):
    SID = "sid-alias-0001"

    def setUp(self):
        super().setUp()
        self.first = make_project(self.data, "甲项目", [self.SID])
        self.second = make_project(self.data, "乙项目")
        write_json(
            self.data / "links.json",
            {
                "version": 1,
                "links": {
                    self.SID: {
                        "project": "甲项目",
                        "at": "2026-01-01T09:00:00+08:00",
                    }
                },
            },
        )
        self.ws1 = Path(self.tmp.name) / "ws-一"
        self.ws2 = Path(self.tmp.name) / "ws-二"
        self.ws3 = Path(self.tmp.name) / "ws-三"
        for path in (self.ws1, self.ws2, self.ws3):
            path.mkdir()

    def read_json(self, path: Path):
        return json.loads(path.read_text(encoding="utf-8"))

    def read_links(self):
        return self.read_json(self.data / "links.json")["links"]

    def write_project(self, path: Path, **changes):
        doc = self.read_json(path / "project.json")
        doc.update(changes)
        write_json(path / "project.json", doc)

    def path_keys(self, values):
        return [engine.norm_path(str(value)) for value in values]

    def test_alias_add_list_and_remove(self):
        self.assertEqual(
            engine.set_project_alias("甲项目", "甲", "add", quiet=True),
            engine.EXIT_OK,
        )
        doc = self.read_json(self.first / "project.json")
        self.assertEqual(doc["aliases"], ["甲"])
        self.assertEqual(engine.find_project_doc("甲")[1]["name"], "甲项目")
        self.assertIn("甲", self.read_json(self.first / "state.json")["aliases"])

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.set_project_alias("甲项目", action="list")
        self.assertEqual(code, engine.EXIT_OK)
        self.assertIn("显式别名：甲", output.getvalue())

        self.assertEqual(
            engine.set_project_alias("甲项目", "甲", "add", quiet=True),
            engine.EXIT_SKIP,
        )
        self.assertEqual(
            engine.set_project_alias("甲项目", "甲", "remove", quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(self.read_json(self.first / "project.json")["aliases"], [])
        self.assertIsNone(engine.find_project_doc("甲"))

    def test_alias_ignores_whitespace_and_case_when_comparing(self):
        self.assertEqual(
            engine.set_project_alias("甲项目", "  旧的  项目 ", "add", quiet=True),
            engine.EXIT_OK,
        )
        doc = self.read_json(self.first / "project.json")
        self.assertEqual(doc["aliases"], ["旧的 项目"])
        self.assertEqual(
            engine.find_project_doc("旧的项目")[1]["name"], "甲项目"
        )
        self.assertEqual(
            engine.set_project_alias("甲项目", "旧的项目", "add", quiet=True),
            engine.EXIT_SKIP,
        )

    def test_alias_refuses_names_owned_by_another_project(self):
        self.write_project(self.second, aliases=["乙"])
        for alias in ("乙项目", "乙"):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = engine.set_project_alias("甲项目", alias, "add")
            self.assertEqual(code, engine.EXIT_ERROR)
            self.assertIn("已被项目", output.getvalue())
        self.assertEqual(self.read_json(self.first / "project.json")["aliases"], [])

    def test_alias_refuses_its_own_name_and_group_name(self):
        self.assertEqual(
            engine.set_project_alias("甲项目", "甲项目", "add", quiet=True),
            engine.EXIT_ERROR,
        )
        self.write_project(
            self.first,
            groups=[
                {
                    "id": "group-甲",
                    "name": "甲分组",
                    "workspace": r"D:\work\甲项目",
                }
            ],
        )
        self.assertEqual(
            engine.set_project_alias("甲项目", "甲分组", "add", quiet=True),
            engine.EXIT_SKIP,
        )

    def test_removing_a_group_name_points_at_setdir(self):
        self.write_project(
            self.first,
            groups=[
                {
                    "id": "group-甲",
                    "name": "甲分组",
                    "workspace": r"D:\work\甲项目",
                }
            ],
        )
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.set_project_alias("甲项目", "甲分组", "remove")
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertIn("setdir", output.getvalue())
        self.assertEqual(engine.find_project_doc("甲分组")[1]["name"], "甲项目")

    def test_alias_remove_rewrites_links_and_undo_restores_both(self):
        self.assertEqual(
            engine.set_project_alias("甲项目", "甲", "add", quiet=True),
            engine.EXIT_OK,
        )
        links = self.read_links()
        links[self.SID]["project"] = "甲"
        write_json(self.data / "links.json", {"version": 1, "links": links})

        self.assertEqual(
            engine.set_project_alias("甲项目", "甲", "remove", quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(self.read_links()[self.SID]["project"], "甲项目")

        self.assertEqual(engine.undo_last(), engine.EXIT_OK)
        self.assertIn("甲", self.read_json(self.first / "project.json")["aliases"])
        self.assertEqual(self.read_links()[self.SID]["project"], "甲")

    def test_alias_undo_keeps_aliases_added_after_it(self):
        self.assertEqual(
            engine.set_project_alias("甲项目", "甲", "add", quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(
            engine.set_project_alias("甲项目", "旧的项目", "add", quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(engine.undo_last(), engine.EXIT_OK)
        self.assertEqual(
            self.read_json(self.first / "project.json")["aliases"], ["甲"]
        )

    def test_alias_undo_refuses_a_recreated_project(self):
        self.write_project(self.first, created_at="2026-01-01T00:00:00+08:00")
        self.assertEqual(
            engine.set_project_alias("甲项目", "甲", "add", quiet=True),
            engine.EXIT_OK,
        )
        self.write_project(self.first, created_at="2026-02-02T00:00:00+08:00")
        self.assertEqual(engine.undo_last(), engine.EXIT_ERROR)
        self.assertIn("甲", self.read_json(self.first / "project.json")["aliases"])

    def test_setdir_add_routes_a_new_cwd(self):
        self.assertIsNone(
            engine.resolve_capture_project("sid-new", str(self.ws1))
        )
        self.assertEqual(
            engine.set_project_dir("甲项目", str(self.ws1), "add", quiet=True),
            engine.EXIT_OK,
        )
        doc = self.read_json(self.first / "project.json")
        self.assertEqual(len([g for g in doc["groups"] if g.get("workspace")]), 2)
        self.assertNotIn("workspace_optouts", doc)
        found = engine.resolve_capture_project("sid-new", str(self.ws1))
        self.assertEqual(found[1]["name"], "甲项目")
        self.assertEqual(
            engine.set_project_dir("甲项目", str(self.ws1), "add", quiet=True),
            engine.EXIT_SKIP,
        )

    def test_setdir_rejects_relative_broad_and_duplicate_paths(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(
                engine.set_project_dir("甲项目", "work", "add"), engine.EXIT_ERROR
            )
            self.assertIn("绝对路径", output.getvalue())

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(
                engine.set_project_dir("甲项目", str(engine.DEFAULT_DATA_DIR.parent), "add"),
                engine.EXIT_ERROR,
            )
            self.assertIn("太宽", output.getvalue())

        duplicate = str(self.ws1).upper().replace("\\", "/")
        self.assertEqual(
            engine.set_project_dir("甲项目", str(self.ws1), "add", quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(
            engine.set_project_dir("乙项目", duplicate, "add", quiet=True),
            engine.EXIT_ERROR,
        )
        second_doc = self.read_json(self.second / "project.json")
        self.assertEqual(len([g for g in second_doc["groups"] if g.get("workspace")]), 1)

    def test_setdir_remove_blocks_capture_from_learning_it_back(self):
        workspace = str(self.ws1)
        self.assertEqual(
            engine.set_project_dir("甲项目", workspace, "add", quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(
            engine.set_project_dir("甲项目", workspace, "remove", quiet=True),
            engine.EXIT_OK,
        )
        doc = self.read_json(self.first / "project.json")
        self.assertTrue(
            all(
                engine.norm_path(g.get("workspace") or "") != engine.norm_path(workspace)
                for g in doc["groups"]
            )
        )
        self.assertIn(engine.norm_path(workspace), self.path_keys(doc["workspace_optouts"]))
        self.assertIsNone(engine.resolve_capture_project("sid-new", workspace))
        self.assertEqual(
            engine.learn_workspace([], workspace, "甲项目", doc["workspace_optouts"]),
            [],
        )
        self.assertEqual(
            engine.learn_workspace(
                [], workspace + r"\子目录", "甲项目", doc["workspace_optouts"]
            ),
            [],
        )
        self.assertEqual(
            engine.set_project_dir("甲项目", workspace, "remove", quiet=True),
            engine.EXIT_SKIP,
        )

    def test_setdir_remove_undo_restores_group_and_optouts(self):
        workspace = str(self.ws1)
        self.assertEqual(
            engine.set_project_dir("甲项目", workspace, "add", quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(
            engine.set_project_dir("甲项目", workspace, "remove", quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(engine.undo_last(), engine.EXIT_OK)

        doc = self.read_json(self.first / "project.json")
        workspaces = [g.get("workspace") for g in doc["groups"] if g.get("workspace")]
        self.assertIn(engine.norm_path(workspace), self.path_keys(workspaces))
        self.assertNotIn("workspace_optouts", doc)
        self.assertEqual(
            engine.resolve_capture_project("sid-new", workspace)[1]["name"],
            "甲项目",
        )

    def test_setdir_replace_keeps_one_directory_and_opts_out_the_rest(self):
        self.assertEqual(
            engine.set_project_dir("甲项目", str(self.ws1), "add", quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(
            engine.set_project_dir("甲项目", str(self.ws3), "replace", quiet=True),
            engine.EXIT_OK,
        )
        doc = self.read_json(self.first / "project.json")
        workspaces = [g.get("workspace") for g in doc["groups"] if g.get("workspace")]
        self.assertEqual(self.path_keys(workspaces), [engine.norm_path(str(self.ws3))])
        self.assertIn(engine.norm_path(str(self.ws1)), self.path_keys(doc["workspace_optouts"]))
        self.assertIn(engine.norm_path(r"D:\work\甲项目"), self.path_keys(doc["workspace_optouts"]))
        self.assertNotIn(engine.norm_path(str(self.ws3)), self.path_keys(doc.get("workspace_optouts", [])))

    def test_setdir_clear_keeps_label_groups_and_opts_out_every_directory(self):
        self.write_project(
            self.first,
            groups=[
                {
                    "id": "group-甲",
                    "name": "甲分组",
                    "workspace": str(self.ws1),
                },
                {"id": "label-only", "name": "甲标签"},
            ],
        )
        self.assertEqual(
            engine.set_project_dir("甲项目", mode="clear", quiet=True),
            engine.EXIT_OK,
        )
        doc = self.read_json(self.first / "project.json")
        self.assertEqual(
            [g for g in doc["groups"] if g.get("workspace")], []
        )
        self.assertEqual(
            [g["id"] for g in doc["groups"]], ["label-only"]
        )
        self.assertIn(engine.norm_path(str(self.ws1)), self.path_keys(doc["workspace_optouts"]))
        self.assertEqual(engine.find_project_doc("甲标签")[1]["name"], "甲项目")
        self.assertIsNone(engine.find_project_doc("甲分组"))

    def test_setdir_undo_keeps_a_later_added_directory(self):
        self.assertEqual(
            engine.set_project_dir("甲项目", str(self.ws1), "add", quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(
            engine.set_project_dir("甲项目", str(self.ws2), "add", quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(engine.undo_last(), engine.EXIT_OK)
        doc = self.read_json(self.first / "project.json")
        workspaces = [g.get("workspace") for g in doc["groups"] if g.get("workspace")]
        self.assertIn(engine.norm_path(str(self.ws1)), self.path_keys(workspaces))
        self.assertNotIn(engine.norm_path(str(self.ws2)), self.path_keys(workspaces))

    def test_setdir_list_prints_directories_and_optouts(self):
        self.assertEqual(
            engine.set_project_dir("甲项目", str(self.ws1), "add", quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(
            engine.set_project_dir("甲项目", str(self.ws1), "remove", quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(
            engine.set_project_dir("甲项目", str(self.ws2), "add", quiet=True),
            engine.EXIT_OK,
        )
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.set_project_dir("甲项目", mode="list")
        text = output.getvalue()
        self.assertEqual(code, engine.EXIT_OK)
        self.assertIn(engine.norm_path(str(self.ws2)), engine.norm_path(text))
        self.assertIn("已排除的目录", text)
        self.assertIn(engine.norm_path(str(self.ws1)), engine.norm_path(text))


class ManualP1Test(TempDataTest):
    def setUp(self):
        super().setUp()
        self.project = make_project(self.data, "手写项目", ["sid-manual-1"])
        engine.rebuild_project(self.project)
        self.brief = self.project / "brief.md"

    def test_set_show_append_clear_keeps_auto_sections(self):
        code = engine.set_project_manual(
            "手写项目", "set", "第一条约束\n第二条约束", quiet=True
        )
        self.assertEqual(code, engine.EXIT_OK)
        self.assertEqual(
            engine.read_manual(self.brief), "第一条约束\n第二条约束"
        )
        brief = self.brief.read_text(encoding="utf-8")
        self.assertIn("<!-- AUTO:BEGIN -->", brief)
        self.assertIn("第一条约束", brief)

        # A later rebuild (as capture does) must preserve the hand-written block.
        engine.rebuild_project(self.project)
        self.assertEqual(
            engine.read_manual(self.brief), "第一条约束\n第二条约束"
        )

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.set_project_manual("手写项目", "show")
        self.assertEqual(code, engine.EXIT_OK)
        self.assertIn("第一条约束", output.getvalue())
        self.assertIn("brief.md", output.getvalue())

        code = engine.set_project_manual(
            "手写项目", "append", "第三条", quiet=True
        )
        self.assertEqual(code, engine.EXIT_OK)
        self.assertEqual(
            engine.read_manual(self.brief), "第一条约束\n第二条约束\n\n第三条"
        )

        code = engine.set_project_manual("手写项目", "clear", quiet=True)
        self.assertEqual(code, engine.EXIT_OK)
        self.assertEqual(
            engine.read_manual(self.brief), engine.DEFAULT_MANUAL
        )

    def test_manual_rejects_empty_marker_and_oversize(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.set_project_manual("手写项目", "set", "", quiet=True)
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertIn("不能为空", output.getvalue())

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.set_project_manual(
                "手写项目", "set", "坏 <!-- MANUAL:END --> 标记", quiet=True
            )
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertIn("MANUAL 标记", output.getvalue())

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.set_project_manual(
                "手写项目",
                "set",
                "长" * (engine.MAX_MANUAL_CHARS + 1),
                quiet=True,
            )
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertIn("太长", output.getvalue())

    def test_manual_undo_restores_previous_and_refuses_later_edit(self):
        self.assertEqual(
            engine.set_project_manual("手写项目", "set", "初始说明", quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(
            engine.set_project_manual("手写项目", "set", "更新说明", quiet=True),
            engine.EXIT_OK,
        )
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.undo_last()
        self.assertEqual(code, engine.EXIT_OK, output.getvalue())
        self.assertEqual(engine.read_manual(self.brief), "初始说明")

        # A later hand edit is not part of the undo record; undo must refuse.
        self.assertEqual(
            engine.set_project_manual("手写项目", "set", "待撤回", quiet=True),
            engine.EXIT_OK,
        )
        engine.write_manual(self.brief, "后来手工改的内容")
        engine.rebuild_project(self.project)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.undo_last()
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertIn("未撤回", output.getvalue())
        self.assertEqual(engine.read_manual(self.brief), "后来手工改的内容")


class MergeP1Test(TempDataTest):
    SOURCE = "甲项目"
    TARGET = "乙项目"
    THIRD = "丙项目"

    def setUp(self):
        super().setUp()
        self.source = make_project(
            self.data, self.SOURCE, ["sid-a", "sid-dup"]
        )
        self.target = make_project(
            self.data, self.TARGET, ["sid-b", "sid-dup"]
        )
        self.third = make_project(self.data, self.THIRD, ["sid-foreign"])
        source_doc = self.read_json(self.source / "project.json")
        source_doc["aliases"] = ["甲别名"]
        source_doc["groups"].append(
            {
                "id": "group-old",
                "name": "甲旧分组",
                "workspace": r"D:\work\甲旧目录",
            }
        )
        source_doc["session_ids"].extend(["sid-doc-only", "sid-foreign"])
        write_json(self.source / "project.json", source_doc)
        write_json(
            self.source / "removed" / "sid-removed.json",
            {"session_id": "sid-removed"},
        )
        write_json(
            self.source / "sessions" / "sid-foreign.json",
            {"session_id": "sid-foreign", "title": "源项目的副本"},
        )
        write_json(
            self.data / "links.json",
            {
                "version": 1,
                "links": {
                    "sid-a": {"project": self.SOURCE, "at": "2026-01-01T09:00:00+08:00"},
                    "sid-doc-only": {
                        "project": "甲别名",
                        "at": "2026-01-01T09:00:00+08:00",
                    },
                    "sid-dup": {
                        "project": self.TARGET,
                        "at": "2026-01-01T09:00:00+08:00",
                    },
                    "sid-foreign": {
                        "project": self.THIRD,
                        "at": "2026-01-01T09:00:00+08:00",
                    },
                },
            },
        )
        self._old_projects = engine.CLAUDE_PROJECTS
        engine.CLAUDE_PROJECTS = Path(self.tmp.name) / "transcripts"

    def tearDown(self):
        engine.CLAUDE_PROJECTS = self._old_projects
        super().tearDown()

    def read_json(self, path: Path):
        return json.loads(path.read_text(encoding="utf-8"))

    def read_links(self):
        return self.read_json(self.data / "links.json")["links"]

    def project_names(self):
        names, _broken = engine.collect_index_entries()
        return [item["name"] for item in names]

    def backups(self):
        root = self.data / "backups" / "merged"
        if not root.is_dir():
            return []
        return [path for path in root.iterdir() if path.is_dir()]

    def merge(self, **kwargs):
        return engine.merge_projects(
            self.SOURCE, self.TARGET, yes=True, quiet=True, **kwargs
        )

    def test_preview_writes_nothing(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.merge_projects(self.SOURCE, self.TARGET)
        text = output.getvalue()
        self.assertEqual(code, engine.EXIT_SKIP)
        self.assertIn("合并「甲项目」→「乙项目」", text)
        self.assertIn("复制 1 个", text)
        self.assertIn("其他项目占用 1 个", text)
        self.assertTrue((self.source / "project.json").is_file())
        self.assertFalse((self.data / "backups" / "merged").exists())
        self.assertEqual(
            self.read_json(self.target / "project.json")["aliases"], []
        )

    def test_merge_keeps_target_manual_and_source_manual_in_backup(self):
        engine.rebuild_project(self.source)
        engine.rebuild_project(self.target)
        self.assertEqual(
            engine.set_project_manual(
                self.SOURCE, "set", "源项目的手写备注", quiet=True, record=False
            ),
            engine.EXIT_OK,
        )
        self.assertEqual(
            engine.set_project_manual(
                self.TARGET, "set", "目标项目的手写备注", quiet=True, record=False
            ),
            engine.EXIT_OK,
        )
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.merge_projects(self.SOURCE, self.TARGET)
        self.assertEqual(code, engine.EXIT_SKIP)
        self.assertIn("手写备注只随源目录", output.getvalue())

        self.assertEqual(self.merge(), engine.EXIT_OK)
        self.assertEqual(
            engine.read_manual(self.target / "brief.md"), "目标项目的手写备注"
        )
        backups = self.backups()
        self.assertEqual(len(backups), 1)
        self.assertEqual(
            engine.read_manual(backups[0] / "brief.md"), "源项目的手写备注"
        )

    def test_merge_copies_sessions_aliases_groups_and_links(self):
        self.assertEqual(self.merge(), engine.EXIT_OK)

        self.assertFalse(self.source.exists())
        backups = self.backups()
        self.assertEqual(len(backups), 1)
        backup = backups[0]
        self.assertTrue((backup / "project.json").is_file())
        self.assertTrue((backup / "removed" / "sid-removed.json").is_file())

        self.assertTrue((self.target / "sessions" / "sid-a.json").is_file())
        self.assertFalse(
            (self.target / "sessions" / "sid-foreign.json").is_file()
        )
        self.assertTrue((self.third / "sessions" / "sid-foreign.json").is_file())

        target_doc = self.read_json(self.target / "project.json")
        self.assertIn(self.SOURCE, target_doc["aliases"])
        self.assertIn("甲别名", target_doc["aliases"])
        self.assertIn("sid-a", target_doc["session_ids"])
        self.assertIn("sid-doc-only", target_doc["session_ids"])
        workspaces = [
            engine.norm_path(group.get("workspace") or "")
            for group in target_doc["groups"]
        ]
        self.assertIn(engine.norm_path(r"D:\work\甲项目"), workspaces)
        self.assertIn(engine.norm_path(r"D:\work\甲旧目录"), workspaces)

        links = self.read_links()
        self.assertEqual(links["sid-a"]["project"], self.TARGET)
        self.assertEqual(links["sid-doc-only"]["project"], self.TARGET)
        self.assertEqual(links["sid-dup"]["project"], self.TARGET)
        self.assertEqual(links["sid-foreign"]["project"], self.THIRD)
        self.assertEqual(set(self.project_names()), {self.TARGET, self.THIRD})
        self.assertEqual(engine.find_project_doc(self.SOURCE)[1]["name"], self.TARGET)

    def test_duplicate_session_keeps_the_target_version(self):
        target_doc = self.read_json(self.target / "sessions" / "sid-dup.json")
        target_doc["title"] = "目标版本"
        write_json(self.target / "sessions" / "sid-dup.json", target_doc)
        source_doc = self.read_json(self.source / "sessions" / "sid-dup.json")
        source_doc["title"] = "源版本"
        write_json(self.source / "sessions" / "sid-dup.json", source_doc)

        self.assertEqual(self.merge(), engine.EXIT_OK)
        kept = self.read_json(self.target / "sessions" / "sid-dup.json")
        self.assertEqual(kept["title"], "目标版本")
        backup_kept = self.read_json(
            self.backups()[0] / "sessions" / "sid-dup.json"
        )
        self.assertEqual(backup_kept["title"], "源版本")

    def test_merge_undo_restores_source_and_removes_this_merge_only(self):
        self.assertEqual(self.merge(), engine.EXIT_OK)
        self.assertEqual(engine.undo_last(), engine.EXIT_OK)

        self.assertTrue((self.source / "project.json").is_file())
        self.assertFalse((self.target / "sessions" / "sid-a.json").exists())
        self.assertTrue((self.target / "sessions" / "sid-dup.json").is_file())
        target_doc = self.read_json(self.target / "project.json")
        self.assertNotIn(self.SOURCE, target_doc["aliases"])
        self.assertNotIn("甲别名", target_doc["aliases"])
        self.assertNotIn("sid-a", target_doc["session_ids"])
        self.assertNotIn("sid-doc-only", target_doc["session_ids"])
        workspaces = [
            engine.norm_path(group.get("workspace") or "")
            for group in target_doc["groups"]
        ]
        self.assertNotIn(engine.norm_path(r"D:\work\甲旧目录"), workspaces)
        links = self.read_links()
        self.assertEqual(links["sid-a"]["project"], self.SOURCE)
        self.assertEqual(links["sid-doc-only"]["project"], "甲别名")
        self.assertEqual(links["sid-foreign"]["project"], self.THIRD)
        self.assertEqual(set(self.project_names()), {self.SOURCE, self.TARGET, self.THIRD})
        self.assertEqual(self.backups(), [])

    def test_merge_undo_keeps_later_aliases_and_sessions(self):
        self.assertEqual(self.merge(), engine.EXIT_OK)
        self.assertEqual(
            engine.set_project_alias(
                self.TARGET, "乙新别名", "add", quiet=True, record=False
            ),
            engine.EXIT_OK,
        )
        later = {
            "session_id": "sid-later",
            "title": "合并后新增",
            "last_at": "2026-03-01T10:00:00+08:00",
            "counts": {"human": 1, "assistant": 1, "tool_use": {}},
            "human_turns": [],
            "asks": [],
            "files": {},
        }
        write_json(self.target / "sessions" / "sid-later.json", later)
        engine.rebuild_project(self.target)

        self.assertEqual(engine.undo_last(), engine.EXIT_OK)
        target_doc = self.read_json(self.target / "project.json")
        self.assertIn("乙新别名", target_doc["aliases"])
        self.assertNotIn(self.SOURCE, target_doc["aliases"])
        self.assertIn("sid-later", target_doc["session_ids"])
        self.assertTrue((self.target / "sessions" / "sid-later.json").is_file())

    def test_merge_refuses_archived_target_and_private_source(self):
        self.assertEqual(
            engine.set_project_archived(self.TARGET, True, quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(self.merge(), engine.EXIT_ERROR)
        self.assertEqual(
            engine.set_project_archived(self.TARGET, False, quiet=True),
            engine.EXIT_OK,
        )

        source_doc = self.read_json(self.source / "project.json")
        source_doc["private"] = True
        write_json(self.source / "project.json", source_doc)
        self.assertEqual(self.merge(), engine.EXIT_ERROR)
        self.assertEqual(self.merge(allow_private=True), engine.EXIT_OK)

    def test_merge_archived_source_requires_and_accepts_the_flag(self):
        self.assertEqual(
            engine.set_project_archived(self.SOURCE, True, quiet=True),
            engine.EXIT_OK,
        )
        self.assertEqual(self.merge(), engine.EXIT_ERROR)
        self.assertEqual(self.merge(include_archived=True), engine.EXIT_OK)
        self.assertEqual(self.read_links()["sid-a"]["project"], self.TARGET)

    def test_merge_refuses_the_same_project_through_an_alias(self):
        self.assertEqual(
            engine.merge_projects("甲别名", self.SOURCE, yes=True, quiet=True),
            engine.EXIT_ERROR,
        )
        self.assertTrue((self.source / "project.json").is_file())

    def test_merge_skips_aliases_and_directories_owned_by_a_third_project(self):
        third_doc = self.read_json(self.third / "project.json")
        third_doc["aliases"] = ["甲别名"]
        third_doc["groups"].append(
            {
                "id": "third-old",
                "name": "丙旧分组",
                "workspace": r"D:\work\甲旧目录",
            }
        )
        write_json(self.third / "project.json", third_doc)

        self.assertEqual(self.merge(), engine.EXIT_OK)
        target_doc = self.read_json(self.target / "project.json")
        self.assertIn(self.SOURCE, target_doc["aliases"])
        self.assertNotIn("甲别名", target_doc["aliases"])
        workspaces = [
            engine.norm_path(group.get("workspace") or "")
            for group in target_doc["groups"]
        ]
        self.assertIn(engine.norm_path(r"D:\work\甲项目"), workspaces)
        self.assertNotIn(engine.norm_path(r"D:\work\甲旧目录"), workspaces)

    def test_merge_undo_refuses_to_overwrite_a_recreated_source(self):
        self.assertEqual(self.merge(), engine.EXIT_OK)
        write_json(
            self.source / "project.json",
            {
                "version": 2,
                "name": self.SOURCE,
                "groups": [],
                "aliases": [],
                "session_ids": [],
            },
        )
        self.assertEqual(engine.undo_last(), engine.EXIT_ERROR)
        self.assertTrue((self.source / "project.json").is_file())
        self.assertTrue((self.target / "sessions" / "sid-a.json").is_file())


class PruneP1Test(TempDataTest):
    def setUp(self):
        super().setUp()
        self.backups = self.data / "backups"
        self.entries = {
            "groups": self.backups / "groups-20260101-010101",
            "before": self.backups / "before-0.4.0-20260102-020202",
            "notes": self.backups / "notes-20260103-030303.md",
            "flat_merged": self.backups / "merged-20260104-040404",
            "merged": self.backups / "merged" / "20260105-050505-甲项目",
            "deleted": self.backups / "deleted" / "20260106-060606-乙项目",
            "archives": self.backups / "session-archives" / "20260107-070707-会话",
            "unknown": self.backups / "mystery",
            "index": self.backups / "index-before-step4.json",
        }
        for path in self.entries.values():
            if path.suffix in (".md", ".json"):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x", encoding="utf-8")
            else:
                path.mkdir(parents=True, exist_ok=True)
                (path / "data.txt").write_text("x", encoding="utf-8")
        self.sidecar = self.backups / "deleted" / "20260106-060606-乙项目.json"
        self.sidecar.write_text("{}", encoding="utf-8")
        self.project = make_project(self.data, "甲项目")

    def run_prune(self, keep, yes=False):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.prune_backups(keep, yes)
        return code, output.getvalue()

    def test_preview_lists_old_backups_without_deleting(self):
        code, text = self.run_prune(keep=2)
        self.assertEqual(code, engine.EXIT_SKIP)
        self.assertIn("备份清理预览", text)
        self.assertIn("groups-20260101-010101", text)
        self.assertIn("--yes", text)
        self.assertTrue(self.entries["groups"].exists())

    def test_yes_deletes_only_old_unprotected_entries(self):
        code, text = self.run_prune(keep=1, yes=True)
        self.assertEqual(code, engine.EXIT_OK)
        self.assertFalse(self.entries["groups"].exists())
        self.assertFalse(self.entries["before"].exists())
        self.assertFalse(self.entries["notes"].exists())
        self.assertFalse(self.entries["flat_merged"].exists())
        self.assertFalse(self.entries["merged"].exists())
        self.assertFalse(self.entries["deleted"].exists())
        self.assertFalse(self.sidecar.exists())
        self.assertTrue(self.entries["index"].exists())
        self.assertTrue(self.entries["archives"].exists())
        self.assertTrue(self.entries["unknown"].exists())
        self.assertTrue((self.project / "project.json").is_file())

        code, text = self.run_prune(keep=1)
        self.assertEqual(code, engine.EXIT_OK)

    def test_undo_referenced_backup_is_kept(self):
        engine.write_undo_stack(
            [
                {
                    "id": "abc12345",
                    "at": "2026-12-12T00:00:00Z",
                    "action": "merge",
                    "summary": "合并项目",
                    "payload": {
                        "source_backup": "backups/merged/20260105-050505-甲项目"
                    },
                }
            ]
        )
        code, text = self.run_prune(keep=1, yes=True)
        self.assertEqual(code, engine.EXIT_OK)
        self.assertTrue(self.entries["merged"].exists())
        self.assertIn("受撤销或历史引用保护", text)
        self.assertFalse(self.entries["groups"].exists())

    def test_history_referenced_backup_is_kept(self):
        (self.data / "operations.ndjson").write_text(
            entry(action="prune", summary="x", payload="backups/groups-20260101-010101")
            + "\n",
            encoding="utf-8",
        )
        code, text = self.run_prune(keep=1, yes=True)
        self.assertEqual(code, engine.EXIT_OK)
        self.assertTrue(self.entries["groups"].exists())
        self.assertIn("受撤销或历史引用保护", text)

    def test_keep_zero_is_rejected(self):
        code, text = self.run_prune(keep=0)
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertIn("--keep", text)

    def test_yes_requires_prune(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = engine.doctor(False, True)
        self.assertEqual(code, engine.EXIT_ERROR)
        self.assertIn("--prune", output.getvalue())


if __name__ == "__main__":
    unittest.main()
