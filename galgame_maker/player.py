"""Qt Widgets player shared by the maker preview and exported game."""

from __future__ import annotations

from collections import deque
from copy import deepcopy
import json
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, QRectF, Signal
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPainter
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
    QSlider, QStackedWidget, QVBoxLayout, QWidget,
)

from .effects import resting_camera_state
from .engine import StoryEngine, StoryError
from .player_settings import (
    DEFAULT_PLAYER_SETTINGS,
    load_player_settings,
    normalize_player_settings,
    save_player_settings,
)
from .project import resolve_asset_path
from .rich_text import RichSpan, slice_rich_spans, spans_to_qt_html
from .saves import AUTO_SLOT, SaveSlot, list_save_slots, load_game, save_game
from .stage_effects import (
    apply_camera_transform,
    paint_curtain,
    paint_dimmed_sprite,
    paint_particles,
    paint_screen_filter,
    paint_vignette,
    should_dim_sprite,
)
from .text_pages import grapheme_ends


class Stage(QWidget):
    """Paint the configured canvas aspect ratio without stretching source images."""

    clicked = Signal()

    def __init__(self, game: dict, root: Path):
        super().__init__()
        self.game = game
        self.root = root
        self.assets = {asset["id"]: asset for asset in game["assets"]}
        self.images: dict[str, QImage] = {}
        self.presentation: dict = {}
        self.active_character_id: str | None = None
        self._time_sec: float = 0.0
        self._cam_from: dict | None = None
        self._cam_to: dict | None = None
        self._cam_elapsed_ms: int = 0
        self._cam_duration_ms: int = 0
        self._cam_shake: int = 0
        self._curtain_cfg: dict | None = None
        self._curtain_action: str = "close"
        self._curtain_elapsed_ms: int = 0
        self._curtain_duration_ms: int = 0
        self._overlay_widget: QWidget | None = None
        cw, ch = self.canvas_dimensions()
        if ch > cw:
            self.setMinimumSize(270, 420)
        elif cw == ch:
            self.setMinimumSize(320, 320)
        else:
            self.setMinimumSize(480, 270)

    def canvas_dimensions(self) -> tuple[float, float]:
        display = self.game.get("display") or {}
        try:
            canvas_w = float(display.get("canvas_width", 1920) or 1920)
        except (TypeError, ValueError):
            canvas_w = 1920.0
        try:
            canvas_h = float(display.get("canvas_height", 1080) or 1080)
        except (TypeError, ValueError):
            canvas_h = 1080.0
        return max(1.0, canvas_w), max(1.0, canvas_h)

    def canvas_rect(self) -> QRectF:
        canvas_w, canvas_h = self.canvas_dimensions()
        w = max(1.0, float(self.width()))
        h = max(1.0, float(self.height()))
        scale = min(w / canvas_w, h / canvas_h)
        rw = canvas_w * scale
        rh = canvas_h * scale
        return QRectF((w - rw) / 2.0, (h - rh) / 2.0, rw, rh)

    def set_overlay_widget(self, widget: QWidget) -> None:
        self._overlay_widget = widget
        self._sync_overlay_geometry()

    def _sync_overlay_geometry(self) -> None:
        if self._overlay_widget is not None:
            self._overlay_widget.setGeometry(self.canvas_rect().toRect())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_overlay_geometry()

    def start_curtain_anim(self, cmd: dict) -> None:
        dur = int(cmd.get("duration_ms", 0))
        if dur <= 0:
            self._curtain_cfg = None
            self._curtain_duration_ms = 0
            return
        self._curtain_cfg = dict(cmd)
        self._curtain_action = str(cmd.get("action", "close"))
        self._curtain_elapsed_ms = 0
        self._curtain_duration_ms = dur

    def start_camera_anim(
        self,
        prev_cam: dict | None,
        next_cam: dict | None,
        duration_ms: int,
        shake_intensity: int = 0,
    ) -> None:
        eff_dur = max(250 if shake_intensity > 0 else 0, int(duration_ms))
        if eff_dur <= 0:
            self._cam_duration_ms = 0
            self._cam_shake = 0
            self._cam_from = None
            self._cam_to = None
            return
        self._cam_from = deepcopy(prev_cam)
        self._cam_to = deepcopy(next_cam)
        self._cam_elapsed_ms = 0
        self._cam_duration_ms = eff_dur
        self._cam_shake = int(shake_intensity)

    def reset_effects(self) -> None:
        self.presentation = {}
        self.active_character_id = None
        self._time_sec = 0.0
        self._cam_from = None
        self._cam_to = None
        self._cam_elapsed_ms = 0
        self._cam_duration_ms = 0
        self._cam_shake = 0
        self._curtain_cfg = None
        self._curtain_elapsed_ms = 0
        self._curtain_duration_ms = 0

    def has_active_particle(self) -> bool:
        particle = self.presentation.get("particle")
        return bool(particle and particle.get("preset", "none") != "none")

    def needs_animation(self) -> bool:
        win = self.window()
        if win is not None and win.isMinimized():
            return False
        return bool(
            self._cam_duration_ms > 0
            or self._curtain_duration_ms > 0
            or (self.isVisible() and self.has_active_particle())
        )

    def tick_animation(self, dt_ms: int = 33) -> bool:
        win = self.window()
        if win is not None and win.isMinimized():
            return False
        changed = False
        if self._cam_duration_ms > 0:
            self._cam_elapsed_ms += dt_ms
            changed = True
            if self._cam_elapsed_ms >= self._cam_duration_ms:
                self._cam_duration_ms = 0
                self._cam_shake = 0
                self._cam_from = None
                self._cam_to = None
        if self._curtain_duration_ms > 0:
            self._curtain_elapsed_ms += dt_ms
            changed = True
            if self._curtain_elapsed_ms >= self._curtain_duration_ms:
                self._curtain_duration_ms = 0
                self._curtain_cfg = None
        if self.isVisible() and self.has_active_particle():
            self._time_sec += dt_ms / 1000.0
            changed = True
        if changed:
            self.update()
        return self.needs_animation()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def image(self, asset_id: str) -> QImage:
        if asset_id not in self.images:
            asset = self.assets[asset_id]
            path = resolve_asset_path(self.root, asset["path"])
            self.images[asset_id] = QImage(str(path))
        return self.images[asset_id]

    def paintEvent(self, event):
        display = self.game.get("display") or {}
        canvas_w, canvas_h = self.canvas_dimensions()
        bg_raw = display.get("background_color", "#000000")
        bg_color = (
            QColor(bg_raw)
            if isinstance(bg_raw, str) and QColor.isValidColorName(bg_raw)
            else QColor("#000000")
        )
        if not bg_color.isValid():
            bg_color = QColor("#000000")
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        rect = self.canvas_rect()
        painter.save()
        painter.setClipRect(rect)
        painter.fillRect(rect, bg_color)
        painter.translate(rect.x(), rect.y())
        painter.scale(rect.width() / canvas_w, rect.height() / canvas_h)
        stage_rect = QRectF(0.0, 0.0, canvas_w, canvas_h)

        active_cam = self.presentation.get("camera")
        prev_cam = None
        cam_t = 1.0
        shake_intensity = 0.0
        shake_phase = 0.0
        if self._cam_duration_ms > 0:
            cam_t = max(0.0, min(1.0, self._cam_elapsed_ms / float(self._cam_duration_ms)))
            active_cam = self._cam_to
            prev_cam = self._cam_from
            shake_intensity = float(self._cam_shake)
            shake_phase = cam_t if shake_intensity > 0 else 0.0

        active_curtain = self.presentation.get("curtain")
        curtain_progress: float | None = None
        if self._curtain_duration_ms > 0 and self._curtain_cfg is not None:
            t = max(0.0, min(1.0, self._curtain_elapsed_ms / float(self._curtain_duration_ms)))
            active_curtain = self._curtain_cfg
            if self._curtain_action == "close":
                curtain_progress = t
            elif self._curtain_action == "open":
                curtain_progress = 1.0 - t
            else:
                curtain_progress = t * 2.0 if t < 0.5 else 2.0 - t * 2.0

        painter.save()
        vignette_pct = apply_camera_transform(
            painter,
            active_cam,
            prev_camera=prev_cam,
            anim_t=cam_t,
            shake_intensity=shake_intensity,
            shake_phase=shake_phase,
            stage_w=canvas_w,
            stage_h=canvas_h,
        )
        background_id = self.presentation.get("background_asset_id")
        if background_id and background_id in self.assets:
            image = self.image(background_id)
            if not image.isNull():
                factor = min(canvas_w / image.width(), canvas_h / image.height())
                width, height = image.width() * factor, image.height() * factor
                painter.drawImage(
                    QRectF((canvas_w - width) / 2.0, (canvas_h - height) / 2.0, width, height),
                    image,
                )
        defaults = {"left": (480, 1), "center": (960, 2), "right": (1440, 3)}
        highlight_speaker = bool(display.get("highlight_speaker", True))
        slot_order = list(defaults)
        sprites = self.presentation.get("sprites", {})
        ordered = sorted(
            sprites.items(),
            key=lambda pair: (
                (pair[1].get("placement") or {}).get("z", defaults.get(pair[0], (960, 2))[1]),
                slot_order.index(pair[0]) if pair[0] in slot_order else 99,
            ),
        )
        ref_h = min(canvas_h * 0.8, canvas_w * 1.1)
        for slot, sprite in ordered:
            if sprite["asset_id"] not in self.assets:
                continue
            image = self.image(sprite["asset_id"])
            if image.isNull():
                continue
            asset = self.assets.get(sprite["asset_id"])
            dimmed = should_dim_sprite(
                sprite,
                asset,
                self.active_character_id,
                highlight_speaker=highlight_speaker,
            )
            placement = sprite.get("placement") or {}
            factor = (ref_h / image.height()) * placement.get("scale_pct", 100) / 100.0
            width, height = image.width() * factor, image.height() * factor
            default_x = defaults.get(slot, (960, 2))[0]
            x = (float(placement.get("x", default_x)) / 1920.0) * canvas_w
            y = (float(placement.get("y", 1040)) / 1080.0) * canvas_h
            painter.save()
            if dimmed:
                paint_dimmed_sprite(
                    painter,
                    QRectF(x - width / 2.0, y - height, width, height),
                    image,
                )
            else:
                painter.drawImage(QRectF(x - width / 2.0, y - height, width, height), image)
            painter.restore()
        painter.restore()

        paint_screen_filter(painter, stage_rect, self.presentation.get("filter"))
        paint_particles(painter, stage_rect, self.presentation.get("particle"), time_sec=self._time_sec)
        paint_vignette(painter, stage_rect, vignette_pct)
        paint_curtain(painter, stage_rect, active_curtain, progress=curtain_progress)
        painter.restore()


def _theme_image(game: dict, root: Path, part: str) -> QImage:
    image_id = game["theme"][part]["image_asset_id"]
    if image_id is None:
        return QImage()
    asset = next(asset for asset in game["assets"] if asset["id"] == image_id)
    return QImage(str(resolve_asset_path(root, asset["path"])))


def _paint_theme(painter: QPainter, bounds: QRectF, style: dict, image: QImage) -> None:
    painter.fillRect(bounds, QColor(style["background_color"]))
    if not image.isNull():
        factor = min(bounds.width() / image.width(), bounds.height() / image.height())
        width, height = image.width() * factor, image.height() * factor
        painter.drawImage(QRectF(
            bounds.x() + (bounds.width() - width) / 2,
            bounds.y() + (bounds.height() - height) / 2,
            width, height,
        ), image)


class ThemedFrame(QFrame):
    clicked = Signal()

    def __init__(self, game: dict, root: Path, part: str):
        super().__init__()
        self.theme_style = game["theme"][part]
        self.image = _theme_image(game, root, part)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        _paint_theme(painter, QRectF(self.rect()), self.theme_style, self.image)


class ThemedButton(QPushButton):
    def __init__(self, text: str, game: dict, root: Path, part: str):
        super().__init__(text)
        self.theme_style = game["theme"][part]
        self.image = _theme_image(game, root, part)
        self.setMinimumHeight(40)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hovered = False

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        bounds = QRectF(self.rect())
        _paint_theme(painter, bounds, self.theme_style, self.image)
        if self._hovered and self.isEnabled():
            painter.fillRect(bounds, QColor(255, 255, 255, 28))
        border = QColor("#67B3E8") if self._hovered else QColor(255, 255, 255, 70)
        painter.setPen(border)
        painter.drawRect(bounds.adjusted(0.5, 0.5, -0.5, -0.5))
        color = QColor(self.theme_style["text_color"])
        if not self.isEnabled():
            color.setAlpha(110)
        painter.setPen(color)
        font = painter.font()
        font.setPixelSize(self.theme_style["font_size_px"])
        painter.setFont(font)
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())


class PlayerSettingsDialog(QDialog):
    """In-game mixer and text-pacing settings modal."""

    settings_changed = Signal(dict)
    settings_committed = Signal(dict)

    def __init__(self, settings: dict[str, int], parent=None):
        super().__init__(parent)
        self.setWindowTitle("游戏设置 · 音量与文字速度")
        self.resize(440, 320)
        self._loading = False
        self._dirty_persist = False
        self._settings = normalize_player_settings(settings)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(10)

        self.bgm_slider, self.bgm_val_label = self._add_slider(
            form, "背景音乐音量", 0, 100, self._settings["bgm_volume_pct"], lambda v: f"{v}%", "bgm_volume_pct"
        )
        self.sfx_slider, self.sfx_val_label = self._add_slider(
            form, "音效音量", 0, 100, self._settings["sfx_volume_pct"], lambda v: f"{v}%", "sfx_volume_pct"
        )
        self.voice_slider, self.voice_val_label = self._add_slider(
            form, "语音音量", 0, 100, self._settings["voice_volume_pct"], lambda v: f"{v}%", "voice_volume_pct"
        )
        self.speed_slider, self.speed_val_label = self._add_slider(
            form, "文字速度", 10, 80, self._settings["text_speed_ms"], lambda v: f"{v} ms/字（越小越快）", "text_speed_ms"
        )
        self.auto_slider, self.auto_val_label = self._add_slider(
            form, "自动等待间隔", 400, 4000, self._settings["auto_delay_ms"], lambda v: f"{v} ms", "auto_delay_ms"
        )
        layout.addLayout(form)

        bottom = QHBoxLayout()
        self.reset_btn = QPushButton("恢复默认")
        self.reset_btn.clicked.connect(self.reset_defaults)
        bottom.addWidget(self.reset_btn)
        bottom.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.accept)
        bottom.addWidget(buttons)
        layout.addLayout(bottom)

    def _add_slider(self, form: QFormLayout, title: str, low: int, high: int, value: int, fmt, key: str):
        row = QHBoxLayout()
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(low, high)
        slider.setValue(value)
        val_label = QLabel(fmt(value))
        val_label.setMinimumWidth(110)

        def on_changed(val: int) -> None:
            val_label.setText(fmt(val))
            if not self._loading:
                self._settings[key] = int(val)
                self._dirty_persist = True
                self.settings_changed.emit(dict(self._settings))

        slider.valueChanged.connect(on_changed)
        slider.sliderReleased.connect(self._commit_pending_settings)
        row.addWidget(slider, 1)
        row.addWidget(val_label)
        form.addRow(title, row)
        return slider, val_label

    def _commit_pending_settings(self) -> None:
        if self._dirty_persist:
            self._dirty_persist = False
            self.settings_committed.emit(dict(self._settings))

    def done(self, result: int) -> None:
        self._commit_pending_settings()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._commit_pending_settings()
        super().closeEvent(event)

    def reset_defaults(self) -> None:
        self._loading = True
        try:
            self._settings = dict(DEFAULT_PLAYER_SETTINGS)
            self.bgm_slider.setValue(self._settings["bgm_volume_pct"])
            self.sfx_slider.setValue(self._settings["sfx_volume_pct"])
            self.voice_slider.setValue(self._settings["voice_volume_pct"])
            self.speed_slider.setValue(self._settings["text_speed_ms"])
            self.auto_slider.setValue(self._settings["auto_delay_ms"])
        finally:
            self._loading = False
        self._dirty_persist = False
        self.settings_changed.emit(dict(self._settings))
        self.settings_committed.emit(dict(self._settings))

    def current_settings(self) -> dict[str, int]:
        return dict(self._settings)


class PlayerWindow(QMainWindow):
    def __init__(
        self,
        game: dict,
        root: Path,
        start_node_id: str | None = None,
        initial_variables: dict[str, int | bool] | None = None,
        auto_start: bool = False,
        *,
        autosave: bool = True,
        local_appdata: Path | str | None = None,
        allow_manual_save: bool = True,
        initial_presentation: dict | None = None,
    ):
        super().__init__()
        self.game = game
        self.root = root
        self.start_node_id = start_node_id
        self.initial_variables = initial_variables
        self.initial_presentation = initial_presentation
        self.autosave = autosave
        self._local_appdata = local_appdata
        self.allow_manual_save = bool(allow_manual_save)
        self.engine: StoryEngine | None = None
        self.player_settings = (
            load_player_settings(game.get("game_id", "default"), local_appdata)
            if (autosave or local_appdata is not None)
            else dict(DEFAULT_PLAYER_SETTINGS)
        )
        self.current_bgm_base_volume: int = 100
        self.ui_hidden: bool = False
        window_title = (game.get("display") or {}).get("window_title") or game["title"]
        self.setWindowTitle(window_title)
        self.assets = {asset["id"]: asset for asset in game["assets"]}
        self.characters = {character["id"]: character["name"] for character in game["characters"]}
        self.pages = QStackedWidget()
        self.setCentralWidget(self.pages)

        title = QWidget()
        title.setStyleSheet(
            "background: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 #111625, stop:0.6 #1B2438, stop:1 #0E121D);"
        )
        title_layout = QVBoxLayout(title)
        title_layout.setSpacing(16)
        title_layout.addStretch(2)
        heading = QLabel(game["title"])
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        heading.setStyleSheet(
            "font-size: 46px; font-weight: bold; color: #F4F7FB; background: transparent; padding-bottom: 18px;"
        )
        title_layout.addWidget(heading)
        for label, action in (
            ("开始游戏", self.start_new_game),
            ("读取存档", self.show_title_load),
            ("游戏设置", self.show_settings),
            ("退出", self.close),
        ):
            row = QHBoxLayout()
            row.addStretch()
            button = ThemedButton(label, game, root, "menu")
            button.setFixedWidth(300)
            button.setMinimumHeight(46)
            button.clicked.connect(action)
            row.addWidget(button)
            row.addStretch()
            title_layout.addLayout(row)
        title_layout.addStretch(3)
        self.pages.addWidget(title)

        story = QWidget()
        story_layout = QVBoxLayout(story)
        story_layout.setContentsMargins(0, 0, 0, 0)
        story_layout.setSpacing(0)
        self.stage = Stage(game, root)
        self.stage.clicked.connect(self.advance)
        story_layout.addWidget(self.stage, 1)

        cw, ch = self.stage.canvas_dimensions()
        is_portrait = ch > cw
        if is_portrait:
            max_w, max_h = 900.0, 820.0
        else:
            max_w, max_h = 1200.0, 720.0
        init_scale = min(max_w / cw, max_h / ch)
        self.resize(max(360, int(round(cw * init_scale))), max(360, int(round(ch * init_scale))))

        # Visual-novel overlay constrained cleanly inside the active canvas_rect
        self.overlay_container = QWidget(self.stage)
        self.overlay_container.setObjectName("stageOverlay")
        self.overlay_container.setStyleSheet("#stageOverlay { background: transparent; }")
        overlay = QVBoxLayout(self.overlay_container)
        if is_portrait:
            overlay.setContentsMargins(14, 14, 14, 14)
        else:
            overlay.setContentsMargins(36, 24, 36, 20)
        overlay.setSpacing(12)
        overlay.addStretch(3)

        self.choice_area = QWidget()
        self.choice_area.setStyleSheet("background: transparent;")
        self.choice_area.setMaximumWidth(720)
        self.choice_layout = QVBoxLayout(self.choice_area)
        self.choice_layout.setSpacing(10)
        choice_row = QHBoxLayout()
        choice_row.addStretch()
        choice_row.addWidget(self.choice_area, 1)
        choice_row.addStretch()
        overlay.addLayout(choice_row)
        overlay.addStretch(1)

        self.dialogue_panel = ThemedFrame(game, root, "dialogue")
        self.dialogue_panel.clicked.connect(self.advance)
        self.dialogue_panel.setMinimumHeight(170 if is_portrait else 185)
        dialogue_layout = QVBoxLayout(self.dialogue_panel)
        if is_portrait:
            dialogue_layout.setContentsMargins(14, 12, 14, 10)
        else:
            dialogue_layout.setContentsMargins(24, 16, 24, 12)
        dialogue_layout.setSpacing(6)
        self.speaker = QLabel()
        self.speaker.setTextFormat(Qt.TextFormat.PlainText)
        dialogue_layout.addWidget(self.speaker)
        self.text = QLabel()
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        self.text.setWordWrap(True)
        self.text.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.text.setMinimumHeight(76 if is_portrait else 86)
        dialogue_layout.addWidget(self.text, 1)

        self.mode_buttons = {}
        if is_portrait:
            row1 = QHBoxLayout()
            row1.setSpacing(6)
            row1.addStretch()
            for mode, label in (("auto", "自动"), ("skip", "快进")):
                button = ThemedButton(label, game, root, "menu")
                button.setFixedSize(70, 30)
                button.clicked.connect(lambda checked=False, selected=mode: self.toggle_mode(selected))
                self.mode_buttons[mode] = button
                row1.addWidget(button)
            backlog_button = ThemedButton("回看", game, root, "menu")
            backlog_button.setFixedSize(64, 30)
            backlog_button.clicked.connect(self.show_backlog)
            row1.addWidget(backlog_button)
            self.hide_ui_button = ThemedButton("隐藏", game, root, "menu")
            self.hide_ui_button.setFixedSize(64, 30)
            self.hide_ui_button.clicked.connect(self.toggle_ui_hidden)
            row1.addWidget(self.hide_ui_button)
            self.advance_button = ThemedButton("继续", game, root, "menu")
            self.advance_button.setFixedSize(70, 30)
            self.advance_button.clicked.connect(self.advance)
            row1.addWidget(self.advance_button)
            row2 = QHBoxLayout()
            row2.setSpacing(6)
            row2.addStretch()
            self.settings_button = ThemedButton("设置", game, root, "menu")
            self.settings_button.setFixedSize(64, 30)
            self.settings_button.clicked.connect(self.show_settings)
            row2.addWidget(self.settings_button)
            self.save_button = ThemedButton("保存", game, root, "menu")
            self.save_button.setFixedSize(68, 30)
            self.save_button.clicked.connect(self.show_save_menu)
            row2.addWidget(self.save_button)
            load_button = ThemedButton("读取", game, root, "menu")
            load_button.setFixedSize(68, 30)
            load_button.clicked.connect(self.show_load_menu)
            row2.addWidget(load_button)
            title_button = ThemedButton("返回标题", game, root, "menu")
            title_button.setFixedSize(92, 30)
            title_button.clicked.connect(self.return_to_title)
            row2.addWidget(title_button)
            dialogue_layout.addLayout(row1)
            dialogue_layout.addLayout(row2)
        else:
            actions = QHBoxLayout()
            actions.setSpacing(6)
            actions.addStretch()
            for mode, label in (("auto", "自动"), ("skip", "快进")):
                button = ThemedButton(label, game, root, "menu")
                button.setFixedSize(72, 32)
                button.clicked.connect(lambda checked=False, selected=mode: self.toggle_mode(selected))
                self.mode_buttons[mode] = button
                actions.addWidget(button)
            backlog_button = ThemedButton("回看", game, root, "menu")
            backlog_button.setFixedSize(68, 32)
            backlog_button.clicked.connect(self.show_backlog)
            actions.addWidget(backlog_button)
            self.advance_button = ThemedButton("继续", game, root, "menu")
            self.advance_button.setFixedSize(72, 32)
            self.advance_button.clicked.connect(self.advance)
            actions.addWidget(self.advance_button)
            self.hide_ui_button = ThemedButton("隐藏", game, root, "menu")
            self.hide_ui_button.setFixedSize(68, 32)
            self.hide_ui_button.clicked.connect(self.toggle_ui_hidden)
            actions.addWidget(self.hide_ui_button)
            self.settings_button = ThemedButton("设置", game, root, "menu")
            self.settings_button.setFixedSize(68, 32)
            self.settings_button.clicked.connect(self.show_settings)
            actions.addWidget(self.settings_button)
            self.save_button = ThemedButton("保存", game, root, "menu")
            self.save_button.setFixedSize(68, 32)
            self.save_button.clicked.connect(self.show_save_menu)
            actions.addWidget(self.save_button)
            load_button = ThemedButton("读取", game, root, "menu")
            load_button.setFixedSize(68, 32)
            load_button.clicked.connect(self.show_load_menu)
            actions.addWidget(load_button)
            title_button = ThemedButton("返回标题", game, root, "menu")
            title_button.setFixedSize(96, 32)
            title_button.clicked.connect(self.return_to_title)
            actions.addWidget(title_button)
            dialogue_layout.addLayout(actions)
        overlay.addWidget(self.dialogue_panel)
        self.stage.set_overlay_widget(self.overlay_container)
        self.pages.addWidget(story)

        self.video = QVideoWidget()
        self.pages.addWidget(self.video)
        self.current_bgm_asset_id: str | None = None
        self.current_credits_asset_id: str | None = None
        self.bgm = QMediaPlayer(self)
        bgm_output = QAudioOutput(self.bgm)
        self.bgm.setAudioOutput(bgm_output)
        self.bgm.errorOccurred.connect(self.bgm_error)
        self.voice: QMediaPlayer | None = None
        self.credits = QMediaPlayer(self)
        credits_output = QAudioOutput(self.credits)
        self.credits.setAudioOutput(credits_output)
        self.credits.setVideoOutput(self.video)
        self.credits.mediaStatusChanged.connect(self.video_status_changed)
        self.credits.errorOccurred.connect(self.media_error)
        self.effects: list[QMediaPlayer] = []
        self.timer = QTimer(self)
        self.timer.setInterval(int(self.player_settings["text_speed_ms"]))
        self.timer.timeout.connect(self.reveal_character)
        self.mode = None
        self.mode_timer = QTimer(self)
        self.mode_timer.setSingleShot(True)
        self.mode_timer.timeout.connect(self.timed_advance)
        self._effect_timer = QTimer(self)
        self._effect_timer.setInterval(33)
        self._effect_timer.timeout.connect(self._on_effect_tick)
        self._wait_timer = QTimer(self)
        self._wait_timer.setSingleShot(True)
        self._wait_timer.timeout.connect(self._on_wait_finished)
        self._command_queue: deque[dict] = deque()
        self._pending_reveal_immediately = False
        self.revealed = 0
        self.current_text = ""
        self.current_rich_spans: list[RichSpan] = []
        self.current_page_has_rich = False
        self.apply_theme()
        if auto_start:
            self.start_new_game()

    def asset_url(self, asset_id: str) -> QUrl:
        path = resolve_asset_path(self.root, self.assets[asset_id]["path"])
        return QUrl.fromLocalFile(str(path))

    def apply_theme(self):
        theme = self.game["theme"]
        for widget, part in ((self.text, "dialogue"), (self.speaker, "dialogue")):
            style = theme[part]
            widget.setStyleSheet(
                f"color: {style['text_color']}; background-color: transparent; "
                f"font-size: {style['font_size_px']}px;"
            )

    def dialogue_page_capacity(self) -> int:
        """Return max visible graphemes per page, bounded by 80 and dialog box capacity."""
        font_size = self.game["theme"]["dialogue"]["font_size_px"]
        canvas_w = int(self.stage.canvas_rect().width())
        width = max(self.text.width(), canvas_w - 48, 240)
        height = max(self.text.height(), self.text.minimumHeight(), 100)
        font = self.text.font()
        font.setPixelSize(font_size)
        metrics = QFontMetrics(font)
        char_width = max(metrics.horizontalAdvance("汉"), font_size)
        line_height = max(metrics.lineSpacing(), int(font_size * 1.25))
        cols = max(1, width // char_width)
        rows = max(1, height // line_height)
        return min(80, max(1, cols * rows))

    def _apply_audio_volumes(self) -> None:
        bgm_vol = (self.current_bgm_base_volume / 100.0) * (self.player_settings["bgm_volume_pct"] / 100.0)
        self.bgm.audioOutput().setVolume(max(0.0, min(1.0, bgm_vol)))
        if self.voice is not None and self.voice.audioOutput() is not None:
            self.voice.audioOutput().setVolume(max(0.0, min(1.0, self.player_settings["voice_volume_pct"] / 100.0)))
        sfx_scale = self.player_settings["sfx_volume_pct"] / 100.0
        for effect in self.effects:
            output = effect.audioOutput()
            if output is not None:
                raw_pct = effect.property("base_volume_pct")
                base_pct = int(raw_pct) if raw_pct is not None else 100
                output.setVolume(max(0.0, min(1.0, (base_pct / 100.0) * sfx_scale)))

    def apply_player_settings(self, settings: dict[str, int], *, persist: bool = True) -> None:
        self.player_settings = normalize_player_settings(settings)
        self.timer.setInterval(int(self.player_settings["text_speed_ms"]))
        self._apply_audio_volumes()
        if persist and (self.autosave or self._local_appdata is not None):
            try:
                save_player_settings(
                    self.game.get("game_id", "default"),
                    self.player_settings,
                    self._local_appdata,
                )
            except (OSError, ValueError, KeyError) as exc:
                self.statusBar().showMessage(f"保存设置失败：{exc}", 4000)

    def show_settings(self) -> None:
        self.set_mode(None)
        dialog = PlayerSettingsDialog(self.player_settings, parent=self)
        dialog.settings_changed.connect(lambda s: self.apply_player_settings(s, persist=False))
        dialog.settings_committed.connect(lambda s: self.apply_player_settings(s, persist=True))
        dialog.exec()

    def set_ui_hidden(self, hidden: bool) -> None:
        self.ui_hidden = bool(hidden)
        if hidden:
            self.set_mode(None)
            self.dialogue_panel.hide()
            self.choice_area.hide()
        else:
            self.dialogue_panel.show()
            if (
                self.engine is not None
                and self.engine.phase in {"waiting_choice", "stalled"}
                and not self._command_queue
                and not self._wait_timer.isActive()
            ):
                choices = self.engine.nodes[self.engine.node_id].get("choices", [])
                self.choice_area.setVisible(bool(choices))

    def toggle_ui_hidden(self) -> None:
        if self.pages.currentIndex() == 1:
            self.set_ui_hidden(not self.ui_hidden)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_F11:
            if self.isFullScreen():
                self.showNormal()
            else:
                self.showFullScreen()
            return
        if event.key() == Qt.Key.Key_Escape:
            if self.pages.currentIndex() == 1 and self.ui_hidden:
                self.set_ui_hidden(False)
                return
            if self.isFullScreen():
                self.showNormal()
                return
        if self.pages.currentIndex() == 1:
            if event.key() == Qt.Key.Key_H:
                self.toggle_ui_hidden()
                return
            if event.key() in {Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter}:
                self.advance()
                return
        super().keyPressEvent(event)

    def start_new_game(self):
        self.stop_session_media()
        self.set_ui_hidden(False)
        if isinstance(self.initial_presentation, dict):
            seeded = deepcopy(self.initial_presentation)
            seeded.setdefault("sprites", {})
            self.stage.presentation = seeded
        self.engine = StoryEngine(
            self.game,
            start_node_id=self.start_node_id,
            initial_variables=self.initial_variables,
            initial_presentation=self.initial_presentation,
        )
        self.pages.setCurrentIndex(1)
        self.refresh()
        self.write_autosave()

    def return_to_title(self):
        self.stop_session_media()
        self.set_ui_hidden(False)
        self.pages.setCurrentIndex(0)

    def stop_session_media(self):
        self.set_mode(None)
        self.timer.stop()
        self._effect_timer.stop()
        self._wait_timer.stop()
        self._command_queue.clear()
        self._pending_reveal_immediately = False
        self.overlay_container.setVisible(True)
        self.stage.reset_effects()
        for player in (self.bgm, self.voice, self.credits):
            if player is not None:
                player.stop()
                if not player.source().isEmpty():
                    player.setSource(QUrl())
        self.current_bgm_asset_id = None
        self.current_credits_asset_id = None
        for effect in self.effects:
            effect.stop()
            effect.deleteLater()
        self.effects.clear()

    def showEvent(self, event):
        super().showEvent(event)
        if self.stage.needs_animation() and not self._effect_timer.isActive():
            self._effect_timer.start()

    def closeEvent(self, event):
        self.stop_session_media()
        super().closeEvent(event)

    def _action(self, operation, reveal_immediately: bool = False):
        try:
            operation()
            self.refresh(reveal_immediately=reveal_immediately)
        except (OSError, ValueError, KeyError) as error:
            self.set_mode(None)
            QMessageBox.warning(self, "无法继续", str(error))

    def _story_action(self, operation, *, checkpoint=False):
        before = (self.engine.node_id, self.engine.phase)
        operation()
        after = (self.engine.node_id, self.engine.phase)
        if after != before or checkpoint:
            self.write_autosave()

    def write_autosave(self):
        if not self.autosave or self.engine.phase not in {"waiting_advance", "waiting_choice", "stalled"}:
            return
        try:
            save_game(self.engine, self.game, AUTO_SLOT, local_appdata=self._local_appdata)
        except (OSError, ValueError, KeyError) as error:
            self.statusBar().showMessage(f"自动存档失败：{error}", 5000)

    def _sync_overlay_visibility(self):
        curtain = self.stage.presentation.get("curtain")
        resting_fullscreen = isinstance(curtain, dict) and curtain.get("mode") == "fullscreen"
        anim_fullscreen = (
            self.stage._curtain_duration_ms > 0
            and isinstance(self.stage._curtain_cfg, dict)
            and self.stage._curtain_cfg.get("mode") == "fullscreen"
            and self.stage._curtain_action in {"close", "close_open"}
        )
        queue_busy = bool(self._command_queue) or self._wait_timer.isActive()
        self.overlay_container.setVisible(not (anim_fullscreen or (resting_fullscreen and queue_busy)))

    def _on_effect_tick(self):
        still_running = self.stage.tick_animation(33)
        self._sync_overlay_visibility()
        if not still_running:
            self._effect_timer.stop()

    def _on_wait_finished(self):
        self._drain_command_queue()

    def _set_dialogue_reveal(self, revealed_count: int) -> None:
        if revealed_count <= 0 or not self.current_text:
            self.text.setTextFormat(Qt.TextFormat.PlainText)
            self.text.clear()
            return
        boundaries = grapheme_ends(self.current_text)
        cut = len(self.current_text) if revealed_count >= len(boundaries) else boundaries[revealed_count - 1]
        if self.current_page_has_rich:
            self.text.setTextFormat(Qt.TextFormat.RichText)
            sliced = slice_rich_spans(self.current_rich_spans, 0, cut)
            self.text.setText(spans_to_qt_html(sliced))
        else:
            self.text.setTextFormat(Qt.TextFormat.PlainText)
            self.text.setText(self.current_text[:cut])

    def advance(self):
        if self.engine is None:
            return
        if self.ui_hidden:
            self.set_ui_hidden(False)
            return
        if self._wait_timer.isActive() or self._command_queue:
            self.set_mode(None)
            self._wait_timer.stop()
            self._flush_command_queue(reveal_immediately=False)
            if self.engine.phase == "waiting_advance":
                clusters = grapheme_ends(self.current_text)
                if self.revealed < len(clusters):
                    self.revealed = len(clusters)
                    self.timer.stop()
                    self._set_dialogue_reveal(self.revealed)
            return
        if self.engine.phase != "waiting_advance":
            return
        self.set_mode(None)
        clusters = grapheme_ends(self.current_text)
        if self.revealed < len(clusters):
            self.revealed = len(clusters)
            self.timer.stop()
            self._set_dialogue_reveal(self.revealed)
            return
        self.advance_page()

    def advance_page(self):
        capacity = self.dialogue_page_capacity()
        self._action(
            lambda: self._story_action(lambda: self.engine.advance(max_chars=capacity)),
            reveal_immediately=self.mode is not None,
        )

    def choose(self, choice_id: str):
        self._action(lambda: self._story_action(lambda: self.engine.select(choice_id), checkpoint=True))

    def set_mode(self, mode):
        self.mode_timer.stop()
        self.mode = mode
        for name, label in (("auto", "自动"), ("skip", "快进")):
            self.mode_buttons[name].setText(f"{label}中" if name == mode else label)

    def toggle_mode(self, mode):
        if self.engine is None or self.engine.phase != "waiting_advance":
            return
        self.set_mode(None if self.mode == mode else mode)
        if self.mode == "skip" and self.voice is not None:
            self.voice.stop()
        if self.mode:
            self.refresh(reveal_immediately=True)

    def schedule_advance(self):
        if self.mode == "skip":
            self.mode_timer.start(75)
        elif self.mode == "auto":
            base_delay = int(self.player_settings.get("auto_delay_ms", 1200))
            self.mode_timer.start(min(8500, base_delay + 65 * len(self.current_text)))

    def timed_advance(self):
        if self.mode is None or self.engine.phase != "waiting_advance":
            return
        if (
            self.mode == "auto" and self.voice is not None
            and self.voice.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        ):
            self.mode_timer.start(100)
            return
        self.advance_page()

    def show_backlog(self):
        if self.engine is None:
            return
        self.set_mode(None)
        dialog = QDialog(self)
        dialog.setWindowTitle("剧情回看")
        dialog.resize(620, 480)
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        paragraphs = []
        for entry in self.engine.history:
            item = self.engine.history_item(entry)
            speaker = self.characters.get(item.get("character_id"))
            text_val = item["text"]
            if "choice_id" in entry:
                speaker = "已选"
            else:
                text_val = self.engine.render_plain_text(text_val)
            paragraphs.append(f"{speaker}：{text_val}" if speaker else text_val)
        text.setPlainText("\n\n".join(paragraphs) or "暂无记录")
        text.verticalScrollBar().setValue(text.verticalScrollBar().maximum())
        layout.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def reveal_character(self):
        boundaries = grapheme_ends(self.current_text)
        self.revealed += 1
        if self.revealed >= len(boundaries):
            self.timer.stop()
        self._set_dialogue_reveal(self.revealed)

    def _clear_choice_buttons(self):
        while self.choice_layout.count():
            item = self.choice_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.choice_area.hide()

    def _prepare_stage_for_engine(self):
        if self.engine is None:
            return
        phase = self.engine.phase
        if phase == "waiting_advance":
            item = self.engine.nodes[self.engine.node_id]["items"][self.engine.item_index]
            self.stage.active_character_id = (
                item.get("character_id") if item.get("type") == "dialogue" else None
            )
            self.speaker.setText(self.characters.get(item.get("character_id"), ""))
        else:
            self.stage.active_character_id = None
            self.speaker.clear()
        self.text.clear()
        self._clear_choice_buttons()

    def refresh(self, reveal_immediately: bool = False):
        if self.engine is None:
            return
        self.timer.stop()
        self.mode_timer.stop()
        self._wait_timer.stop()
        self._command_queue.extend(self.engine.take_commands())
        self._pending_reveal_immediately = bool(reveal_immediately)
        self._prepare_stage_for_engine()
        if self.mode == "skip":
            self._flush_command_queue(reveal_immediately=True)
        else:
            self._drain_command_queue()

    def _asset_label(self, asset_id: str | None) -> str:
        if asset_id and asset_id in self.assets:
            return self.assets[asset_id]["path"]
        return asset_id or "未知素材"

    def _execute_command(self, command: dict, *, instant: bool = False) -> int:
        kind = command["type"]
        if kind == "play_bgm":
            self.current_bgm_asset_id = command["asset_id"]
            self.current_bgm_base_volume = int(command.get("volume_pct", 100))
            self.bgm.setSource(self.asset_url(command["asset_id"]))
            self.bgm.setLoops(
                QMediaPlayer.Loops.Infinite if command["loop"] else QMediaPlayer.Loops.Once
            )
            self._apply_audio_volumes()
            self.bgm.play()
        elif kind == "stop_bgm":
            self.current_bgm_asset_id = None
            self.bgm.stop()
        elif kind == "play_voice":
            if self.mode != "skip":
                if self.voice is None:
                    self.voice = QMediaPlayer(self)
                    self.voice.setAudioOutput(QAudioOutput(self.voice))
                    self.voice.errorOccurred.connect(self.voice_error)
                self._apply_audio_volumes()
                self.voice.setSource(self.asset_url(command["asset_id"]))
                self.voice.play()
        elif kind == "stop_voice":
            if self.voice is not None:
                self.voice.stop()
        elif kind == "play_sfx":
            asset_id = command["asset_id"]
            base_vol = int(command.get("volume_pct", 100))
            effect = QMediaPlayer(self)
            effect.setProperty("base_volume_pct", base_vol)
            output = QAudioOutput(effect)
            sfx_vol = (base_vol / 100.0) * (self.player_settings["sfx_volume_pct"] / 100.0)
            output.setVolume(max(0.0, min(1.0, sfx_vol)))
            effect.setAudioOutput(output)
            effect.setSource(self.asset_url(asset_id))
            self.effects.append(effect)
            effect.mediaStatusChanged.connect(
                lambda status, player=effect: self.remove_effect(player, status)
            )
            effect.errorOccurred.connect(
                lambda err, detail, aid=asset_id: self.sfx_error(aid, detail)
            )
            effect.play()
        elif kind == "play_credits":
            self.bgm.stop()
            self.current_bgm_asset_id = None
            self.current_credits_asset_id = command["asset_id"]
            self.credits.setSource(self.asset_url(command["asset_id"]))
            self.pages.setCurrentWidget(self.video)
            self.credits.play()
        elif kind == "set_background":
            self.stage.presentation["background_asset_id"] = command["asset_id"]
        elif kind == "show_sprite":
            self.stage.presentation.setdefault("sprites", {})[command["slot"]] = {
                "asset_id": command["asset_id"],
                "placement": deepcopy(command.get("placement")),
            }
        elif kind == "hide_sprite":
            self.stage.presentation.get("sprites", {}).pop(command["slot"], None)
        elif kind == "curtain":
            action = command.get("action", "close")
            if action == "close":
                self.stage.presentation["curtain"] = {k: v for k, v in command.items() if k != "type"}
            else:
                self.stage.presentation.pop("curtain", None)
            dur = 0 if instant else int(command.get("duration_ms", 0))
            if instant:
                self.stage._curtain_cfg = None
                self.stage._curtain_duration_ms = 0
            else:
                self.stage.start_curtain_anim(command)
                if not self._effect_timer.isActive() and dur > 0:
                    self._effect_timer.start()
            if (
                dur > 0
                and self.mode != "skip"
                and (
                    action == "close_open"
                    or any(
                        c["type"] in {"curtain", "wait", "set_background", "show_sprite", "hide_sprite"}
                        for c in self._command_queue
                    )
                    or (
                        not self._command_queue
                        and self.engine is not None
                        and self.engine.phase == "waiting_choice"
                        and command.get("mode") == "fullscreen"
                    )
                )
            ):
                return dur
        elif kind == "camera":
            prev_cam = deepcopy(self.stage.presentation.get("camera"))
            target_cam = resting_camera_state(command)
            if target_cam is None:
                self.stage.presentation.pop("camera", None)
            else:
                self.stage.presentation["camera"] = target_cam
            dur = int(command.get("duration_ms", 500))
            shake = int(command.get("shake_intensity", 0))
            if instant:
                self.stage._cam_from = None
                self.stage._cam_to = None
                self.stage._cam_duration_ms = 0
                self.stage._cam_shake = 0
            else:
                self.stage.start_camera_anim(prev_cam, target_cam, dur, shake)
                if not self._effect_timer.isActive() and self.stage.needs_animation():
                    self._effect_timer.start()
            if (
                not instant
                and dur > 0
                and self.mode != "skip"
                and any(c["type"] in {"camera", "reset_camera", "wait"} for c in self._command_queue)
            ):
                return dur
        elif kind == "reset_camera":
            prev_cam = deepcopy(self.stage.presentation.get("camera"))
            self.stage.presentation.pop("camera", None)
            dur = int(command.get("duration_ms", 400))
            if instant:
                self.stage._cam_from = None
                self.stage._cam_to = None
                self.stage._cam_duration_ms = 0
                self.stage._cam_shake = 0
            else:
                self.stage.start_camera_anim(prev_cam, None, dur, 0)
                if not self._effect_timer.isActive() and self.stage.needs_animation():
                    self._effect_timer.start()
            if (
                not instant
                and dur > 0
                and self.mode != "skip"
                and any(c["type"] in {"camera", "reset_camera", "wait"} for c in self._command_queue)
            ):
                return dur
        elif kind == "particle":
            if command.get("preset", "none") == "none":
                self.stage.presentation.pop("particle", None)
            else:
                self.stage.presentation["particle"] = {k: v for k, v in command.items() if k != "type"}
            if not instant and not self._effect_timer.isActive() and command.get("preset", "none") != "none":
                self._effect_timer.start()
        elif kind == "filter":
            if command.get("preset", "none") == "none":
                self.stage.presentation.pop("filter", None)
            else:
                self.stage.presentation["filter"] = {k: v for k, v in command.items() if k != "type"}
        elif kind == "wait":
            dur = int(command.get("duration_ms", 500))
            if not instant and dur > 0 and self.mode != "skip":
                return dur
        return 0

    def _drain_command_queue(self):
        if self.engine is None:
            return
        while self._command_queue:
            cmd = self._command_queue.popleft()
            delay_ms = self._execute_command(cmd, instant=False)
            if delay_ms > 0:
                self.stage.update()
                self._sync_overlay_visibility()
                self._wait_timer.start(delay_ms)
                return
        self._finalize_refresh_ui(reveal_immediately=self._pending_reveal_immediately)

    def _flush_command_queue(self, *, reveal_immediately: bool = False):
        if self.engine is None:
            return
        self._wait_timer.stop()
        self.stage._curtain_cfg = None
        self.stage._curtain_duration_ms = 0
        self.stage._cam_from = None
        self.stage._cam_to = None
        self.stage._cam_duration_ms = 0
        self.stage._cam_shake = 0
        while self._command_queue:
            cmd = self._command_queue.popleft()
            self._execute_command(cmd, instant=True)
        self._finalize_refresh_ui(reveal_immediately=reveal_immediately)

    def _finalize_refresh_ui(self, *, reveal_immediately: bool = False):
        if self.engine is None:
            return
        self.stage.presentation = deepcopy(self.engine.presentation)
        phase = self.engine.phase
        self.timer.stop()
        self.mode_timer.stop()
        if phase != "waiting_advance":
            self.set_mode(None)
        for button in self.mode_buttons.values():
            button.setEnabled(phase == "waiting_advance")
        self.advance_button.setEnabled(phase == "waiting_advance")
        self.save_button.setEnabled(
            self.allow_manual_save and phase in {"waiting_advance", "waiting_choice", "stalled"}
        )
        if phase == "waiting_advance":
            item = self.engine.nodes[self.engine.node_id]["items"][self.engine.item_index]
            self.stage.active_character_id = (
                item.get("character_id") if item.get("type") == "dialogue" else None
            )
            self.speaker.setText(self.characters.get(item.get("character_id"), ""))
            self.current_text, self.current_rich_spans, self.current_page_has_rich = (
                self.engine.current_page_rich(max_chars=self.dialogue_page_capacity())
            )
            if reveal_immediately:
                self.revealed = len(grapheme_ends(self.current_text))
                self._set_dialogue_reveal(self.revealed)
            else:
                self.revealed = 0
                self._set_dialogue_reveal(0)
                self.timer.start()
        else:
            self.current_text = ""
            self.current_rich_spans = []
            self.current_page_has_rich = False
            self.stage.active_character_id = None
            self.speaker.clear()
            self.text.setTextFormat(Qt.TextFormat.PlainText)
            if self.engine.error:
                self.text.setText("没有可进入的后继")
            elif phase == "stalled" and not self.engine.nodes[self.engine.node_id].get("choices"):
                self.text.setText("已到达当前分支终点（该节点未设为结局，可返回标题）")
            else:
                self.text.setText("")
        self._sync_overlay_visibility()
        self.stage.update()
        if self.stage.needs_animation() and not self._effect_timer.isActive():
            self._effect_timer.start()
        self._clear_choice_buttons()
        if phase in {"waiting_choice", "stalled"}:
            choices = self.engine.nodes[self.engine.node_id].get("choices", [])
            for choice in choices:
                button = ThemedButton(choice["text"], self.game, self.root, "choice")
                button.clicked.connect(
                    lambda checked=False, selected=choice["id"]: self.choose(selected)
                )
                self.choice_layout.addWidget(button)
            self.choice_area.setVisible(bool(choices) and not self.ui_hidden)
        if phase == "finished":
            self.text.setText("故事结束，可返回标题")
        self.schedule_advance()

    def play_commands(self):
        self._command_queue.extend(self.engine.take_commands())
        self._drain_command_queue()

    def remove_effect(self, player: QMediaPlayer, status):
        if status in {QMediaPlayer.MediaStatus.EndOfMedia, QMediaPlayer.MediaStatus.InvalidMedia}:
            if player in self.effects:
                self.effects.remove(player)
                player.deleteLater()

    def bgm_error(self, error, detail):
        QMessageBox.warning(
            self, "背景音乐播放失败",
            f"素材：{self._asset_label(self.current_bgm_asset_id)}\n{detail}",
        )

    def sfx_error(self, asset_id: str, detail: str):
        QMessageBox.warning(
            self, "音效播放失败",
            f"素材：{self._asset_label(asset_id)}\n{detail}",
        )

    def voice_error(self, error, detail):
        self.statusBar().showMessage(f"角色语音播放失败：{detail}", 5000)

    def video_status_changed(self, status):
        if status == QMediaPlayer.MediaStatus.EndOfMedia and self.engine:
            if self.engine.phase == "playing_credits":
                self.engine.media_finished()
                self.pages.setCurrentIndex(1)
                self.refresh()

    def media_error(self, error, detail):
        QMessageBox.warning(
            self, "片尾播放失败",
            f"素材：{self._asset_label(self.current_credits_asset_id)}\n{detail}",
        )
        if self.engine and self.engine.phase == "playing_credits":
            self.engine.media_finished()
            self.pages.setCurrentIndex(1)
            self.refresh()

    def _slot_label(self, info: dict) -> str:
        label = "自动存档" if info["slot"] == AUTO_SLOT else f"档位 {info['slot']}"
        if not info["exists"]:
            return f"{label} · 空"
        if not info["compatible"]:
            return f"{label} · {info['error'] or '无法读取'}"
        node_name = info["node_name"] or "未知节点"
        saved_at = (info["saved_at"] or "")[:19].replace("T", " ")
        return f"{label} · {node_name} · {saved_at}"

    def show_save_menu(self):
        if not self.allow_manual_save:
            self.statusBar().showMessage("调试试玩模式已禁用手动存档", 3000)
            return
        self.set_mode(None)
        menu = QMenu(self)
        for info in list_save_slots(self.game, local_appdata=self._local_appdata):
            slot = info["slot"]
            menu.addAction(
                self._slot_label(info),
                lambda checked=False, selected=slot: self.save_slot(selected),
            )
        menu.exec(self.save_button.mapToGlobal(self.save_button.rect().bottomLeft()))

    def show_load_menu(self):
        self.set_mode(None)
        menu = QMenu(self)
        for info in list_save_slots(
            self.game, local_appdata=self._local_appdata, include_auto=self.autosave,
        ):
            slot = info["slot"]
            action = menu.addAction(
                self._slot_label(info),
                lambda checked=False, selected=slot: self._action(
                    lambda: self.load_slot(selected), reveal_immediately=True
                ),
            )
            action.setEnabled(info["exists"])
        menu.exec(self.mapToGlobal(self.rect().center()))

    def show_title_load(self):
        self.show_load_menu()

    def save_slot(self, slot: SaveSlot):
        if not self.allow_manual_save:
            self.statusBar().showMessage("调试试玩模式已禁用手动存档", 3000)
            return
        try:
            save_game(self.engine, self.game, slot, local_appdata=self._local_appdata)
        except (OSError, ValueError, KeyError) as error:
            QMessageBox.warning(self, "无法保存", str(error))

    def load_slot(self, slot: SaveSlot):
        replacement = load_game(self.game, slot, local_appdata=self._local_appdata)
        self.stop_session_media()
        self.set_ui_hidden(False)
        self.engine = replacement
        self.pages.setCurrentIndex(1)


def main() -> int:
    root = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path.cwd()
    with (root / "game.json").open(encoding="utf-8") as stream:
        game = json.load(stream)
    app = QApplication(sys.argv)
    window = PlayerWindow(game, root)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
