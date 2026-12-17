from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


APP_NAME = "Obsidian Quick Capture"
DEFAULT_VAULT = Path.home() / "Desktop" / "Universe storage"
DEFAULT_MODEL = "qwen2.5:7b-instruct"


def app_data_dir() -> Path:
    override = os.environ.get("OBSIDIAN_QUICK_CAPTURE_DATA")
    if override:
        path = Path(override).expanduser()
    else:
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        path = base / "ObsidianQuickCapture"
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass(slots=True)
class AppConfig:
    vault_path: str = str(DEFAULT_VAULT)
    model: str = DEFAULT_MODEL
    hotkey: str = "Ctrl+Alt+V"
    auto_process_paste: bool = True
    open_obsidian_after_save: bool = True
    ollama_url: str = "http://127.0.0.1:11434"
    obsidian_exe: str = ""

    @property
    def vault(self) -> Path:
        return Path(self.vault_path).expanduser()

    def validate(self) -> None:
        vault = self.vault
        if not vault.is_dir():
            raise ValueError(f"Obsidian 笔记库不存在：{vault}")
        if not (vault / ".obsidian").is_dir():
            raise ValueError(f"该文件夹不是 Obsidian 笔记库：{vault}")
        if not (vault / "AI-OS").is_dir():
            raise ValueError(f"笔记库中缺少 AI-OS 文件夹：{vault / 'AI-OS'}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "AppConfig":
        allowed = cls.__dataclass_fields__.keys()
        return cls(**{key: value[key] for key in allowed if key in value})


def config_path() -> Path:
    return app_data_dir() / "config.json"


def load_config() -> AppConfig:
    path = config_path()
    if not path.exists():
        config = AppConfig()
        save_config(config)
        return config
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return AppConfig.from_dict(value)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return AppConfig()


def save_config(config: AppConfig) -> None:
    path = config_path()
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(config.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(temporary, path)
