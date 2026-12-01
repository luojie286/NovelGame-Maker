"""Persistent pure-Python settings store for player audio mixer and text pacing."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .project import _atomic_json, _unique_object

DEFAULT_PLAYER_SETTINGS: dict[str, int] = {
    "bgm_volume_pct": 100,
    "sfx_volume_pct": 100,
    "voice_volume_pct": 100,
    "text_speed_ms": 30,
    "auto_delay_ms": 1200,
}

_RANGES: dict[str, tuple[int, int]] = {
    "bgm_volume_pct": (0, 100),
    "sfx_volume_pct": (0, 100),
    "voice_volume_pct": (0, 100),
    "text_speed_ms": (10, 80),
    "auto_delay_ms": (400, 4000),
}


def normalize_player_settings(raw: dict[str, Any] | None) -> dict[str, int]:
    """Clamp and merge raw player settings over safe defaults."""
    merged = dict(DEFAULT_PLAYER_SETTINGS)
    if not isinstance(raw, dict):
        return merged
    for key, (low, high) in _RANGES.items():
        val = raw.get(key)
        if type(val) is int:
            merged[key] = max(low, min(high, val))
    return merged


def player_settings_path(game_id: str, local_appdata: Path | str | None = None) -> Path:
    from .project import local_appdata_root, validate_game_id

    safe_id = validate_game_id(game_id)
    root = local_appdata_root(local_appdata)
    return root / "GalGameMaker" / "Settings" / f"{safe_id}.json"


def load_player_settings(
    game_id: str,
    local_appdata: Path | str | None = None,
) -> dict[str, int]:
    """Load per-game player settings, returning defaults if absent or unreadable."""
    try:
        path = player_settings_path(game_id, local_appdata)
    except KeyError:
        return dict(DEFAULT_PLAYER_SETTINGS)
    if not path.is_file():
        return dict(DEFAULT_PLAYER_SETTINGS)
    try:
        with path.open(encoding="utf-8") as stream:
            data = json.load(stream, object_pairs_hook=_unique_object)
    except (OSError, ValueError):
        return dict(DEFAULT_PLAYER_SETTINGS)
    return normalize_player_settings(data if isinstance(data, dict) else None)


def save_player_settings(
    game_id: str,
    settings: dict[str, Any],
    local_appdata: Path | str | None = None,
) -> Path:
    """Atomically persist normalized player settings."""
    path = player_settings_path(game_id, local_appdata)
    payload = {
        "schema_version": 1,
        "game_id": game_id,
        **normalize_player_settings(settings),
    }
    _atomic_json(path, payload)
    return path
