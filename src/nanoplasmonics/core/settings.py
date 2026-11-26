"""Application-wide preferences (kept separate from project data)."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from .filenames import RegexConvention
from .pipeline import Pipeline


def settings_dir() -> Path:
    """Per-user configuration directory (``%APPDATA%`` on Windows)."""
    override = os.environ.get("NANOPLASMONICS_CONFIG_DIR")
    if override:
        return Path(override)
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "NanoplasmonikAnalyzer"


@dataclass
class AppSettings:
    recent_projects: list[str] = field(default_factory=list)
    last_directory: str = ""
    frame_cache_mb: int = 1024
    custom_conventions: list[dict[str, str]] = field(default_factory=list)  # name, pattern
    pipeline_library: list[dict[str, Any]] = field(default_factory=list)
    plot_presets: dict[str, dict[str, Any]] = field(default_factory=dict)
    csv_delimiter: str = ";"
    csv_decimal: str = ","
    window_geometry: str = ""
    window_state: str = ""

    def conventions(self) -> list[RegexConvention]:
        out = []
        for entry in self.custom_conventions:
            try:
                out.append(RegexConvention(entry["name"], entry["pattern"]))
            except (KeyError, ValueError, Exception):  # invalid user regex: skip
                continue
        return out

    def library(self) -> list[Pipeline]:
        out = []
        for entry in self.pipeline_library:
            try:
                out.append(Pipeline.from_dict(entry))
            except (KeyError, TypeError):
                continue
        return out

    def add_recent(self, path: str | Path) -> None:
        text = str(path)
        self.recent_projects = [text] + [p for p in self.recent_projects if p != text][:9]


def load_settings(path: Optional[Path] = None) -> AppSettings:
    path = path or settings_dir() / "settings.json"
    settings = AppSettings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return settings
    for key, value in data.items():
        if hasattr(settings, key) and isinstance(value, type(getattr(settings, key))):
            setattr(settings, key, value)
    return settings


def save_settings(settings: AppSettings, path: Optional[Path] = None) -> None:
    path = path or settings_dir() / "settings.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(asdict(settings), ensure_ascii=False, indent=1),
                        encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        pass  # preferences are a convenience; never block the analysis
