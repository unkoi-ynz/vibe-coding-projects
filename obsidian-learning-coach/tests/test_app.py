from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from coach_core import LearningService, save_config


class FakeModel:
    def health(self) -> dict:
        return {
            "ok": True,
            "models": ["fake-model"],
            "current_model": "fake-model",
        }

    def complete(self, prompt: str, **_: object) -> str:
        if "给出一级提示" in prompt:
            return json.dumps({"hint": "先回忆这个概念和相邻概念的区别。"}, ensure_ascii=False)
        if "评价学习者回答" in prompt:
            return json.dumps(
                {
                    "verdict": "部分正确",
                    "feedback": "你抓住了主动取回，但还需要说明反馈如何纠正错误。",
                    "model_answer": "主动取回暴露缺口，反馈随后纠正错误，间隔复习再检验保持。",
                    "grade": "good",
                    "scores": {
                        "accuracy": 2,
                        "reasoning": 2,
                        "transfer": None,
                    },
                },
                ensure_ascii=False,
            )
        if "道闭卷测验题" in prompt:
            return json.dumps(
                {
                    "questions": [
                        {
                            "concept_title": "主动取回",
                            "question_type": "recall",
                            "difficulty": "foundation",
                            "question": "主动取回和重读的证据有什么不同？",
                            "reference_answer": "主动取回要求合上资料重建，重读只提供当前识别。",
                            "grading_rubric": ["指出闭卷取回", "指出熟悉感不等于可提取"],
                            "source_file": "notes.md",
                            "source_anchor": "核心方法",
                        },
                        {
                            "concept_title": "反馈修复",
                            "question_type": "explain",
                            "difficulty": "working",
                            "question": "为什么测验之后还需要反馈？",
                            "reference_answer": "反馈可以防止错误答案被反复强化。",
                            "grading_rubric": ["说明反馈纠正错误"],
                            "source_file": "notes.md",
                            "source_anchor": "核心方法",
                        },
                        {
                            "concept_title": "间隔复习",
                            "question_type": "apply",
                            "difficulty": "transfer",
                            "question": "一次答题很流畅，为什么仍要安排后续复习？",
                            "reference_answer": "流畅只说明当前可提取，长期保持需要未来再次检验。",
                            "grading_rubric": ["区分当前表现和长期保持"],
                            "source_file": "notes.md",
                            "source_anchor": "核心方法",
                        },
                    ]
                },
                ensure_ascii=False,
            )
        lesson = (
            "## 先建立主线\n\n"
            "主动取回不是重读，而是合上资料后尝试从记忆中重建概念。"
            "反馈负责纠正错误，间隔复习负责检验未来是否仍能取回。"
            "理解这三者的关系，比单纯增加阅读次数更重要。"
            "当学习者只反复阅读时，熟悉感会掩盖真正的提取缺口，"
            "因此必须把输入、尝试和纠正分成不同步骤。"
            "主动尝试时，即使答得不完整，也能让后续反馈有明确目标；"
            "反馈之后再用稍晚的复习检验，才能区分当前流畅和长期保持。\n\n"
            "## 一个对照\n\n"
            "看一遍材料会带来熟悉感，而闭卷复述会暴露真正缺失的连接。"
            "示例刻意与正式问题分开，避免把短期记忆误当成理解。"
            "真正可迁移的学习过程应当能够解释机制、指出适用边界，"
            "并在新的案例中重新组织已有知识，而不是只认出原句。"
            "\n\n## 适用边界\n\n"
            "这套方法并不意味着所有内容都必须立刻闭卷复述。"
            "当材料完全陌生时，需要先建立最小概念结构，再尝试取回；"
            "当概念容易混淆时，应该先比较两个相近案例，再进入解释题。"
            "如果回答错误后没有反馈，反复回忆也可能强化错误路径。"
            "因此，测前讲解负责建立骨架，闭卷取回负责暴露缺口，"
            "具体反馈负责修复连接，间隔复习负责检验未来是否仍然可取回。"
            "只有这四步形成闭环，当前流畅才不会替代长期掌握。"
            "\n\n### 闭卷测验题\n\n"
            "1. 主动取回和重读的证据有什么不同？\n"
            "- **参考答案**：主动取回要求合上资料重建，重读只提供当前识别。"
        )
        concepts = [
            {
                "title": "主动取回",
                "summary": "合上资料后从记忆中重建内容。",
                "source_file": "notes.md",
                "source_anchor": "核心方法",
                "importance": "core",
                "tags": ["学习"],
                "question_types": ["recall", "explain"],
            },
            {
                "title": "反馈修复",
                "summary": "用正确参照纠正错误连接。",
                "source_file": "notes.md",
                "source_anchor": "核心方法",
                "importance": "core",
                "tags": ["学习"],
                "question_types": ["explain"],
            },
            {
                "title": "间隔复习",
                "summary": "在不同时间点再次检验保持。",
                "source_file": "notes.md",
                "source_anchor": "核心方法",
                "importance": "core",
                "tags": ["学习"],
                "question_types": ["apply"],
            },
        ]
        if "只输出测前讲解" in prompt:
            return lesson
        if "只生成 3-5 个原子概念" in prompt:
            return json.dumps({"concepts": concepts}, ensure_ascii=False)
        return json.dumps(
            {
                "lesson_title": "检索、反馈与间隔",
                "lesson_markdown": lesson,
                "concepts": concepts
            },
            ensure_ascii=False,
        )


class LearningServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.vault = self.root / "vault"
        (self.vault / ".obsidian").mkdir(parents=True)
        (self.vault / "notes.md").write_text(
            "# 核心方法\n\n主动取回、反馈和间隔复习共同形成学习闭环。\n",
            encoding="utf-8",
        )
        self.config_path = self.root / "config.json"
        save_config(
            {
                "vault": str(self.vault),
                "model": "fake-model",
                "ollama_url": "http://127.0.0.1:11434",
                "store_folder": "Learning Review",
                "max_source_chars": 8000,
                "request_timeout_seconds": 60,
            },
            self.config_path,
        )
        review_script = (
            Path(__file__).resolve().parents[1] / "vendor" / "review_store.py"
        )
        self.service = LearningService(
            config_path=self.config_path,
            runtime_dir=self.root / "runtime",
            review_script=review_script,
            model_client=FakeModel(),
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_lesson_precedes_questions_and_session_archives(self) -> None:
        started = self.service.start_session(["notes.md"], question_count=3)
        self.assertIn("lesson_markdown", started)
        self.assertNotIn("questions", started)
        self.assertNotIn("reference_answer", started)
        self.assertNotIn("闭卷测验题", started["lesson_markdown"])
        self.assertNotIn("主动取回和重读的证据", started["lesson_markdown"])

        session_id = started["session_id"]
        first = self.service.begin_quiz(session_id)["question"]
        self.assertEqual(first["index"], 1)
        self.assertNotIn("reference_answer", first)

        hint = self.service.hint(session_id)
        self.assertEqual(hint["hint_level"], 1)
        first_feedback = self.service.answer(
            session_id, "主动取回是合上资料后回想。"
        )
        self.assertFalse(first_feedback["complete"])
        self.assertEqual(first_feedback["feedback"]["grade"], "good")

        second = self.service.next_question(session_id)["question"]
        self.assertEqual(second["index"], 2)
        self.service.answer(session_id, "测验后要用反馈纠正错误。")

        third = self.service.next_question(session_id)["question"]
        self.assertEqual(third["index"], 3)
        final = self.service.answer(session_id, "因为长期保持还没有被未来取回检验。")
        self.assertTrue(final["complete"])

        archived = self.service.finish(session_id)
        self.assertTrue(archived["ok"])
        store = self.vault / "Learning Review"
        self.assertTrue((store / "dashboard.md").is_file())
        session_files = list((store / "sessions").glob("*.md"))
        self.assertTrue(session_files)
        archive = session_files[0].read_text(encoding="utf-8")
        self.assertIn("主动取回是合上资料后回想。", archive)
        self.assertIn("### 参考要点", archive)
        self.assertTrue((store / ".state" / "attempts.jsonl").is_file())

    def test_rejects_unselected_note_and_duplicate_submit(self) -> None:
        with self.assertRaises(Exception):
            self.service.start_session(["missing.md"], question_count=3)

        started = self.service.start_session(["notes.md"], question_count=3)
        session_id = started["session_id"]
        self.service.begin_quiz(session_id)
        self.service.answer(session_id, "我的回答")
        with self.assertRaises(Exception):
            self.service.answer(session_id, "重复提交")


if __name__ == "__main__":
    unittest.main()
