"""Interactive WYSIWYG 1920x1080 stage preview inspired by LetsGal Studio.

Creators can:
- See the live game frame (background, layered sprites, themed dialogue box,
  and choices) right inside the editor or in an independent floating window.
- Click any visible sprite to select it, drag to reposition (x, y) in stage
  coordinates, and scroll the mouse wheel to resize (scale_pct) in real time.
- Double-click the dialogue box to focus the inline text editor immediately.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .maker_style import MAKER_STYLESHEET
from .project import normalized_project_settings, resolve_asset_path

STAGE_WIDTH = 1920.0
STAGE_HEIGHT = 1080.0
DEFAULT_SLOTS = {"left": (480, 1), "center": (960, 2), "right": (1440, 3)}
DIALOGUE_BOX_RECT = QRectF(120, 760, 1680, 260)


def _theme_color(theme: dict[str, Any], section: str, key: str, fallback: QColor) -> QColor:
    raw = (theme.get(section) or {}).get(key)
    if isinstance(raw, str) and QColor.isValidColorName(raw):
        color = QColor(raw)
        if color.isValid():
            return color
    return fallback


class LiveStagePreview(QWidget):
    """Interactive 1920x1080 real-time preview of the active story step."""

    sprite_selected = Signal(str, str)               # (slot, item_id)
    sprite_placement_changed = Signal(str, str, dict)  # (slot, item_id, placement)
    dialogue_activated = Signal()

    def __init__(self, parent=None, *, interactive: bool = True):
        super().__init__(parent)
        self.interactive = interactive
        self.root: Path | None = None
        self.assets: dict[str, dict[str, Any]] = {}
        self.theme: dict[str, Any] = {}
        self.images: dict[tuple[str, str], QImage] = {}
        self.background_id: str | None = None
        self.sprites: dict[str, dict[str, Any]] = {}
        self.speaker: str = ""
        self.dialogue_text: str = ""
        self.choices: list[str] = []
        self.status_hint: str = "选择节点或演出条目即可实时预览画面"
        self.selected_slot: str | None = None
        self.canvas_bg_color: QColor | None = None
        self._canvas_width: float = STAGE_WIDTH
        self._canvas_height: float = STAGE_HEIGHT

        self._sprite_rects: dict[str, QRectF] = {}
        self._dragging_slot: str | None = None
        self._drag_origin_stage: QPointF | None = None
        self._drag_origin_xy: tuple[int, int] = (960, 1040)
        self._drag_moved = False

        self.setMinimumSize(360, 210)
        self.setMouseTracking(True)

    def clear_cache(self) -> None:
        self.images.clear()

    def canvas_dimensions(self) -> tuple[float, float]:
        return max(1.0, self._canvas_width), max(1.0, self._canvas_height)

    def canvas_rect(self) -> QRectF:
        canvas_w, canvas_h = self.canvas_dimensions()
        w = max(1.0, float(self.width()))
        h = max(1.0, float(self.height()))
        scale = min(w / canvas_w, h / canvas_h)
        rw, rh = canvas_w * scale, canvas_h * scale
        return QRectF((w - rw) / 2.0, (h - rh) / 2.0, rw, rh)

    def _dialogue_box_rect(self) -> QRectF:
        canvas_w, canvas_h = self.canvas_dimensions()
        return QRectF(
            120.0 * canvas_w / STAGE_WIDTH,
            760.0 * canvas_h / STAGE_HEIGHT,
            1680.0 * canvas_w / STAGE_WIDTH,
            260.0 * canvas_h / STAGE_HEIGHT,
        )

    def _stage_transform(self) -> tuple[float, float, float]:
        canvas_w, canvas_h = self.canvas_dimensions()
        scale = min(self.width() / canvas_w, self.height() / canvas_h)
        scale = max(scale, 1e-4)
        ox = (self.width() - canvas_w * scale) / 2.0
        oy = (self.height() - canvas_h * scale) / 2.0
        return scale, ox, oy

    def widget_to_stage(self, pos: QPointF) -> QPointF:
        scale, ox, oy = self._stage_transform()
        return QPointF((pos.x() - ox) / scale, (pos.y() - oy) / scale)

    def _load_image(self, asset_id: str) -> QImage:
        if self.root is None or asset_id not in self.assets:
            return QImage()
        asset = self.assets[asset_id]
        cache_key = (asset_id, asset.get("sha256", ""))
        if cache_key not in self.images:
            try:
                path = resolve_asset_path(self.root, asset["path"])
                self.images[cache_key] = QImage(str(path))
            except (OSError, ValueError):
                return QImage()
        return self.images[cache_key]

    def set_state(
        self,
        root: Path | None,
        project: dict[str, Any] | None,
        background_id: str | None,
        sprites: dict[str, dict[str, Any]],
        speaker: str = "",
        dialogue_text: str = "",
        status_hint: str = "",
        choices: list[str] | None = None,
    ) -> None:
        self.root = root
        self.assets = {a["id"]: a for a in project["assets"]} if project else {}
        self.theme = (project or {}).get("theme") or {}
        settings = normalized_project_settings(project)
        self._canvas_width = max(1.0, float(settings.get("canvas_width", STAGE_WIDTH) or STAGE_WIDTH))
        self._canvas_height = max(1.0, float(settings.get("canvas_height", STAGE_HEIGHT) or STAGE_HEIGHT))
        bg_raw = settings.get("background_color")
        if isinstance(bg_raw, str) and QColor.isValidColorName(bg_raw):
            bg_color = QColor(bg_raw)
            self.canvas_bg_color = bg_color if bg_color.isValid() else None
        else:
            self.canvas_bg_color = None
        self.background_id = background_id
        self.sprites = sprites
        if self.selected_slot not in self.sprites:
            self.selected_slot = None
        self.speaker = speaker
        self.dialogue_text = dialogue_text
        self.choices = choices or []
        self.status_hint = status_hint
        self._recompute_sprite_rects()
        self.update()

    def _ordered_sprites(self) -> list[tuple[str, dict[str, Any]]]:
        return sorted(
            self.sprites.items(),
            key=lambda pair: (
                (pair[1].get("placement") or {}).get(
                    "z", DEFAULT_SLOTS.get(pair[0], (960, 2))[1]
                ),
                list(DEFAULT_SLOTS).index(pair[0]) if pair[0] in DEFAULT_SLOTS else 1,
            ),
        )

    def _sprite_rect_for(self, slot: str, sprite: dict[str, Any]) -> QRectF:
        canvas_w, canvas_h = self.canvas_dimensions()
        ref_h = min(canvas_h * 0.8, canvas_w * 1.1)
        image = self._load_image(sprite["asset_id"])
        placement = sprite.get("placement") or {}
        scale_pct = max(20, min(300, int(placement.get("scale_pct", 100))))
        if not image.isNull() and image.height() > 0:
            factor = (ref_h / image.height()) * scale_pct / 100.0
            w, h = image.width() * factor, image.height() * factor
        else:
            # Fallback silhouette size for unloaded/synthetic assets so WYSIWYG hit-testing still works.
            w = (ref_h * 420.0 / 864.0) * scale_pct / 100.0
            h = (ref_h * 820.0 / 864.0) * scale_pct / 100.0
        x = (float(placement.get("x", DEFAULT_SLOTS.get(slot, (960, 2))[0])) / STAGE_WIDTH) * canvas_w
        y = (float(placement.get("y", 1040)) / STAGE_HEIGHT) * canvas_h
        return QRectF(x - w / 2.0, y - h, w, h)

    def _recompute_sprite_rects(self) -> None:
        self._sprite_rects = {
            slot: self._sprite_rect_for(slot, sprite)
            for slot, sprite in self._ordered_sprites()
        }

    def hit_test_sprite(self, stage_pos: QPointF) -> str | None:
        # Check topmost (highest z) sprite first.
        for slot, _ in reversed(self._ordered_sprites()):
            rect = self._sprite_rects.get(slot)
            if rect is not None and rect.contains(stage_pos):
                return slot
        return None

    def _normalized_placement(self, slot: str, sprite: dict[str, Any]) -> dict[str, int]:
        raw = sprite.get("placement") or {}
        default_x, default_z = DEFAULT_SLOTS.get(slot, (960, 2))
        return {
            "x": int(raw.get("x", default_x)),
            "y": int(raw.get("y", 1040)),
            "scale_pct": int(raw.get("scale_pct", 100)),
            "z": int(raw.get("z", default_z)),
        }

    def mousePressEvent(self, event):
        if self.interactive and event.button() == Qt.MouseButton.LeftButton:
            stage_pos = self.widget_to_stage(event.position())
            hit = self.hit_test_sprite(stage_pos)
            self.selected_slot = hit
            if hit is not None:
                sprite = self.sprites[hit]
                placement = self._normalized_placement(hit, sprite)
                self._dragging_slot = hit
                self._drag_origin_stage = stage_pos
                self._drag_origin_xy = (placement["x"], placement["y"])
                self._drag_moved = False
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self.sprite_selected.emit(hit, str(sprite.get("item_id", "")))
            else:
                self._dragging_slot = None
            self.update()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not self.interactive:
            return super().mouseMoveEvent(event)
        stage_pos = self.widget_to_stage(event.position())
        if self._dragging_slot and self._dragging_slot in self.sprites and self._drag_origin_stage is not None:
            canvas_w, canvas_h = self.canvas_dimensions()
            dx = (stage_pos.x() - self._drag_origin_stage.x()) * (STAGE_WIDTH / canvas_w)
            dy = (stage_pos.y() - self._drag_origin_stage.y()) * (STAGE_HEIGHT / canvas_h)
            if abs(dx) >= 1 or abs(dy) >= 1:
                self._drag_moved = True
            sprite = self.sprites[self._dragging_slot]
            placement = self._normalized_placement(self._dragging_slot, sprite)
            placement["x"] = max(-200, min(2120, round(self._drag_origin_xy[0] + dx)))
            placement["y"] = max(200, min(1500, round(self._drag_origin_xy[1] + dy)))
            sprite["placement"] = placement
            self._recompute_sprite_rects()
            self.update()
        else:
            hit = self.hit_test_sprite(stage_pos)
            self.setCursor(
                Qt.CursorShape.OpenHandCursor if hit is not None else Qt.CursorShape.ArrowCursor
            )
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.interactive and event.button() == Qt.MouseButton.LeftButton and self._dragging_slot:
            slot = self._dragging_slot
            moved = self._drag_moved
            self._dragging_slot = None
            self._drag_origin_stage = None
            self._drag_moved = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            if moved and slot in self.sprites:
                sprite = self.sprites[slot]
                placement = self._normalized_placement(slot, sprite)
                self.sprite_placement_changed.emit(
                    slot, str(sprite.get("item_id", "")), placement
                )
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.interactive and event.button() == Qt.MouseButton.LeftButton:
            stage_pos = self.widget_to_stage(event.position())
            if self._dialogue_box_rect().contains(stage_pos):
                self.dialogue_activated.emit()
                return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event):
        if self.interactive and self.selected_slot and self.selected_slot in self.sprites:
            delta = event.angleDelta().y()
            if delta != 0:
                step = 5 if delta > 0 else -5
                sprite = self.sprites[self.selected_slot]
                placement = self._normalized_placement(self.selected_slot, sprite)
                new_scale = max(20, min(300, placement["scale_pct"] + step))
                if new_scale != placement["scale_pct"]:
                    placement["scale_pct"] = new_scale
                    sprite["placement"] = placement
                    self._recompute_sprite_rects()
                    self.update()
                    self.sprite_placement_changed.emit(
                        self.selected_slot, str(sprite.get("item_id", "")), placement
                    )
                event.accept()
                return
        super().wheelEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#10131A"))
        canvas_w, canvas_h = self.canvas_dimensions()
        scale, ox, oy = self._stage_transform()
        painter.save()
        painter.translate(ox, oy)
        painter.scale(scale, scale)
        stage_rect = QRectF(0, 0, canvas_w, canvas_h)
        painter.setClipRect(stage_rect)
        painter.fillRect(stage_rect, self.canvas_bg_color or QColor("#1A1F2B"))

        # 1. Background
        if self.background_id:
            image = self._load_image(self.background_id)
            if not image.isNull():
                factor = min(canvas_w / image.width(), canvas_h / image.height())
                w, h = image.width() * factor, image.height() * factor
                painter.drawImage(
                    QRectF((canvas_w - w) / 2.0, (canvas_h - h) / 2.0, w, h),
                    image,
                )

        # 2. Sprites (with optional interactive selection overlay)
        self._recompute_sprite_rects()
        for slot, sprite in self._ordered_sprites():
            rect = self._sprite_rects[slot]
            image = self._load_image(sprite["asset_id"])
            if not image.isNull():
                painter.drawImage(rect, image)
            else:
                painter.setBrush(QColor(60, 95, 135, 90))
                painter.setPen(QPen(QColor("#5FA8D3"), 3, Qt.PenStyle.DashLine))
                painter.drawRoundedRect(rect, 16, 16)
                painter.setPen(QColor("#D8E7F5"))
                font = painter.font()
                font.setPixelSize(28)
                painter.setFont(font)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"立绘 ({slot})")

            if self.interactive and slot == self.selected_slot:
                placement = self._normalized_placement(slot, sprite)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor("#38BDF8"), 4, Qt.PenStyle.DashLine))
                painter.drawRect(rect)
                # Coordinate & scale HUD badge
                badge_w = min(420.0, canvas_w - 24.0)
                badge_x = max(12.0, min(rect.left(), canvas_w - badge_w - 12.0))
                badge_rect = QRectF(badge_x, max(16.0, rect.top() - 48.0), badge_w, 40)
                painter.setBrush(QColor(15, 23, 42, 225))
                painter.setPen(QPen(QColor("#38BDF8"), 2))
                painter.drawRoundedRect(badge_rect, 8, 8)
                font = painter.font()
                font.setPixelSize(22)
                font.setBold(True)
                painter.setFont(font)
                painter.setPen(QColor("#E0F2FE"))
                painter.drawText(
                    badge_rect,
                    Qt.AlignmentFlag.AlignCenter,
                    f"{slot} · ({placement['x']}, {placement['y']}) · {placement['scale_pct']}%",
                )

        # 3. Dialogue box (theme-aware)
        if self.dialogue_text or self.speaker:
            dlg_rect = self._dialogue_box_rect()
            pad_x = 40.0 * canvas_w / STAGE_WIDTH
            pad_y = 20.0 * canvas_h / STAGE_HEIGHT
            speaker_h = 56.0 * canvas_h / STAGE_HEIGHT
            font_scale = max(0.65, min(1.35, dlg_rect.height() / 260.0))
            box_bg = _theme_color(self.theme, "dialogue_box", "bg_color", QColor(18, 24, 38, 215))
            box_bg.setAlpha(218)
            box_border = _theme_color(self.theme, "dialogue_box", "border_color", QColor(145, 190, 235, 200))
            text_color = _theme_color(self.theme, "dialogue_box", "text_color", QColor("#F4F7FB"))
            painter.setBrush(box_bg)
            painter.setPen(QPen(box_border, 4))
            painter.drawRoundedRect(dlg_rect, 18, 18)
            font = painter.font()
            font.setPixelSize(max(18, int(round(38 * font_scale))))
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor("#8BD3FF"))
            if self.speaker:
                painter.drawText(
                    QRectF(dlg_rect.x() + pad_x, dlg_rect.y() + pad_y, dlg_rect.width() - 2 * pad_x, speaker_h),
                    Qt.AlignmentFlag.AlignLeft,
                    self.speaker,
                )
            font.setBold(False)
            font.setPixelSize(max(16, int(round(34 * font_scale))))
            painter.setFont(font)
            painter.setPen(text_color)
            text_top = dlg_rect.y() + (
                pad_y + speaker_h + 9.0 * canvas_h / STAGE_HEIGHT if self.speaker else 40.0 * canvas_h / STAGE_HEIGHT
            )
            painter.drawText(
                QRectF(
                    dlg_rect.x() + pad_x,
                    text_top,
                    dlg_rect.width() - 2 * pad_x,
                    max(40.0, dlg_rect.bottom() - text_top - 12.0),
                ),
                Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft,
                self.dialogue_text,
            )

        # 4. Choices overlay
        if self.choices:
            choice_bg = _theme_color(self.theme, "choice_button", "bg_color", QColor(32, 48, 74, 225))
            choice_bg.setAlpha(228)
            choice_border = _theme_color(self.theme, "choice_button", "border_color", QColor("#67B3E8"))
            choice_text_color = _theme_color(self.theme, "choice_button", "text_color", QColor("#F4F7FB"))
            font = painter.font()
            font.setPixelSize(max(18, int(round(32 * min(1.2, max(0.75, canvas_h / STAGE_HEIGHT))))))
            painter.setFont(font)
            choice_w = min(800.0, canvas_w * 0.78)
            choice_x = (canvas_w - choice_w) / 2.0
            choice_h = 72.0 * min(1.2, max(0.75, canvas_h / STAGE_HEIGHT))
            step_h = choice_h + 20.0
            total_h = len(self.choices) * step_h
            start_y = max(canvas_h * 0.14, (canvas_h * 0.66 - total_h) / 2.0)
            for idx, choice_text in enumerate(self.choices[:5]):
                rect = QRectF(choice_x, start_y + idx * step_h, choice_w, choice_h)
                painter.setBrush(choice_bg)
                painter.setPen(QPen(choice_border, 3))
                painter.drawRoundedRect(rect, 14, 14)
                painter.setPen(choice_text_color)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, choice_text)

        painter.restore()

        if self.status_hint:
            hint_rect = QRectF(10, 6, self.width() - 20, 22)
            painter.setPen(QColor("#9BB0C9"))
            painter.drawText(
                hint_rect,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self.status_hint,
            )


class LivePreviewWindow(QWidget):
    """Independent floating window for real-time story stage preview."""

    def __init__(self, maker):
        super().__init__(maker, Qt.WindowType.Window)
        self.maker = maker
        self.setWindowTitle("实时画面预览 · GalGame Maker")
        self.resize(900, 560)
        self.setStyleSheet(MAKER_STYLESHEET)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.step_label = QLabel("未选中节点")
        self.step_label.setProperty("sectionTitle", True)
        top.addWidget(self.step_label, 1)
        tip = QLabel("提示：拖拽立绘调整位置 · 滚轮缩放 · 双击对话框编辑对白")
        tip.setStyleSheet("color: #8BA3BF; font-size: 12px;")
        top.addWidget(tip)
        prev_btn = QPushButton("◀ 上一步")
        prev_btn.clicked.connect(lambda: self.maker.step_live_preview(-1))
        top.addWidget(prev_btn)
        next_btn = QPushButton("下一步 ▶")
        next_btn.clicked.connect(lambda: self.maker.step_live_preview(1))
        top.addWidget(next_btn)
        layout.addLayout(top)
        self.stage = LiveStagePreview(interactive=True)
        layout.addWidget(self.stage, 1)
