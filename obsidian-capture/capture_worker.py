from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
import traceback
from pathlib import Path

from quick_capture.ai import OllamaClient, fallback_analysis
from quick_capture.config import AppConfig, app_data_dir
from quick_capture.extractors import CaptureBundle, extract_file
from quick_capture.notes import NoteStore


def write_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def write_text(path: Path, value: str) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(value, encoding="utf-8")
    os.replace(temporary, path)


def run_job(job_path: Path) -> int:
    job = json.loads(job_path.read_text(encoding="utf-8"))
    work_dir = job_path.parent
    progress_path = work_dir / "progress.txt"
    result_path = work_dir / "result.json"
    error_path = work_dir / "error.txt"
    data_dir = Path(job["data_dir"])
    os.environ["OBSIDIAN_QUICK_CAPTURE_DATA"] = str(data_dir)

    config = AppConfig(
        vault_path=job["vault"],
        model=job["model"],
        auto_process_paste=True,
        open_obsidian_after_save=True,
    )
    config.validate()

    if job.get("mode") == "undo":
        store = NoteStore(config)
        recovery = store.undo(Path(job["path"]))
        write_json(result_path, {"mode": "undo", "recovery": str(recovery)})
        return 0

    def progress(message: str) -> None:
        write_text(progress_path, message)

    bundle = CaptureBundle(
        text=str(job.get("text", "")),
        files=[Path(value) for value in job.get("files", [])],
    )
    warnings: list[str] = []
    try:
        for path in bundle.files:
            progress(f"正在读取：{path.name}")
            try:
                bundle.extracted.append(extract_file(path))
            except Exception as error:
                warnings.append(f"{path.name} 的文字提取失败：{error}")
        source_text = bundle.combined_text
        if not source_text:
            source_text = "\n".join(f"导入文件：{path.name}" for path in bundle.files)
        progress("正在调用本地 AI 整理…")
        try:
            analysis = OllamaClient(config).analyze(
                source_text,
                [path.name for path in bundle.files],
                config.vault,
                on_status=progress,
            )
        except Exception as error:
            logging.exception("AI processing failed; using fallback")
            analysis = fallback_analysis(source_text, [path.name for path in bundle.files])
            warnings.append(f"本地 AI 调用失败，已改用基础排版：{error}")
        analysis.warnings = warnings + analysis.warnings
        progress("正在写入 Obsidian 笔记…")
        result = NoteStore(config).save(bundle, analysis, source_text)
        write_json(
            result_path,
            {
                "mode": "capture",
                "path": str(result.path),
                "relative_path": result.relative_path,
                "folder": analysis.folder,
                "duplicate": result.duplicate,
                "warnings": result.warnings,
                "title": analysis.title,
                "type": analysis.note_type,
                "ai_used": analysis.ai_used,
            },
        )
        return 0
    finally:
        bundle.cleanup()
        temp_root = Path(tempfile.gettempdir()).resolve()
        for value in job.get("cleanup_files", []):
            candidate = Path(value).resolve()
            try:
                candidate.relative_to(temp_root)
                candidate.unlink(missing_ok=True)
            except (ValueError, OSError):
                pass


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job", required=True)
    arguments = parser.parse_args()
    job_path = Path(arguments.job).resolve()
    error_path = job_path.parent / "error.txt"
    log_dir = app_data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=log_dir / "worker.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        encoding="utf-8",
    )
    try:
        return run_job(job_path)
    except Exception:
        detail = traceback.format_exc()
        logging.error("Worker failed\n%s", detail)
        write_text(error_path, detail)
        return 1


if __name__ == "__main__":
    sys.exit(main())
