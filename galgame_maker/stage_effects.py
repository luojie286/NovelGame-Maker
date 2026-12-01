"""Shared pure-Qt cinematic stage rendering helpers for LiveStagePreview and PlayerWindow."""

from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QRadialGradient, QTransform


def resolve_sprite_character_id(
    sprite: dict[str, Any],
    asset: dict[str, Any] | None,
) -> str | None:
    """Resolve the owning character_id for a placed sprite if available."""
    direct = sprite.get("character_id")
    if isinstance(direct, str) and direct:
        return direct
    if isinstance(asset, dict):
        variant = asset.get("sprite_variant")
        if isinstance(variant, dict):
            char_id = variant.get("character_id")
            if isinstance(char_id, str) and char_id:
                return char_id
        asset_char = asset.get("character_id")
        if isinstance(asset_char, str) and asset_char:
            return asset_char
    return None


def should_dim_sprite(
    sprite: dict[str, Any],
    asset: dict[str, Any] | None,
    active_character_id: str | None,
    *,
    highlight_speaker: bool = True,
) -> bool:
    """Return True when another identified character is speaking and dimming is enabled."""
    if not highlight_speaker or not active_character_id:
        return False
    owner_id = resolve_sprite_character_id(sprite, asset)
    if not owner_id:
        return False
    return owner_id != active_character_id


def _smoothstep(t: float) -> float:
    x = max(0.0, min(1.0, t))
    return x * x * (3.0 - 2.0 * x)


def interpolate_camera(
    camera: dict[str, Any] | None,
    prev_camera: dict[str, Any] | None = None,
    anim_t: float = 1.0,
) -> dict[str, float]:
    """Return interpolated camera parameters between prev_camera and camera."""
    base = {
        "zoom_pct": 100.0,
        "offset_x": 0.0,
        "offset_y": 0.0,
        "rotation_deg": 0.0,
        "vignette_pct": 0.0,
    }
    start = dict(base)
    if prev_camera:
        for key in start:
            start[key] = float(prev_camera.get(key, start[key]))
    target = dict(base)
    if camera:
        for key in target:
            target[key] = float(camera.get(key, target[key]))
    w = _smoothstep(anim_t)
    return {
        key: start[key] + (target[key] - start[key]) * w
        for key in base
    }


def apply_camera_transform(
    painter: QPainter,
    camera: dict[str, Any] | None,
    *,
    prev_camera: dict[str, Any] | None = None,
    anim_t: float = 1.0,
    shake_intensity: float = 0.0,
    shake_phase: float = 0.0,
    stage_w: float = 1920.0,
    stage_h: float = 1080.0,
) -> float:
    """Apply camera zoom/pan/rotation/shake transform to painter and return effective vignette_pct."""
    if not camera and not prev_camera and shake_intensity <= 0.0:
        return 0.0
    params = interpolate_camera(camera, prev_camera=prev_camera, anim_t=anim_t)
    zoom = max(0.5, min(2.5, params["zoom_pct"] / 100.0))
    ox = params["offset_x"] * (stage_w / 1920.0)
    oy = params["offset_y"] * (stage_h / 1080.0)
    rot = params["rotation_deg"]
    if shake_intensity > 0.0 and shake_phase > 0.0:
        decay = max(0.0, 1.0 - shake_phase)
        amp = shake_intensity * 2.2 * decay
        ox += amp * math.sin(shake_phase * 44.0) * (stage_w / 1920.0)
        oy += amp * 0.72 * math.cos(shake_phase * 57.0) * (stage_h / 1080.0)
    if (
        abs(zoom - 1.0) > 1e-4
        or abs(ox) > 1e-4
        or abs(oy) > 1e-4
        or abs(rot) > 1e-4
    ):
        cx, cy = stage_w / 2.0, stage_h / 2.0
        painter.translate(cx + ox, cy + oy)
        if abs(rot) > 1e-4:
            painter.rotate(rot)
        if abs(zoom - 1.0) > 1e-4:
            painter.scale(zoom, zoom)
        painter.translate(-cx, -cy)
    return params["vignette_pct"]


def invert_camera_point(
    pt: QPointF,
    camera: dict[str, Any] | None,
    *,
    stage_w: float = 1920.0,
    stage_h: float = 1080.0,
) -> QPointF:
    """Invert active camera transform so widget hit-testing maps cleanly to world coordinates."""
    if not camera:
        return pt
    params = interpolate_camera(camera, anim_t=1.0)
    zoom = max(0.5, min(2.5, params["zoom_pct"] / 100.0))
    ox = params["offset_x"] * (stage_w / 1920.0)
    oy = params["offset_y"] * (stage_h / 1080.0)
    rot = params["rotation_deg"]
    if (
        abs(zoom - 1.0) <= 1e-4
        and abs(ox) <= 1e-4
        and abs(oy) <= 1e-4
        and abs(rot) <= 1e-4
    ):
        return pt
    cx, cy = stage_w / 2.0, stage_h / 2.0
    transform = QTransform()
    transform.translate(cx + ox, cy + oy)
    if abs(rot) > 1e-4:
        transform.rotate(rot)
    if abs(zoom - 1.0) > 1e-4:
        transform.scale(zoom, zoom)
    transform.translate(-cx, -cy)
    inv, ok = transform.inverted()
    return inv.map(pt) if ok else pt


def paint_dimmed_sprite(
    painter: QPainter,
    target_rect: QRectF,
    image: QImage,
    *,
    dark_alpha: int = 96,
) -> None:
    """Paint a sprite darkened via SourceAtop without making its pixels semi-transparent."""
    if image.isNull():
        return
    tinted = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    overlay_painter = QPainter(tinted)
    overlay_painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
    overlay_painter.fillRect(tinted.rect(), QColor(0, 0, 0, max(0, min(255, dark_alpha))))
    overlay_painter.end()
    painter.drawImage(target_rect, tinted)


def paint_screen_filter(
    painter: QPainter,
    stage_rect: QRectF,
    screen_filter: dict[str, Any] | None,
) -> None:
    """Paint color mood filter overlay over the stage."""
    if not screen_filter:
        return
    preset = screen_filter.get("preset", "none")
    intensity = max(0.0, min(1.0, float(screen_filter.get("intensity_pct", 0)) / 100.0))
    if preset == "none" or intensity <= 0.0:
        return

    painter.save()
    if preset == "warm":
        painter.fillRect(stage_rect, QColor(255, 168, 76, int(75 * intensity)))
    elif preset == "sepia":
        painter.fillRect(stage_rect, QColor(148, 102, 54, int(115 * intensity)))
    elif preset == "cool":
        painter.fillRect(stage_rect, QColor(72, 148, 255, int(78 * intensity)))
    elif preset == "night":
        painter.fillRect(stage_rect, QColor(10, 18, 48, int(148 * intensity)))
    elif preset == "grayscale":
        painter.fillRect(stage_rect, QColor(96, 102, 112, int(145 * intensity)))
    painter.restore()


def paint_particles(
    painter: QPainter,
    stage_rect: QRectF,
    particle: dict[str, Any] | None,
    *,
    time_sec: float = 0.0,
) -> None:
    """Render deterministic animated weather/atmosphere particles across the stage."""
    if not particle:
        return
    preset = particle.get("preset", "none")
    if preset == "none":
        return
    density = max(10, min(100, int(particle.get("density", 50))))
    count = max(8, int(density * 0.9))
    w = stage_rect.width()
    h = stage_rect.height()
    ox = stage_rect.left()
    oy = stage_rect.top()

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    for idx in range(count):
        # Deterministic pseudo-random seeds per particle index
        u = ((idx * 73 + 19) % 97) / 97.0
        v = ((idx * 137 + 41) % 101) / 101.0
        z = ((idx * 53 + 7) % 29) / 29.0

        if preset == "snow":
            speed = 85.0 + z * 95.0
            px = ox + ((u * w + math.sin(time_sec * 1.4 + idx) * 28.0 + time_sec * 18.0) % w)
            py = oy + ((v * h + time_sec * speed) % h)
            r = 3.2 + z * 5.2
            painter.setBrush(QColor(255, 255, 255, int(165 + z * 75)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(px, py), r, r)

        elif preset == "rain":
            speed = 760.0 + z * 340.0
            px = ox + ((u * w - time_sec * 150.0) % w)
            py = oy + ((v * h + time_sec * speed) % h)
            length = 26.0 + z * 22.0
            painter.setPen(QPen(QColor(186, 224, 255, int(115 + z * 90)), 2.2))
            painter.drawLine(QPointF(px, py), QPointF(px - length * 0.24, py + length))

        elif preset == "petals":
            speed = 70.0 + z * 65.0
            px = ox + ((u * w + time_sec * 42.0 + math.sin(time_sec * 1.9 + idx * 0.8) * 44.0) % w)
            py = oy + ((v * h + time_sec * speed) % h)
            rw = 8.0 + z * 6.0
            rh = 4.5 + z * 3.5
            painter.save()
            painter.translate(px, py)
            painter.rotate((idx * 37 + time_sec * 65.0) % 360.0)
            painter.setBrush(QColor(255, 182, 206, int(175 + z * 65)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QRectF(-rw / 2.0, -rh / 2.0, rw, rh))
            painter.restore()

        elif preset == "sparkles":
            px = ox + ((u * w + math.cos(time_sec * 0.6 + idx) * 20.0) % w)
            py = oy + ((v * h - time_sec * (24.0 + z * 22.0)) % h)
            pulse = 0.45 + 0.55 * math.sin(time_sec * 3.2 + idx * 1.3)
            r = 4.0 + z * 5.0 * pulse
            alpha = int(120 + 125 * pulse)
            painter.setBrush(QColor(255, 244, 178, alpha))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(px, py), r, r)
            painter.setPen(QPen(QColor(255, 255, 240, alpha), 1.6))
            painter.drawLine(QPointF(px - r * 1.7, py), QPointF(px + r * 1.7, py))
            painter.drawLine(QPointF(px, py - r * 1.7), QPointF(px, py + r * 1.7))

    painter.restore()


def paint_vignette(
    painter: QPainter,
    stage_rect: QRectF,
    vignette_pct: float,
) -> None:
    """Paint radial dark vignette border around the stage."""
    strength = max(0.0, min(1.0, float(vignette_pct) / 100.0))
    if strength <= 0.0:
        return
    center = stage_rect.center()
    radius = math.hypot(stage_rect.width(), stage_rect.height()) * 0.55
    grad = QRadialGradient(center, radius)
    grad.setColorAt(0.42, QColor(0, 0, 0, 0))
    grad.setColorAt(1.0, QColor(0, 0, 0, int(230 * strength)))
    painter.save()
    painter.fillRect(stage_rect, grad)
    painter.restore()


def paint_curtain(
    painter: QPainter,
    stage_rect: QRectF,
    curtain: dict[str, Any] | None,
    *,
    progress: float | None = None,
) -> None:
    """Paint curtain transition or cinematic letterbox bars onto stage_rect."""
    if not curtain:
        return
    p = 1.0 if progress is None else max(0.0, min(1.0, float(progress)))
    if p <= 0.0:
        return

    raw_color = str(curtain.get("color", "#000000"))
    color = QColor(raw_color) if QColor.isValidColorName(raw_color) else QColor("#000000")
    if not color.isValid():
        color = QColor("#000000")

    mode = curtain.get("mode", "fullscreen")
    w = stage_rect.width()
    h = stage_rect.height()
    left = stage_rect.left()
    top = stage_rect.top()

    painter.save()
    if mode == "fullscreen":
        fill = QColor(color)
        fill.setAlpha(int(255 * p))
        painter.fillRect(stage_rect, fill)
    elif mode == "letterbox_tb":
        bar_h = h * 0.14 * p
        painter.fillRect(QRectF(left, top, w, bar_h), color)
        painter.fillRect(QRectF(left, top + h - bar_h, w, bar_h), color)
    elif mode == "letterbox_lr":
        bar_w = w * 0.14 * p
        painter.fillRect(QRectF(left, top, bar_w, h), color)
        painter.fillRect(QRectF(left + w - bar_w, top, bar_w, h), color)
    elif mode == "frame":
        bar_x = w * 0.08 * p
        bar_y = h * 0.10 * p
        path = QPainterPath()
        path.addRect(stage_rect)
        inner = QRectF(left + bar_x, top + bar_y, w - 2.0 * bar_x, h - 2.0 * bar_y)
        inner_path = QPainterPath()
        inner_path.addRect(inner)
        painter.fillPath(path.subtracted(inner_path), color)
    painter.restore()
