"""LetsGal-style inline script composer, live item property inspector, and batch script dialog."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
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
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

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

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("studioCard", True)
        self._item: dict[str, Any] | None = None
        self._characters: list[dict[str, Any]] = []
        self._assets: dict[str, dict[str, Any]] = {}
        self._loading = False
        self.last_change_key: str | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 6, 8, 6)
        outer.setSpacing(6)

        header_row = QHBoxLayout()
        self.title_label = QLabel("选中条目属性")
        header_row.addWidget(self.title_label, 1)
        self.title_label.setProperty("sectionTitle", True)
        outer.addLayout(header_row)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack)

        # Page 0: empty placeholder
        empty = QLabel("选择上方播放顺序中的任意条目，即可在此实时微调属性。")
        empty.setWordWrap(True)
        empty.setStyleSheet("color: #8BA3BF; font-size: 12px;")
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
        text_layout.addLayout(top_row)

        self.text_edit = QTextEdit()
        self.text_edit.setMaximumHeight(82)
        self.text_edit.setPlaceholderText("直接编辑对白或旁白内容，预览画面将实时同步…")
        self.text_edit.textChanged.connect(self._on_text_changed)
        text_layout.addWidget(self.text_edit)
        self.stack.addWidget(text_page)

        # Page 2: show_sprite live placement & slot editor
        sprite_page = QWidget()
        sprite_layout = QVBoxLayout(sprite_page)
        sprite_layout.setContentsMargins(0, 0, 0, 0)
        sprite_layout.setSpacing(6)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("槽位"))
        self.slot_combo = QComboBox()
        for slot in ("left", "center", "right"):
            self.slot_combo.addItem(slot, slot)
        self.slot_combo.currentIndexChanged.connect(self._on_sprite_changed)
        row1.addWidget(self.slot_combo)
        self.sprite_asset_label = QLabel("")
        self.sprite_asset_label.setStyleSheet("color: #9EC5E6;")
        row1.addWidget(self.sprite_asset_label, 1)
        switch_btn = QPushButton("切换立绘")
        switch_btn.clicked.connect(self.sprite_switch_requested.emit)
        row1.addWidget(switch_btn)
        sprite_layout.addLayout(row1)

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

        # Page 3: generic media / stage item summary + edit button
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

    def focus_text_editor(self) -> None:
        if self.stack.currentIndex() == 1:
            self.text_edit.setFocus()

    def load_item(
        self,
        item: dict[str, Any] | None,
        characters: list[dict[str, Any]],
        assets: list[dict[str, Any]],
    ) -> None:
        self._loading = True
        try:
            self._item = item
            self._characters = characters
            self._assets = {a["id"]: a for a in assets}
            self.last_change_key = None
            if item is None:
                self.title_label.setText("选中条目属性")
                self.stack.setCurrentIndex(0)
                return

            kind = item["type"]
            if kind in {"dialogue", "narration"}:
                self.title_label.setText("对白 / 旁白属性（实时编辑）")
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
                if self.text_edit.toPlainText() != item.get("text", ""):
                    self.text_edit.setPlainText(item.get("text", ""))
                self.stack.setCurrentIndex(1)
            elif kind == "show_sprite":
                self.title_label.setText("立绘演出属性（支持舞台拖拽/滚轮同步）")
                slot = item.get("slot", "center")
                slot_idx = self.slot_combo.findData(slot)
                self.slot_combo.setCurrentIndex(max(0, slot_idx))
                asset_name = self._assets.get(item.get("asset_id", ""), {}).get("name", "未找到素材")
                self.sprite_asset_label.setText(f"立绘：{asset_name}")
                defaults = {"left": (480, 1), "center": (960, 2), "right": (1440, 3)}
                dx, dz = defaults.get(slot, (960, 2))
                placement = item.get("placement") or {}
                self.x_spin.setValue(int(placement.get("x", dx)))
                self.y_spin.setValue(int(placement.get("y", 1040)))
                self.scale_spin.setValue(int(placement.get("scale_pct", 100)))
                self.z_spin.setValue(int(placement.get("z", dz)))
                self.stack.setCurrentIndex(2)
            else:
                self.title_label.setText(f"演出条目属性 · {kind}")
                asset_id = item.get("asset_id")
                if asset_id:
                    name = self._assets.get(asset_id, {}).get("name", asset_id[:8])
                    self.generic_summary.setText(f"类型：{kind} · 当前素材：{name}")
                elif kind == "hide_sprite":
                    self.generic_summary.setText(f"隐藏立绘槽位：{item.get('slot', '')}")
                else:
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
            self.voice_btn.setText("关联语音")
        else:
            self._item["type"] = "dialogue"
            self._item["character_id"] = char_id
            self.voice_btn.setEnabled(True)
        self.last_change_key = None
        self.item_modified.emit(self._item["id"])

    def _on_text_changed(self) -> None:
        if self._loading or self._item is None:
            return
        if self._item["type"] not in {"dialogue", "narration"}:
            return
        new_text = self.text_edit.toPlainText()
        if self._item.get("text") != new_text:
            self._item["text"] = new_text
            self.last_change_key = f"text:{self._item['id']}"
            self.item_modified.emit(self._item["id"])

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
        hint.setStyleSheet("color: #9EC5E6; font-size: 12px;")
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
        self.summary_label.setStyleSheet("color: #8BA3BF;")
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
