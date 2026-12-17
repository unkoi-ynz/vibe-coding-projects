from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from .ai import AnalysisResult, TYPE_RULES, clean_url
from .config import AppConfig, app_data_dir
from .extractors import CaptureBundle, normalize_text


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".svg"}


@dataclass(slots=True)
class SaveResult:
    path: Path
    relative_path: str
    duplicate: bool = False
    attachments: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class DuplicateIndex:
    def __init__(self, vault: Path) -> None:
        self.vault = vault
        self.path = app_data_dir() / "content_index.json"
        self._lock = threading.Lock()
        index_existed = self.path.exists()
        self._values = self._load()
        if not index_existed:
            self._scan_vault()
            self._save()

    def _load(self) -> dict[str, str]:
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
            return {str(key): str(value) for key, value in value.items()}
        except (OSError, ValueError, TypeError):
            return {}

    def _save(self) -> None:
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(self._values, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary, self.path)

    def _scan_vault(self) -> None:
        ai_os = self.vault / "AI-OS"
        if not ai_os.is_dir():
            return
        for path in ai_os.rglob("*.md"):
            try:
                head = path.read_text(encoding="utf-8-sig", errors="ignore")[:4_000]
            except OSError:
                continue
            match = re.search(r'^content_hash:\s*["\']?([a-f0-9]{64})', head, re.MULTILINE)
            if match:
                self._values[match.group(1)] = self._relative(path)

    def lookup(self, fingerprint: str) -> Path | None:
        with self._lock:
            value = self._values.get(fingerprint)
            if not value:
                return None
            path = self.vault / value
            if path.is_file():
                return path
            self._values.pop(fingerprint, None)
            self._save()
            return None

    def add(self, fingerprint: str, path: Path) -> None:
        with self._lock:
            self._values[fingerprint] = self._relative(path)
            self._save()

    def remove(self, fingerprint: str) -> None:
        with self._lock:
            if self._values.pop(fingerprint, None) is not None:
                self._save()

    def _relative(self, path: Path) -> str:
        return path.relative_to(self.vault).as_posix()


class NoteStore:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.vault = config.vault
        self.index = DuplicateIndex(self.vault)

    def save(
        self,
        bundle: CaptureBundle,
        analysis: AnalysisResult,
        original_text: str,
    ) -> SaveResult:
        fingerprint = bundle.fingerprint()
        existing = self.index.lookup(fingerprint)
        if existing is not None:
            return SaveResult(
                path=existing,
                relative_path=existing.relative_to(self.vault).as_posix(),
                duplicate=True,
                warnings=["检测到完全相同的已导入内容，已直接打开原笔记。"],
            )

        now = time.localtime()
        attachment_links = self._install_attachments(bundle.files, fingerprint, now)
        folder = self.vault / analysis.folder
        folder.mkdir(parents=True, exist_ok=True)
        path = self._unique_path(folder, analysis, now)
        created = time.strftime("%Y-%m-%dT%H:%M:%S%z", now)
        note = build_note(
            analysis=analysis,
            fingerprint=fingerprint,
            created=created,
            attachment_links=attachment_links,
            original_text=original_text,
            model=self.config.model,
        )
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(note, encoding="utf-8", newline="\n")
        os.replace(temporary, path)
        self.index.add(fingerprint, path)
        return SaveResult(
            path=path,
            relative_path=path.relative_to(self.vault).as_posix(),
            attachments=attachment_links,
            warnings=list(analysis.warnings),
        )

    def _install_attachments(
        self,
        files: list[Path],
        fingerprint: str,
        now: time.struct_time,
    ) -> list[str]:
        destination = (
            self.vault
            / "AI-OS"
            / "08_Assets"
            / "Attachments"
            / time.strftime("%Y", now)
            / time.strftime("%m", now)
        )
        links: list[str] = []
        for source in files:
            source = source.resolve()
            try:
                relative = source.relative_to(self.vault.resolve())
                links.append(relative.as_posix())
                continue
            except ValueError:
                pass
            destination.mkdir(parents=True, exist_ok=True)
            clean_name = sanitize_filename(source.name, max_length=80)
            candidate = destination / f"{fingerprint[:10]}-{clean_name}"
            if candidate.exists():
                if candidate.stat().st_size == source.stat().st_size:
                    links.append(candidate.relative_to(self.vault).as_posix())
                    continue
                counter = 2
                while candidate.exists():
                    candidate = destination / f"{fingerprint[:10]}-{counter}-{clean_name}"
                    counter += 1
            shutil.copy2(source, candidate)
            links.append(candidate.relative_to(self.vault).as_posix())
        return links

    def _unique_path(
        self,
        folder: Path,
        analysis: AnalysisResult,
        now: time.struct_time,
    ) -> Path:
        title = sanitize_filename(analysis.title, max_length=18)
        candidate = folder / f"{title}.md"
        counter = 2
        while candidate.exists():
            candidate = folder / f"{title} {counter}.md"
            counter += 1
        return candidate

    def undo(self, path: Path) -> Path:
        resolved = path.resolve()
        ai_os = (self.vault / "AI-OS").resolve()
        try:
            resolved.relative_to(ai_os)
        except ValueError as error:
            raise ValueError("拒绝撤销笔记库之外的文件。") from error
        if not resolved.is_file():
            raise FileNotFoundError("要撤销的笔记已经不存在。")

        recovery = app_data_dir() / "recovery"
        recovery.mkdir(parents=True, exist_ok=True)
        target = recovery / f"{time.strftime('%Y%m%d-%H%M%S')}-{resolved.name}"
        shutil.move(str(resolved), str(target))
        try:
            head = target.read_text(encoding="utf-8-sig", errors="ignore")[:4_000]
            match = re.search(r'^content_hash:\s*["\']?([a-f0-9]{64})', head, re.MULTILINE)
            if match:
                self.index.remove(match.group(1))
        except OSError:
            pass
        return target

    def open_obsidian(self, relative_path: str) -> None:
        vault_name = quote(self.vault.name, safe="")
        note_name = quote(relative_path, safe="/")
        uri = f"obsidian://open?vault={vault_name}&file={note_name}"
        executable = Path(self.config.obsidian_exe).expanduser()
        if self.config.obsidian_exe and executable.is_file():
            subprocess.Popen([str(executable), uri], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return
        try:
            os.startfile(uri)
            return
        except OSError:
            pass
        candidates = [
            Path(os.environ.get("LOCALAPPDATA", "")) / "Obsidian" / "Obsidian.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Obsidian" / "Obsidian.exe",
            Path(os.environ.get("ProgramFiles", "")) / "Obsidian" / "Obsidian.exe",
            Path(r"D:\360Downloads\Obsidian\Obsidian.exe"),
        ]
        for candidate in candidates:
            if candidate.is_file():
                subprocess.Popen(
                    [str(candidate), uri],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                return
        raise FileNotFoundError("找不到 Obsidian 程序，也无法使用 obsidian:// 协议。")


def build_note(
    analysis: AnalysisResult,
    fingerprint: str,
    created: str,
    attachment_links: list[str],
    original_text: str,
    model: str,
) -> str:
    prefix = TYPE_RULES[analysis.note_type][0]
    note_id = f"{prefix}-{time.strftime('%Y%m%d-%H%M%S')}"
    tags = "\n".join(f"  - {yaml_string(tag)}" for tag in analysis.tags)
    detected_urls: list[str] = []
    for match in re.findall(r"https?://[^\s<>\]\)\"']+", original_text):
        url = clean_url(match)
        if not url:
            continue
        if url not in detected_urls:
            detected_urls.append(url)
        if len(detected_urls) >= 5:
            break
    sources = list(attachment_links) + detected_urls
    source_lines = "\n".join(f"  - {yaml_string(source)}" for source in sources)
    if not source_lines:
        source_lines = "  - \"剪贴板\""
    frontmatter = (
        "---\n"
        f"id: {yaml_string(note_id)}\n"
        f"type: {yaml_string(analysis.note_type)}\n"
        'status: "draft"\n'
        f"created: {yaml_string(created)}\n"
        f"domain: {yaml_string(analysis.folder.split('/')[-1])}\n"
        f"source_kind: {yaml_string(analysis.source_kind or 'unknown')}\n"
        "tags:\n"
        f"{tags}\n"
        "sources:\n"
        f"{source_lines}\n"
        f"confidence: {analysis.confidence:.2f}\n"
        f"content_hash: {yaml_string(fingerprint)}\n"
        f"ai_model: {yaml_string(model)}\n"
        "---\n\n"
    )
    body = analysis.body.strip()
    if not body.startswith("##"):
        body = "## 核心内容\n\n" + body
    overview = ""
    if analysis.key_points and "## 核心要点" not in body:
        overview = (
            "## 核心要点\n\n"
            + "\n".join(f"- {point}" for point in analysis.key_points[:8])
        )
    parts = [
        frontmatter,
        f"# {analysis.title}\n",
        f"> {analysis.summary}\n",
        overview,
        body,
    ]

    if attachment_links:
        source_items = []
        for link in attachment_links:
            suffix = Path(link).suffix.lower()
            if suffix in IMAGE_EXTENSIONS:
                source_items.append(f"- ![[{link}]]")
            else:
                source_items.append(f"- [[{link}|{Path(link).name}]]")
        parts.append("\n## 导入文件\n\n" + "\n".join(source_items))

    warning_text = "\n".join(f"> [!warning] {message}" for message in analysis.warnings)
    if warning_text:
        parts.append("\n" + warning_text)

    if original_text.strip():
        parts.append(
            "\n## 原始材料\n\n"
            "> 以下内容按导入时原样保留，用于逐字核对、追溯和防止整理遗漏。\n\n"
            "<details>\n<summary>展开完整原文</summary>\n\n"
            f"{normalize_text(original_text)}\n\n"
            "</details>"
        )
    return "\n\n".join(part.rstrip() for part in parts if part.strip()) + "\n"


def yaml_string(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def sanitize_filename(value: str, max_length: int = 60) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", value)
    value = re.sub(r"\s+", " ", value).strip(" .-_")
    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{number}" for number in range(1, 10)),
        *(f"LPT{number}" for number in range(1, 10)),
    }
    if value.upper() in reserved:
        value = f"_{value}"
    return (value or f"快速收集-{hashlib.sha1(os.urandom(16)).hexdigest()[:6]}")[:max_length].rstrip()
