"""Shared schemas, defaults, normalization, and validation for cinematic performance blocks."""

from __future__ import annotations

import re
from typing import Any

PERFORMANCE_ITEM_TYPES = ("curtain", "camera", "reset_camera", "particle", "filter", "wait")

CURTAIN_ACTIONS = ("close", "open", "close_open")
CURTAIN_ACTION_LABELS = {
    "close": "合上",
    "open": "打开",
    "close_open": "合上再打开",
}

CURTAIN_MODES = ("fullscreen", "letterbox_tb", "letterbox_lr", "frame")
CURTAIN_MODE_LABELS = {
    "fullscreen": "全屏",
    "letterbox_tb": "上下黑边",
    "letterbox_lr": "左右黑边",
    "frame": "四周黑边",
}

PARTICLE_PRESETS = ("none", "snow", "rain", "petals", "sparkles")
PARTICLE_PRESET_LABELS = {
    "none": "关闭粒子",
    "snow": "飘雪",
    "rain": "细雨",
    "petals": "樱花瓣",
    "sparkles": "星尘微光",
}

FILTER_PRESETS = ("none", "warm", "sepia", "cool", "night", "grayscale")
FILTER_PRESET_LABELS = {
    "none": "无滤镜",
    "warm": "暖阳",
    "sepia": "怀旧",
    "cool": "清冷",
    "night": "夜幕",
    "grayscale": "黑白回忆",
}

WAIT_PRESET_DURATIONS = (200, 500, 1000, 2000, 3000)

HEX_COLOR_PATTERN = re.compile(r"#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})\Z")


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(low, min(high, value))


def _normalize_hex_color(value: Any, default: str = "#000000") -> str:
    if isinstance(value, str):
        cleaned = value.strip()
        if HEX_COLOR_PATTERN.fullmatch(cleaned):
            if len(cleaned) == 4:
                r, g, b = cleaned[1], cleaned[2], cleaned[3]
                return f"#{r}{r}{g}{g}{b}{b}".upper()
            return cleaned.upper()
    return default


def default_performance_fields(kind: str) -> dict[str, Any]:
    """Return fresh default fields for inserting a performance item."""
    if kind == "curtain":
        return {
            "action": "close",
            "mode": "fullscreen",
            "duration_ms": 600,
            "color": "#000000",
        }
    if kind == "camera":
        return {
            "zoom_pct": 115,
            "offset_x": 0,
            "offset_y": 0,
            "rotation_deg": 0,
            "shake_intensity": 0,
            "vignette_pct": 0,
            "duration_ms": 500,
        }
    if kind == "reset_camera":
        return {"duration_ms": 400}
    if kind == "particle":
        return {"preset": "snow", "density": 50, "fade_ms": 500}
    if kind == "filter":
        return {"preset": "warm", "intensity_pct": 60}
    if kind == "wait":
        return {"duration_ms": 500}
    raise ValueError(f"unsupported performance block kind: {kind}")


def normalize_curtain(item: dict[str, Any]) -> dict[str, Any]:
    action = item.get("action", "close")
    if action not in CURTAIN_ACTIONS:
        action = "close"
    mode = item.get("mode", "fullscreen")
    if mode not in CURTAIN_MODES:
        mode = "fullscreen"
    return {
        "action": action,
        "mode": mode,
        "duration_ms": _clamp_int(item.get("duration_ms"), 600, 0, 10000),
        "color": _normalize_hex_color(item.get("color"), "#000000"),
    }


def normalize_camera(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "zoom_pct": _clamp_int(item.get("zoom_pct"), 100, 50, 250),
        "offset_x": _clamp_int(item.get("offset_x"), 0, -960, 960),
        "offset_y": _clamp_int(item.get("offset_y"), 0, -540, 540),
        "rotation_deg": _clamp_int(item.get("rotation_deg"), 0, -45, 45),
        "shake_intensity": _clamp_int(item.get("shake_intensity"), 0, 0, 40),
        "vignette_pct": _clamp_int(item.get("vignette_pct"), 0, 0, 100),
        "duration_ms": _clamp_int(item.get("duration_ms"), 500, 0, 10000),
    }


def normalize_particle(item: dict[str, Any]) -> dict[str, Any]:
    preset = item.get("preset", "none")
    if preset not in PARTICLE_PRESETS:
        preset = "none"
    return {
        "preset": preset,
        "density": _clamp_int(item.get("density"), 50, 10, 100),
        "fade_ms": _clamp_int(item.get("fade_ms"), 500, 0, 5000),
    }


def normalize_filter(item: dict[str, Any]) -> dict[str, Any]:
    preset = item.get("preset", "none")
    if preset not in FILTER_PRESETS:
        preset = "none"
    return {
        "preset": preset,
        "intensity_pct": _clamp_int(item.get("intensity_pct"), 60, 0, 100),
    }


def normalize_wait(item: dict[str, Any]) -> dict[str, Any]:
    return {"duration_ms": _clamp_int(item.get("duration_ms"), 500, 50, 10000)}


def normalize_reset_camera(item: dict[str, Any]) -> dict[str, Any]:
    return {"duration_ms": _clamp_int(item.get("duration_ms"), 400, 0, 10000)}


def is_identity_camera(camera: dict[str, Any] | None) -> bool:
    if not camera:
        return True
    return (
        int(camera.get("zoom_pct", 100)) == 100
        and int(camera.get("offset_x", 0)) == 0
        and int(camera.get("offset_y", 0)) == 0
        and int(camera.get("rotation_deg", 0)) == 0
        and int(camera.get("shake_intensity", 0)) == 0
        and int(camera.get("vignette_pct", 0)) == 0
    )


def resting_camera_state(item: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize camera fields and strip transient shake; return None for identity camera."""
    state = normalize_camera(item)
    resting = {**state, "shake_intensity": 0}
    if is_identity_camera(resting):
        return None
    return resting


def apply_curtain_state(
    prev_curtain: dict[str, Any] | None,
    item: dict[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Compute next resting curtain state and command payload, inheriting mode/color on open."""
    state = normalize_curtain(item)
    if state["action"] == "open" and isinstance(prev_curtain, dict):
        if "mode" not in item and prev_curtain.get("mode") in CURTAIN_MODES:
            state["mode"] = prev_curtain["mode"]
        if "color" not in item and isinstance(prev_curtain.get("color"), str):
            state["color"] = _normalize_hex_color(prev_curtain["color"], state["color"])
    resting = dict(state) if state["action"] == "close" else None
    return resting, state


def format_performance_summary(item: dict[str, Any]) -> str:
    """Return a compact Chinese summary for block cards, debugger views, and source traces."""
    kind = item.get("type")
    if kind == "curtain":
        norm = normalize_curtain(item)
        action = CURTAIN_ACTION_LABELS[norm["action"]]
        mode = CURTAIN_MODE_LABELS[norm["mode"]]
        return f"{action} · {mode} · {norm['duration_ms']}ms · {norm['color']}"
    if kind == "camera":
        norm = normalize_camera(item)
        parts = [f"{norm['zoom_pct']}%"]
        if norm["offset_x"] or norm["offset_y"]:
            parts.append(f"({norm['offset_x']},{norm['offset_y']})")
        if norm["rotation_deg"]:
            parts.append(f"{norm['rotation_deg']}°")
        if norm["shake_intensity"]:
            parts.append(f"震动{norm['shake_intensity']}")
        if norm["vignette_pct"]:
            parts.append(f"暗角{norm['vignette_pct']}%")
        parts.append(f"{norm['duration_ms']}ms")
        return " · ".join(parts)
    if kind == "reset_camera":
        duration_ms = _clamp_int(item.get("duration_ms"), 400, 0, 10000)
        return f"过渡 {duration_ms}ms"
    if kind == "particle":
        norm = normalize_particle(item)
        label = PARTICLE_PRESET_LABELS[norm["preset"]]
        if norm["preset"] == "none":
            return f"{label} · 淡出 {norm['fade_ms']}ms"
        return f"{label} · 密度 {norm['density']}% · {norm['fade_ms']}ms"
    if kind == "filter":
        norm = normalize_filter(item)
        label = FILTER_PRESET_LABELS[norm["preset"]]
        if norm["preset"] == "none":
            return label
        return f"{label} · 强度 {norm['intensity_pct']}%"
    if kind == "wait":
        norm = normalize_wait(item)
        return f"{norm['duration_ms']}ms"
    return str(kind or "")


def _require_int_range(item: dict[str, Any], field: str, low: int, high: int, location: str, default: int) -> None:
    if field not in item:
        val = default
    else:
        val = item[field]
    if type(val) is not int or not (low <= val <= high):
        raise ValueError(f"{location} has invalid {field}: expected int in {low}..{high}")


def validate_performance_item(item: dict[str, Any], location: str) -> None:
    """Strictly validate performance item fields during compilation."""
    kind = item.get("type")
    if kind == "curtain":
        action = item.get("action", "close")
        mode = item.get("mode", "fullscreen")
        color = item.get("color", "#000000")
        if not isinstance(action, str) or action not in CURTAIN_ACTIONS:
            raise ValueError(f"{location} has invalid curtain action: {action}")
        if not isinstance(mode, str) or mode not in CURTAIN_MODES:
            raise ValueError(f"{location} has invalid curtain mode: {mode}")
        if not isinstance(color, str) or not HEX_COLOR_PATTERN.fullmatch(color.strip()):
            raise ValueError(f"{location} has invalid curtain color: {color}")
        _require_int_range(item, "duration_ms", 0, 10000, location, 600)
    elif kind == "camera":
        _require_int_range(item, "zoom_pct", 50, 250, location, 100)
        _require_int_range(item, "offset_x", -960, 960, location, 0)
        _require_int_range(item, "offset_y", -540, 540, location, 0)
        _require_int_range(item, "rotation_deg", -45, 45, location, 0)
        _require_int_range(item, "shake_intensity", 0, 40, location, 0)
        _require_int_range(item, "vignette_pct", 0, 100, location, 0)
        _require_int_range(item, "duration_ms", 0, 10000, location, 500)
    elif kind == "reset_camera":
        _require_int_range(item, "duration_ms", 0, 10000, location, 400)
    elif kind == "particle":
        preset = item.get("preset", "none")
        if not isinstance(preset, str) or preset not in PARTICLE_PRESETS:
            raise ValueError(f"{location} has invalid particle preset: {preset}")
        _require_int_range(item, "density", 10, 100, location, 50)
        _require_int_range(item, "fade_ms", 0, 5000, location, 500)
    elif kind == "filter":
        preset = item.get("preset", "none")
        if not isinstance(preset, str) or preset not in FILTER_PRESETS:
            raise ValueError(f"{location} has invalid filter preset: {preset}")
        _require_int_range(item, "intensity_pct", 0, 100, location, 60)
    elif kind == "wait":
        _require_int_range(item, "duration_ms", 50, 10000, location, 500)
    else:
        raise ValueError(f"{location} has unsupported type {kind}")
