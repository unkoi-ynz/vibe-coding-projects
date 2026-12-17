from __future__ import annotations

import hashlib
import html
import os
import re
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable
from xml.etree import ElementTree

from PIL import Image

try:
    import pymupdf as fitz
except ImportError:  # pragma: no cover - handled with a clear runtime error
    try:
        import fitz
    except ImportError:
        fitz = None

try:
    import openpyxl
except ImportError:  # pragma: no cover
    openpyxl = None


BASE_DIR = Path(__file__).resolve().parent.parent
OCR_SCRIPT = BASE_DIR / "scripts" / "windows_ocr.ps1"
LEGACY_WORD_SCRIPT = BASE_DIR / "scripts" / "extract_legacy_word.ps1"

TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".json",
    ".xml",
    ".yaml",
    ".yml",
    ".log",
    ".py",
    ".js",
    ".ts",
    ".html",
    ".htm",
    ".rtf",
}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}


@dataclass(slots=True)
class ExtractedFile:
    path: Path
    text: str
    cleanup_paths: list[Path] = field(default_factory=list)


@dataclass(slots=True)
class CaptureBundle:
    text: str = ""
    files: list[Path] = field(default_factory=list)
    extracted: list[ExtractedFile] = field(default_factory=list)

    @property
    def combined_text(self) -> str:
        sections: list[str] = []
        if self.text.strip():
            sections.append(self.text.strip())
        for item in self.extracted:
            content = item.text.strip()
            if content:
                sections.append(f"### 文件：{item.path.name}\n\n{content}")
        return "\n\n".join(sections).strip()

    @property
    def cleanup_paths(self) -> list[Path]:
        paths: list[Path] = []
        for item in self.extracted:
            paths.extend(item.cleanup_paths)
        return paths

    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        digest.update(normalize_text(self.text).encode("utf-8"))
        for path in self.files:
            digest.update(path.name.encode("utf-8", errors="replace"))
            digest.update(file_digest(path))
        return digest.hexdigest()

    def cleanup(self) -> None:
        for path in self.cleanup_paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


class _HTMLTextParser(HTMLParser):
    BLOCK_TAGS = {
        "p",
        "div",
        "section",
        "article",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "tr",
        "br",
    }

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._ignored_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript"}:
            self._ignored_depth += 1
        if tag in self.BLOCK_TAGS and self._ignored_depth == 0:
            self.parts.append("\n")
        if tag == "li" and self._ignored_depth == 0:
            self.parts.append("- ")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"} and self._ignored_depth:
            self._ignored_depth -= 1
        if tag in self.BLOCK_TAGS and self._ignored_depth == 0:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._ignored_depth == 0:
            self.parts.append(html.unescape(data))

    def text(self) -> str:
        raw = "".join(self.parts)
        raw = re.sub(r"[ \t]+\n", "\n", raw)
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        return raw.strip()


def normalize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.splitlines()]
    text = "\n".join(lines).strip()
    return re.sub(r"\n{4,}", "\n\n\n", text)


def file_digest(path: Path) -> bytes:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.digest()


def read_plain_text(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "utf-16", "latin-1"):
        try:
            return normalize_text(data.decode(encoding))
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _xml_text(path: Path, members: Iterable[str], text_tag: str = "t") -> str:
    parts: list[str] = []
    with zipfile.ZipFile(path) as archive:
        for member in members:
            try:
                root = ElementTree.fromstring(archive.read(member))
            except (KeyError, ElementTree.ParseError):
                continue
            paragraph: list[str] = []
            for element in root.iter():
                if element.tag.endswith(f"}}{text_tag}") or element.tag == text_tag:
                    paragraph.append(element.text or "")
                if element.tag.endswith("}p"):
                    value = "".join(paragraph).strip()
                    if value:
                        parts.append(value)
                    paragraph = []
            if paragraph:
                parts.append("".join(paragraph).strip())
    return normalize_text("\n\n".join(parts))


def extract_docx(path: Path) -> str:
    return _xml_text(path, ["word/document.xml"])


def extract_pptx(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        members = sorted(
            (
                name
                for name in archive.namelist()
                if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)
            ),
            key=lambda name: int(re.search(r"(\d+)", name).group(1)),
        )
    return _xml_text(path, members, text_tag="t")


def extract_xlsx(path: Path) -> str:
    if openpyxl is None:
        raise RuntimeError("缺少 openpyxl，无法读取 Excel 文件")
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sections: list[str] = []
    try:
        for sheet in workbook.worksheets:
            rows: list[str] = []
            for row in sheet.iter_rows(values_only=True):
                values = ["" if value is None else str(value) for value in row]
                if any(value.strip() for value in values):
                    rows.append(" | ".join(values))
            if rows:
                sections.append(f"## 工作表：{sheet.title}\n\n" + "\n".join(rows))
    finally:
        workbook.close()
    return normalize_text("\n\n".join(sections))


def _powershell_file(script: Path, path: Path) -> str:
    completed = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-Path",
            str(path),
        ],
        capture_output=True,
        timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    stdout = _decode_console(completed.stdout).strip()
    stderr = _decode_console(completed.stderr).strip()
    if completed.returncode != 0:
        raise RuntimeError(stderr or stdout or "Windows OCR/Word 提取失败")
    return normalize_text(stdout)


def _decode_console(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "utf-16-le"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def ocr_image(path: Path) -> str:
    return _powershell_file(OCR_SCRIPT, path)


def extract_pdf(path: Path) -> ExtractedFile:
    if fitz is None:
        raise RuntimeError("缺少 PyMuPDF，无法读取 PDF")
    document = fitz.open(path)
    if document.page_count > 300:
        document.close()
        raise ValueError("PDF 超过 300 页，请先拆分后再导入。")
    sections: list[str] = []
    cleanup: list[Path] = []
    try:
        for index, page in enumerate(document, start=1):
            text = normalize_text(page.get_text("text"))
            if len(text) < 20:
                descriptor, raw_path = tempfile.mkstemp(suffix=".png")
                os.close(descriptor)
                image_path = Path(raw_path)
                cleanup.append(image_path)
                pixmap = page.get_pixmap(dpi=180, alpha=False)
                pixmap.save(image_path)
                ocr_text = ocr_image(image_path)
                if ocr_text:
                    text = ocr_text
            if text:
                sections.append(f"## 第 {index} 页\n\n{text}")
    finally:
        document.close()
    return ExtractedFile(
        path=path,
        text=normalize_text("\n\n".join(sections)),
        cleanup_paths=cleanup,
    )


def html_to_text(text: str) -> str:
    parser = _HTMLTextParser()
    parser.feed(text)
    return parser.text()


def extract_file(path: Path) -> ExtractedFile:
    path = path.expanduser().resolve()
    if not path.is_file():
        raise ValueError(f"文件不存在：{path}")
    if path.stat().st_size > 150 * 1024 * 1024:
        raise ValueError(f"文件超过 150 MB：{path.name}")

    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return extract_pdf(path)
    if suffix == ".docx":
        text = extract_docx(path)
    elif suffix == ".doc":
        text = _powershell_file(LEGACY_WORD_SCRIPT, path)
    elif suffix == ".pptx":
        text = extract_pptx(path)
    elif suffix in {".xlsx", ".xlsm"}:
        text = extract_xlsx(path)
    elif suffix in IMAGE_EXTENSIONS:
        text = ocr_image(path)
    elif suffix in {".html", ".htm"}:
        text = html_to_text(read_plain_text(path))
    elif suffix == ".rtf":
        text = read_plain_text(path)
        text = re.sub(r"\\[a-zA-Z]+\d* ?", "", text)
        text = text.replace("{", "").replace("}", "")
    else:
        text = read_plain_text(path)
    return ExtractedFile(path=path, text=normalize_text(text))


def prepare_clipboard_image(image: Image.Image) -> Path:
    descriptor, raw_path = tempfile.mkstemp(suffix=".png")
    os.close(descriptor)
    path = Path(raw_path)
    image.convert("RGB").save(path, format="PNG")
    return path
