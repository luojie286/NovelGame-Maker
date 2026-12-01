"""LetsGal-style inline script composer, rich live item property inspector, and batch script dialog."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .effects import (
    CURTAIN_ACTION_LABELS,
    CURTAIN_ACTIONS,
    CURTAIN_MODE_LABELS,
    CURTAIN_MODES,
    FILTER_PRESET_LABELS,
    FILTER_PRESETS,
    HEX_COLOR_PATTERN,
    PARTICLE_PRESET_LABELS,
    PARTICLE_PRESETS,
    WAIT_PRESET_DURATIONS,
    normalize_camera,
    normalize_curtain,
    normalize_filter,
    normalize_particle,
    normalize_reset_camera,
    normalize_wait,
)
from .project import resolve_asset_path
from .rich_text import strip_rich_tags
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

        effects_row = QHBoxLayout()
        effects_row.setSpacing(5)
        for label, action_id in (
            ("+ 幕布", "curtain"),
            ("+ 镜头", "camera"),
            ("⟲ 复位镜头", "reset_camera"),
            ("+ 粒子", "particle"),
            ("+ 滤镜", "filter"),
            ("+ 等待", "wait"),
        ):
            btn = QPushButton(label)
            btn.setProperty("pill", True)
            btn.clicked.connect(lambda _=False, aid=action_id: self.quick_action_requested.emit(aid))
            effects_row.addWidget(btn)
        effects_row.addStretch()
        layout.addLayout(effects_row)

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
        self._variables: list[dict[str, Any]] = []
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

        rt_row = QHBoxLayout()
        rt_row.setSpacing(4)
        self.rt_bold_btn = QPushButton("B")
        self.rt_bold_btn.setProperty("pill", True)
        self.rt_bold_btn.setToolTip("加粗 [b]...[/b]")
        self.rt_bold_btn.clicked.connect(lambda: self.wrap_selection_with_tag("[b]", "[/b]", "重点"))
        rt_row.addWidget(self.rt_bold_btn)

        self.rt_italic_btn = QPushButton("I")
        self.rt_italic_btn.setProperty("pill", True)
        self.rt_italic_btn.setToolTip("斜体 [i]...[/i]")
        self.rt_italic_btn.clicked.connect(lambda: self.wrap_selection_with_tag("[i]", "[/i]", "心声"))
        rt_row.addWidget(self.rt_italic_btn)

        self.rt_color_btn = QPushButton("颜色")
        self.rt_color_btn.setProperty("pill", True)
        self.rt_color_btn.setToolTip("插入颜色标签 [color=#HEX]...[/color]")
        self.rt_color_btn.clicked.connect(self._insert_color_tag)
        rt_row.addWidget(self.rt_color_btn)

        self.rt_ruby_btn = QPushButton("注音")
        self.rt_ruby_btn.setProperty("pill", True)
        self.rt_ruby_btn.setToolTip("插入注音 [ruby=注音]正文[/ruby]")
        self.rt_ruby_btn.clicked.connect(self._insert_ruby_tag)
        rt_row.addWidget(self.rt_ruby_btn)

        self.rt_var_combo = QComboBox()
        self.rt_var_combo.setMinimumWidth(90)
        rt_row.addWidget(self.rt_var_combo, 1)

        self.rt_var_insert_btn = QPushButton("{{变量}}")
        self.rt_var_insert_btn.setProperty("pill", True)
        self.rt_var_insert_btn.setToolTip("在光标处插入变量占位符 {{变量名}}")
        self.rt_var_insert_btn.clicked.connect(self._insert_selected_variable)
        rt_row.addWidget(self.rt_var_insert_btn)
        text_layout.addLayout(rt_row)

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

        variant_row = QHBoxLayout()
        variant_row.setSpacing(6)
        variant_row.addWidget(QLabel("神态/变体"))
        self.sprite_variant_combo = QComboBox()
        self.sprite_variant_combo.currentIndexChanged.connect(self._on_sprite_variant_changed)
        variant_row.addWidget(self.sprite_variant_combo, 1)
        sprite_layout.addLayout(variant_row)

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

        # Page 7: curtain inspector (LetsGal Studio style)
        curtain_page = QWidget()
        curtain_layout = QVBoxLayout(curtain_page)
        curtain_layout.setContentsMargins(0, 0, 0, 0)
        curtain_layout.setSpacing(6)
        mode_row, self.curtain_mode_group, self.curtain_mode_buttons = self._make_pill_toggle_group(
            [(m, CURTAIN_MODE_LABELS[m]) for m in CURTAIN_MODES],
            self._on_curtain_changed,
        )
        mode_wrap = QHBoxLayout()
        mode_wrap.addWidget(QLabel("模式"))
        mode_wrap.addLayout(mode_row, 1)
        curtain_layout.addLayout(mode_wrap)

        action_row, self.curtain_action_group, self.curtain_action_buttons = self._make_pill_toggle_group(
            [(a, CURTAIN_ACTION_LABELS[a]) for a in CURTAIN_ACTIONS],
            self._on_curtain_changed,
        )
        action_wrap = QHBoxLayout()
        action_wrap.addWidget(QLabel("动作"))
        action_wrap.addLayout(action_row, 1)
        curtain_layout.addLayout(action_wrap)

        dur_row, self.curtain_duration_slider, self.curtain_duration_spin = self._make_slider_spin(
            "时长", 0, 10000, " ms", self._on_curtain_changed
        )
        curtain_layout.addLayout(dur_row)

        color_row = QHBoxLayout()
        color_row.setSpacing(6)
        color_row.addWidget(QLabel("颜色"))
        self.curtain_color_swatch = QPushButton()
        self.curtain_color_swatch.setFixedSize(24, 24)
        self.curtain_color_swatch.clicked.connect(self._pick_curtain_color)
        color_row.addWidget(self.curtain_color_swatch)
        self.curtain_color_input = QLineEdit("#000000")
        self.curtain_color_input.setMaximumWidth(96)
        self.curtain_color_input.textChanged.connect(self._on_curtain_color_text_changed)
        color_row.addWidget(self.curtain_color_input)
        for hex_val, hex_label in (("#000000", "黑"), ("#FFFFFF", "白"), ("#7F1D1D", "深红")):
            btn = QPushButton(hex_label)
            btn.setProperty("pill", True)
            btn.clicked.connect(lambda _=False, c=hex_val: self.curtain_color_input.setText(c))
            color_row.addWidget(btn)
        color_row.addStretch()
        curtain_layout.addLayout(color_row)
        self.stack.addWidget(curtain_page)

        # Page 8: camera inspector
        camera_page = QWidget()
        camera_layout = QVBoxLayout(camera_page)
        camera_layout.setContentsMargins(0, 0, 0, 0)
        camera_layout.setSpacing(6)

        cam_row1 = QHBoxLayout()
        cam_row1.setSpacing(6)
        self.camera_zoom_spin = self._make_spin(50, 250, "%", "缩放 ", self._on_camera_changed)
        self.camera_x_spin = self._make_spin(-960, 960, "", "X ", self._on_camera_changed)
        self.camera_y_spin = self._make_spin(-540, 540, "", "Y ", self._on_camera_changed)
        self.camera_rot_spin = self._make_spin(-45, 45, "°", "旋转 ", self._on_camera_changed)
        for w in (self.camera_zoom_spin, self.camera_x_spin, self.camera_y_spin, self.camera_rot_spin):
            cam_row1.addWidget(w)
        camera_layout.addLayout(cam_row1)

        cam_row2 = QHBoxLayout()
        cam_row2.setSpacing(6)
        self.camera_shake_spin = self._make_spin(0, 40, "", "震动 ", self._on_camera_changed)
        self.camera_vignette_spin = self._make_spin(0, 100, "%", "暗角 ", self._on_camera_changed)
        self.camera_duration_spin = self._make_spin(0, 10000, "ms", "时长 ", self._on_camera_changed)
        cam_reset_btn = QPushButton("重置默认")
        cam_reset_btn.setProperty("pill", True)
        cam_reset_btn.clicked.connect(self._reset_camera_fields)
        for w in (self.camera_shake_spin, self.camera_vignette_spin, self.camera_duration_spin):
            cam_row2.addWidget(w)
        cam_row2.addWidget(cam_reset_btn)
        camera_layout.addLayout(cam_row2)
        self.stack.addWidget(camera_page)

        # Page 9: reset_camera inspector
        reset_cam_page = QWidget()
        reset_cam_layout = QVBoxLayout(reset_cam_page)
        reset_cam_layout.setContentsMargins(0, 0, 0, 0)
        rc_row, self.reset_cam_duration_slider, self.reset_cam_duration_spin = self._make_slider_spin(
            "复位过渡", 0, 10000, " ms", self._on_reset_camera_changed
        )
        reset_cam_layout.addLayout(rc_row)
        self.stack.addWidget(reset_cam_page)

        # Page 10: particle inspector
        particle_page = QWidget()
        particle_layout = QVBoxLayout(particle_page)
        particle_layout.setContentsMargins(0, 0, 0, 0)
        particle_layout.setSpacing(6)
        p_form = QFormLayout()
        p_form.setSpacing(6)
        self.particle_preset_combo = QComboBox()
        for preset in PARTICLE_PRESETS:
            self.particle_preset_combo.addItem(PARTICLE_PRESET_LABELS[preset], preset)
        self.particle_preset_combo.currentIndexChanged.connect(self._on_particle_changed)
        p_form.addRow("粒子预设", self.particle_preset_combo)
        particle_layout.addLayout(p_form)

        pd_row, self.particle_density_slider, self.particle_density_spin = self._make_slider_spin(
            "密度", 10, 100, "%", self._on_particle_changed
        )
        particle_layout.addLayout(pd_row)

        pf_row, self.particle_fade_slider, self.particle_fade_spin = self._make_slider_spin(
            "淡入淡出", 0, 5000, " ms", self._on_particle_changed
        )
        particle_layout.addLayout(pf_row)
        self.stack.addWidget(particle_page)

        # Page 11: filter inspector
        filter_page = QWidget()
        filter_layout = QVBoxLayout(filter_page)
        filter_layout.setContentsMargins(0, 0, 0, 0)
        filter_layout.setSpacing(6)
        f_form = QFormLayout()
        f_form.setSpacing(6)
        self.filter_preset_combo = QComboBox()
        for preset in FILTER_PRESETS:
            self.filter_preset_combo.addItem(FILTER_PRESET_LABELS[preset], preset)
        self.filter_preset_combo.currentIndexChanged.connect(self._on_filter_changed)
        f_form.addRow("滤镜风格", self.filter_preset_combo)
        filter_layout.addLayout(f_form)

        fi_row, self.filter_intensity_slider, self.filter_intensity_spin = self._make_slider_spin(
            "强度", 0, 100, "%", self._on_filter_changed
        )
        filter_layout.addLayout(fi_row)
        self.stack.addWidget(filter_page)

        # Page 12: wait inspector
        wait_page = QWidget()
        wait_layout = QVBoxLayout(wait_page)
        wait_layout.setContentsMargins(0, 0, 0, 0)
        wait_layout.setSpacing(6)
        w_presets = QHBoxLayout()
        w_presets.setSpacing(4)
        w_presets.addWidget(QLabel("快捷时长"))
        for ms_val in WAIT_PRESET_DURATIONS:
            btn = QPushButton(f"{ms_val}ms")
            btn.setProperty("pill", True)
            btn.clicked.connect(lambda _=False, v=ms_val: self.wait_duration_spin.setValue(v))
            w_presets.addWidget(btn)
        w_presets.addStretch()
        wait_layout.addLayout(w_presets)

        w_row, self.wait_duration_slider, self.wait_duration_spin = self._make_slider_spin(
            "等待时长", 50, 10000, " ms", self._on_wait_changed
        )
        wait_layout.addLayout(w_row)
        self.stack.addWidget(wait_page)

    def _make_spin(self, low: int, high: int, suffix: str, prefix: str, on_change) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(low, high)
        if suffix:
            spin.setSuffix(suffix)
        if prefix:
            spin.setPrefix(prefix)
        spin.valueChanged.connect(on_change)
        return spin

    def _make_slider_spin(
        self,
        label: str,
        low: int,
        high: int,
        suffix: str,
        on_change,
    ) -> tuple[QHBoxLayout, QSlider, QSpinBox]:
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(QLabel(label))
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(low, high)
        spin = QSpinBox()
        spin.setRange(low, high)
        spin.setSuffix(suffix)

        def from_slider(val: int) -> None:
            if not spin.signalsBlocked():
                spin.blockSignals(True)
                spin.setValue(val)
                spin.blockSignals(False)
            on_change()

        def from_spin(val: int) -> None:
            if not slider.signalsBlocked():
                slider.blockSignals(True)
                slider.setValue(val)
                slider.blockSignals(False)
            on_change()

        slider.valueChanged.connect(from_slider)
        spin.valueChanged.connect(from_spin)
        row.addWidget(slider, 1)
        row.addWidget(spin)
        return row, slider, spin

    def _make_pill_toggle_group(
        self,
        options: list[tuple[str, str]],
        on_select,
    ) -> tuple[QHBoxLayout, QButtonGroup, dict[str, QPushButton]]:
        row = QHBoxLayout()
        row.setSpacing(4)
        group = QButtonGroup(self)
        group.setExclusive(True)
        buttons: dict[str, QPushButton] = {}
        for key, label in options:
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setProperty("pill", True)
            group.addButton(btn)
            buttons[key] = btn
            row.addWidget(btn)
        group.buttonClicked.connect(lambda _btn: on_select())
        row.addStretch()
        return row, group, buttons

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
        chars = len(strip_rich_tags(text))
        pages = max(1, (chars + 79) // 80) if chars else 1
        self.text_stats_label.setText(f"{chars} 字 · 约 {pages} 页")

    def load_item(
        self,
        item: dict[str, Any] | None,
        characters: list[dict[str, Any]],
        assets: list[dict[str, Any]],
        *,
        root: Path | None = None,
        variables: list[dict[str, Any]] | None = None,
    ) -> None:
        self._loading = True
        try:
            self._item = item
            self._characters = characters
            self._assets = {a["id"]: a for a in assets}
            if variables is not None:
                self._variables = list(variables)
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
                self._refresh_rt_variables()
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
                self._populate_sprite_variants(asset_id)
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
            elif kind == "curtain":
                self.title_label.setText("幕布转场")
                norm = normalize_curtain(item)
                for key, btn in self.curtain_mode_buttons.items():
                    btn.setChecked(key == norm["mode"])
                for key, btn in self.curtain_action_buttons.items():
                    btn.setChecked(key == norm["action"])
                self.curtain_duration_slider.setValue(norm["duration_ms"])
                self.curtain_duration_spin.setValue(norm["duration_ms"])
                self.curtain_color_input.setText(norm["color"])
                self._sync_curtain_swatch(norm["color"])
                self.stack.setCurrentIndex(7)
            elif kind == "camera":
                self.title_label.setText("镜头运镜")
                norm = normalize_camera(item)
                self.camera_zoom_spin.setValue(norm["zoom_pct"])
                self.camera_x_spin.setValue(norm["offset_x"])
                self.camera_y_spin.setValue(norm["offset_y"])
                self.camera_rot_spin.setValue(norm["rotation_deg"])
                self.camera_shake_spin.setValue(norm["shake_intensity"])
                self.camera_vignette_spin.setValue(norm["vignette_pct"])
                self.camera_duration_spin.setValue(norm["duration_ms"])
                self.stack.setCurrentIndex(8)
            elif kind == "reset_camera":
                self.title_label.setText("复位摄像机")
                norm = normalize_reset_camera(item)
                self.reset_cam_duration_slider.setValue(norm["duration_ms"])
                self.reset_cam_duration_spin.setValue(norm["duration_ms"])
                self.stack.setCurrentIndex(9)
            elif kind == "particle":
                self.title_label.setText("粒子特效")
                norm = normalize_particle(item)
                self.particle_preset_combo.setCurrentIndex(
                    max(0, self.particle_preset_combo.findData(norm["preset"]))
                )
                self.particle_density_slider.setValue(norm["density"])
                self.particle_density_spin.setValue(norm["density"])
                self.particle_fade_slider.setValue(norm["fade_ms"])
                self.particle_fade_spin.setValue(norm["fade_ms"])
                self.stack.setCurrentIndex(10)
            elif kind == "filter":
                self.title_label.setText("画面滤镜")
                norm = normalize_filter(item)
                self.filter_preset_combo.setCurrentIndex(
                    max(0, self.filter_preset_combo.findData(norm["preset"]))
                )
                self.filter_intensity_slider.setValue(norm["intensity_pct"])
                self.filter_intensity_spin.setValue(norm["intensity_pct"])
                self.stack.setCurrentIndex(11)
            elif kind == "wait":
                self.title_label.setText("等待")
                norm = normalize_wait(item)
                self.wait_duration_slider.setValue(norm["duration_ms"])
                self.wait_duration_spin.setValue(norm["duration_ms"])
                self.stack.setCurrentIndex(12)
            else:
                self.title_label.setText(f"演出条目 · {kind}")
                self.generic_summary.setText(f"演出指令：{kind}")
                self.stack.setCurrentIndex(3)
        finally:
            self._loading = False

    def set_variables(self, variables: list[dict[str, Any]]) -> None:
        self._variables = list(variables)
        self._refresh_rt_variables()

    def _refresh_rt_variables(self) -> None:
        prev = self.rt_var_combo.currentData()
        self.rt_var_combo.blockSignals(True)
        self.rt_var_combo.clear()
        selected_idx = -1
        for idx, var in enumerate(self._variables):
            name = str(var.get("name", ""))
            if not name:
                continue
            self.rt_var_combo.addItem(f"{name} ({var.get('type', 'int')})", name)
            if name == prev:
                selected_idx = self.rt_var_combo.count() - 1
        if self.rt_var_combo.count() == 0:
            self.rt_var_combo.addItem("无变量", "")
            self.rt_var_insert_btn.setEnabled(False)
        else:
            self.rt_var_combo.setCurrentIndex(max(0, selected_idx))
            self.rt_var_insert_btn.setEnabled(True)
        self.rt_var_combo.blockSignals(False)

    def wrap_selection_with_tag(self, prefix: str, suffix: str, placeholder: str = "文本") -> None:
        """Wrap selected text in text_edit with rich tags or insert placeholder at cursor."""
        if self._item is None or self._item.get("type") not in {"dialogue", "narration"}:
            return
        cursor = self.text_edit.textCursor()
        selected = cursor.selectedText().replace("\u2029", "\n")
        body = selected if selected else placeholder
        cursor.insertText(f"{prefix}{body}{suffix}")
        self.text_edit.setTextCursor(cursor)
        self.text_edit.setFocus()

    def _insert_color_tag(self) -> None:
        chosen = QColorDialog.getColor(QColor("#D92D20"), self, "选择文字颜色")
        if chosen.isValid():
            self.wrap_selection_with_tag(f"[color={chosen.name().upper()}]", "[/color]", "彩色")

    def _insert_ruby_tag(self) -> None:
        reading, accepted = QInputDialog.getText(self, "添加注音", "注音读法（Ruby）：", text="zhù yīn")
        if not accepted:
            return
        cleaned = reading.strip()
        if not cleaned:
            return
        if any(ch in cleaned for ch in ("[", "]", "\r", "\n")):
            QMessageBox.warning(self, "注音格式无效", "注音读法不能包含方括号 [ ] 或换行符。")
            return
        self.wrap_selection_with_tag(f"[ruby={cleaned}]", "[/ruby]", "文字")

    def _insert_selected_variable(self) -> None:
        var_name = self.rt_var_combo.currentData()
        if not var_name or self._item is None or self._item.get("type") not in {"dialogue", "narration"}:
            return
        cursor = self.text_edit.textCursor()
        cursor.insertText(f"{{{{{var_name}}}}}")
        self.text_edit.setTextCursor(cursor)
        self.text_edit.setFocus()

    def _populate_sprite_variants(self, current_asset_id: str) -> None:
        self.sprite_variant_combo.blockSignals(True)
        self.sprite_variant_combo.clear()
        current_asset = self._assets.get(current_asset_id)
        char_id = None
        if current_asset and isinstance(current_asset.get("sprite_variant"), dict):
            char_id = current_asset["sprite_variant"].get("character_id")

        candidates: list[dict[str, Any]] = []
        for asset in self._assets.values():
            if asset.get("kind") != "image":
                continue
            variant = asset.get("sprite_variant")
            if char_id:
                if isinstance(variant, dict) and variant.get("character_id") == char_id:
                    candidates.append(asset)
            else:
                if isinstance(variant, dict) or "立绘" in asset.get("tags", []):
                    candidates.append(asset)
        if current_asset and all(a["id"] != current_asset_id for a in candidates):
            candidates.insert(0, current_asset)

        target_idx = 0
        for idx, asset in enumerate(candidates):
            variant = asset.get("sprite_variant")
            if isinstance(variant, dict):
                label = (
                    f"{variant.get('expression', '')} · {variant.get('outfit', '')} · "
                    f"{variant.get('action', '')}（{asset['name']}）"
                )
            else:
                label = asset["name"]
            self.sprite_variant_combo.addItem(label, asset["id"])
            if asset["id"] == current_asset_id:
                target_idx = idx
        if candidates:
            self.sprite_variant_combo.setCurrentIndex(target_idx)
            self.sprite_variant_combo.setEnabled(True)
        else:
            self.sprite_variant_combo.addItem("暂无立绘变体", current_asset_id)
            self.sprite_variant_combo.setEnabled(False)
        self.sprite_variant_combo.blockSignals(False)

    def _on_sprite_variant_changed(self) -> None:
        if self._loading or self._item is None or self._item["type"] != "show_sprite":
            return
        chosen_id = self.sprite_variant_combo.currentData()
        if not chosen_id or chosen_id == self._item.get("asset_id"):
            return
        self._item["asset_id"] = chosen_id
        asset_name = self._assets.get(chosen_id, {}).get("name", "未找到素材")
        self.sprite_asset_label.setText(f"立绘：{asset_name}")
        pix = self._load_thumb_pixmap(chosen_id, 46, 46)
        if not pix.isNull():
            self.sprite_thumb_label.setPixmap(pix)
        else:
            self.sprite_thumb_label.clear()
            self.sprite_thumb_label.setText("立绘")
        self.item_modified.emit(self._item["id"])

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

    def _sync_curtain_swatch(self, hex_color: str) -> None:
        cleaned = hex_color.strip()
        if HEX_COLOR_PATTERN.fullmatch(cleaned):
            self.curtain_color_swatch.setStyleSheet(
                f"background-color: {cleaned.upper()}; border: 1px solid #98A2B3; border-radius: 5px;"
            )

    def _pick_curtain_color(self) -> None:
        if self._item is None or self._item["type"] != "curtain":
            return
        raw = self.curtain_color_input.text().strip()
        initial = QColor(raw) if QColor.isValidColorName(raw) else QColor("#000000")
        chosen = QColorDialog.getColor(initial, self, "选择幕布颜色")
        if chosen.isValid():
            self.curtain_color_input.setText(chosen.name().upper())

    def _on_curtain_color_text_changed(self, text: str) -> None:
        cleaned = text.strip()
        if HEX_COLOR_PATTERN.fullmatch(cleaned):
            self._sync_curtain_swatch(cleaned)
            self._on_curtain_changed()

    def _on_curtain_changed(self) -> None:
        if self._loading or self._item is None or self._item["type"] != "curtain":
            return
        mode = next((k for k, b in self.curtain_mode_buttons.items() if b.isChecked()), "fullscreen")
        action = next((k for k, b in self.curtain_action_buttons.items() if b.isChecked()), "close")
        raw_color = self.curtain_color_input.text().strip()
        color = raw_color.upper() if HEX_COLOR_PATTERN.fullmatch(raw_color) else self._item.get("color", "#000000")
        self._item["mode"] = mode
        self._item["action"] = action
        self._item["duration_ms"] = int(self.curtain_duration_spin.value())
        self._item["color"] = color
        self.last_change_key = f"perf:{self._item['id']}"
        self.item_modified.emit(self._item["id"])

    def _reset_camera_fields(self) -> None:
        if self._item is None or self._item["type"] != "camera":
            return
        self._loading = True
        try:
            self.camera_zoom_spin.setValue(100)
            self.camera_x_spin.setValue(0)
            self.camera_y_spin.setValue(0)
            self.camera_rot_spin.setValue(0)
            self.camera_shake_spin.setValue(0)
            self.camera_vignette_spin.setValue(0)
            self.camera_duration_spin.setValue(500)
        finally:
            self._loading = False
        self._on_camera_changed()

    def _on_camera_changed(self) -> None:
        if self._loading or self._item is None or self._item["type"] != "camera":
            return
        self._item["zoom_pct"] = int(self.camera_zoom_spin.value())
        self._item["offset_x"] = int(self.camera_x_spin.value())
        self._item["offset_y"] = int(self.camera_y_spin.value())
        self._item["rotation_deg"] = int(self.camera_rot_spin.value())
        self._item["shake_intensity"] = int(self.camera_shake_spin.value())
        self._item["vignette_pct"] = int(self.camera_vignette_spin.value())
        self._item["duration_ms"] = int(self.camera_duration_spin.value())
        self.last_change_key = f"perf:{self._item['id']}"
        self.item_modified.emit(self._item["id"])

    def _on_reset_camera_changed(self) -> None:
        if self._loading or self._item is None or self._item["type"] != "reset_camera":
            return
        self._item["duration_ms"] = int(self.reset_cam_duration_spin.value())
        self.last_change_key = f"perf:{self._item['id']}"
        self.item_modified.emit(self._item["id"])

    def _on_particle_changed(self) -> None:
        if self._loading or self._item is None or self._item["type"] != "particle":
            return
        self._item["preset"] = self.particle_preset_combo.currentData() or "none"
        self._item["density"] = int(self.particle_density_spin.value())
        self._item["fade_ms"] = int(self.particle_fade_spin.value())
        self.last_change_key = f"perf:{self._item['id']}"
        self.item_modified.emit(self._item["id"])

    def _on_filter_changed(self) -> None:
        if self._loading or self._item is None or self._item["type"] != "filter":
            return
        self._item["preset"] = self.filter_preset_combo.currentData() or "none"
        self._item["intensity_pct"] = int(self.filter_intensity_spin.value())
        self.last_change_key = f"perf:{self._item['id']}"
        self.item_modified.emit(self._item["id"])

    def _on_wait_changed(self) -> None:
        if self._loading or self._item is None or self._item["type"] != "wait":
            return
        self._item["duration_ms"] = int(self.wait_duration_spin.value())
        self.last_change_key = f"perf:{self._item['id']}"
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
