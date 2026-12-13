#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""记忆引擎的自测（只用标准库 unittest，合成数据，不碰真实记忆目录）。"""
from __future__ import annotations

import importlib.util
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


class ParseCompactTest(unittest.TestCase):
    def test_splits_nine_sections(self):
        text = (
            "This session is being continued...\n\nSummary:\n"
            "1. **Primary Request and Intent**\n\n   Build the demo project.\n\n"
            "7. **Pending Tasks**\n\n   - Finish the panel.\n   - Test injection.\n\n"
            "8. **Current Work**\n\n   Wiring the engine.\n"
        )
        compact = engine.parse_compact(text)
        self.assertEqual(compact["sections"]["1"]["text"], "Build the demo project.")
        self.assertIn("Finish the panel.", compact["sections"]["7"]["text"])
        self.assertEqual(compact["sections"]["8"]["text"], "Wiring the engine.")
        self.assertNotIn("9", compact["sections"])

    def test_bullets_only_take_top_level(self):
        text = "- 顶层一\n     - 子项\n- 顶层二\n1. 数字项"
        self.assertEqual(engine.parse_bullets(text), ["顶层一", "顶层二", "数字项"])


class ParseTranscriptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "abc12345-0000-0000-0000-000000000000.jsonl"
        lines = [
            entry(type="custom-title", customTitle="测试项目"),
            entry(
                type="user",
                origin={"kind": "human"},
                timestamp="2026-01-01T10:00:00+08:00",
                cwd="D:\\work\\demo",
                gitBranch="main",
                message={"content": "帮我把面板做出来"},
            ),
            entry(
                type="assistant",
                timestamp="2026-01-01T10:01:00+08:00",
                message={
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "tool-1",
                            "name": "Write",
                            "input": {"file_path": "D:\\work\\demo\\pane.tsx"},
                        },
                        {"type": "text", "text": "面板写好了，下一步接数据。"},
                    ]
                },
            ),
            entry(
                type="assistant",
                timestamp="2026-01-01T10:02:00+08:00",
                message={
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "ask-1",
                            "name": "AskUserQuestion",
                            "input": {"questions": [{"question": "先做面板还是先接数据？"}]},
                        }
                    ]
                },
            ),
            entry(
                type="user",
                timestamp="2026-01-01T10:03:00+08:00",
                message={
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "ask-1",
                            "content": 'The user answered: "先做面板还是先接数据？"="先接数据". Read the answers carefully — it matters.',
                        }
                    ]
                },
            ),
            entry(
                type="user",
                isCompactSummary=True,
                timestamp="2026-01-01T10:04:00+08:00",
                message={
                    "content": (
                        "This session is being continued...\n\nSummary:\n"
                        "1. **Primary Request and Intent**\n\n   Make a memory panel.\n\n"
                        "7. **Pending Tasks**\n\n   - Wire the data layer.\n\n"
                        "8. **Current Work**\n\n   Panel skeleton done.\n"
                    )
                },
            ),
            entry(
                type="user",
                origin={"kind": "human"},
                timestamp="2026-01-01T10:05:00+08:00",
                message={"content": "This session is being continued from a previous conversation"},
            ),
        ]
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_extracts_fields(self):
        record = engine.parse_transcript(self.path)
        self.assertEqual(record["title"], "测试项目")
        self.assertEqual(record["cwd"], "D:\\work\\demo")
        self.assertEqual(record["counts"]["human"], 1)
        self.assertEqual(record["human_turns"][0]["text"], "帮我把面板做出来")
        self.assertEqual(record["files"], {"d:\\work\\demo\\pane.tsx": 1})
        self.assertEqual(record["asks"][0]["questions"], ["先做面板还是先接数据？"])
        self.assertEqual(engine.clean_answer(record["asks"][0]["answer_raw"]), "先接数据")
        self.assertIn("Make a memory panel.", engine.section_text(record["compact"], "1"))
        self.assertEqual(record["counts"]["compacts"], 1)

    def test_state_and_brief(self):
        record = engine.parse_transcript(self.path)
        sessions = [record]
        state = engine.build_state("测试项目", [], sessions)
        self.assertIn("Make a memory panel.", state["goal"])
        self.assertEqual(state["todos"], ["Wire the data layer."])
        self.assertEqual(state["decisions"][0]["answer"], "先接数据")
        brief = engine.render_brief(
            "测试项目", [], sessions, state, "用户手写的偏好：别动 D 盘素材。"
        )
        self.assertIn("用户手写的偏好：别动 D 盘素材。", brief)
        self.assertIn("## 项目目标", brief)
        self.assertIn("## 关键决策", brief)
        self.assertIn("先接数据", brief)


class CaptureTest(unittest.TestCase):
    SID = "cap12345-0000-0000-0000-000000000000"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name) / "data"
        self.project = self.data / "projects" / "演示项目"
        (self.project / "sessions").mkdir(parents=True)
        (self.project / "project.json").write_text(
            json.dumps(
                {
                    "version": 2,
                    "name": "演示项目",
                    "aliases": ["演示"],
                    "session_ids": [self.SID],
                    "groups": [{"name": "演示组", "workspace": r"D:\work\demo"}],
                    "updated_at": "2026-01-01T00:00:00+08:00",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.project / "brief.md").write_text(
            "# 演示项目\n\n<!-- MANUAL:BEGIN -->\n用户手写：保留这一段。\n<!-- MANUAL:END -->\n",
            encoding="utf-8",
        )
        self.transcript = Path(self.tmp.name) / f"{self.SID}.jsonl"
        self.transcript.write_text(
            "\n".join(
                [
                    entry(type="custom-title", customTitle="演示会话"),
                    entry(
                        type="user",
                        origin={"kind": "human"},
                        timestamp="2026-01-01T10:00:00+08:00",
                        cwd=r"D:\work\demo",
                        message={"content": "把演示项目跑起来"},
                    ),
                    entry(
                        type="assistant",
                        timestamp="2026-01-01T10:01:00+08:00",
                        message={"content": "已经跑起来了。"},
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        self._old_data = engine.DATA_DIR
        engine.DATA_DIR = self.data

    def tearDown(self):
        engine.DATA_DIR = self._old_data
        self.tmp.cleanup()

    def test_capture_updates_archive_and_keeps_manual(self):
        code = engine.capture_session(
            self.SID,
            project_name="演示项目",
            transcript_path=str(self.transcript),
            event="turn.complete",
            quiet=True,
        )
        self.assertEqual(code, 0)
        record = json.loads(
            (self.project / "sessions" / f"{self.SID}.json").read_text(encoding="utf-8")
        )
        self.assertEqual(record["title"], "演示会话")
        self.assertEqual(record["counts"]["human"], 1)
        self.assertEqual(record["capture"]["event"], "turn.complete")
        state = json.loads(
            (self.project / "state.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(state["sessions"]), 1)
        brief = (self.project / "brief.md").read_text(encoding="utf-8")
        self.assertIn("用户手写：保留这一段。", brief)
        index = json.loads(
            (self.data / "index.json").read_text(encoding="utf-8")
        )
        self.assertEqual(index["projects"][0]["name"], "演示项目")

    def test_capture_skips_an_unchanged_transcript(self):
        engine.capture_session(
            self.SID,
            project_name="演示项目",
            transcript_path=str(self.transcript),
            quiet=True,
        )
        state_path = self.project / "state.json"
        before = state_path.read_text(encoding="utf-8")
        engine.capture_session(
            self.SID,
            project_name="演示项目",
            transcript_path=str(self.transcript),
            quiet=True,
        )
        self.assertEqual(state_path.read_text(encoding="utf-8"), before)

    def test_auto_matches_by_session_id_and_link(self):
        found = engine.resolve_capture_project(self.SID, "")
        self.assertIsNotNone(found)
        self.assertEqual(found[1]["name"], "演示项目")

        other = "other123-0000-0000-0000-000000000000"
        (self.data / "links.json").write_text(
            json.dumps(
                {"version": 1, "links": {other: {"project": "演示"}}},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        found = engine.resolve_capture_project(other, "")
        self.assertIsNotNone(found)
        self.assertEqual(found[1]["name"], "演示项目")

    def test_broad_workspace_is_not_a_match(self):
        # The memory root's parent is broad; a project group at that level must
        # not claim an unrelated session.
        broad = str(self.data.parent)
        project = json.loads(
            (self.project / "project.json").read_text(encoding="utf-8")
        )
        project["session_ids"] = []
        project["groups"] = [{"name": "宽目录", "workspace": broad}]
        (self.project / "project.json").write_text(
            json.dumps(project, ensure_ascii=False), encoding="utf-8"
        )
        found = engine.resolve_capture_project("unknown-session", broad)
        self.assertIsNone(found)

    def test_narrow_workspace_matches(self):
        project = json.loads(
            (self.project / "project.json").read_text(encoding="utf-8")
        )
        project["session_ids"] = []
        project["groups"] = [{"name": "窄目录", "workspace": r"D:\work\demo"}]
        (self.project / "project.json").write_text(
            json.dumps(project, ensure_ascii=False), encoding="utf-8"
        )
        found = engine.resolve_capture_project("unknown-session", r"D:\work\demo\sub")
        self.assertIsNotNone(found)
        self.assertEqual(found[1]["name"], "演示项目")


class ManualTest(unittest.TestCase):
    def test_read_manual_round_trip(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "brief.md"
            path.write_text(
                "# 项目\n\n<!-- MANUAL:BEGIN -->\n用户手写：别动 D 盘素材。\n<!-- MANUAL:END -->\n",
                encoding="utf-8",
            )
            self.assertEqual(engine.read_manual(path), "用户手写：别动 D 盘素材。")

    def test_missing_manual_returns_empty(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "brief.md"
            path.write_text("# 项目\n", encoding="utf-8")
            self.assertEqual(engine.read_manual(path), "")


class RedactTest(unittest.TestCase):
    def test_redacts_common_secrets(self):
        text = "api_key=abcdefgh12345678 and sk-abcdefghijklmn"
        cleaned = engine.redact(text)
        self.assertNotIn("abcdefgh12345678", cleaned)
        self.assertNotIn("sk-abcdefghijklmn", cleaned)


class ProjectNameTest(unittest.TestCase):
    def test_group_rule_overrides_merge_rule(self):
        config = {
            "mergeRules": [{"project": "合并项目", "groups": ["同名组"]}],
            "groupRules": [
                {"group": "同名组-aaaaaaaa", "project": "同名组-D盘"},
                {"group": "同名组-bbbbbbbb", "project": "同名组-C盘"},
            ],
        }
        self.assertEqual(
            engine.project_name_for(
                {"name": "同名组", "dir_name": "同名组-aaaaaaaa"}, config
            ),
            "同名组-D盘",
        )
        self.assertEqual(
            engine.project_name_for(
                {"name": "同名组", "dir_name": "同名组-bbbbbbbb"}, config
            ),
            "同名组-C盘",
        )
        self.assertEqual(
            engine.project_name_for(
                {"name": "另一种", "dir_name": "另一种-cccccccc"}, config
            ),
            "另一种",
        )


class MigrateTest(unittest.TestCase):
    OLD = "o1d12345-0000-0000-0000-000000000000"
    NEW = "new12345-0000-0000-0000-000000000000"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name) / "data"
        group = self.data / "groups" / "样例组-aaaaaaaa"
        (group / "sessions").mkdir(parents=True)
        (group / "group.json").write_text(
            json.dumps(
                {
                    "id": "aaaaaaaa-0000-0000-0000-000000000000",
                    "name": "样例组",
                    "workspace": r"D:\work\样例",
                    "updated_at": "2026-01-01T10:00:00+08:00",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (group / "sessions" / f"{self.OLD}.json").write_text(
            json.dumps(
                {
                    "session_id": self.OLD,
                    "title": "旧会话",
                    "status": "archived",
                    "updated_at": "2026-01-01T10:00:00+08:00",
                    "last_user": "旧问题",
                    "last_assistant": "旧回答",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        project = self.data / "projects" / "样例项目"
        (project / "sessions").mkdir(parents=True)
        (project / "project.json").write_text(
            json.dumps(
                {
                    "version": 2,
                    "name": "样例项目",
                    "created_at": "2026-01-01T00:00:00+08:00",
                    "updated_at": "2026-01-02T10:00:00+08:00",
                    "aliases": [],
                    "groups": [
                        {
                            "name": "样例项目",
                            "workspace": r"D:\work\样例项目",
                            "dir": "样例项目",
                        }
                    ],
                    "session_ids": [self.NEW],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (project / "sessions" / f"{self.NEW}.json").write_text(
            json.dumps(
                {
                    "version": 2,
                    "session_id": self.NEW,
                    "title": "新捕获",
                    "last_at": "2026-01-02T10:00:00+08:00",
                    "counts": {"human": 1, "assistant": 1, "tool_use": {}},
                    "human_turns": [],
                    "asks": [],
                    "files": {},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.data / "config.json").write_text(
            json.dumps(
                {
                    "version": 2,
                    "mergeRules": [],
                    "groupRules": [
                        {"group": "样例组-aaaaaaaa", "project": "样例项目"}
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        self._old_data = engine.DATA_DIR
        self._old_projects = engine.CLAUDE_PROJECTS
        engine.DATA_DIR = self.data
        engine.CLAUDE_PROJECTS = Path(self.tmp.name) / "no-transcripts"

    def tearDown(self):
        engine.DATA_DIR = self._old_data
        engine.CLAUDE_PROJECTS = self._old_projects
        self.tmp.cleanup()

    def test_migrate_keeps_captured_session_and_synthetic_group(self):
        code = engine.migrate_project("样例项目", False)
        self.assertEqual(code, 0)

        project_dir = self.data / "projects" / "样例项目"
        doc = json.loads(
            (project_dir / "project.json").read_text(encoding="utf-8")
        )
        self.assertIn(self.OLD, doc["session_ids"])
        self.assertIn(self.NEW, doc["session_ids"])
        self.assertEqual({g.get("name") for g in doc["groups"]}, {"样例组", "样例项目"})

        state = json.loads((project_dir / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(len(state["sessions"]), 2)
        self.assertEqual(state["sessions"][0]["session_id"], self.NEW)

        index = json.loads((self.data / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["projects"][0]["sessions"], 2)

    def test_migrate_preserves_private_and_aliases(self):
        project_json = self.data / "projects" / "样例项目" / "project.json"
        doc = json.loads(project_json.read_text(encoding="utf-8"))
        doc["private"] = True
        doc["aliases"] = ["样例别名"]
        project_json.write_text(
            json.dumps(doc, ensure_ascii=False), encoding="utf-8"
        )

        code = engine.migrate_project("样例项目", False)
        self.assertEqual(code, 0)

        migrated = json.loads(project_json.read_text(encoding="utf-8"))
        self.assertTrue(migrated["private"])
        self.assertIn("样例别名", migrated["aliases"])

    def test_migrate_refuses_an_archived_project(self):
        project_json = self.data / "projects" / "样例项目" / "project.json"
        doc = json.loads(project_json.read_text(encoding="utf-8"))
        doc["archived"] = True
        project_json.write_text(
            json.dumps(doc, ensure_ascii=False), encoding="utf-8"
        )

        self.assertEqual(engine.migrate_project("样例项目", False), engine.EXIT_ERROR)

        migrated = json.loads(project_json.read_text(encoding="utf-8"))
        self.assertTrue(migrated["archived"])

    def test_migrate_skips_a_removed_session(self):
        removed_dir = self.data / "projects" / "样例项目" / "removed"
        removed_dir.mkdir(parents=True)
        (removed_dir / f"{self.OLD}.json").write_text(
            json.dumps({"session_id": self.OLD}), encoding="utf-8"
        )

        code = engine.migrate_project("样例项目", False)
        self.assertEqual(code, 0)

        project_dir = self.data / "projects" / "样例项目"
        doc = json.loads(
            (project_dir / "project.json").read_text(encoding="utf-8")
        )
        self.assertNotIn(self.OLD, doc["session_ids"])
        self.assertIn(self.NEW, doc["session_ids"])
        state = json.loads((project_dir / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(
            [session["session_id"] for session in state["sessions"]], [self.NEW]
        )


class SessionMembershipTest(unittest.TestCase):
    SID = "mov12345-0000-0000-0000-000000000000"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name) / "data"
        self.old_project = self.data / "projects" / "旧项目"
        self.new_project = self.data / "projects" / "新项目"
        for project, session_ids in (
            (self.old_project, [self.SID]),
            (self.new_project, []),
        ):
            (project / "sessions").mkdir(parents=True)
            (project / "project.json").write_text(
                json.dumps(
                    {
                        "version": 2,
                        "name": project.name,
                        "aliases": [],
                        "groups": [],
                        "session_ids": session_ids,
                        "updated_at": "2026-01-01T00:00:00+08:00",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        (self.old_project / "sessions" / f"{self.SID}.json").write_text(
            json.dumps(
                {
                    "version": 2,
                    "session_id": self.SID,
                    "title": "旧会话",
                    "last_at": "2026-01-01T10:00:00+08:00",
                    "counts": {"human": 1, "assistant": 1, "tool_use": {}},
                    "human_turns": [],
                    "asks": [],
                    "files": {},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.data / "links.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "links": {self.SID: {"project": "旧项目", "at": "2026-01-01"}},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        self.transcripts = Path(self.tmp.name) / "transcripts" / "demo"
        self.transcripts.mkdir(parents=True)
        self.transcript = self.transcripts / f"{self.SID}.jsonl"
        self.transcript.write_text(
            "\n".join(
                [
                    entry(type="custom-title", customTitle="移动会话"),
                    entry(
                        type="user",
                        origin={"kind": "human"},
                        timestamp="2026-01-02T10:00:00+08:00",
                        cwd=r"D:\work\demo",
                        message={"content": "把这个会话移到新项目"},
                    ),
                    entry(
                        type="assistant",
                        timestamp="2026-01-02T10:01:00+08:00",
                        message={"content": "已经移过去了。"},
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        self._old_data = engine.DATA_DIR
        self._old_projects = engine.CLAUDE_PROJECTS
        engine.DATA_DIR = self.data
        engine.CLAUDE_PROJECTS = Path(self.tmp.name) / "transcripts"

    def tearDown(self):
        engine.DATA_DIR = self._old_data
        engine.CLAUDE_PROJECTS = self._old_projects
        self.tmp.cleanup()

    def project_doc(self, project: Path) -> dict:
        return json.loads((project / "project.json").read_text(encoding="utf-8"))

    def state(self, project: Path) -> dict:
        return json.loads((project / "state.json").read_text(encoding="utf-8"))

    def test_move_moves_archive_and_rewrites_link(self):
        code = engine.move_session(self.SID, "新项目", quiet=True)
        self.assertEqual(code, 0)

        self.assertFalse(
            (self.old_project / "sessions" / f"{self.SID}.json").exists()
        )
        self.assertTrue(
            (self.new_project / "sessions" / f"{self.SID}.json").is_file()
        )
        self.assertNotIn(self.SID, self.project_doc(self.old_project)["session_ids"])
        self.assertIn(self.SID, self.project_doc(self.new_project)["session_ids"])
        self.assertEqual(self.state(self.old_project)["sessions"], [])
        self.assertEqual(len(self.state(self.new_project)["sessions"]), 1)
        self.assertEqual(
            self.state(self.new_project)["sessions"][0]["title"], "移动会话"
        )

        links = json.loads(
            (self.data / "links.json").read_text(encoding="utf-8")
        )
        self.assertEqual(links["links"][self.SID]["project"], "新项目")

    def test_move_stashes_a_duplicate_instead_of_overwriting(self):
        (self.new_project / "sessions" / f"{self.SID}.json").write_text(
            json.dumps(
                {
                    "version": 2,
                    "session_id": self.SID,
                    "title": "目标项目旧档案",
                    "last_at": "2026-01-01T09:00:00+08:00",
                    "counts": {"human": 1, "assistant": 0, "tool_use": {}},
                    "human_turns": [],
                    "asks": [],
                    "files": {},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        code = engine.move_session(self.SID, "新项目", quiet=True)
        self.assertEqual(code, 0)

        self.assertFalse(
            (self.old_project / "sessions" / f"{self.SID}.json").exists()
        )
        self.assertTrue(
            (self.new_project / "sessions" / f"{self.SID}.json").is_file()
        )
        # The transcript wins the target copy; the old duplicate is kept aside.
        self.assertEqual(
            self.state(self.new_project)["sessions"][0]["title"], "移动会话"
        )
        backups = list(
            (self.data / "backups" / "session-archives").rglob(f"{self.SID}.json")
        )
        self.assertEqual(len(backups), 1)

    def test_remove_keeps_transcript_and_archive_under_removed(self):
        project = self.project_doc(self.old_project)
        project["groups"] = [{"name": "demo", "workspace": r"D:\work\demo"}]
        (self.old_project / "project.json").write_text(
            json.dumps(project, ensure_ascii=False), encoding="utf-8"
        )
        self.assertIsNotNone(
            engine.resolve_capture_project(self.SID, r"D:\work\demo")
        )

        code = engine.remove_session(self.SID, quiet=True)
        self.assertEqual(code, 0)

        self.assertFalse(
            (self.old_project / "sessions" / f"{self.SID}.json").exists()
        )
        self.assertTrue(
            (self.old_project / "removed" / f"{self.SID}.json").is_file()
        )
        self.assertNotIn(self.SID, self.project_doc(self.old_project)["session_ids"])
        self.assertEqual(self.state(self.old_project)["sessions"], [])
        self.assertTrue(self.transcript.is_file())
        self.assertIsNone(
            engine.resolve_capture_project(self.SID, r"D:\work\demo")
        )
        links = json.loads(
            (self.data / "links.json").read_text(encoding="utf-8")
        )
        self.assertNotIn(self.SID, links["links"])

    def test_move_after_remove_clears_the_old_removed_marker(self):
        engine.remove_session(self.SID, quiet=True)
        self.assertTrue(
            (self.old_project / "removed" / f"{self.SID}.json").is_file()
        )

        code = engine.move_session(self.SID, "新项目", quiet=True)
        self.assertEqual(code, 0)

        self.assertFalse(
            (self.old_project / "removed" / f"{self.SID}.json").exists()
        )
        self.assertTrue(
            (self.new_project / "sessions" / f"{self.SID}.json").is_file()
        )
        backups = list(
            (self.data / "backups" / "session-archives").rglob(f"{self.SID}.json")
        )
        self.assertGreaterEqual(len(backups), 1)

    def test_restore_brings_archive_back_and_relinks(self):
        engine.remove_session(self.SID, quiet=True)
        code = engine.restore_session(self.SID, "旧项目", quiet=True)
        self.assertEqual(code, 0)

        self.assertTrue(
            (self.old_project / "sessions" / f"{self.SID}.json").is_file()
        )
        self.assertFalse(
            (self.old_project / "removed" / f"{self.SID}.json").exists()
        )
        self.assertIn(self.SID, self.project_doc(self.old_project)["session_ids"])
        self.assertEqual(len(self.state(self.old_project)["sessions"]), 1)
        self.assertEqual(
            self.state(self.old_project)["sessions"][0]["title"], "移动会话"
        )
        links = json.loads(
            (self.data / "links.json").read_text(encoding="utf-8")
        )
        self.assertEqual(links["links"][self.SID]["project"], "旧项目")


if __name__ == "__main__":
    unittest.main()
