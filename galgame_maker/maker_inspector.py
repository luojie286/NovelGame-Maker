"""LetsGal-style inline script composer, rich live item property inspector, and batch script dialog."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .project import resolve_asset_path
from .script_composer import ParsedScriptLine, parse_quick_script


class QuickComposerBar(QFrame):
    """LetsGal-inspired 'writing is creating' bar for instant dialogue & stage actions."""

    quick_line_submitted = Signal(object, str)  # (character_id | None, text)
    quick_action_requested = Signal(str)        # "set_background" | "show_sprite" | "hide_sprite" | "play_bgm" | "play_sfx" | "batch_script"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("studioCard", True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)

        header = QLabel("快速写作（回车直接追加对白 / 旁白）")
        header.setProperty("sectionTitle", True)
        layout.addWidget(header)

        input_row = QHBoxLayout()
        input_row.setSpacing(6)
        self.speaker_combo = QComboBox()
        self.speaker_combo.setMinimumWidth(104)
        self.speaker_combo.addItem("旁白", None)
        input_row.addWidget(self.speaker_combo)

        self.line_input = QLineEdit()
        self.line_input.setPlaceholderText("输入对白或旁白，按回车立即写入并刷新预览…")
        self.line_input.returnPressed.connect(self._submit)
        input_row.addWidget(self.line_input, 1)

        send_btn = QPushButton("写入")
        send_btn.setProperty("accent", True)
        send_btn.clicked.connect(self._submit)
        input_row.addWidget(send_btn)
        layout.addLayout(input_row)

        pills_row = QHBoxLayout()
        pills_row.setSpacing(5)
        for label, action_id in (
            ("+ 背景", "set_background"),
            ("+ 立绘", "show_sprite"),
            ("- 隐立绘", "hide_sprite"),
            ("+ BGM", "play_bgm"),
            ("+ 音效", "play_sfx"),
            ("批量剧本", "batch_script"),
        ):
            btn = QPushButton(label)
            btn.setProperty("pill", True)
            btn.clicked.connect(lambda _=False, aid=action_id: self.quick_action_requested.emit(aid))
            pills_row.addWidget(btn)
        pills_row.addStretch()
        layout.addLayout(pills_row)

    def refresh_characters(self, characters: list[dict[str, Any]]) -> None:
        current_id = self.speaker_combo.currentData()
        self.speaker_combo.blockSignals(True)
        self.speaker_combo.clear()
        self.speaker_combo.addItem("旁白", None)
        selected_idx = 0
        for idx, char in enumerate(characters, start=1):
            self.speaker_combo.addItem(char["name"], char["id"])
            if char["id"] == current_id:
                selected_idx = idx
        self.speaker_combo.setCurrentIndex(selected_idx)
        self.speaker_combo.blockSignals(False)

    def _submit(self) -> None:
        text = self.line_input.text().strip()
        if not text:
            return
        char_id = self.speaker_combo.currentData()
        self.line_input.clear()
        self.quick_line_submitted.emit(char_id, text)


class ItemPropertyInspector(QFrame):
    """Context-sensitive inline property inspector for the currently selected playback item."""

    item_modified = Signal(str)          # item_id
    voice_action_requested = Signal()
    sprite_switch_requested = Signal()
    edit_dialog_requested = Signal()
    replay_requested = Signal()
    background_pick_requested = Signal()
    background_clear_requested = Signal()
    audio_pick_requested = Signal()
    audio_preview_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("studioCard", True)
        self._item: dict[str, Any] | None = None
        self._characters: list[dict[str, Any]] = []
        self._assets: dict[str, dict[str, Any]] = {}
        self._root: Path | None = None
        self._loading = False
        self.last_change_key: str | None = None
        self._thumb_cache: dict[tuple[str, str, int, int], QPixmap] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(8)

        header_row = QHBoxLayout()
        self.title_label = QLabel("检查器")
        self.title_label.setProperty("sectionTitle", True)
        header_row.addWidget(self.title_label, 1)
        self.replay_btn = QPushButton("▷ 重播")
        self.replay_btn.setProperty("pill", True)
        self.replay_btn.setEnabled(False)
        self.replay_btn.clicked.connect(self.replay_requested.emit)
        header_row.addWidget(self.replay_btn)
        outer.addLayout(header_row)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack)

        # Page 0: empty placeholder
        empty = QLabel("选中中间剧本中的任意块，即可在此实时调整参数。")
        empty.setWordWrap(True)
        empty.setProperty("muted", True)
        self.stack.addWidget(empty)

        # Page 1: dialogue / narration inline editor
        text_page = QWidget()
        text_layout = QVBoxLayout(text_page)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(6)
        top_row = QHBoxLayout()
        top_row.addWidget(QLabel("发言者"))
        self.speaker_combo = QComboBox()
        self.speaker_combo.currentIndexChanged.connect(self._on_speaker_changed)
        top_row.addWidget(self.speaker_combo, 1)
        self.voice_btn = QPushButton("关联语音")
        self.voice_btn.clicked.connect(self.voice_action_requested.emit)
        top_row.addWidget(self.voice_btn)
        self.voice_preview_btn = QPushButton("▷ 试听")
        self.voice_preview_btn.setProperty("pill", True)
        self.voice_preview_btn.setEnabled(False)
        self.voice_preview_btn.clicked.connect(self.audio_preview_requested.emit)
        top_row.addWidget(self.voice_preview_btn)
        text_layout.addLayout(top_row)

        self.text_edit = QTextEdit()
        self.text_edit.setMaximumHeight(92)
        self.text_edit.setPlaceholderText("直接编辑对白或旁白内容，预览画面将实时同步…")
        self.text_edit.textChanged.connect(self._on_text_changed)
        text_layout.addWidget(self.text_edit)

        self.text_stats_label = QLabel("0 字 · 约 1 页")
        self.text_stats_label.setProperty("muted", True)
        text_layout.addWidget(self.text_stats_label)
        self.stack.addWidget(text_page)

        # Page 2: show_sprite live placement & slot editor
        sprite_page = QWidget()
        sprite_layout = QVBoxLayout(sprite_page)
        sprite_layout.setContentsMargins(0, 0, 0, 0)
        sprite_layout.setSpacing(6)

        row1 = QHBoxLayout()
        self.sprite_thumb_label = QLabel()
        self.sprite_thumb_label.setFixedSize(48, 48)
        self.sprite_thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row1.addWidget(self.sprite_thumb_label)

        info_col = QVBoxLayout()
        slot_line = QHBoxLayout()
        slot_line.addWidget(QLabel("槽位"))
        self.slot_combo = QComboBox()
        for slot in ("left", "center", "right"):
            self.slot_combo.addItem(slot, slot)
        self.slot_combo.currentIndexChanged.connect(self._on_sprite_changed)
        slot_line.addWidget(self.slot_combo)
        switch_btn = QPushButton("切换立绘")
        switch_btn.clicked.connect(self.sprite_switch_requested.emit)
        slot_line.addWidget(switch_btn)
        info_col.addLayout(slot_line)
        self.sprite_asset_label = QLabel("")
        self.sprite_asset_label.setProperty("muted", True)
        info_col.addWidget(self.sprite_asset_label)
        row1.addLayout(info_col, 1)
        sprite_layout.addLayout(row1)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(4)
        for label, slot_val, px, pz in (
            ("左位", "left", 480, 1),
            ("中位", "center", 960, 2),
            ("右位", "right", 1440, 3),
        ):
            btn = QPushButton(label)
            btn.setProperty("pill", True)
            btn.clicked.connect(
                lambda _=False, s=slot_val, x=px, z=pz: self._apply_sprite_preset(s, x, z)
            )
            preset_row.addWidget(btn)
        reset_btn = QPushButton("重置")
        reset_btn.setProperty("pill", True)
        reset_btn.clicked.connect(self._reset_sprite_preset)
        preset_row.addWidget(reset_btn)
        preset_row.addStretch()
        sprite_layout.addLayout(preset_row)

        row2 = QHBoxLayout()
        row2.setSpacing(6)
        self.x_spin = QSpinBox()
        self.x_spin.setRange(-200, 2120)
        self.x_spin.setPrefix("X ")
        self.x_spin.valueChanged.connect(self._on_sprite_changed)
        self.y_spin = QSpinBox()
        self.y_spin.setRange(200, 1500)
        self.y_spin.setPrefix("Y ")
        self.y_spin.valueChanged.connect(self._on_sprite_changed)
        self.scale_spin = QSpinBox()
        self.scale_spin.setRange(20, 300)
        self.scale_spin.setSuffix("%")
        self.scale_spin.setPrefix("缩放 ")
        self.scale_spin.valueChanged.connect(self._on_sprite_changed)
        self.z_spin = QSpinBox()
        self.z_spin.setRange(0, 20)
        self.z_spin.setPrefix("层级 ")
        self.z_spin.valueChanged.connect(self._on_sprite_changed)
        for widget in (self.x_spin, self.y_spin, self.scale_spin, self.z_spin):
            row2.addWidget(widget)
        sprite_layout.addLayout(row2)
        self.stack.addWidget(sprite_page)

        # Page 3: generic fallback summary + edit button
        generic_page = QWidget()
        generic_layout = QHBoxLayout(generic_page)
        generic_layout.setContentsMargins(0, 0, 0, 0)
        self.generic_summary = QLabel("")
        self.generic_summary.setWordWrap(True)
        generic_layout.addWidget(self.generic_summary, 1)
        edit_btn = QPushButton("修改素材/参数")
        edit_btn.clicked.connect(self.edit_dialog_requested.emit)
        generic_layout.addWidget(edit_btn)
        self.stack.addWidget(generic_page)

        # Page 4: set_background rich inspector
        bg_page = QWidget()
        bg_layout = QVBoxLayout(bg_page)
        bg_layout.setContentsMargins(0, 0, 0, 0)
        bg_layout.setSpacing(6)
        bg_top = QHBoxLayout()
        self.bg_thumb_label = QLabel("无背景")
        self.bg_thumb_label.setFixedSize(144, 81)
        self.bg_thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.bg_thumb_label.setStyleSheet("border: 1px solid #374155; border-radius: 6px;")
        bg_top.addWidget(self.bg_thumb_label)
        bg_right = QVBoxLayout()
        self.bg_asset_label = QLabel("")
        self.bg_asset_label.setWordWrap(True)
        bg_right.addWidget(self.bg_asset_label)
        bg_btns = QHBoxLayout()
        bg_pick = QPushButton("更换背景")
        bg_pick.clicked.connect(self.background_pick_requested.emit)
        bg_btns.addWidget(bg_pick)
        bg_clear = QPushButton("清除背景")
        bg_clear.clicked.connect(self.background_clear_requested.emit)
        bg_btns.addWidget(bg_clear)
        bg_right.addLayout(bg_btns)
        bg_right.addStretch()
        bg_top.addLayout(bg_right, 1)
        bg_layout.addLayout(bg_top)
        self.stack.addWidget(bg_page)

        # Page 5: play_bgm / play_sfx live volume & loop inspector
        audio_page = QWidget()
        audio_layout = QVBoxLayout(audio_page)
        audio_layout.setContentsMargins(0, 0, 0, 0)
        audio_layout.setSpacing(8)
        audio_top = QHBoxLayout()
        self.audio_asset_label = QLabel("")
        self.audio_asset_label.setWordWrap(True)
        audio_top.addWidget(self.audio_asset_label, 1)
        audio_pick = QPushButton("更换音频")
        audio_pick.clicked.connect(self.audio_pick_requested.emit)
        audio_top.addWidget(audio_pick)
        audio_play = QPushButton("▷ 试听")
        audio_play.setProperty("pill", True)
        audio_play.clicked.connect(self.audio_preview_requested.emit)
        audio_top.addWidget(audio_play)
        audio_layout.addLayout(audio_top)

        vol_row = QHBoxLayout()
        vol_row.addWidget(QLabel("音量"))
        self.audio_volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.audio_volume_slider.setRange(0, 100)
        self.audio_volume_slider.valueChanged.connect(self._on_audio_slider_changed)
        vol_row.addWidget(self.audio_volume_slider, 1)
        self.audio_volume_spin = QSpinBox()
        self.audio_volume_spin.setRange(0, 100)
        self.audio_volume_spin.setSuffix("%")
        self.audio_volume_spin.valueChanged.connect(self._on_audio_spin_changed)
        vol_row.addWidget(self.audio_volume_spin)
        audio_layout.addLayout(vol_row)

        self.audio_loop_check = QCheckBox("循环播放")
        self.audio_loop_check.toggled.connect(self._on_audio_loop_changed)
        audio_layout.addWidget(self.audio_loop_check)
        self.stack.addWidget(audio_page)

        # Page 6: hide_sprite slot inspector
        hide_page = QWidget()
        hide_layout = QHBoxLayout(hide_page)
        hide_layout.setContentsMargins(0, 0, 0, 0)
        hide_layout.addWidget(QLabel("隐藏立绘槽位"))
        self.hide_slot_combo = QComboBox()
        for slot in ("left", "center", "right"):
            self.hide_slot_combo.addItem(slot, slot)
        self.hide_slot_combo.currentIndexChanged.connect(self._on_hide_slot_changed)
        hide_layout.addWidget(self.hide_slot_combo, 1)
        self.stack.addWidget(hide_page)

    def focus_text_editor(self) -> None:
        if self.stack.currentIndex() == 1:
            self.text_edit.setFocus()

    def clear_cache(self) -> None:
        self._thumb_cache.clear()

    def _load_thumb_pixmap(self, asset_id: str | None, width: int, height: int) -> QPixmap:
        if not asset_id or self._root is None:
            return QPixmap()
        asset = self._assets.get(asset_id)
        if not asset:
            return QPixmap()
        cache_key = (asset_id, str(asset.get("sha256", "")), width, height)
        if cache_key in self._thumb_cache:
            return self._thumb_cache[cache_key]
        try:
            path = resolve_asset_path(self._root, asset["path"])
            pix = QPixmap(str(path))
            if pix.isNull():
                result = QPixmap()
            else:
                result = pix.scaled(
                    width,
                    height,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
        except (OSError, ValueError):
            result = QPixmap()
        self._thumb_cache[cache_key] = result
        return result

    def _update_text_stats(self, text: str) -> None:
        chars = len(text)
        pages = max(1, (chars + 79) // 80) if chars else 1
        self.text_stats_label.setText(f"{chars} 字 · 约 {pages} 页")

    def load_item(
        self,
        item: dict[str, Any] | None,
        characters: list[dict[str, Any]],
        assets: list[dict[str, Any]],
        *,
        root: Path | None = None,
    ) -> None:
        self._loading = True
        try:
            self._item = item
            self._characters = characters
            self._assets = {a["id"]: a for a in assets}
            if root is not None:
                self._root = root
            self.last_change_key = None
            self.replay_btn.setEnabled(item is not None)
            if item is None:
                self.title_label.setText("检查器")
                self.stack.setCurrentIndex(0)
                return

            kind = item["type"]
            if kind in {"dialogue", "narration"}:
                self.title_label.setText("对白 / 旁白（实时编辑）")
                self.speaker_combo.clear()
                self.speaker_combo.addItem("旁白", None)
                target_idx = 0
                current_char = item.get("character_id") if kind == "dialogue" else None
                for idx, char in enumerate(characters, start=1):
                    self.speaker_combo.addItem(char["name"], char["id"])
                    if char["id"] == current_char:
                        target_idx = idx
                self.speaker_combo.setCurrentIndex(target_idx)
                voice_id = item.get("voice_asset_id")
                voice_name = self._assets.get(voice_id, {}).get("name") if voice_id else None
                self.voice_btn.setText(f"语音：{voice_name}" if voice_name else "关联语音")
                self.voice_btn.setEnabled(kind == "dialogue")
                self.voice_preview_btn.setEnabled(kind == "dialogue" and bool(voice_id))
                text = item.get("text", "")
                if self.text_edit.toPlainText() != text:
                    self.text_edit.setPlainText(text)
                self._update_text_stats(text)
                self.stack.setCurrentIndex(1)
            elif kind == "show_sprite":
                self.title_label.setText("立绘演出（舞台拖拽同步）")
                slot = item.get("slot", "center")
                slot_idx = self.slot_combo.findData(slot)
                self.slot_combo.setCurrentIndex(max(0, slot_idx))
                asset_id = item.get("asset_id", "")
                asset_name = self._assets.get(asset_id, {}).get("name", "未找到素材")
                self.sprite_asset_label.setText(f"立绘：{asset_name}")
                pix = self._load_thumb_pixmap(asset_id, 46, 46)
                if not pix.isNull():
                    self.sprite_thumb_label.setPixmap(pix)
                else:
                    self.sprite_thumb_label.clear()
                    self.sprite_thumb_label.setText("立绘")
                defaults = {"left": (480, 1), "center": (960, 2), "right": (1440, 3)}
                dx, dz = defaults.get(slot, (960, 2))
                placement = item.get("placement") or {}
                self.x_spin.setValue(int(placement.get("x", dx)))
                self.y_spin.setValue(int(placement.get("y", 1040)))
                self.scale_spin.setValue(int(placement.get("scale_pct", 100)))
                self.z_spin.setValue(int(placement.get("z", dz)))
                self.stack.setCurrentIndex(2)
            elif kind == "set_background":
                self.title_label.setText("场景背景")
                aid = item.get("asset_id")
                name = self._assets.get(aid, {}).get("name", "未找到素材") if aid else "清除背景"
                self.bg_asset_label.setText(f"当前场景：{name}")
                pix = self._load_thumb_pixmap(aid, 142, 79)
                if not pix.isNull():
                    self.bg_thumb_label.setPixmap(pix)
                else:
                    self.bg_thumb_label.clear()
                    self.bg_thumb_label.setText("清除背景" if not aid else "场景")
                self.stack.setCurrentIndex(4)
            elif kind in {"play_bgm", "play_sfx"}:
                self.title_label.setText("背景音乐" if kind == "play_bgm" else "音效")
                aid = item.get("asset_id")
                name = self._assets.get(aid, {}).get("name", "未找到素材") if aid else "未选择"
                self.audio_asset_label.setText(f"当前音频：{name}")
                vol = int(item.get("volume_pct", 100))
                self.audio_volume_slider.setValue(vol)
                self.audio_volume_spin.setValue(vol)
                self.audio_loop_check.setVisible(kind == "play_bgm")
                if kind == "play_bgm":
                    self.audio_loop_check.setChecked(bool(item.get("loop", True)))
                self.stack.setCurrentIndex(5)
            elif kind == "hide_sprite":
                self.title_label.setText("隐藏立绘")
                idx = self.hide_slot_combo.findData(item.get("slot", "center"))
                self.hide_slot_combo.setCurrentIndex(max(0, idx))
                self.stack.setCurrentIndex(6)
            else:
                self.title_label.setText(f"演出条目 · {kind}")
                self.generic_summary.setText(f"演出指令：{kind}")
                self.stack.setCurrentIndex(3)
        finally:
            self._loading = False

    def _on_speaker_changed(self) -> None:
        if self._loading or self._item is None:
            return
        if self._item["type"] not in {"dialogue", "narration"}:
            return
        char_id = self.speaker_combo.currentData()
        if char_id is None:
            self._item["type"] = "narration"
            self._item.pop("character_id", None)
            self._item.pop("voice_asset_id", None)
            self.voice_btn.setEnabled(False)
            self.voice_preview_btn.setEnabled(False)
            self.voice_btn.setText("关联语音")
        else:
            self._item["type"] = "dialogue"
            self._item["character_id"] = char_id
            self.voice_btn.setEnabled(True)
            self.voice_preview_btn.setEnabled(bool(self._item.get("voice_asset_id")))
        self.last_change_key = None
        self.item_modified.emit(self._item["id"])

    def _on_text_changed(self) -> None:
        if self._loading or self._item is None:
            return
        if self._item["type"] not in {"dialogue", "narration"}:
            return
        new_text = self.text_edit.toPlainText()
        self._update_text_stats(new_text)
        if self._item.get("text") != new_text:
            self._item["text"] = new_text
            self.last_change_key = f"text:{self._item['id']}"
            self.item_modified.emit(self._item["id"])

    def _apply_sprite_preset(self, slot: str, x: int, z: int) -> None:
        if self._item is None or self._item["type"] != "show_sprite":
            return
        self._loading = True
        try:
            idx = self.slot_combo.findData(slot)
            if idx >= 0:
                self.slot_combo.setCurrentIndex(idx)
            self.x_spin.setValue(x)
            self.y_spin.setValue(1040)
            self.z_spin.setValue(z)
        finally:
            self._loading = False
        self._on_sprite_changed()

    def _reset_sprite_preset(self) -> None:
        if self._item is None or self._item["type"] != "show_sprite":
            return
        slot = self.slot_combo.currentData() or "center"
        defaults = {"left": (480, 1), "center": (960, 2), "right": (1440, 3)}
        dx, dz = defaults.get(slot, (960, 2))
        self._loading = True
        try:
            self.x_spin.setValue(dx)
            self.y_spin.setValue(1040)
            self.scale_spin.setValue(100)
            self.z_spin.setValue(dz)
        finally:
            self._loading = False
        self._on_sprite_changed()

    def _on_sprite_changed(self) -> None:
        if self._loading or self._item is None or self._item["type"] != "show_sprite":
            return
        self._item["slot"] = self.slot_combo.currentData() or "center"
        self._item["placement"] = {
            "x": self.x_spin.value(),
            "y": self.y_spin.value(),
            "scale_pct": self.scale_spin.value(),
            "z": self.z_spin.value(),
        }
        self.last_change_key = f"sprite:{self._item['id']}"
        self.item_modified.emit(self._item["id"])

    def _on_audio_slider_changed(self, value: int) -> None:
        if self._loading or self._item is None or self._item["type"] not in {"play_bgm", "play_sfx"}:
            return
        self._loading = True
        try:
            self.audio_volume_spin.setValue(value)
        finally:
            self._loading = False
        self._item["volume_pct"] = int(value)
        self.last_change_key = f"audio:{self._item['id']}:volume_pct"
        self.item_modified.emit(self._item["id"])

    def _on_audio_spin_changed(self, value: int) -> None:
        if self._loading or self._item is None or self._item["type"] not in {"play_bgm", "play_sfx"}:
            return
        self._loading = True
        try:
            self.audio_volume_slider.setValue(value)
        finally:
            self._loading = False
        self._item["volume_pct"] = int(value)
        self.last_change_key = f"audio:{self._item['id']}:volume_pct"
        self.item_modified.emit(self._item["id"])

    def _on_audio_loop_changed(self, checked: bool) -> None:
        if self._loading or self._item is None or self._item["type"] != "play_bgm":
            return
        self._item["loop"] = bool(checked)
        self.last_change_key = None
        self.item_modified.emit(self._item["id"])

    def _on_hide_slot_changed(self) -> None:
        if self._loading or self._item is None or self._item["type"] != "hide_sprite":
            return
        self._item["slot"] = self.hide_slot_combo.currentData() or "center"
        self.last_change_key = None
        self.item_modified.emit(self._item["id"])


class BatchScriptDialog(QDialog):
    """LetsGal-style multi-line script drafting modal with live parse summary."""

    def __init__(self, characters: list[dict[str, Any]], parent=None):
        super().__init__(parent)
        self.characters = characters
        self.setWindowTitle("批量剧本写作 · 写作即创作")
        self.resize(640, 440)

        layout = QVBoxLayout(self)
        hint = QLabel(
            "直接按剧本格式书写，每行自动转为对白或旁白：\n"
            "· 角色名：对白内容（自动匹配已有角色，未定义角色可自动新建）\n"
            "· ：旁白内容 或 直接输入无冒号文本（转为旁白）\n"
            "· 以 # 或 // 开头的注释行和空行将被忽略"
        )
        hint.setWordWrap(True)
        hint.setProperty("muted", True)
        layout.addWidget(hint)

        self.editor = QTextEdit()
        self.editor.setPlaceholderText(
            "示例：\n"
            "：黄昏的微风吹过教室窗帘。\n"
            "林晓：今天放学后一起去天台看星星吧？\n"
            "苏晚晴：好啊，我把望远镜也带上。"
        )
        self.editor.textChanged.connect(self._update_summary)
        layout.addWidget(self.editor, 1)

        opts = QHBoxLayout()
        self.auto_create_check = QCheckBox("自动新建未定义的角色")
        self.auto_create_check.setChecked(True)
        opts.addWidget(self.auto_create_check)
        self.insert_after_check = QCheckBox("插入到当前选中条目之后（默认追加到末尾）")
        opts.addWidget(self.insert_after_check)
        opts.addStretch()
        layout.addLayout(opts)

        self.summary_label = QLabel("已解析 0 条演出内容")
        self.summary_label.setProperty("muted", True)
        layout.addWidget(self.summary_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def parsed_lines(self) -> list[ParsedScriptLine]:
        return parse_quick_script(self.editor.toPlainText(), self.characters)

    def _update_summary(self) -> None:
        lines = self.parsed_lines()
        missing = sorted(
            {
                line.speaker_name
                for line in lines
                if line.kind == "dialogue" and line.speaker_name and line.character_id is None
            }
        )
        if missing:
            self.summary_label.setText(
                f"已解析 {len(lines)} 条（将新建 {len(missing)} 个角色：{', '.join(missing[:5])}）"
            )
        else:
            self.summary_label.setText(f"已解析 {len(lines)} 条对白/旁白")
