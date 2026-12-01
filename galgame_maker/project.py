"""Versioned, movable project folders and owned media files."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import uuid
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any


PROJECT_VERSION = 1
MUSIC_KINDS = ("bgm", "song")
ASSET_KINDS = {"image", "text", "sfx", "voice", "video", *MUSIC_KINDS}
SPRITE_DIMENSIONS = {"expression": "神态", "outfit": "服装", "action": "动作"}
CANVAS_PRESETS = (
    ("1920x1080", 1920, 1080, "1920 × 1080 (Full HD)"),
    ("1280x720", 1280, 720, "1280 × 720 (HD)"),
    ("2560x1440", 2560, 1440, "2560 × 1440 (2K)"),
    ("1080x1920", 1080, 1920, "1080 × 1920 (竖屏)"),
)
DEFAULT_PROJECT_SETTINGS = {
    "canvas_width": 1920,
    "canvas_height": 1080,
    "author": "",
    "description": "",
    "window_title": "",
    "background_color": "#000000",
    "autosave_enabled": True,
    "autosave_interval_sec": 60,
    "highlight_speaker": True,
}
ROOT_REQUIRED = {
    "schema_version", "project_id", "title", "start_node_id",
    "nodes", "edges", "variables", "assets", "characters",
}
ROOT_OPTIONAL = {"theme", "relationships", "documents", "excerpts", "editor", "settings"}
ENTITY_COLLECTIONS = (
    "nodes", "edges", "variables", "assets", "characters",
    "relationships", "documents", "excerpts",
)
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
HEX_COLOR_PATTERN = re.compile(r"#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})\Z")


def normalized_project_settings(project: dict[str, Any] | None) -> dict[str, Any]:
    """Return project settings merged over defaults."""
    merged = dict(DEFAULT_PROJECT_SETTINGS)
    if project and isinstance(project.get("settings"), dict):
        for key, value in project["settings"].items():
            if key in merged:
                merged[key] = value
    return merged


class ProjectFormatError(ValueError):
    """A project file violates its versioned data contract."""


def new_id() -> str:
    return str(uuid.uuid4())


def _uuid(value: Any, location: str) -> None:
    if not isinstance(value, str):
        raise ProjectFormatError(f"{location} must be a UUID string")
    try:
        parsed = uuid.UUID(value)
    except ValueError as error:
        raise ProjectFormatError(f"{location} must be a UUID string") from error
    if str(parsed) != value:
        raise ProjectFormatError(f"{location} must use canonical UUID spelling")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ProjectFormatError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def resolve_asset_path(directory: Path | str, relative: str) -> Path:
    """Resolve an owned asset, rejecting lexical escapes and symlink escapes."""
    if not isinstance(relative, str) or not relative:
        raise ProjectFormatError("asset path must be a nonempty string")
    posix = PurePosixPath(relative)
    windows = PureWindowsPath(relative)
    if (
        "\\" in relative
        or windows.drive
        or windows.root
        or ":" in relative
        or posix.is_absolute()
        or len(posix.parts) < 2
        or posix.parts[0] != "assets"
        or any(part in {".", ".."} for part in relative.split("/"))
    ):
        raise ProjectFormatError(f"unsafe asset path: {relative}")
    root = Path(directory).resolve()
    assets_root = (root / "assets").resolve()
    if not assets_root.is_relative_to(root):
        raise ProjectFormatError("assets directory escapes the project")
    target = (root / Path(*posix.parts)).resolve()
    if not target.is_relative_to(assets_root) or target == assets_root:
        raise ProjectFormatError(f"asset path escapes the project: {relative}")
    return target


def validate_project(data: Any, directory: Path | str) -> None:
    if not isinstance(data, dict):
        raise ProjectFormatError("project root must be an object")
    missing = ROOT_REQUIRED - data.keys()
    unknown = data.keys() - ROOT_REQUIRED - ROOT_OPTIONAL
    if missing:
        raise ProjectFormatError(f"missing project field: {sorted(missing)[0]}")
    if unknown:
        raise ProjectFormatError(f"unknown project field: {sorted(unknown)[0]}")
    if type(data["schema_version"]) is not int or data["schema_version"] != PROJECT_VERSION:
        raise ProjectFormatError(f"unsupported project schema_version: {data['schema_version']}")
    _uuid(data["project_id"], "project_id")
    if not isinstance(data["title"], str) or not data["title"].strip():
        raise ProjectFormatError("title must be a nonempty string")
    if data["start_node_id"] is not None:
        _uuid(data["start_node_id"], "start_node_id")

    seen_ids = {data["project_id"]}
    for collection in ENTITY_COLLECTIONS:
        records = data.get(collection, [])
        if not isinstance(records, list):
            raise ProjectFormatError(f"{collection} must be an array")
        for index, record in enumerate(records):
            location = f"{collection}[{index}]"
            if not isinstance(record, dict) or "id" not in record:
                raise ProjectFormatError(f"{location}.id is required")
            _uuid(record["id"], f"{location}.id")
            if record["id"] in seen_ids:
                raise ProjectFormatError(f"duplicate entity ID at {location}")
            seen_ids.add(record["id"])

    character_ids = {character["id"] for character in data["characters"]}
    for index, asset in enumerate(data["assets"]):
        location = f"assets[{index}]"
        required = {"id", "name", "kind", "path", "sha256"}
        if required - asset.keys() or asset.keys() - required - {"tags", "sprite_variant"}:
            raise ProjectFormatError(f"{location} has missing or unknown fields")
        if not isinstance(asset["name"], str) or not asset["name"].strip():
            raise ProjectFormatError(f"{location}.name must be nonempty")
        if not isinstance(asset["kind"], str) or asset["kind"] not in ASSET_KINDS:
            raise ProjectFormatError(f"{location}.kind is invalid")
        if not isinstance(asset["sha256"], str) or not SHA256_PATTERN.fullmatch(asset["sha256"]):
            raise ProjectFormatError(f"{location}.sha256 is invalid")
        if not isinstance(asset.get("tags", []), list) or any(
            not isinstance(tag, str) for tag in asset.get("tags", [])
        ):
            raise ProjectFormatError(f"{location}.tags must be strings")
        resolve_asset_path(directory, asset["path"])
        if "sprite_variant" in asset:
            variant = asset["sprite_variant"]
            if (
                asset["kind"] != "image" or not isinstance(variant, dict)
                or set(variant) != {"character_id", *SPRITE_DIMENSIONS}
                or not all(isinstance(value, str) for value in variant.values())
                or variant["character_id"] not in character_ids
            ):
                raise ProjectFormatError(f"{location}.sprite_variant is invalid")

    if "settings" in data:
        settings = data["settings"]
        if not isinstance(settings, dict):
            raise ProjectFormatError("settings must be an object")
        unknown_settings = set(settings) - set(DEFAULT_PROJECT_SETTINGS)
        if unknown_settings:
            raise ProjectFormatError(f"unknown settings field: {sorted(unknown_settings)[0]}")
        for dim in ("canvas_width", "canvas_height"):
            if dim in settings:
                val = settings[dim]
                if type(val) is not int or not 320 <= val <= 7680:
                    raise ProjectFormatError(
                        f"settings.{dim} must be an integer between 320 and 7680"
                    )
        for text_key in ("author", "description", "window_title"):
            if text_key in settings and not isinstance(settings[text_key], str):
                raise ProjectFormatError(f"settings.{text_key} must be a string")
        if "background_color" in settings:
            color = settings["background_color"]
            if not isinstance(color, str) or not HEX_COLOR_PATTERN.fullmatch(color):
                raise ProjectFormatError("settings.background_color must be a hex color")
        if "autosave_enabled" in settings and type(settings["autosave_enabled"]) is not bool:
            raise ProjectFormatError("settings.autosave_enabled must be a boolean")
        if "autosave_interval_sec" in settings:
            interval = settings["autosave_interval_sec"]
            if type(interval) is not int or not 10 <= interval <= 3600:
                raise ProjectFormatError(
                    "settings.autosave_interval_sec must be an integer between 10 and 3600"
                )
        if "highlight_speaker" in settings and type(settings["highlight_speaker"]) is not bool:
            raise ProjectFormatError("settings.highlight_speaker must be a boolean")


def _atomic_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n",
            dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def create_project(
    directory: Path | str,
    title: str,
    *,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    root = Path(directory)
    if root.exists():
        if not root.is_dir():
            raise FileExistsError(f"target path exists and is not a directory: {root}")
        if any(root.iterdir()):
            raise FileExistsError(f"project directory is not empty: {root}")
    data: dict[str, Any] = {
        "schema_version": PROJECT_VERSION,
        "project_id": new_id(),
        "title": title,
        "start_node_id": None,
        "nodes": [],
        "edges": [],
        "variables": [],
        "assets": [],
        "characters": [],
    }
    if settings is not None:
        data["settings"] = dict(settings)
    validate_project(data, root)
    root.mkdir(parents=True, exist_ok=True)
    (root / "assets").mkdir(exist_ok=True)
    _atomic_json(root / "project.json", data)
    return data


def load_project(directory: Path | str) -> dict[str, Any]:
    root = Path(directory)
    with (root / "project.json").open(encoding="utf-8") as stream:
        data = json.load(stream, object_pairs_hook=_unique_object)
    validate_project(data, root)
    return data


def save_project(
    directory: Path | str,
    data: dict[str, Any],
    *,
    record_version: bool = False,
    version_label: str = "保存快照",
    auto_version: bool = False,
    skip_if_unchanged: bool = True,
    max_auto_versions: int | None = None,
    verify_existing_blobs: bool = True,
) -> None:
    root = Path(directory)
    if not (root / "project.json").is_file():
        raise FileNotFoundError(root / "project.json")
    validate_project(data, root)
    _atomic_json(root / "project.json", data)
    if record_version:
        from .versioning import create_version

        create_version(
            root,
            data,
            label=version_label,
            auto=auto_version,
            skip_if_unchanged=skip_if_unchanged,
            max_auto_versions=max_auto_versions,
            verify_existing_blobs=verify_existing_blobs,
        )


def import_asset(
    directory: Path | str,
    data: dict[str, Any],
    source: Path | str,
    kind: str,
    name: str,
) -> dict[str, Any]:
    """Copy and hash once, publish bytes, then expose the new record in memory.

    The caller saves the project snapshot after this returns. If that later save
    fails, the unreferenced new file can be retried or cleaned without damaging
    the prior project snapshot.
    """
    root = Path(directory)
    validate_project(data, root)
    if kind not in ASSET_KINDS:
        raise ValueError(f"unsupported asset kind: {kind}")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("asset name must be nonempty")
    source_path = Path(source)
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    asset_id = new_id()
    suffix = source_path.suffix.lower()
    relative = f"assets/{asset_id}{suffix}"
    destination = resolve_asset_path(root, relative)
    destination.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=destination.parent, prefix=f".{asset_id}.",
            suffix=".tmp", delete=False,
        ) as output:
            temporary = Path(output.name)
            with source_path.open("rb") as input_file:
                while chunk := input_file.read(1024 * 1024):
                    output.write(chunk)
                    digest.update(chunk)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, destination)
        record = {
            "id": asset_id, "name": name, "kind": kind,
            "path": relative, "sha256": digest.hexdigest(),
        }
        data["assets"].append(record)
        return record
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def replace_asset(
    directory: Path | str,
    data: dict[str, Any],
    asset_id: str,
    source: Path | str,
) -> dict[str, Any]:
    """Replace an asset's file bytes while preserving its stable ID and references."""
    root = Path(directory)
    validate_project(data, root)
    record = next((asset for asset in data["assets"] if asset["id"] == asset_id), None)
    if record is None:
        raise ValueError(f"unknown asset: {asset_id}")
    source_path = Path(source)
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    file_id = new_id()
    suffix = source_path.suffix.lower()
    relative = f"assets/{file_id}{suffix}"
    destination = resolve_asset_path(root, relative)
    destination.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=destination.parent, prefix=f".{file_id}.",
            suffix=".tmp", delete=False,
        ) as output:
            temporary = Path(output.name)
            with source_path.open("rb") as input_file:
                while chunk := input_file.read(1024 * 1024):
                    output.write(chunk)
                    digest.update(chunk)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, destination)
        record["path"] = relative
        record["sha256"] = digest.hexdigest()
        return record
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def verify_assets(
    directory: Path | str,
    data: dict[str, Any],
    *,
    hash_cache: dict[tuple[str, int, int], str] | None = None,
) -> list[dict[str, str]]:
    """Recompute SHA-256 for every asset in the project and return any issues."""
    root = Path(directory)
    issues: list[dict[str, str]] = []
    for asset in data.get("assets", []):
        try:
            path = resolve_asset_path(root, asset["path"])
        except ProjectFormatError as error:
            issues.append({
                "asset_id": asset["id"], "name": asset["name"],
                "path": asset.get("path", ""), "issue": str(error),
            })
            continue
        try:
            if not path.is_file():
                issues.append({
                    "asset_id": asset["id"], "name": asset["name"],
                    "path": asset["path"], "issue": "missing",
                })
                continue
            stat = path.stat()
            cache_key = (str(path), stat.st_mtime_ns, stat.st_size)
            actual_sha: str | None = (
                hash_cache.get(cache_key) if hash_cache is not None else None
            )
            if actual_sha is None:
                digest = hashlib.sha256()
                with path.open("rb") as stream:
                    while chunk := stream.read(1024 * 1024):
                        digest.update(chunk)
                actual_sha = digest.hexdigest()
                if hash_cache is not None:
                    hash_cache[cache_key] = actual_sha
        except OSError:
            issues.append({
                "asset_id": asset["id"], "name": asset["name"],
                "path": asset["path"], "issue": "unreadable",
            })
            continue
        if actual_sha != asset["sha256"]:
            issues.append({
                "asset_id": asset["id"], "name": asset["name"],
                "path": asset["path"], "issue": "mismatch",
            })
    return issues


_SAFE_GAME_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def validate_game_id(game_id: str) -> str:
    """Validate game_id as a single safe path segment without path traversal."""
    if (
        not isinstance(game_id, str)
        or not game_id
        or game_id == "."
        or ".." in game_id
        or not _SAFE_GAME_ID_RE.fullmatch(game_id)
    ):
        raise ValueError(f"invalid game_id: {game_id!r}")
    return game_id


def local_appdata_root(local_appdata: Path | str | None = None) -> Path:
    """Resolve user data root, falling back when LOCALAPPDATA is unset."""
    if local_appdata is not None:
        return Path(local_appdata)
    env_root = os.environ.get("LOCALAPPDATA", "").strip()
    if env_root:
        return Path(env_root)
    try:
        return Path.home() / ".local" / "share"
    except RuntimeError:
        return Path(tempfile.gettempdir()) / "local_share"
