"""Studio workspace configuration, recent projects index, and project templates."""

from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .project import (
    _atomic_json,
    create_project,
    load_project,
    new_id,
    save_project,
)

DEFAULT_STUDIO_CONFIG: dict[str, Any] = {
    "workspace_dir": None,
    "recent_projects": [],
    "studio_theme": "light",
    "studio_mode": "standard",
}

PROJECT_TEMPLATES: list[dict[str, str]] = [
    {
        "id": "blank",
        "name": "空白模板",
        "subtitle": "从零开始",
        "description": "从零开始，完全由你创作。包含一个空白的「开始」节点。",
        "accent_color": "#D92D20",
        "badge": "内置模板",
    },
    {
        "id": "short_story",
        "name": "晨光回声 · 示例短篇",
        "subtitle": "完整多结局范例",
        "description": "内置完整多结局短篇范例，含双路线、汇合节点、立绘背景、音乐与片尾。",
        "accent_color": "#2E90FA",
        "badge": "示例模板",
    },
    {
        "id": "branching_starter",
        "name": "恋爱分支起步模板",
        "subtitle": "快速上手多分支",
        "description": "预置双角色、好感度变量、分支选项与双结局的开箱模板，直接通过 Z3 分支检查。",
        "accent_color": "#7F56D9",
        "badge": "分支模板",
    },
]


def resolve_config_path(config_path: Path | str | None = None) -> Path:
    """Resolve the persistent studio configuration JSON path."""
    if config_path is not None:
        return Path(config_path)
    env_path = os.environ.get("GALGAME_MAKER_CONFIG_PATH")
    if env_path:
        return Path(env_path)
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        return Path(local_appdata) / "GalGameMaker" / "studio_config.json"
    return Path.home() / ".galgame_maker" / "studio_config.json"


def _normalize_config(raw: Any) -> dict[str, Any]:
    config = {
        "workspace_dir": None,
        "recent_projects": [],
        "studio_theme": "light",
        "studio_mode": "standard",
    }
    if not isinstance(raw, dict):
        return config
    workspace_dir = raw.get("workspace_dir")
    if isinstance(workspace_dir, str) and workspace_dir.strip():
        config["workspace_dir"] = workspace_dir.strip()
    recent = raw.get("recent_projects")
    if isinstance(recent, list):
        cleaned_recent: list[dict[str, str]] = []
        seen: set[str] = set()
        for entry in recent:
            if not isinstance(entry, dict):
                continue
            path_val = entry.get("path")
            title_val = entry.get("title")
            if not isinstance(path_val, str) or not path_val.strip():
                continue
            norm = os.path.normcase(os.path.normpath(path_val))
            if norm in seen:
                continue
            seen.add(norm)
            cleaned_recent.append({
                "path": path_val,
                "title": str(title_val or Path(path_val).name),
                "last_opened": str(entry.get("last_opened", "")),
            })
        config["recent_projects"] = cleaned_recent[:12]
    theme = raw.get("studio_theme")
    if theme in {"light", "dark"}:
        config["studio_theme"] = theme
    mode = raw.get("studio_mode")
    if isinstance(mode, str) and mode in {"standard", "advanced"}:
        config["studio_mode"] = mode
    return config


def load_studio_config(config_path: Path | str | None = None) -> dict[str, Any]:
    """Load studio config from disk, falling back cleanly to defaults."""
    path = resolve_config_path(config_path)
    if not path.is_file():
        return _normalize_config(None)
    try:
        with path.open(encoding="utf-8") as stream:
            raw = json.load(stream)
    except (OSError, ValueError):
        return _normalize_config(None)
    return _normalize_config(raw)


def save_studio_config(config: dict[str, Any], config_path: Path | str | None = None) -> None:
    """Persist normalized studio config atomically."""
    path = resolve_config_path(config_path)
    normalized = _normalize_config(config)
    _atomic_json(path, normalized)


def record_recent_project(
    config: dict[str, Any],
    project_dir: Path | str,
    title: str,
    *,
    limit: int = 12,
) -> dict[str, Any]:
    """Insert or move a project to the front of ``config['recent_projects']``."""
    resolved = str(Path(project_dir).resolve())
    norm_target = os.path.normcase(os.path.normpath(resolved))
    existing = [
        entry
        for entry in config.get("recent_projects", [])
        if isinstance(entry, dict)
        and isinstance(entry.get("path"), str)
        and os.path.normcase(os.path.normpath(entry["path"])) != norm_target
    ]
    entry = {
        "path": resolved,
        "title": title.strip() or Path(resolved).name,
        "last_opened": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    config["recent_projects"] = [entry, *existing][: max(1, limit)]
    return config


def scan_workspace_projects(workspace_dir: Path | str | None) -> list[dict[str, Any]]:
    """Scan immediate subdirectories of ``workspace_dir`` for valid GalGame Maker projects."""
    if not workspace_dir:
        return []
    root = Path(workspace_dir)
    if not root.is_dir():
        return []
    found: list[dict[str, Any]] = []
    try:
        children = list(root.iterdir())
    except OSError:
        return []
    for child in children:
        if not child.is_dir() or child.name.startswith("."):
            continue
        project_file = child / "project.json"
        if not project_file.is_file():
            continue
        try:
            data = load_project(child)
            mtime = project_file.stat().st_mtime
        except (OSError, ValueError):
            continue
        found.append({
            "path": str(child.resolve()),
            "title": data["title"],
            "node_count": len(data.get("nodes", [])),
            "asset_count": len(data.get("assets", [])),
            "modified_at": mtime,
        })
    found.sort(key=lambda item: item["modified_at"], reverse=True)
    return found


def example_story_path() -> Path:
    """Return the repository's bundled example project directory."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        frozen_dir = Path(sys._MEIPASS) / "examples" / "short_story"
        if frozen_dir.exists():
            return frozen_dir
    return Path(__file__).resolve().parent.parent / "examples" / "short_story"


def is_bundled_example_path(path: Path | str) -> bool:
    """Return True if *path* is the bundled example directory or located inside it."""
    example = example_story_path().resolve()
    target = Path(path).resolve()
    return target == example or example in target.parents


def _create_blank_project(
    directory: Path,
    title: str,
    *,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    project = create_project(directory, title, settings=settings)
    start_id = new_id()
    project["start_node_id"] = start_id
    project["nodes"] = [
        {
            "id": start_id,
            "name": "开始",
            "items": [],
            "choices": [],
            "ending": None,
        }
    ]
    project["editor"] = {"node_positions": {start_id: {"x": 80, "y": 80}}}
    save_project(directory, project)
    return project


def _create_branching_starter(
    directory: Path,
    title: str,
    *,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    project = create_project(directory, title, settings=settings)
    lin_id = new_id()
    su_id = new_id()
    affection_id = new_id()
    n1_id = new_id()
    n2_id = new_id()
    n3_id = new_id()
    n4_id = new_id()
    choice_yes_id = new_id()
    choice_no_id = new_id()

    project["start_node_id"] = n1_id
    project["characters"] = [
        {
            "id": lin_id,
            "name": "林晓",
            "description": "热情爽朗的同班同学，喜欢放学后在天台观察星空。",
            "reference_art_id": None,
        },
        {
            "id": su_id,
            "name": "苏晚晴",
            "description": "文静细心的天文社成员，总带着一本笔记本。",
            "reference_art_id": None,
        },
    ]
    project["variables"] = [
        {
            "id": affection_id,
            "name": "好感度",
            "type": "int",
            "initial_value": 0,
            "scope": "global",
        }
    ]
    project["nodes"] = [
        {
            "id": n1_id,
            "name": "序章",
            "items": [
                {
                    "id": new_id(),
                    "type": "narration",
                    "text": "黄昏的风轻轻吹过教学楼走廊，夕阳把窗台染成暖金色。",
                },
                {
                    "id": new_id(),
                    "type": "dialogue",
                    "character_id": lin_id,
                    "text": "放学后有空吗？今天天台的视野特别好，一起去看看吧！",
                },
            ],
            "choices": [],
            "ending": None,
        },
        {
            "id": n2_id,
            "name": "天台抉择",
            "items": [
                {
                    "id": new_id(),
                    "type": "dialogue",
                    "character_id": su_id,
                    "text": "微风正好，你决定怎么回答呢？",
                }
            ],
            "choices": [
                {"id": choice_yes_id, "text": "答应一起去天台"},
                {"id": choice_no_id, "text": "今天先回家吧"},
            ],
            "ending": None,
        },
        {
            "id": n3_id,
            "name": "星空结局",
            "items": [
                {
                    "id": new_id(),
                    "type": "dialogue",
                    "character_id": lin_id,
                    "text": "太好了！你看，天边已经亮起第一颗星星了。",
                },
                {
                    "id": new_id(),
                    "type": "narration",
                    "text": "两人的约定在夜风里悄然展开。（星空结局）",
                },
            ],
            "choices": [],
            "ending": {"credits_video_asset_id": None},
        },
        {
            "id": n4_id,
            "name": "晚风结局",
            "items": [
                {
                    "id": new_id(),
                    "type": "dialogue",
                    "character_id": su_id,
                    "text": "没关系，那我们明天放学再约吧。",
                },
                {
                    "id": new_id(),
                    "type": "narration",
                    "text": "夕阳缓缓落下，平凡却温柔的一天结束了。（晚风结局）",
                },
            ],
            "choices": [],
            "ending": {"credits_video_asset_id": None},
        },
    ]
    project["edges"] = [
        {
            "id": new_id(),
            "from_node_id": n1_id,
            "to_node_id": n2_id,
            "condition": None,
            "effects": [],
        },
        {
            "id": new_id(),
            "from_node_id": n2_id,
            "to_node_id": n3_id,
            "condition": {"kind": "choice", "op": "eq", "choice_id": choice_yes_id},
            "effects": [{"variable_id": affection_id, "op": "add", "value": 10}],
        },
        {
            "id": new_id(),
            "from_node_id": n2_id,
            "to_node_id": n4_id,
            "condition": {"kind": "choice", "op": "eq", "choice_id": choice_no_id},
            "effects": [{"variable_id": affection_id, "op": "subtract", "value": 5}],
        },
    ]
    project["editor"] = {
        "node_positions": {
            n1_id: {"x": 60, "y": 140},
            n2_id: {"x": 360, "y": 140},
            n3_id: {"x": 680, "y": 40},
            n4_id: {"x": 680, "y": 240},
        }
    }
    save_project(directory, project)
    return project


def create_project_from_template(
    template_id: str,
    directory: Path | str,
    title: str,
    *,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a validated project in ``directory`` from a built-in template."""
    target = Path(directory)
    cleaned_title = title.strip()
    if not cleaned_title:
        raise ValueError("作品标题不能为空")
    if is_bundled_example_path(target):
        raise ValueError("不能在内置示例项目目录内部创建新工程")
    if target.exists():
        if not target.is_dir():
            raise FileExistsError(f"target path exists and is not a directory: {target}")
        if any(target.iterdir()):
            raise FileExistsError(f"project directory is not empty: {target}")

    existed_before = target.exists()
    try:
        if template_id == "blank":
            return _create_blank_project(target, cleaned_title, settings=settings)

        if template_id == "short_story":
            example_root = example_story_path()
            if not (example_root / "project.json").is_file():
                raise FileNotFoundError(f"built-in example project not found: {example_root}")
            target.mkdir(parents=True, exist_ok=True)
            shutil.copytree(
                example_root,
                target,
                ignore=shutil.ignore_patterns(".cache", ".versions", "__pycache__"),
                dirs_exist_ok=True,
            )
            project = load_project(target)
            project["project_id"] = new_id()
            project["title"] = cleaned_title
            if settings is not None:
                project["settings"] = dict(settings)
            save_project(target, project)
            return project

        if template_id == "branching_starter":
            return _create_branching_starter(target, cleaned_title, settings=settings)

        raise ValueError(f"unknown project template: {template_id}")
    except Exception:
        if not existed_before and target.exists():
            shutil.rmtree(target, ignore_errors=True)
        raise
