from __future__ import annotations

import os
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from quick_capture.ai import (
    LONG_DOCUMENT_THRESHOLD,
    AnalysisResult,
    OllamaClient,
    clean_source_text,
    clean_title,
    choose_title,
    normalize_analysis,
    preservation_report,
    resolve_classification,
)
from quick_capture.extractors import CaptureBundle, extract_docx, extract_file, ocr_image
from quick_capture.notes import NoteStore


class CoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        os.environ["OBSIDIAN_QUICK_CAPTURE_DATA"] = str(self.root / "appdata")
        self.vault = self.root / "Vault With Space"
        (self.vault / ".obsidian").mkdir(parents=True)
        folders = [
            "AI-OS/01_Inbox",
            "AI-OS/02_Research",
            "AI-OS/03_Knowledge/Knowledge-Cards",
            "AI-OS/04_AI_Lab/Prompts",
            "AI-OS/05_Business_Intelligence",
            "AI-OS/06_Projects/Active",
            "AI-OS/07_Personal_Growth",
            "AI-OS/08_Assets/Templates",
        ]
        for folder in folders:
            (self.vault / folder).mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        os.environ.pop("OBSIDIAN_QUICK_CAPTURE_DATA", None)
        self.temp.cleanup()

    def config(self):
        from quick_capture.config import AppConfig

        return AppConfig(vault_path=str(self.vault))

    def test_normalize_analysis_rejects_unknown_folder(self) -> None:
        value = normalize_analysis(
            {
                "title": "  ## 测试标题 ",
                "type": "knowledge",
                "folder": "../../Outside",
                "tags": ["#测试", "知识"],
                "summary": "摘要",
                "body": "## 核心观点\n\n这是充分详细且有实际意义的内容。",
                "confidence": 0.9,
            },
            "没有原文的测试内容，但需要达到整理长度。",
            [],
        )
        self.assertEqual(value.folder, "AI-OS/03_Knowledge/Knowledge-Cards")
        self.assertEqual(value.tags, ["测试", "知识"])

    def test_duplicate_empty_template_sections_are_removed(self) -> None:
        value = normalize_analysis(
            {
                "title": "去重测试",
                "type": "knowledge",
                "folder": "AI-OS/03_Knowledge/Knowledge-Cards",
                "tags": ["测试"],
                "summary": "摘要",
                "body": (
                    "## 核心观点\n\n这是有效的观点内容。\n\n"
                    "## 例子与反例\n\n这里有一个有效例子。\n\n"
                    "## 例子与反例\n\n未在原始内容中提及"
                ),
            },
            "测试内容足够长，用来验证重复标题的清理逻辑。",
            [],
        )
        self.assertEqual(value.body.count("## 例子与反例"), 1)
        self.assertIn("这里有一个有效例子", value.body)

    def test_title_is_short_and_web_image_links_are_removed(self) -> None:
        self.assertEqual(
            clean_title("四期AI播客深度解析：从技术原理到个人应用"),
            "四期AI播客",
        )
        self.assertEqual(
            clean_title("2026-12-04 AI四期播客深度解析"),
            "AI四期播客",
        )
        cleaned = clean_source_text(
            "[标题](https://images.openai.com/static-rsc-4/abc?purpose=inline)\n\n"
            "[原始页面](https://www.xiaoyuzhoufm.com/episode/1?utm_source=chatgpt.com&a=1)"
        )
        self.assertIn("标题", cleaned)
        self.assertIn(
            "[原始页面](https://www.xiaoyuzhoufm.com/episode/1?a=1)",
            cleaned,
        )
        self.assertNotIn("images.openai.com", cleaned)

    def test_long_document_is_fully_processed_in_chunks(self) -> None:
        class FakeClient(OllamaClient):
            def ensure_available(self):
                return None

            def _extract_chunk_insights(self, chunk, index, total):
                points = []
                for marker in ("开头标记", "中部唯一标记", "结尾唯一标记"):
                    if marker in chunk:
                        points.append(marker)
                return {
                    "central_subject": "四期AI播客",
                    "content_kind": "source_artifact",
                    "themes": ["AI", "播客"],
                    "key_points": points,
                    "evidence_terms": points,
                    "confidence": 0.8,
                }

            def _synthesize_metadata(self, insights, file_names):
                points = [
                    point
                    for insight in insights
                    for point in insight.get("key_points", [])
                ]
                return {
                    "title": "四期AI播客产业框架",
                    "type": "research",
                    "folder": "AI-OS/02_Research/Podcasts",
                    "source_kind": "podcast_transcript",
                    "tags": ["AI", "播客"],
                    "summary": "完整整理四期播客的技术、产业与个人应用。",
                    "key_points": points,
                    "confidence": 0.8,
                }

            def _format_chunk(self, chunk, index, total):
                return f"### 第 {index} 段\n\n{chunk}"

        source = (
            "# 四期AI播客解析\n\n"
            + "开头标记。\n\n"
            + ("中间普通段落，包含需要完整保留的内容。\n\n" * 500)
            + "中部唯一标记。\n\n"
            + ("结尾普通段落，包含需要完整保留的内容。\n\n" * 500)
            + "结尾唯一标记。"
        )
        self.assertGreater(len(source), LONG_DOCUMENT_THRESHOLD)
        client = FakeClient(self.config())
        result = client.analyze(source, ["ai播客解析.txt"], self.vault)
        self.assertIn("开头标记", result.body)
        self.assertIn("中部唯一标记", result.body)
        self.assertIn("结尾唯一标记", result.body)
        self.assertIn("中部唯一标记", result.key_points)
        self.assertEqual(result.folder, "AI-OS/02_Research/Podcasts")
        self.assertLessEqual(len(result.title), 18)
        self.assertNotIn("内容过长", result.body)

    def test_note_save_duplicate_and_undo(self) -> None:
        store = NoteStore(self.config())
        bundle = CaptureBundle(text="测试知识：先确认问题，再给出解决方案。")
        analysis = AnalysisResult(
            title="先确认问题再解决",
            note_type="knowledge",
            folder="AI-OS/03_Knowledge/Knowledge-Cards",
            tags=["沟通"],
            summary="先确认问题，再给出方案。",
            body="## 核心观点\n\n先确认问题，再给出解决方案。",
            confidence=0.8,
        )
        first = store.save(bundle, analysis, bundle.text)
        self.assertTrue(first.path.is_file())
        content = first.path.read_text(encoding="utf-8")
        self.assertIn("content_hash:", content)
        self.assertIn("# 先确认问题再解决", content)
        self.assertIn("## 原始材料", content)
        self.assertEqual(first.path.name, "先确认问题再解决.md")
        self.assertNotRegex(first.path.name, r"\d{8}")

        duplicate = store.save(bundle, analysis, bundle.text)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.path, first.path)

        recovered = store.undo(first.path)
        self.assertTrue(recovered.is_file())
        self.assertFalse(first.path.exists())

    def test_complex_filename_is_sanitized(self) -> None:
        store = NoteStore(self.config())
        bundle = CaptureBundle(text="项目：需要改进客户报价和交付流程。")
        analysis = AnalysisResult(
            title='客户:报价/交付?*"流程"',
            note_type="project",
            folder="AI-OS/06_Projects/Active",
            tags=["项目"],
            summary="项目测试",
            body="## 目标\n\n改进报价流程。",
        )
        result = store.save(bundle, analysis, bundle.text)
        self.assertTrue(result.path.is_file())
        self.assertNotIn(":", result.path.name)
        self.assertNotIn("/", result.path.name)
        self.assertFalse(result.path.name.startswith("P-"))

    def test_folder_is_always_compatible_with_detected_type(self) -> None:
        value = normalize_analysis(
            {
                "title": "测试知识",
                "type": "knowledge",
                "folder": "AI-OS/02_Research",
                "tags": ["测试"],
                "summary": "测试",
                "body": "## 核心观点\n\n这是足够详细的测试内容。",
                "confidence": 0.9,
            },
            "这是一个知识点，讨论底层机制与适用边界。",
            [],
        )
        self.assertEqual(value.folder, "AI-OS/03_Knowledge/Knowledge-Cards")

    def test_research_without_podcast_evidence_is_not_put_in_podcasts(self) -> None:
        value = normalize_analysis(
            {
                "title": "AI摘要不能替代原文",
                "type": "research",
                "folder": "AI-OS/02_Research/Podcasts",
                "source_kind": "podcast_transcript",
                "tags": ["AI"],
                "summary": "检查 AI 结论需要回到原文。",
                "body": "## 核心观点\n\n摘要会遗漏条件与反例。",
                "confidence": 0.9,
            },
            "来源：某研究机构。这是一份行业报告，讨论 AI 摘要遗漏数字、条件和反例的风险。",
            ["AI摘要行业报告.pdf"],
        )
        self.assertEqual(value.folder, "AI-OS/02_Research")
        self.assertNotEqual(value.source_kind, "podcast_transcript")

    def test_title_prefers_document_heading_over_local_example(self) -> None:
        source = (
            "# 如何判断 AI 结论是否可信\n\n"
            "先检查来源、证据位置和反例。\n\n"
            "例如，模型量化把 70B 模型的内存从 140GB 降到 40GB。"
        )
        self.assertEqual(
            choose_title("模型量化内存", source),
            "如何判断 AI 结论是否可信",
        )

    def test_prompt_engineering_note_gets_topic_title_not_filename(self) -> None:
        source = (
            "我随手想保存一个关于上下文与提示词工程有关的三大要点：\n"
            "- 告诉它判断标准，别只让它“做一下”\n"
            "- 让它给出证据，别只给结论\n"
            "- 把领域知识写进 CLAUDE.md，让它每次自动加载"
        )
        self.assertEqual(
            choose_title("CLAUDE.md", source),
            "上下文与提示词工程三大要点",
        )
        value = normalize_analysis(
            {
                "title": "CLAUDE.md",
                "type": "prompt",
                "folder": "AI-OS/04_AI_Lab/Prompts",
                "source_kind": "prompt",
                "tags": ["提示词工程", "上下文工程"],
                "summary": "提示词应明确判断标准、要求和证据，并自动加载领域知识。",
                "key_points": [
                    "告诉它判断标准，别只让它“做一下”",
                    "让它给出证据，别只给结论",
                    "把领域知识写进 CLAUDE.md，让它每次自动加载",
                ],
                "confidence": 0.95,
                "body": "## 三大要点\n\n- 给出判断标准\n- 要求证据\n- 自动加载领域知识",
            },
            source,
            [],
        )
        self.assertEqual(value.title, "上下文与提示词工程三大要点")
        self.assertEqual(value.note_type, "knowledge")
        self.assertEqual(value.folder, "AI-OS/03_Knowledge/Knowledge-Cards")
        self.assertEqual(value.source_kind, "knowledge_note")

    def test_reusable_prompt_template_is_still_a_prompt(self) -> None:
        source = (
            "# 旅行规划提示词\n\n"
            "你是一个旅行规划师。\n\n"
            "输入：目的地、日期、预算。\n"
            "输出格式：按天列出路线和预算。\n"
            "约束条件：每天不超过三个景点。"
        )
        note_type, folder = resolve_classification(
            "prompt",
            "AI-OS/04_AI_Lab/Prompts",
            source,
            [],
            0.9,
        )
        self.assertEqual(note_type, "prompt")
        self.assertEqual(folder, "AI-OS/04_AI_Lab/Prompts")

    def test_strong_project_structure_wins_over_ai_category(self) -> None:
        source = (
            "## 项目目标\n\n完成客户交付系统。\n\n"
            "## 里程碑\n\n- 10 月完成原型\n- 11 月上线\n\n"
            "## 任务清单\n\n- 负责人：小王\n- 截止日期：11 月 30 日\n"
        )
        note_type, folder = resolve_classification(
            "knowledge",
            "AI-OS/03_Knowledge/Knowledge-Cards",
            source,
            ["交付计划.md"],
            0.92,
        )
        self.assertEqual(note_type, "project")
        self.assertEqual(folder, "AI-OS/06_Projects/Active")

    def test_aggressive_summary_fails_preservation_check(self) -> None:
        source = (
            "模型量化把 70B 参数模型压缩后，内存占用从 140GB 降到 40GB。\n"
            "在 2026 年的测试中，推理速度提升 30%，但准确性下降 2%。\n"
            "这个方案只适用于显存受限且允许轻微精度损失的个人电脑。"
        )
        report = preservation_report(source, "模型量化可以降低内存并提升速度。")
        self.assertFalse(report.safe)
        self.assertLess(report.character_coverage, 0.82)

    def test_docx_and_pdf_extraction(self) -> None:
        docx = self.root / "sample.docx"
        document_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>第一段</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>第二段</w:t></w:r></w:p></w:body></w:document>"
        )
        with zipfile.ZipFile(docx, "w") as archive:
            archive.writestr("word/document.xml", document_xml)
        self.assertIn("第一段", extract_docx(docx))

        import pymupdf

        pdf = self.root / "sample.pdf"
        document = pymupdf.open()
        page = document.new_page()
        page.insert_text((72, 72), "A useful PDF sentence.")
        document.save(pdf)
        document.close()
        extracted = extract_file(pdf)
        self.assertIn("useful PDF", extracted.text)

    def test_windows_ocr(self) -> None:
        image_path = self.root / "ocr.png"
        image = Image.new("RGB", (1000, 220), "white")
        draw = ImageDraw.Draw(image)
        try:
            font = ImageFont.truetype("arial.ttf", 42)
        except OSError:
            font = ImageFont.load_default()
        draw.text((30, 80), "Obsidian Quick Capture 2026", fill="black", font=font)
        image.save(image_path)
        self.assertIn("Obsidian", ocr_image(image_path))


if __name__ == "__main__":
    unittest.main()
