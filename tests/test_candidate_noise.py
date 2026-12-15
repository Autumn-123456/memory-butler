#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""候选决定/约束降噪测试（0.9.3）。"""
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[1] / "scripts" / "memory_engine.py"
spec = importlib.util.spec_from_file_location("memory_engine", ENGINE)
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)


def make_session(turns=None, compact6: str = "", sid: str = "s-cand"):
    session = {
        "session_id": sid,
        "last_at": "2026-12-14T10:00:00+08:00",
        "human_turns": [
            {"at": f"2026-12-14T10:0{i}:00+08:00", "text": text}
            for i, text in enumerate(turns or [])
        ],
    }
    if compact6:
        session["compact"] = {"sections": {"6": {"text": compact6}}}
    return session


class CandidateNoiseTest(unittest.TestCase):
    def test_questions_and_hypotheticals_are_rejected(self):
        session = make_session(
            [
                "我想问的是示例项目能把用户给的图片一键转换成渲染形态，那我这个示例项目如何实现这个功能",
                "这个hook硬约束能起到什么作用",
                "但如果它没有出现在可识别的问答结构或压缩摘要中，就可能无法进入 decisions。",
                "“你就不能重新写一份专门用于上传的readme吗”",
                "你说这些东西要不要做成一个插件会不会比做成全局记忆更好一点",
                "公开，只在本仓库设置 noreply 邮箱这个操作是什么意思，补 .gitignore这个操作也解释一下",
                "如果以后要加数据库，就必须先问过我。",
            ]
        )
        self.assertEqual(engine.build_decision_candidates([session]), [])

    def test_pasted_block_and_global_constraint_blocks_are_rejected(self):
        long_line = "这一行是粘贴进来的分析内容，包含无关的背景说明和推理过程，不构成用户自己的决定。"
        pasted = "\n".join(
            ["下面是一段分析，请参考："]
            + [long_line] * 8
            + ["我们最终决定使用 SQLite，而不是 PostgreSQL，因为项目规模较小。"]
        )
        session = make_session([pasted])
        self.assertEqual(engine.build_decision_candidates([session]), [])

        compact6 = "\n".join(
            [
                "- 「我们决定以后统一用 uv 管理依赖」",
                "- Binding global constraints from `C:\\Users\\Sample\\.claude\\CLAUDE.md` (must continue to apply, verbatim):",
                '- "不要写到系统目录、桌面或根目录。"',
                '- "说「完成」前必须真的执行过并给出实际结果；"',
                "- Security-relevant constraints stated by the user: when deleting, check both drives, but **系统文件一律不准删**; save this.",
            ]
        )
        result = engine.build_decision_candidates([make_session(compact6=compact6)])
        texts = [item["text"] for item in result]
        self.assertEqual(len(result), 1)
        self.assertIn("统一用 uv", texts[0])
        self.assertEqual(result[0]["kind"], "decision")
        self.assertFalse(any("不要写到 C 盘" in text for text in texts))
        self.assertFalse(any("Security-relevant" in text for text in texts))

    def test_real_decisions_and_constraints_are_kept(self):
        session = make_session(
            [
                "有道理，还是改成统一使用标准库吧",
                "“安装 / 删除 / 发布”变成必须先经你点确认。",
                "记住：不要把所有 MCP 都部署成独立服务。",
            ],
            sid="s-real-1",
        )
        session2 = make_session(
            [
                "我们最终决定使用 Python 标准库，不引入第三方依赖。",
                "We decided to use SQLite instead of PostgreSQL.",
            ],
            sid="s-real-2",
        )
        result = engine.build_decision_candidates([session, session2])
        self.assertEqual(len(result), 5)
        kinds = {item["text"]: item["kind"] for item in result}
        self.assertEqual(kinds["有道理，还是改成统一使用标准库吧"], "decision")
        self.assertEqual(
            kinds["“安装 / 删除 / 发布”变成必须先经你点确认。"], "constraint"
        )
        self.assertEqual(kinds["记住：不要把所有 MCP 都部署成独立服务。"], "constraint")
        self.assertEqual(
            kinds["我们最终决定使用 Python 标准库，不引入第三方依赖。"], "decision"
        )
        self.assertEqual(kinds["We decided to use SQLite instead of PostgreSQL."], "decision")

    def test_similar_candidates_merge_and_per_session_cap(self):
        seen = make_session(
            [
                "我们决定统一使用一个数据目录。",
                "我们决定统一使用一个数据目录吧。",
            ]
        )
        self.assertEqual(len(engine.build_decision_candidates([seen])), 1)

        many = make_session(
            [
                "我们决定采用方案一。",
                "我们决定采用方案二。",
                "我们决定采用方案三。",
                "我们决定采用方案四。",
                "我们决定采用方案五。",
            ]
        )
        result = engine.build_decision_candidates([many])
        self.assertEqual(len(result), engine.MAX_CANDIDATES_PER_SESSION)

    def test_constraint_block_without_blank_line_still_kept_before_heading(self):
        compact6 = "\n".join(
            [
                "- 「我们不要引入新的数据库服务」",
                "- 安全/操作约束（沿用全局规则，原文要点）：默认用中文回答；删除前先说明影响并等确认；说「完成」之前必须真的执行过并给出实际命令和结果；",
            ]
        )
        result = engine.build_decision_candidates([make_session(compact6=compact6)])
        texts = [item["text"] for item in result]
        self.assertEqual(len(result), 1)
        self.assertIn("不要引入新的数据库服务", texts[0])


if __name__ == "__main__":
    unittest.main()
