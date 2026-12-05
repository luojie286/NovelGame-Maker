"""Qt Widgets player shared by the maker preview and exported game."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, QRectF, Signal
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPainter
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel,
    QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QStackedWidget,
    QVBoxLayout, QWidget,
)

from .engine import StoryEngine, StoryError
from .project import resolve_asset_path
from .saves import AUTO_SLOT, SaveSlot, list_save_slots, load_game, save_game, save_path
from .text_pages import grapheme_ends


SAVEABLE_PHASES = {"waiting_advance", "waiting_choice", "stalled"}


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
        background_id = self.presentation.get("background_asset_id")
        if background_id:
            image = self.image(background_id)
            if not image.isNull():
                factor = min(canvas_w / image.width(), canvas_h / image.height())
                width, height = image.width() * factor, image.height() * factor
                painter.drawImage(
                    QRectF((canvas_w - width) / 2.0, (canvas_h - height) / 2.0, width, height),
                    image,
                )
        defaults = {"left": (480, 1), "center": (960, 2), "right": (1440, 3)}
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
            image = self.image(sprite["asset_id"])
            if image.isNull():
                continue
            placement = sprite.get("placement") or {}
            factor = (ref_h / image.height()) * placement.get("scale_pct", 100) / 100.0
            width, height = image.width() * factor, image.height() * factor
            default_x = defaults.get(slot, (960, 2))[0]
            x = (float(placement.get("x", default_x)) / 1920.0) * canvas_w
            y = (float(placement.get("y", 1040)) / 1080.0) * canvas_h
            painter.drawImage(QRectF(x - width / 2.0, y - height, width, height), image)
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
    ):
        super().__init__()
        self.game = game
        self.root = root
        self.start_node_id = start_node_id
        self.initial_variables = initial_variables
        self.autosave = autosave
        self.engine: StoryEngine | None = None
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
                button.setFixedSize(76, 30)
                button.clicked.connect(lambda checked=False, selected=mode: self.toggle_mode(selected))
                self.mode_buttons[mode] = button
                row1.addWidget(button)
            backlog_button = ThemedButton("回看", game, root, "menu")
            backlog_button.setFixedSize(68, 30)
            backlog_button.clicked.connect(self.show_backlog)
            row1.addWidget(backlog_button)
            self.advance_button = ThemedButton("继续", game, root, "menu")
            self.advance_button.setFixedSize(76, 30)
            self.advance_button.clicked.connect(self.advance)
            row1.addWidget(self.advance_button)
            row2 = QHBoxLayout()
            row2.setSpacing(6)
            row2.addStretch()
            self.save_button = ThemedButton("保存", game, root, "menu")
            self.save_button.setFixedSize(72, 30)
            self.save_button.clicked.connect(self.show_save_menu)
            row2.addWidget(self.save_button)
            load_button = ThemedButton("读取", game, root, "menu")
            load_button.setFixedSize(72, 30)
            load_button.clicked.connect(self.show_load_menu)
            row2.addWidget(load_button)
            title_button = ThemedButton("返回标题", game, root, "menu")
            title_button.setFixedSize(96, 30)
            title_button.clicked.connect(self.return_to_title)
            row2.addWidget(title_button)
            dialogue_layout.addLayout(row1)
            dialogue_layout.addLayout(row2)
        else:
            actions = QHBoxLayout()
            actions.setSpacing(8)
            actions.addStretch()
            for mode, label in (("auto", "自动"), ("skip", "快进")):
                button = ThemedButton(label, game, root, "menu")
                button.setFixedSize(92, 32)
                button.clicked.connect(lambda checked=False, selected=mode: self.toggle_mode(selected))
                self.mode_buttons[mode] = button
                actions.addWidget(button)
            backlog_button = ThemedButton("回看", game, root, "menu")
            backlog_button.setFixedSize(82, 32)
            backlog_button.clicked.connect(self.show_backlog)
            actions.addWidget(backlog_button)
            self.advance_button = ThemedButton("继续", game, root, "menu")
            self.advance_button.setFixedSize(92, 32)
            self.advance_button.clicked.connect(self.advance)
            actions.addWidget(self.advance_button)
            self.save_button = ThemedButton("保存", game, root, "menu")
            self.save_button.setFixedSize(82, 32)
            self.save_button.clicked.connect(self.show_save_menu)
            actions.addWidget(self.save_button)
            load_button = ThemedButton("读取", game, root, "menu")
            load_button.setFixedSize(82, 32)
            load_button.clicked.connect(self.show_load_menu)
            actions.addWidget(load_button)
            title_button = ThemedButton("返回标题", game, root, "menu")
            title_button.setFixedSize(112, 32)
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
        self.timer.setInterval(30)
        self.timer.timeout.connect(self.reveal_character)
        self.mode = None
        self.mode_timer = QTimer(self)
        self.mode_timer.setSingleShot(True)
        self.mode_timer.timeout.connect(self.timed_advance)
        self.revealed = 0
        self.current_text = ""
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

    def keyPressEvent(self, event):
        if (
            self.pages.currentIndex() == 1
            and event.key() in {Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter}
        ):
            self.advance()
            return
        super().keyPressEvent(event)

    def start_new_game(self):
        replacement = StoryEngine(
            self.game,
            start_node_id=self.start_node_id,
            initial_variables=self.initial_variables,
        )
        if (
            self.autosave and replacement.phase in SAVEABLE_PHASES
            and not self._confirm_autosave_overwrite()
        ):
            return
        self.stop_session_media()
        self.engine = replacement
        self.pages.setCurrentIndex(1)
        self.refresh()
        self.write_autosave()

    def _confirm_autosave_overwrite(self) -> bool:
        try:
            exists = save_path(self.game, AUTO_SLOT).is_file()
        except (OSError, KeyError):
            # An unavailable save location is reported by write_autosave.
            return True
        if not exists:
            return True
        return QMessageBox.question(
            self, "覆盖自动存档", "开始新游戏会覆盖现有自动存档。要继续吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes

    def return_to_title(self):
        self.stop_session_media()
        self.pages.setCurrentIndex(0)

    def stop_session_media(self):
        self.set_mode(None)
        self.timer.stop()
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
        if not self.autosave or self.engine.phase not in SAVEABLE_PHASES:
            return
        try:
            save_game(self.engine, self.game, AUTO_SLOT)
        except (OSError, ValueError, KeyError) as error:
            self.statusBar().showMessage(f"自动存档失败：{error}", 5000)

    def advance(self):
        if self.engine is None or self.engine.phase != "waiting_advance":
            return
        self.set_mode(None)
        clusters = grapheme_ends(self.current_text)
        if self.revealed < len(clusters):
            self.revealed = len(clusters)
            self.timer.stop()
            self.text.setText(self.current_text)
            return
        self.advance_page()

    def advance_page(self):
        # The available space can change after a page has already been shown.
        capacity = len(grapheme_ends(self.current_text))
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
            self.mode_timer.start(min(6500, 1200 + 65 * len(self.current_text)))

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
        current_item_id = self.engine.presentation["line_item_id"]
        visible_end = self.engine.page_start_offset + len(self.text.text())
        paragraphs = []
        for entry in self.engine.history:
            item = self.engine.history_item(entry)
            entry_text = item["text"]
            if (
                current_item_id is not None and entry.get("item_id") == current_item_id
                and entry["node_id"] == self.engine.node_id
            ):
                entry_text = entry_text[:visible_end]
            if not entry_text:
                continue
            speaker = self.characters.get(item.get("character_id"))
            if "choice_id" in entry:
                speaker = "已选"
            paragraphs.append(f"{speaker}：{entry_text}" if speaker else entry_text)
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
            self.text.setText(self.current_text)
        else:
            self.text.setText(self.current_text[:boundaries[self.revealed - 1]])

    def refresh(self, reveal_immediately: bool = False):
        if self.engine is None:
            return
        self.play_commands()
        self.stage.presentation = self.engine.presentation
        self.stage.update()
        while self.choice_layout.count():
            item = self.choice_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        phase = self.engine.phase
        self.timer.stop()
        self.mode_timer.stop()
        if phase != "waiting_advance":
            self.set_mode(None)
        for button in self.mode_buttons.values():
            button.setEnabled(phase == "waiting_advance")
        self.advance_button.setEnabled(phase == "waiting_advance")
        self.save_button.setEnabled(phase in SAVEABLE_PHASES)
        if phase == "waiting_advance":
            item = self.engine.nodes[self.engine.node_id]["items"][self.engine.item_index]
            self.speaker.setText(self.characters.get(item.get("character_id"), ""))
            self.current_text = self.engine.current_page(max_chars=self.dialogue_page_capacity())
            if reveal_immediately:
                self.revealed = len(grapheme_ends(self.current_text))
                self.text.setText(self.current_text)
            else:
                self.revealed = 0
                self.text.clear()
                self.timer.start()
        else:
            self.speaker.clear()
            if self.engine.error:
                self.text.setText("没有可进入的后继")
            elif phase == "stalled" and not self.engine.nodes[self.engine.node_id].get("choices"):
                self.text.setText("已到达当前分支终点（该节点未设为结局，可返回标题）")
            else:
                self.text.setText("")
        if phase in {"waiting_choice", "stalled"}:
            choices = self.engine.nodes[self.engine.node_id].get("choices", [])
            for choice in choices:
                button = ThemedButton(choice["text"], self.game, self.root, "choice")
                button.clicked.connect(
                    lambda checked=False, selected=choice["id"]: self.choose(selected)
                )
                self.choice_layout.addWidget(button)
            self.choice_area.setVisible(bool(choices))
        else:
            self.choice_area.hide()
        if phase == "finished":
            self.text.setText("故事结束，可返回标题")
        self.schedule_advance()

    def _asset_label(self, asset_id: str | None) -> str:
        if asset_id and asset_id in self.assets:
            return self.assets[asset_id]["path"]
        return asset_id or "未知素材"

    def play_commands(self):
        for command in self.engine.take_commands():
            kind = command["type"]
            if kind == "play_bgm":
                self.current_bgm_asset_id = command["asset_id"]
                self.bgm.setSource(self.asset_url(command["asset_id"]))
                self.bgm.setLoops(
                    QMediaPlayer.Loops.Infinite if command["loop"] else QMediaPlayer.Loops.Once
                )
                self.bgm.audioOutput().setVolume(command["volume_pct"] / 100)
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
                    self.voice.setSource(self.asset_url(command["asset_id"]))
                    self.voice.play()
            elif kind == "stop_voice":
                if self.voice is not None:
                    self.voice.stop()
            elif kind == "play_sfx":
                asset_id = command["asset_id"]
                effect = QMediaPlayer(self)
                output = QAudioOutput(effect)
                output.setVolume(command["volume_pct"] / 100)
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
        self.set_mode(None)
        menu = QMenu(self)
        for info in list_save_slots(self.game):
            slot = info["slot"]
            menu.addAction(
                self._slot_label(info),
                lambda checked=False, selected=slot: self.save_slot(selected),
            )
        menu.exec(self.save_button.mapToGlobal(self.save_button.rect().bottomLeft()))

    def show_load_menu(self):
        self.set_mode(None)
        menu = QMenu(self)
        for info in list_save_slots(self.game, include_auto=self.autosave):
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
        try:
            save_game(self.engine, self.game, slot)
        except (OSError, ValueError, KeyError) as error:
            QMessageBox.warning(self, "无法保存", str(error))

    def load_slot(self, slot: SaveSlot):
        replacement = load_game(self.game, slot)
        self.stop_session_media()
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
