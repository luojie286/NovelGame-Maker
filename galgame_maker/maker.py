"""Qt Widgets maker for editing a movable visual-novel project."""

from __future__ import annotations

import math
import os
import shutil
import sys
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QImage, QKeySequence, QPainter, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QCheckBox, QColorDialog, QComboBox, QDialog,
    QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QGraphicsScene, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QSplitter,
    QStackedWidget, QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

from .branch_check import BranchCheckCache, NodeCheckState, referenced_variable_ids
from .condition_parser import format_condition, parse_condition
from .editing import ProjectEditor
from .effects import (
    PERFORMANCE_ITEM_TYPES,
    default_performance_fields,
    format_performance_summary,
)
from .export import export_game
from .maker_assets import AssetPanel, AssetPickerDialog
from .maker_blocks import (
    BLOCK_META_ROLE,
    QuickInsertPaletteDialog,
    ScriptBlockDelegate,
    ScriptBlockListWidget,
)
from .maker_characters import CharacterPanel
from .maker_graph import InteractiveGraphView, StoryEdgeItem, StoryNodeItem
from .maker_inspector import BatchScriptDialog, ItemPropertyInspector, QuickComposerBar
from .maker_publish import PublishPanel
from .maker_replace import SearchReplaceDialog
from .maker_stage import LivePreviewWindow, LiveStagePreview
from .maker_style import MAKER_STYLESHEET, get_studio_stylesheet, repolish
from .maker_text import TextPanel
from .maker_theme import ThemePanel
from .maker_versions import VersionPanel
from .maker_welcome import WelcomeHubWidget
from .player import PlayerWindow
from .project import (
    CANVAS_PRESETS,
    HEX_COLOR_PATTERN,
    MUSIC_KINDS,
    create_project,
    load_project,
    new_id,
    normalized_project_settings,
    resolve_asset_path,
    save_project,
)
from .rich_text import strip_rich_tags
from .runtime_data import compile_game
from .script_composer import UndoHistory, apply_quick_script
from .stage_debugger import StageDebuggerPanel, compute_dag_layout, resolve_stage_state
from .studio_config import (
    example_story_path,
    load_studio_config,
    record_recent_project,
    save_studio_config,
)

ITEM_TYPE_LABELS = {
    "dialogue": "对话",
    "narration": "旁白",
    "set_background": "设置背景",
    "show_sprite": "显示立绘",
    "hide_sprite": "隐藏立绘",
    "curtain": "幕布转场",
    "camera": "镜头运镜",
    "reset_camera": "复位摄像机",
    "particle": "粒子特效",
    "filter": "画面滤镜",
    "play_bgm": "播放背景音乐",
    "stop_bgm": "停止背景音乐",
    "play_sfx": "播放音效",
    "wait": "等待",
}


class ConditionDialog(QDialog):
    """Helper dialog for editing branch conditions with node choices and is/is not/not."""

    def __init__(
        self,
        title: str,
        initial: str,
        variables: list[dict],
        choices: list[dict],
        allow_empty: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(520, 260)
        layout = QVBoxLayout(self)
        hint = QLabel(
            "支持：choice is \"选项\"、choice is not \"选项\"、not、and、or、括号、"
            "变量比较（==, !=, >, >=, <, <=, is, is not）。"
            + ("单一无选项后继可留空表示自动衔接。" if allow_empty else "")
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.input = QLineEdit(initial)
        self.input.setPlaceholderText('例如：choice is "左" and not 已结束')
        layout.addWidget(self.input)

        if choices:
            choice_row = QHBoxLayout()
            choice_row.addWidget(QLabel("本节点选项："))
            for choice in choices:
                btn_is = QPushButton(f'is "{choice["text"]}"')
                btn_is.clicked.connect(
                    lambda _=False, t=choice["text"]: self._insert(f'choice is "{t}"')
                )
                choice_row.addWidget(btn_is)
                btn_not = QPushButton(f'is not "{choice["text"]}"')
                btn_not.clicked.connect(
                    lambda _=False, t=choice["text"]: self._insert(f'choice is not "{t}"')
                )
                choice_row.addWidget(btn_not)
            choice_row.addStretch()
            layout.addLayout(choice_row)

        if variables:
            var_row = QHBoxLayout()
            var_row.addWidget(QLabel("变量："))
            for var in variables[:8]:
                btn = QPushButton(f"{var['name']} ({var['type']})")
                snippet = f"{var['name']} is true" if var["type"] == "bool" else f"{var['name']} >= 1"
                btn.clicked.connect(lambda _=False, s=snippet: self._insert(s))
                var_row.addWidget(btn)
            var_row.addStretch()
            layout.addLayout(var_row)

        op_row = QHBoxLayout()
        op_row.addWidget(QLabel("逻辑："))
        for op in ("and", "or", "not", "is", "is not", "(", ")"):
            btn = QPushButton(op)
            btn.clicked.connect(lambda _=False, tok=op: self._insert(tok))
            op_row.addWidget(btn)
        op_row.addStretch()
        layout.addLayout(op_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _insert(self, snippet: str):
        current = self.input.text()
        sep = " " if current and not current.endswith((" ", "(")) else ""
        self.input.setText(current + sep + snippet)
        self.input.setFocus()

    def expression(self) -> str:
        return self.input.text()


class BranchCheckWorker(QThread):
    """Run one time-budgeted Z3 branch-check batch off the UI thread."""

    batch_finished = Signal(dict, dict)

    def __init__(
        self,
        snapshot: dict,
        pair_cache: dict,
        node_ids: list[str] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.snapshot = snapshot
        self.pair_cache = pair_cache
        self.node_ids = node_ids

    def run(self):
        worker_cache = BranchCheckCache()
        worker_cache.load_pairs(self.pair_cache)
        states = worker_cache.check_batch(
            self.snapshot,
            node_ids=self.node_ids,
            pair_timeout_ms=2000,
            batch_budget_ms=10000,
        )
        self.batch_finished.emit(states, worker_cache.snapshot_pairs())


class ProjectSettingsDialog(QDialog):
    """Modal editor for project canvas resolution, metadata, and autosave settings."""

    def __init__(self, project: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("项目设置")
        self.resize(520, 440)
        settings = normalized_project_settings(project)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(10)

        self.title_input = QLineEdit(project.get("title", ""))
        form.addRow("作品标题 *", self.title_input)

        self.resolution_combo = QComboBox()
        current_dim = (int(settings["canvas_width"]), int(settings["canvas_height"]))
        matched = False
        for _, width, height, label in CANVAS_PRESETS:
            self.resolution_combo.addItem(label, (width, height))
            if (width, height) == current_dim:
                self.resolution_combo.setCurrentIndex(self.resolution_combo.count() - 1)
                matched = True
        if not matched:
            self.resolution_combo.insertItem(
                0, f"{current_dim[0]} × {current_dim[1]} (自定义)", current_dim
            )
            self.resolution_combo.setCurrentIndex(0)
        form.addRow("画布分辨率", self.resolution_combo)

        self.author_input = QLineEdit(settings["author"])
        self.author_input.setPlaceholderText("(可选)")
        form.addRow("作者", self.author_input)

        self.description_input = QTextEdit(settings["description"])
        self.description_input.setMaximumHeight(82)
        self.description_input.setPlaceholderText("(可选)")
        form.addRow("描述", self.description_input)

        self.window_title_input = QLineEdit(settings["window_title"])
        self.window_title_input.setPlaceholderText("留空则使用作品标题")
        form.addRow("窗口标题", self.window_title_input)

        bg_row = QHBoxLayout()
        self.bg_color_swatch = QPushButton()
        self.bg_color_swatch.setFixedSize(26, 26)
        self.bg_color_swatch.clicked.connect(self._pick_color)
        bg_row.addWidget(self.bg_color_swatch)
        self.bg_color_input = QLineEdit(settings["background_color"])
        self.bg_color_input.setMaximumWidth(120)
        self.bg_color_input.textChanged.connect(self._sync_swatch)
        bg_row.addWidget(self.bg_color_input)
        pick_btn = QPushButton("选择颜色")
        pick_btn.clicked.connect(self._pick_color)
        bg_row.addWidget(pick_btn)
        bg_row.addStretch()
        form.addRow("背景色", bg_row)
        self._sync_swatch(settings["background_color"])

        self.autosave_check = QCheckBox("启用定时自动保存")
        self.autosave_check.setChecked(bool(settings["autosave_enabled"]))
        form.addRow("自动保存", self.autosave_check)

        self.autosave_interval_spin = QSpinBox()
        self.autosave_interval_spin.setRange(10, 3600)
        self.autosave_interval_spin.setSuffix(" 秒")
        self.autosave_interval_spin.setValue(int(settings["autosave_interval_sec"]))
        form.addRow("自动保存间隔", self.autosave_interval_spin)

        self.highlight_speaker_check = QCheckBox("发言角色立绘自动高亮（非发言角色柔和压暗）")
        self.highlight_speaker_check.setChecked(bool(settings.get("highlight_speaker", True)))
        form.addRow("演出高亮", self.highlight_speaker_check)

        layout.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _sync_swatch(self, text: str) -> None:
        cleaned = text.strip()
        if HEX_COLOR_PATTERN.fullmatch(cleaned):
            self.bg_color_swatch.setStyleSheet(
                f"background-color: {cleaned.upper()}; border: 1px solid #98A2B3; border-radius: 5px;"
            )

    def _pick_color(self) -> None:
        raw = self.bg_color_input.text().strip()
        initial = QColor(raw) if QColor.isValidColorName(raw) else QColor("#000000")
        chosen = QColorDialog.getColor(initial, self, "选择画布背景色")
        if chosen.isValid():
            self.bg_color_input.setText(chosen.name().upper())

    def _on_accept(self) -> None:
        if not self.title_input.text().strip():
            QMessageBox.warning(self, "项目设置", "作品标题不能为空")
            return
        bg = self.bg_color_input.text().strip()
        if not HEX_COLOR_PATTERN.fullmatch(bg):
            QMessageBox.warning(self, "项目设置", "请输入 #RGB 或 #RRGGBB 格式的背景色")
            return
        self.accept()

    def result_title_and_settings(self) -> tuple[str, dict]:
        width, height = self.resolution_combo.currentData() or (1920, 1080)
        return self.title_input.text().strip(), {
            "canvas_width": int(width),
            "canvas_height": int(height),
            "author": self.author_input.text().strip(),
            "description": self.description_input.toPlainText().strip(),
            "window_title": self.window_title_input.text().strip(),
            "background_color": self.bg_color_input.text().strip().upper(),
            "autosave_enabled": self.autosave_check.isChecked(),
            "autosave_interval_sec": int(self.autosave_interval_spin.value()),
            "highlight_speaker": self.highlight_speaker_check.isChecked(),
        }


class MakerWindow(QMainWindow):
    def __init__(self, *, config_path: Path | str | None = None):
        super().__init__()
        self._config_path = config_path
        self._persist_config = (
            config_path is not None
            or bool(os.environ.get("GALGAME_MAKER_CONFIG_PATH"))
            or os.environ.get("QT_QPA_PLATFORM") != "offscreen"
        )
        self.studio_config = (
            load_studio_config(config_path)
            if self._persist_config
            else {
                "workspace_dir": None,
                "recent_projects": [],
                "studio_theme": "light",
                "studio_mode": "standard",
            }
        )
        self.studio_theme = self.studio_config.get("studio_theme", "light")

        self.root: Path | None = None
        self.project: dict | None = None
        self.editor: ProjectEditor | None = None
        self._is_bundled_example = False
        self.dirty = False
        self.undo_history = UndoHistory()
        self._restoring_history = False
        self.debug_var_overrides: dict[str, int | bool] = {}
        self.preview_window: PlayerWindow | None = None
        self.inline_audio_player = QMediaPlayer(self)
        self.inline_audio_output = QAudioOutput(self.inline_audio_player)
        self.inline_audio_player.setAudioOutput(self.inline_audio_output)
        self.branch_cache = BranchCheckCache()
        self._branch_worker: BranchCheckWorker | None = None
        self._branch_recheck_needed = False
        self.branch_check_timer = QTimer(self)
        self.branch_check_timer.setSingleShot(True)
        self.branch_check_timer.setInterval(300)
        self.branch_check_timer.timeout.connect(self._start_background_branch_check)
        self.autosave_timer = QTimer(self)
        self.autosave_timer.timeout.connect(self._perform_autosave)
        self.setWindowTitle("GalGame Maker")
        self.resize(1460, 920)
        self.live_preview_window = LivePreviewWindow(self)
        self.live_preview = self.live_preview_window.stage
        self.live_preview.sprite_selected.connect(self._on_stage_sprite_selected)
        self.live_preview.sprite_placement_changed.connect(self._on_stage_sprite_moved)
        self.live_preview.dialogue_activated.connect(self._on_stage_dialogue_activated)
        self._make_menu()

        self.root_stack = QStackedWidget()
        self.setCentralWidget(self.root_stack)

        self.welcome_hub = WelcomeHubWidget(self.studio_config, parent=self)
        self.welcome_hub.project_opened.connect(self.set_project)
        self.welcome_hub.workspace_changed.connect(self._on_workspace_changed)
        self.welcome_hub.theme_toggle_requested.connect(self.toggle_studio_theme)
        self.root_stack.addWidget(self.welcome_hub)

        self.workspace_widget = QWidget()
        workspace_layout = QVBoxLayout(self.workspace_widget)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        workspace_layout.setSpacing(0)

        tabs = QTabWidget()
        self.story_tab = self._make_story_tab()
        tabs.addTab(self.story_tab, "剧本")
        self.narrative_map_tab = self._make_narrative_map_tab()
        tabs.addTab(self.narrative_map_tab, "叙事地图")
        self.asset_panel = AssetPanel(self)
        tabs.addTab(self.asset_panel, "素材")
        self.character_panel = CharacterPanel(self)
        tabs.addTab(self.character_panel, "角色与关系")
        self.text_panel = TextPanel(self)
        tabs.addTab(self.text_panel, "文本与设定")
        self.theme_panel = ThemePanel(self)
        tabs.addTab(self.theme_panel, "界面主题")
        self.version_panel = VersionPanel(self)
        tabs.addTab(self.version_panel, "版本管理")
        self.publish_panel = PublishPanel(self)
        tabs.addTab(self.publish_panel, "发布游戏")
        tabs.tabBar().hide()
        self.tabs = tabs

        self.studio_header = self._build_studio_header(tabs)
        workspace_layout.addWidget(self.studio_header)
        workspace_layout.addWidget(tabs, 1)
        tabs.currentChanged.connect(self._on_tab_changed)
        self.root_stack.addWidget(self.workspace_widget)
        self.root_stack.setCurrentWidget(self.welcome_hub)

        self.autosave_status_label = QLabel("自动保存：未打开项目")
        self.statusBar().addWidget(self.autosave_status_label)
        self.branch_status_label = QLabel("分支检查：未打开项目")
        self.statusBar().addPermanentWidget(self.branch_status_label)
        self.apply_studio_theme(self.studio_theme, persist=False)
        self.update_title()

    def _build_studio_header(self, tabs: QTabWidget) -> QFrame:
        header = QFrame()
        header.setProperty("studioHeader", True)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(8)

        self.home_nav_btn = QPushButton("< 首页")
        self.home_nav_btn.setProperty("pill", True)
        self.home_nav_btn.clicked.connect(self.return_to_home)
        layout.addWidget(self.home_nav_btn)

        self.header_project_label = QLabel("未打开项目")
        self.header_project_label.setStyleSheet("font-weight: bold; font-size: 13px;")
        layout.addWidget(self.header_project_label)
        layout.addStretch(1)

        self._nav_buttons: list[QPushButton] = []
        for idx in range(tabs.count()):
            btn = QPushButton(tabs.tabText(idx))
            btn.setProperty("navPill", True)
            btn.setProperty("active", idx == 0)
            btn.clicked.connect(lambda _=False, target=idx: self.tabs.setCurrentIndex(target))
            self._nav_buttons.append(btn)
            layout.addWidget(btn)

        layout.addStretch(1)

        self.header_search_btn = QPushButton("🔍 搜索")
        self.header_search_btn.setProperty("pill", True)
        self.header_search_btn.setToolTip("快速检索项目内容 (Ctrl+F)")
        self.header_search_btn.clicked.connect(self.focus_quick_search)
        layout.addWidget(self.header_search_btn)

        self.header_replace_btn = QPushButton("🔁 替换")
        self.header_replace_btn.setProperty("pill", True)
        self.header_replace_btn.setToolTip("全局查找与替换 (Ctrl+H)")
        self.header_replace_btn.clicked.connect(self.open_search_replace_dialog)
        layout.addWidget(self.header_replace_btn)

        self.project_settings_btn = QPushButton("⚙ 项目设置")
        self.project_settings_btn.setProperty("pill", True)
        self.project_settings_btn.clicked.connect(self.open_project_settings)
        layout.addWidget(self.project_settings_btn)

        self.theme_toggle_btn = QPushButton("🌙 深色")
        self.theme_toggle_btn.setProperty("pill", True)
        self.theme_toggle_btn.setToolTip("切换浅色 / 深色工作室主题")
        self.theme_toggle_btn.clicked.connect(self.toggle_studio_theme)
        layout.addWidget(self.theme_toggle_btn)

        self.header_run_btn = QPushButton("▶ 试玩")
        self.header_run_btn.setProperty("primaryRun", True)
        self.header_run_btn.setToolTip("从开场节点运行完整预览 (F5)")
        self.header_run_btn.clicked.connect(self.preview)
        layout.addWidget(self.header_run_btn)
        return header

    def _sync_nav_pills(self, current_index: int) -> None:
        for idx, btn in enumerate(getattr(self, "_nav_buttons", [])):
            btn.setProperty("active", idx == current_index)
            repolish(btn)

    def _on_tab_changed(self, current_index: int) -> None:
        self._sync_nav_pills(current_index)
        widget = self.tabs.widget(current_index)
        if hasattr(self, "publish_panel") and widget is self.publish_panel:
            self.publish_panel.refresh()
        elif hasattr(self, "asset_panel") and widget is self.asset_panel:
            self.asset_panel.refresh()

    def _save_studio_config(self) -> None:
        if self._persist_config:
            save_studio_config(self.studio_config, self._config_path)

    def _on_workspace_changed(self, workspace_dir: str) -> None:
        self.studio_config["workspace_dir"] = workspace_dir
        self._save_studio_config()

    def apply_studio_theme(self, theme: str, *, persist: bool = True) -> None:
        normalized = "dark" if theme == "dark" else "light"
        self.studio_theme = normalized
        self.studio_config["studio_theme"] = normalized
        stylesheet = get_studio_stylesheet(normalized)
        self.setStyleSheet(stylesheet)
        self.live_preview_window.setStyleSheet(stylesheet)
        if hasattr(self, "graph"):
            self.graph.dark = normalized == "dark"
            self.graph.viewport().update()
        if hasattr(self, "block_delegate"):
            self.block_delegate.dark = normalized == "dark"
            self.items_list.viewport().update()
        if hasattr(self, "theme_toggle_btn"):
            self.theme_toggle_btn.setText("☀ 浅色" if normalized == "dark" else "🌙 深色")
        if hasattr(self, "welcome_hub"):
            self.welcome_hub.set_theme_label(normalized)
        self._sync_nav_pills(self.tabs.currentIndex() if hasattr(self, "tabs") else 0)
        if persist:
            self._save_studio_config()

    def toggle_studio_theme(self) -> None:
        self.apply_studio_theme("dark" if self.studio_theme != "dark" else "light")

    def _make_menu(self):
        file_menu = self.menuBar().addMenu("项目")
        for label, handler, shortcut in (
            ("返回首页", self.return_to_home, None),
            ("新建", self.new_project, None),
            ("打开", self.open_project, None),
            ("保存", self.save, QKeySequence.StandardKey.Save),
            ("项目设置", self.open_project_settings, None),
            ("创建版本快照", lambda: self.version_panel.create_snapshot(), None),
            ("实时画面预览窗口", self.open_live_preview, None),
            ("运行预览", self.preview, "F5"),
            ("从当前节点运行预览", self.preview_from_current_node, "Shift+F5"),
            ("调试预览", self.preview_debug, None),
            ("生成片尾报幕", self.generate_credits, None),
            ("导出游戏", self.export, None),
        ):
            action = QAction(label, self)
            if shortcut is not None:
                action.setShortcut(shortcut)
            action.triggered.connect(handler)
            file_menu.addAction(action)

        edit_menu = self.menuBar().addMenu("编辑")
        self.undo_action = QAction("撤销", self)
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.undo_action.triggered.connect(self.undo)
        self.undo_action.setEnabled(False)
        edit_menu.addAction(self.undo_action)

        self.redo_action = QAction("重做", self)
        self.redo_action.setShortcuts([QKeySequence.StandardKey.Redo, QKeySequence("Ctrl+Y")])
        self.redo_action.triggered.connect(self.redo)
        self.redo_action.setEnabled(False)
        edit_menu.addAction(self.redo_action)

        edit_menu.addSeparator()
        batch_action = QAction("批量剧本写作（写作即创作）", self)
        batch_action.triggered.connect(self.open_batch_script_dialog)
        edit_menu.addAction(batch_action)

        search_action = QAction("快速检索项目内容", self)
        search_action.setShortcut(QKeySequence.StandardKey.Find)
        search_action.triggered.connect(self.focus_quick_search)
        edit_menu.addAction(search_action)

        replace_action = QAction("全局查找替换", self)
        replace_action.setShortcut(QKeySequence("Ctrl+H"))
        replace_action.triggered.connect(self.open_search_replace_dialog)
        edit_menu.addAction(replace_action)

        dup_action = QAction("复制选中剧本块", self)
        dup_action.setShortcut(QKeySequence("Ctrl+D"))
        dup_action.triggered.connect(self._on_duplicate_shortcut)
        edit_menu.addAction(dup_action)

    def _make_story_tab(self):
        container = QWidget()
        outer = QVBoxLayout(container)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(6)

        self.story_splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(self.story_splitter, 1)

        # Column 1: LetsGal-style collapsible Chapter / Node Outline sidebar
        col1 = QFrame()
        col1.setProperty("studioCard", True)
        col1.setMinimumWidth(180)
        self.outline_col = col1
        col1_layout = QVBoxLayout(col1)
        col1_layout.setContentsMargins(8, 8, 8, 8)
        col1_layout.setSpacing(6)

        outline_head = QHBoxLayout()
        outline_title = QLabel("剧本节点")
        outline_title.setProperty("sectionTitle", True)
        outline_head.addWidget(outline_title)
        self.outline_count_label = QLabel("0 节点")
        self.outline_count_label.setProperty("muted", True)
        outline_head.addWidget(self.outline_count_label, 1)
        for cap, tip, handler in (
            ("+", "新建节点", self.add_node),
            ("复", "复制节点", self.copy_node),
            ("删", "删除节点", self.delete_node),
        ):
            b = QPushButton(cap)
            b.setProperty("pill", True)
            b.setToolTip(tip)
            b.clicked.connect(handler)
            outline_head.addWidget(b)
        col1_layout.addLayout(outline_head)

        self.node_filter_input = QLineEdit()
        self.node_filter_input.setPlaceholderText("搜索节点 / 片段…")
        self.node_filter_input.textChanged.connect(self._filter_nodes_list)
        col1_layout.addWidget(self.node_filter_input)

        self.nodes_list = QListWidget()
        self.nodes_list.currentItemChanged.connect(self.on_node_selected)
        col1_layout.addWidget(self.nodes_list, 1)

        node_flags_row = QHBoxLayout()
        for label, handler in (
            ("设为开场", self.set_start),
            ("设/消结局", self.set_ending),
            ("改名", self.rename_node),
        ):
            btn = QPushButton(label)
            btn.setProperty("pill", True)
            btn.clicked.connect(handler)
            node_flags_row.addWidget(btn)
        col1_layout.addLayout(node_flags_row)
        self.story_splitter.addWidget(col1)

        # Column 2: Visual Block Card Script Editor + Quick Composer
        col2 = QFrame()
        col2.setProperty("studioCard", True)
        col2.setMinimumWidth(340)
        col2_layout = QVBoxLayout(col2)
        col2_layout.setContentsMargins(8, 8, 8, 8)
        col2_layout.setSpacing(6)

        script_toolbar = QHBoxLayout()
        script_toolbar.setSpacing(5)
        self.active_node_badge = QLabel("未选中节点")
        self.active_node_badge.setProperty("sectionTitle", True)
        script_toolbar.addWidget(self.active_node_badge, 1)

        self.toggle_outline_btn = QPushButton("◧ 大纲")
        self.toggle_outline_btn.setCheckable(True)
        self.toggle_outline_btn.setChecked(True)
        self.toggle_outline_btn.setProperty("pill", True)
        self.toggle_outline_btn.setToolTip("折叠/展开左侧节点大纲栏")
        self.toggle_outline_btn.toggled.connect(self.outline_col.setVisible)
        script_toolbar.addWidget(self.toggle_outline_btn)

        self.toggle_inspector_btn = QPushButton("◨ 检查器")
        self.toggle_inspector_btn.setCheckable(True)
        self.toggle_inspector_btn.setChecked(True)
        self.toggle_inspector_btn.setProperty("pill", True)
        self.toggle_inspector_btn.setToolTip("折叠/展开右侧属性与连接栏")
        self.toggle_inspector_btn.toggled.connect(lambda checked: self.inspector_col.setVisible(checked))
        script_toolbar.addWidget(self.toggle_inspector_btn)

        self.undo_btn = QPushButton("撤销")
        self.undo_btn.setProperty("pill", True)
        self.undo_btn.setToolTip("撤销上一步编辑 (Ctrl+Z)")
        self.undo_btn.setEnabled(False)
        self.undo_btn.clicked.connect(self.undo)
        script_toolbar.addWidget(self.undo_btn)

        self.redo_btn = QPushButton("重做")
        self.redo_btn.setProperty("pill", True)
        self.redo_btn.setToolTip("重做编辑 (Ctrl+Y)")
        self.redo_btn.setEnabled(False)
        self.redo_btn.clicked.connect(self.redo)
        script_toolbar.addWidget(self.redo_btn)
        col2_layout.addLayout(script_toolbar)

        item_actions = QHBoxLayout()
        item_actions.setSpacing(4)
        self.tab_insert_btn = QPushButton("+ 插入块 (Tab)")
        self.tab_insert_btn.setProperty("accent", True)
        self.tab_insert_btn.setToolTip("打开快捷指令面板 (在剧本区按 Tab)")
        self.tab_insert_btn.clicked.connect(self.open_quick_insert_palette)
        item_actions.addWidget(self.tab_insert_btn)

        insert_button = QPushButton("插入")
        insert_menu = QMenu(insert_button)
        insert_menu.addAction("插入到选中条目前", lambda: self.insert_item(0))
        insert_menu.addAction("插入到选中条目后", lambda: self.insert_item(1))
        insert_button.setMenu(insert_menu)
        item_actions.addWidget(insert_button)

        for label, handler in (
            ("添加", self.add_item),
            ("编辑", self.edit_item),
            ("复制", self.duplicate_item),
            ("上移", lambda: self.move_item(-1)),
            ("下移", lambda: self.move_item(1)),
            ("删除", self.delete_item),
        ):
            button = QPushButton(label)
            button.clicked.connect(handler)
            item_actions.addWidget(button)
        item_actions.addStretch()
        col2_layout.addLayout(item_actions)

        self.items_list = ScriptBlockListWidget()
        self.block_delegate = ScriptBlockDelegate(self, self.items_list)
        self.items_list.setItemDelegate(self.block_delegate)
        self.items_list.setMouseTracking(True)
        self.items_list.setSpacing(2)
        self.items_list.currentRowChanged.connect(self._on_item_row_changed)
        self.items_list.tab_palette_requested.connect(self.open_quick_insert_palette)
        self.items_list.delete_requested.connect(self.delete_item)
        self.items_list.duplicate_requested.connect(self.duplicate_item)
        self.items_list.order_changed.connect(self._on_items_reordered)
        self.items_list.itemDoubleClicked.connect(self._on_block_double_clicked)
        col2_layout.addWidget(self.items_list, 1)

        self.quick_composer = QuickComposerBar(self)
        self.quick_composer.quick_line_submitted.connect(self._on_quick_line_submitted)
        self.quick_composer.quick_action_requested.connect(self._on_quick_action)
        col2_layout.addWidget(self.quick_composer)
        self.story_splitter.addWidget(col2)

        # Column 3: Live WYSIWYG Stage Preview + Resizable OP Timeline & State Debugger
        self.center_stage_splitter = QSplitter(Qt.Orientation.Vertical)
        self.center_stage_splitter.setMinimumWidth(360)

        self.embedded_stage_box = QFrame()
        self.embedded_stage_box.setProperty("studioCard", True)
        stage_layout = QVBoxLayout(self.embedded_stage_box)
        stage_layout.setContentsMargins(8, 6, 8, 6)
        stage_layout.setSpacing(6)

        stage_header = QHBoxLayout()
        stage_header.setSpacing(5)
        self.inherit_prior_btn = QPushButton("继承前文")
        self.inherit_prior_btn.setCheckable(True)
        self.inherit_prior_btn.setChecked(True)
        self.inherit_prior_btn.setProperty("pill", True)
        self.inherit_prior_btn.setToolTip("从开场沿路径推演并继承上游节点的背景、立绘、BGM 与变量")
        self.inherit_prior_btn.toggled.connect(self.update_live_preview)
        stage_header.addWidget(self.inherit_prior_btn)

        self.embedded_step_label = QLabel("舞台预览")
        self.embedded_step_label.setProperty("sectionTitle", True)
        stage_header.addWidget(self.embedded_step_label, 1)

        prev_step_btn = QPushButton("◀")
        prev_step_btn.setProperty("pill", True)
        prev_step_btn.setToolTip("上一步")
        prev_step_btn.clicked.connect(lambda: self.step_live_preview(-1))
        stage_header.addWidget(prev_step_btn)

        next_step_btn = QPushButton("▶")
        next_step_btn.setProperty("pill", True)
        next_step_btn.setToolTip("下一步")
        next_step_btn.clicked.connect(lambda: self.step_live_preview(1))
        stage_header.addWidget(next_step_btn)

        self.toggle_embedded_btn = QPushButton("内嵌预览")
        self.toggle_embedded_btn.setCheckable(True)
        self.toggle_embedded_btn.setChecked(True)
        self.toggle_embedded_btn.setProperty("pill", True)
        self.toggle_embedded_btn.setToolTip("展开/折叠内嵌舞台预览")
        self.toggle_embedded_btn.toggled.connect(self._toggle_embedded_preview)
        stage_header.addWidget(self.toggle_embedded_btn)

        float_btn = QPushButton("分屏预览")
        float_btn.setProperty("pill", True)
        float_btn.clicked.connect(self.open_live_preview)
        stage_header.addWidget(float_btn)

        node_run_btn = QPushButton("▶ 从当前节点试玩")
        node_run_btn.setProperty("accent", True)
        node_run_btn.setToolTip("Shift+F5")
        node_run_btn.clicked.connect(self.preview_from_current_node)
        stage_header.addWidget(node_run_btn)
        stage_layout.addLayout(stage_header)

        self.embedded_preview = LiveStagePreview(interactive=True)
        self.embedded_preview.sprite_selected.connect(self._on_stage_sprite_selected)
        self.embedded_preview.sprite_placement_changed.connect(self._on_stage_sprite_moved)
        self.embedded_preview.dialogue_activated.connect(self._on_stage_dialogue_activated)
        stage_layout.addWidget(self.embedded_preview, 1)
        self.center_stage_splitter.addWidget(self.embedded_stage_box)

        debugger_card = QFrame()
        debugger_card.setProperty("studioCard", True)
        dbg_layout = QVBoxLayout(debugger_card)
        dbg_layout.setContentsMargins(8, 6, 8, 6)
        self.stage_debugger = StageDebuggerPanel(self)
        self.stage_debugger.op_scrubbed.connect(self._on_debugger_op_scrubbed)
        self.stage_debugger.source_activated.connect(self.jump_to_block)
        self.stage_debugger.edge_source_activated.connect(self.jump_to_edge_source)
        self.stage_debugger.variable_override_changed.connect(self._on_debug_variables_changed)
        self.stage_debugger.playtest_with_overrides_requested.connect(self._playtest_with_overrides)
        dbg_layout.addWidget(self.stage_debugger, 1)
        self.center_stage_splitter.addWidget(debugger_card)
        self.center_stage_splitter.setSizes([380, 290])
        self.story_splitter.addWidget(self.center_stage_splitter)

        # Column 4: Context-Sensitive Property Inspector + Node Choices/Variables/Edges
        col4_split = QSplitter(Qt.Orientation.Vertical)
        col4_split.setMinimumWidth(280)
        self.inspector_col = col4_split

        self.item_inspector = ItemPropertyInspector(self)
        self.item_inspector.item_modified.connect(self._on_inspector_item_modified)
        self.item_inspector.voice_action_requested.connect(self.set_dialogue_voice)
        self.item_inspector.sprite_switch_requested.connect(self.switch_sprite)
        self.item_inspector.edit_dialog_requested.connect(self.edit_item)
        self.item_inspector.background_pick_requested.connect(self.pick_background_asset)
        self.item_inspector.background_clear_requested.connect(self.clear_background_asset)
        self.item_inspector.audio_pick_requested.connect(self.pick_audio_asset)
        self.item_inspector.audio_preview_requested.connect(self.preview_selected_item_audio)
        self.item_inspector.replay_requested.connect(self.replay_selected_block)
        col4_split.addWidget(self.item_inspector)

        self.inspector_tabs = QTabWidget()

        vars_tab = QWidget()
        vars_layout = QVBoxLayout(vars_tab)
        choice_title = QLabel("分支选项（本节点局部 choice 变量）")
        choice_title.setProperty("sectionTitle", True)
        vars_layout.addWidget(choice_title)
        self.choices_list = QListWidget()
        self.choices_list.setMaximumHeight(110)
        vars_layout.addWidget(self.choices_list)
        choice_actions = QHBoxLayout()
        for label, handler in (
            ("添加选项", self.add_choice),
            ("编辑选项", self.edit_choice),
            ("删除选项", self.remove_choice),
        ):
            button = QPushButton(label)
            button.clicked.connect(handler)
            choice_actions.addWidget(button)
        vars_layout.addLayout(choice_actions)

        local_title = QLabel("本节点局部变量")
        local_title.setProperty("sectionTitle", True)
        vars_layout.addWidget(local_title)
        self.local_vars_list = QListWidget()
        self.local_vars_list.setMaximumHeight(110)
        vars_layout.addWidget(self.local_vars_list)
        local_actions = QHBoxLayout()
        for label, handler in (
            ("新建局部", self.add_local_variable),
            ("编辑局部", self.edit_local_variable),
            ("删除局部", self.delete_local_variable),
        ):
            button = QPushButton(label)
            button.clicked.connect(handler)
            local_actions.addWidget(button)
        vars_layout.addLayout(local_actions)

        global_title = QLabel("项目全局变量")
        global_title.setProperty("sectionTitle", True)
        vars_layout.addWidget(global_title)
        self.global_vars_list = QListWidget()
        vars_layout.addWidget(self.global_vars_list, 1)
        manage_global_btn = QPushButton("管理全部变量（全局 / 局部）")
        manage_global_btn.clicked.connect(self.manage_variables)
        vars_layout.addWidget(manage_global_btn)
        self.inspector_tabs.addTab(vars_tab, "变量与选项")

        edges_tab = QWidget()
        self.edges_tab = edges_tab
        edges_layout = QVBoxLayout(edges_tab)
        self.leaf_hint = QLabel()
        self.leaf_hint.setWordWrap(True)
        self.leaf_hint.setStyleSheet("color: #D97706; font-size: 12px;")
        edges_layout.addWidget(self.leaf_hint)
        self.edges_list = QListWidget()
        edges_layout.addWidget(self.edges_list, 1)
        edge_actions = QHBoxLayout()
        for label, handler in (
            ("条件", self.edit_edge_condition),
            ("添加变更", self.add_edge_effect),
            ("移除变更", self.remove_edge_effect),
            ("删除连接", self.delete_edge),
        ):
            button = QPushButton(label)
            button.clicked.connect(handler)
            edge_actions.addWidget(button)
        edges_layout.addLayout(edge_actions)
        self.inspector_tabs.addTab(edges_tab, "后继连接")

        col4_split.addWidget(self.inspector_tabs)
        col4_split.setSizes([250, 380])
        self.story_splitter.addWidget(col4_split)
        self.story_splitter.setSizes([210, 420, 460, 320])
        return container

    def _make_narrative_map_tab(self):
        container = QWidget()
        outer = QVBoxLayout(container)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(6)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(5)
        for label, handler in (
            ("新建节点", self.add_node),
            ("改名", self.rename_node),
            ("复制", self.copy_node),
            ("删除", self.delete_node),
            ("连接节点", self.connect_nodes),
            ("设为开场", self.set_start),
            ("设为/取消结局", self.set_ending),
            ("片尾视频", self.set_credits_video),
            ("全局变量", self.manage_variables),
            ("检查分支", self.retry_branch_check),
        ):
            button = QPushButton(label)
            button.clicked.connect(handler)
            toolbar.addWidget(button)

        sep = QFrame()
        sep.setProperty("toolbarSep", True)
        sep.setFixedHeight(22)
        toolbar.addWidget(sep)

        auto_layout_btn = QPushButton("✨ 自动排版")
        auto_layout_btn.setProperty("accent", True)
        auto_layout_btn.clicked.connect(self.auto_layout_graph)
        toolbar.addWidget(auto_layout_btn)

        fit_btn = QPushButton("适应画布")
        fit_btn.clicked.connect(self.fit_graph_view)
        toolbar.addWidget(fit_btn)

        zoom_in_btn = QPushButton("放大")
        zoom_in_btn.clicked.connect(lambda: self._zoom_graph(1.18))
        toolbar.addWidget(zoom_in_btn)

        zoom_out_btn = QPushButton("缩小")
        zoom_out_btn.clicked.connect(lambda: self._zoom_graph(1.0 / 1.18))
        toolbar.addWidget(zoom_out_btn)

        debug_btn = QPushButton("调试预览")
        debug_btn.clicked.connect(self.preview_debug)
        toolbar.addWidget(debug_btn)
        toolbar.addStretch()
        outer.addLayout(toolbar)

        self.map_diagnostics_label = QLabel(
            "叙事地图：拖拽平移 · 滚轮缩放 · 从右侧橙点拖线连接 · 双击节点卡片直接编辑剧本"
        )
        self.map_diagnostics_label.setProperty("muted", True)
        outer.addWidget(self.map_diagnostics_label)

        self.scene = QGraphicsScene()
        self.graph = InteractiveGraphView(self.scene, dark=self.studio_theme == "dark")
        outer.addWidget(self.graph, 1)
        return container

    def _toggle_embedded_preview(self, checked: bool):
        self.embedded_stage_box.setVisible(checked)

    def _sync_history_controls(self):
        can_undo = self.undo_history.can_undo
        can_redo = self.undo_history.can_redo
        if hasattr(self, "undo_action"):
            self.undo_action.setEnabled(can_undo)
        if hasattr(self, "redo_action"):
            self.redo_action.setEnabled(can_redo)
        if hasattr(self, "undo_btn"):
            self.undo_btn.setEnabled(can_undo)
        if hasattr(self, "redo_btn"):
            self.redo_btn.setEnabled(can_redo)

    def _apply_history_snapshot(self, snapshot: dict):
        if self.project is None or self.editor is None:
            return
        selected_node = self.current_node()
        selected_node_id = selected_node["id"] if selected_node else None
        selected_row = self.items_list.currentRow()
        self._restoring_history = True
        try:
            self.project.clear()
            self.project.update(snapshot)
            self.editor.bump_version()
            self.dirty = True
            self.update_title()
            self._configure_autosave()
            self.refresh_story(selected_node_id)
            if selected_row >= 0 and selected_row < self.items_list.count():
                self.items_list.setCurrentRow(selected_row)
            self.asset_panel.refresh()
            self.character_panel.refresh()
            self.text_panel.refresh()
            self.theme_panel.load_part()
            if self.tabs.currentWidget() is self.publish_panel:
                self.publish_panel.refresh()
            else:
                self.publish_panel.mark_stale()
            self.quick_composer.refresh_characters(self.project.get("characters", []))
            self.schedule_branch_check()
        finally:
            self._restoring_history = False
        self._sync_history_controls()

    def undo(self):
        if self.project is None:
            return
        snapshot = self.undo_history.undo()
        if snapshot is not None:
            self._apply_history_snapshot(snapshot)

    def redo(self):
        if self.project is None:
            return
        snapshot = self.undo_history.redo()
        if snapshot is not None:
            self._apply_history_snapshot(snapshot)

    def focus_quick_search(self):
        if not self.require_project():
            return
        self.tabs.setCurrentWidget(self.text_panel)
        self.text_panel.query.setFocus()
        self.text_panel.query.selectAll()

    def open_search_replace_dialog(self):
        if not self.require_project():
            return
        dialog = SearchReplaceDialog(self.project, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.applied_count > 0:
            selected = self.current_node()
            node_id = selected["id"] if selected else None
            self.mark_dirty()
            self.refresh_story(node_id)
            self.text_panel.refresh()
            if self.tabs.currentWidget() is self.publish_panel:
                self.publish_panel.refresh()
            else:
                self.publish_panel.mark_stale()
            self.update_live_preview()
            self.statusBar().showMessage(f"全局替换完成：共替换 {dialog.applied_count} 处", 5000)

    def open_live_preview(self):
        self.update_live_preview()
        self.live_preview_window.show()
        self.live_preview_window.raise_()
        self.live_preview_window.activateWindow()

    def step_live_preview(self, delta: int):
        count = self.items_list.count()
        if count == 0:
            return
        current = self.items_list.currentRow()
        if current < 0:
            target = 0 if delta > 0 else count - 1
        else:
            target = max(0, min(count - 1, current + delta))
        self.items_list.setCurrentRow(target)

    def update_title(self):
        title = self.project["title"] if self.project else "未打开项目"
        self.setWindowTitle(f"GalGame Maker · {title}{' *' if self.dirty else ''}")
        if hasattr(self, "header_project_label"):
            self.header_project_label.setText(f"{title}{' *' if self.dirty else ''}")

    def mark_dirty(self, coalesce_key: str | None = None):
        self.dirty = True
        if self.editor is not None:
            self.editor.bump_version()
        if self.project is not None and not self._restoring_history:
            self.undo_history.record(self.project, coalesce_key=coalesce_key)
            self._sync_history_controls()
            self.quick_composer.refresh_characters(self.project.get("characters", []))
        self.update_title()
        if self.project is not None:
            self.schedule_branch_check()

    def require_project(self) -> bool:
        if self.project is not None:
            return True
        QMessageBox.information(self, "项目", "请先新建或打开项目")
        return False

    def _change_project(self) -> bool:
        self.autosave_timer.stop()
        if self.dirty:
            result = QMessageBox.question(
                self, "未保存修改", "当前项目有未保存的修改，是否先保存？",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
            )
            if result == QMessageBox.StandardButton.Cancel:
                self._configure_autosave()
                return False
            if result == QMessageBox.StandardButton.Yes:
                if not self.save():
                    self._configure_autosave()
                    return False
            elif result == QMessageBox.StandardButton.No:
                self._unload_project()
                return True
        return True

    def _unload_project(self):
        self.autosave_timer.stop()
        self._stop_branch_worker()
        if self.editor is not None:
            self.editor.close()
            self.editor = None
        self.asset_panel.stop_media()
        self.inline_audio_player.stop()
        if not self.inline_audio_player.source().isEmpty():
            self.inline_audio_player.setSource(QUrl())
        preview_win = getattr(self, "preview_window", None)
        if preview_win is not None:
            preview_win.close()
            self.preview_window = None
        self.live_preview_window.hide()
        self.live_preview.clear_cache()
        self.embedded_preview.clear_cache()
        self.item_inspector.clear_cache()
        self.block_delegate.clear_cache()
        self.debug_var_overrides.clear()
        self.stage_debugger.clear_variable_overrides()
        self.stage_debugger.clear()
        self.branch_cache.clear()
        self.root = None
        self.project = None
        self._is_bundled_example = False
        self.dirty = False
        self.undo_history.reset(None)
        self._sync_history_controls()
        self.quick_composer.refresh_characters([])
        self.refresh_story()
        self.asset_panel.refresh()
        self.character_panel.refresh()
        self.text_panel.refresh()
        self.version_panel.refresh()
        self.publish_panel.mark_stale()
        self.update_title()
        self._configure_autosave()

    def new_project(self):
        if not self._change_project():
            return
        self._unload_project()
        self.welcome_hub.start_wizard()
        self.root_stack.setCurrentWidget(self.welcome_hub)

    def return_to_home(self):
        if not self._change_project():
            return
        self._unload_project()
        self.welcome_hub.refresh_projects(self.studio_config)
        self.welcome_hub.show_home()
        self.root_stack.setCurrentWidget(self.welcome_hub)

    def open_project_settings(self):
        if not self.require_project():
            return
        dialog = ProjectSettingsDialog(self.project, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        new_title, new_settings = dialog.result_title_and_settings()
        self.project["title"] = new_title
        self.project["settings"] = new_settings
        self.mark_dirty()
        self._configure_autosave()
        self.update_live_preview()
        if self._persist_config and self.root is not None:
            record_recent_project(self.studio_config, self.root, new_title)
            self._save_studio_config()
            self.welcome_hub.refresh_projects(self.studio_config)

    def _configure_autosave(self):
        if self.project is None:
            self.autosave_timer.stop()
            self.autosave_status_label.setText("自动保存：未打开项目")
            return
        if self._is_bundled_example:
            self.autosave_timer.stop()
            self.autosave_status_label.setText("只读示例模式（已关闭自动保存）")
            return
        settings = normalized_project_settings(self.project)
        if settings["autosave_enabled"]:
            interval_ms = max(10, int(settings["autosave_interval_sec"])) * 1000
            self.autosave_timer.start(interval_ms)
            self.autosave_status_label.setText("自动保存已开启")
        else:
            self.autosave_timer.stop()
            self.autosave_status_label.setText("自动保存已关闭")

    def _perform_autosave(self) -> bool:
        if self.project is None or self.root is None or not self.dirty or self._is_bundled_example:
            return False
        try:
            save_project(
                self.root,
                self.project,
                record_version=True,
                version_label="自动保存",
                auto_version=True,
                skip_if_unchanged=True,
                max_auto_versions=20,
                verify_existing_blobs=False,
            )
        except (OSError, ValueError):
            self.autosave_status_label.setText("自动保存失败")
            return False
        self.dirty = False
        self.update_title()
        self.version_panel.refresh()
        stamp = datetime.now().strftime("%H:%M")
        self.autosave_status_label.setText(f"自动保存已开启 · 已于 {stamp} 保存")
        return True

    def open_project(self):
        if not self._change_project():
            return
        self.autosave_timer.stop()
        try:
            folder = QFileDialog.getExistingDirectory(self, "打开项目文件夹")
            if not folder:
                if self.project is None:
                    self.welcome_hub.refresh_projects(self.studio_config)
                    self.welcome_hub.show_home()
                    self.root_stack.setCurrentWidget(self.welcome_hub)
                return
            try:
                project = load_project(folder)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "打开失败", str(error))
                if self.project is None:
                    self.welcome_hub.refresh_projects(self.studio_config)
                    self.welcome_hub.show_home()
                    self.root_stack.setCurrentWidget(self.welcome_hub)
                return
            self.set_project(Path(folder), project)
        finally:
            self._configure_autosave()

    def set_project(self, root: Path, project: dict):
        self._stop_branch_worker()
        if self.editor is not None:
            self.editor.close()
        self.inline_audio_player.stop()
        self.debug_var_overrides.clear()
        self.stage_debugger.clear_variable_overrides()
        self.stage_debugger.clear()
        self.branch_cache.clear()
        self.live_preview.clear_cache()
        self.embedded_preview.clear_cache()
        self.item_inspector.clear_cache()
        self.block_delegate.clear_cache()
        self.root = root
        self.project = project
        try:
            self._is_bundled_example = root.resolve() == example_story_path().resolve()
        except OSError:
            self._is_bundled_example = False
        self.editor = ProjectEditor(
            project,
            index_path=None if self._is_bundled_example else root / ".cache" / "search_index.sqlite",
        )
        self.editor.sync_search_index(force_version=True)
        self.undo_history.reset(project)
        self._sync_history_controls()
        self.dirty = False
        self.update_title()
        self.node_filter_input.clear()
        self.quick_composer.refresh_characters(project.get("characters", []))
        self.refresh_story()
        self.asset_panel.refresh()
        self.character_panel.refresh()
        self.text_panel.refresh()
        self.theme_panel.load_part()
        self.version_panel.refresh()
        if self.tabs.currentWidget() is self.publish_panel:
            self.publish_panel.refresh()
        else:
            self.publish_panel.mark_stale()
        self.root_stack.setCurrentWidget(self.workspace_widget)
        self._configure_autosave()
        if self._persist_config:
            record_recent_project(self.studio_config, root, project["title"])
            self._save_studio_config()
            self.welcome_hub.refresh_projects(self.studio_config)
        self.schedule_branch_check()

    def _stop_branch_worker(self):
        self.branch_check_timer.stop()
        self._branch_recheck_needed = False
        if self._branch_worker is not None:
            if self._branch_worker.isRunning():
                self._branch_worker.wait(3000)
            self._branch_worker = None

    def schedule_branch_check(self):
        if self.project is None:
            self.branch_status_label.setText("分支检查：未打开项目")
            return
        self.branch_check_timer.start()
        self.update_branch_status_label()

    def retry_branch_check(self):
        if not self.require_project():
            return
        self._start_background_branch_check(force_all=True)

    def _start_background_branch_check(self, force_all: bool = False):
        if self.project is None:
            return
        if self._branch_worker is not None and self._branch_worker.isRunning():
            self._branch_recheck_needed = True
            return
        pending_ids = []
        for node in self.project["nodes"]:
            state = self.branch_cache.get_node_state(self.project, node["id"])
            if force_all or state.status in {"pending", "incomplete"}:
                pending_ids.append(node["id"])
        if not pending_ids:
            self.update_branch_status_label()
            return
        self.branch_status_label.setText(f"分支检查中（待查 {len(pending_ids)} 节点）...")
        worker = BranchCheckWorker(
            deepcopy(self.project),
            self.branch_cache.snapshot_pairs(),
            node_ids=pending_ids,
            parent=self,
        )
        worker.batch_finished.connect(self._on_branch_batch_finished)
        self._branch_worker = worker
        worker.start()

    def _on_branch_batch_finished(self, states: dict[str, NodeCheckState], pairs: dict):
        self._branch_worker = None
        if self.project is None:
            return
        self.branch_cache.merge_node_states(self.project, states, pairs)
        self.update_branch_status_label()
        self.draw_graph()
        still_pending = any(
            self.branch_cache.get_node_state(self.project, node["id"]).status == "pending"
            for node in self.project["nodes"]
        )
        if self._branch_recheck_needed or still_pending:
            self._branch_recheck_needed = False
            self.branch_check_timer.start()

    def update_branch_status_label(self):
        if self.project is None:
            self.branch_status_label.setText("分支检查：未打开项目")
            return
        nodes = self.project["nodes"]
        if not nodes:
            self.branch_status_label.setText("分支检查：无节点")
            return
        conflicts = 0
        incomplete = 0
        pending = 0
        for node in nodes:
            status = self.branch_cache.get_node_state(self.project, node["id"]).status
            if status == "conflict":
                conflicts += 1
            elif status == "incomplete":
                incomplete += 1
            elif status == "pending":
                pending += 1
        if conflicts:
            self.branch_status_label.setText(f"分支检查：{conflicts} 个节点存在冲突")
        elif incomplete:
            self.branch_status_label.setText(f"分支检查：{incomplete} 个节点未完成")
        elif pending:
            self.branch_status_label.setText(f"分支检查：待检查 {pending} 节点")
        else:
            self.branch_status_label.setText(f"分支检查：全部通过（{len(nodes)} 节点）")

    def save_copy_to(self, target_dir: Path | str) -> bool:
        if not self.require_project() or self.project is None or self.root is None:
            return False
        dest = Path(target_dir)
        try:
            if dest.resolve() == example_story_path().resolve():
                QMessageBox.warning(self, "另存失败", "不能覆盖内置示例项目目录，请选择其他文件夹。")
                return False
        except OSError:
            pass
        if dest.exists():
            if not dest.is_dir() or any(dest.iterdir()):
                QMessageBox.warning(self, "另存失败", "目标位置已存在文件或非空文件夹，请选择空白目录。")
                return False
        created_dest = not dest.exists()
        try:
            shutil.copytree(
                self.root,
                dest,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns(".versions", ".cache"),
            )
            save_project(
                dest,
                self.project,
                record_version=True,
                version_label="保存快照",
                auto_version=False,
                skip_if_unchanged=True,
            )
        except (OSError, ValueError) as error:
            if created_dest and dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            QMessageBox.warning(self, "另存失败", str(error))
            return False
        self.root = dest.resolve()
        self._is_bundled_example = False
        if self.editor is not None:
            self.editor.close()
        self.editor = ProjectEditor(
            self.project,
            index_path=self.root / ".cache" / "search_index.sqlite",
        )
        self.editor.sync_search_index(force_version=True)
        self.dirty = False
        self.update_title()
        self._configure_autosave()
        self.version_panel.refresh()
        if self._persist_config:
            record_recent_project(self.studio_config, self.root, self.project["title"])
            self._save_studio_config()
            self.welcome_hub.refresh_projects(self.studio_config)
        return True

    def save(self) -> bool:
        if not self.require_project():
            return False
        if self._is_bundled_example:
            QMessageBox.information(
                self,
                "只读示例项目",
                "内置示例为只读模式，不能直接覆盖原示例目录。\n请选择一个新的空白文件夹另存为可编辑副本。",
            )
            folder = QFileDialog.getExistingDirectory(self, "另存示例项目副本")
            if not folder:
                return False
            return self.save_copy_to(Path(folder))
        try:
            save_project(
                self.root,
                self.project,
                record_version=True,
                version_label="保存快照",
                auto_version=False,
                skip_if_unchanged=True,
            )
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "保存失败", str(error))
            return False
        self.dirty = False
        self.update_title()
        self.version_panel.refresh()
        if self._persist_config and self.root is not None and self.project is not None:
            record_recent_project(self.studio_config, self.root, self.project["title"])
            self._save_studio_config()
            self.welcome_hub.refresh_projects(self.studio_config)
        return True

    def current_node(self) -> dict | None:
        item = self.nodes_list.currentItem()
        if item is None or self.editor is None:
            return None
        return self.editor.node(item.data(Qt.ItemDataRole.UserRole))

    def select_node(self, node_id: str):
        for index in range(self.nodes_list.count()):
            item = self.nodes_list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == node_id:
                self.nodes_list.setCurrentItem(item)
                return

    def _filter_nodes_list(self, query: str = "") -> None:
        needle = query.strip().casefold()
        for idx in range(self.nodes_list.count()):
            item = self.nodes_list.item(idx)
            matches = not needle or needle in item.text().casefold()
            item.setHidden(not matches)

    def refresh_story(self, selected_id: str | None = None):
        self.nodes_list.blockSignals(True)
        self.nodes_list.clear()
        if self.project:
            for node in self.project["nodes"]:
                prefix = "▶ " if node["id"] == self.project["start_node_id"] else (
                    "🏁 " if node.get("ending") is not None else ""
                )
                label = f"{prefix}{node['name']}"
                if node["id"] == self.project["start_node_id"]:
                    label += " · 开场"
                if node.get("ending") is not None:
                    label += " · 结局"
                label += f" ({len(node.get('items', []))} 块)"
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, node["id"])
                self.nodes_list.addItem(item)
            self.outline_count_label.setText(f"{len(self.project['nodes'])} 节点")
        else:
            self.outline_count_label.setText("0 节点")
        self.nodes_list.blockSignals(False)
        self._filter_nodes_list(self.node_filter_input.text())
        self.draw_graph()
        if selected_id:
            self.select_node(selected_id)
        elif self.nodes_list.count():
            self.nodes_list.setCurrentRow(0)
        else:
            self.items_list.clear()
            self.on_node_selected(None, None)

    def open_node_in_script_editor(self, node_id: str) -> None:
        if self.project is None:
            return
        self.select_node(node_id)
        self.tabs.setCurrentWidget(self.story_tab)

    def jump_to_block(self, node_id: str, item_id: str) -> None:
        if self.project is None or self.editor is None:
            return
        self.tabs.setCurrentWidget(self.story_tab)
        self.select_node(node_id)
        node = self.current_node()
        if node is None or node["id"] != node_id:
            return
        for idx, entry in enumerate(node.get("items", [])):
            if entry["id"] == item_id:
                self.items_list.setCurrentRow(idx)
                break

    def jump_to_edge_source(self, node_id: str, edge_id: str) -> None:
        if self.project is None:
            return
        self.tabs.setCurrentWidget(self.story_tab)
        self.select_node(node_id)
        node = self.current_node()
        if node is None or node["id"] != node_id:
            return
        self.inspector_tabs.setCurrentWidget(self.edges_tab)
        for row_idx in range(self.edges_list.count()):
            row = self.edges_list.item(row_idx)
            if row is not None and row.data(Qt.ItemDataRole.UserRole) == edge_id:
                self.edges_list.setCurrentRow(row_idx)
                break

    def auto_layout_graph(self) -> None:
        if not self.require_project():
            return
        positions = compute_dag_layout(self.project)
        self.project.setdefault("editor", {})["node_positions"] = positions
        self.mark_dirty()
        self.draw_graph()
        self.fit_graph_view()

    def fit_graph_view(self) -> None:
        rect = self.scene.itemsBoundingRect()
        if rect.isEmpty():
            return
        self.graph.resetTransform()
        self.graph._zoom = 1.0
        self.graph.fitInView(rect.adjusted(-60, -60, 60, 60), Qt.AspectRatioMode.KeepAspectRatio)
        self.graph._zoom = max(0.35, min(2.4, self.graph.transform().m11()))

    def _zoom_graph(self, factor: float) -> None:
        new_zoom = self.graph._zoom * factor
        if 0.35 <= new_zoom <= 2.4:
            self.graph._zoom = new_zoom
            self.graph.scale(factor, factor)

    def draw_graph(self):
        self.scene.clear()
        self._node_shapes: dict[str, StoryNodeItem] = {}
        if not self.project:
            return
        positions = self.project.get("editor", {}).get("node_positions", {})
        outgoing_counts = {node["id"]: 0 for node in self.project["nodes"]}
        for edge in self.project["edges"]:
            if edge["from_node_id"] in outgoing_counts:
                outgoing_counts[edge["from_node_id"]] += 1
        current = self.current_node()
        current_id = current["id"] if current else None
        for index, node in enumerate(self.project["nodes"]):
            point = positions.get(node["id"], {"x": index % 4 * 280, "y": index // 4 * 155})
            state = self.branch_cache.get_node_state(self.project, node["id"])
            is_start = node["id"] == self.project.get("start_node_id")
            is_ending = node.get("ending") is not None
            is_unended_leaf = (not is_ending) and outgoing_counts.get(node["id"], 0) == 0
            shape = StoryNodeItem(
                self, node, point["x"], point["y"],
                status=state.status,
                is_start=is_start,
                is_ending=is_ending,
                is_unended_leaf=is_unended_leaf,
            )
            if node["id"] == current_id:
                shape.setSelected(True)
            self.scene.addItem(shape)
            self._node_shapes[node["id"]] = shape
        nodes_by_id = {n["id"]: n for n in self.project["nodes"]}
        for edge in self.project["edges"]:
            source = self._node_shapes.get(edge["from_node_id"])
            target = self._node_shapes.get(edge["to_node_id"])
            if source is None or target is None:
                continue
            src_node = nodes_by_id.get(edge["from_node_id"], {})
            cond = edge.get("condition")
            if cond is None:
                label = "自动衔接"
            else:
                try:
                    label = format_condition(cond, self.project["variables"], src_node.get("choices", []))
                except (KeyError, TypeError, ValueError):
                    label = "条件失效"
            src_state = self.branch_cache.get_node_state(self.project, edge["from_node_id"])
            is_conflict = (
                src_state.status == "conflict"
                and src_state.conflict_edges is not None
                and edge["id"] in src_state.conflict_edges
            )
            wire = StoryEdgeItem(source, target, label=label, conflict=is_conflict)
            self.scene.addItem(wire)
        bounds = self.scene.itemsBoundingRect().adjusted(-200, -200, 200, 200)
        if not bounds.isEmpty():
            self.scene.setSceneRect(bounds)
        if hasattr(self, "map_diagnostics_label"):
            ending_count = sum(1 for n in self.project["nodes"] if n.get("ending") is not None)
            unended = sum(
                1 for n in self.project["nodes"]
                if n.get("ending") is None and outgoing_counts.get(n["id"], 0) == 0
            )
            conflicts = sum(
                1 for n in self.project["nodes"]
                if self.branch_cache.get_node_state(self.project, n["id"]).status == "conflict"
            )
            self.map_diagnostics_label.setText(
                f"叙事地图 · {len(self.project['nodes'])} 节点 · {len(self.project['edges'])} 连线 · "
                f"{ending_count} 结局 · {unended} 未设结局终点 · {conflicts} 冲突（双击卡片编辑剧本）"
            )

    def _build_block_meta(self, item: dict) -> dict:
        assets = {a["id"]: a for a in self.project["assets"]} if self.project else {}
        chars = {c["id"]: c["name"] for c in self.project["characters"]} if self.project else {}
        kind = item["type"]
        meta: dict = {
            "id": item["id"],
            "type": kind,
            "root": self.root,
            "text": item.get("text", ""),
            "slot": item.get("slot", "center"),
            "scale_pct": (item.get("placement") or {}).get("scale_pct", 100),
            "loop": item.get("loop", True),
            "volume_pct": item.get("volume_pct", 100),
        }
        if kind == "dialogue":
            meta["speaker"] = chars.get(item.get("character_id"), "未知角色")
            meta["has_voice"] = bool(item.get("voice_asset_id"))
        aid = item.get("asset_id")
        if aid and aid in assets:
            asset = assets[aid]
            meta["asset_id"] = aid
            meta["asset_name"] = asset["name"]
            meta["asset_path"] = asset["path"]
            meta["asset_sha"] = asset.get("sha256", "")
        elif aid:
            meta["asset_id"] = aid
            meta["asset_name"] = "缺失素材"
        if kind in PERFORMANCE_ITEM_TYPES:
            for key, default_val in default_performance_fields(kind).items():
                meta[key] = item.get(key, default_val)
        return meta

    def _refresh_block_row(self, row: int, item: dict) -> None:
        row_item = self.items_list.item(row)
        if row_item is not None:
            row_item.setText(self._format_item_label(item))
            row_item.setData(BLOCK_META_ROLE, self._build_block_meta(item))

    def _format_item_label(self, item: dict) -> str:
        kind = item["type"]
        prefix = ITEM_TYPE_LABELS.get(kind, kind)
        assets = {a["id"]: a["name"] for a in self.project["assets"]} if self.project else {}
        chars = {c["id"]: c["name"] for c in self.project["characters"]} if self.project else {}
        if kind == "dialogue":
            speaker = chars.get(item.get("character_id"), "未知角色")
            voice_id = item.get("voice_asset_id")
            voice = f" [语音：{assets.get(voice_id, '缺失素材')}]" if voice_id else ""
            return f"{prefix} · {speaker}：{strip_rich_tags(item['text'])[:36]}{voice}"
        if kind == "narration":
            return f"{prefix} · {strip_rich_tags(item['text'])[:42]}"
        if kind == "set_background":
            aid = item.get("asset_id")
            return f"{prefix} · {assets.get(aid, '清除背景') if aid else '清除背景'}"
        if kind == "show_sprite":
            aid = item.get("asset_id")
            slot = item.get("slot", "center")
            return f"{prefix} [{slot}] · {assets.get(aid, '缺失素材')}"
        if kind == "hide_sprite":
            return f"{prefix} [{item.get('slot', 'center')}]"
        if kind in {"play_bgm", "play_sfx"}:
            aid = item.get("asset_id")
            return f"{prefix} · {assets.get(aid, '缺失素材')}"
        if kind in PERFORMANCE_ITEM_TYPES:
            return f"{prefix} · {format_performance_summary(item)}"
        return prefix

    def on_node_selected(self, current, previous, *, item_row: int | None = None):
        self.items_list.blockSignals(True)
        self.items_list.clear()
        node = self.current_node()
        if node is None:
            self.items_list.blockSignals(False)
            self.choices_list.clear()
            self.local_vars_list.clear()
            self.global_vars_list.clear()
            self.edges_list.clear()
            self.leaf_hint.clear()
            self.item_inspector.load_item(
                None,
                [],
                [],
                variables=self.project.get("variables", []) if self.project else [],
            )
            self.live_preview.set_state(self.root, self.project, None, {}, status_hint="未选中节点")
            self.embedded_preview.set_state(self.root, self.project, None, {}, status_hint="未选中节点")
            self.live_preview_window.step_label.setText("未选中节点")
            self.embedded_step_label.setText("所见即所得舞台预览 · 未选中节点")
            self.stage_debugger.clear()
            return
        for item in node["items"]:
            row = QListWidgetItem(self._format_item_label(item))
            row.setData(Qt.ItemDataRole.UserRole, item["id"])
            row.setData(BLOCK_META_ROLE, self._build_block_meta(item))
            self.items_list.addItem(row)
        self.items_list.blockSignals(False)
        if self.items_list.count():
            self.items_list.setCurrentRow(self.items_list.count() - 1 if item_row is None else item_row)
        else:
            self._on_item_row_changed(-1)
        self.refresh_node_variables(node)
        self.refresh_edges(node)

    def _available_variables_for_node(self, node_id: str) -> list[dict]:
        if self.project is None:
            return []
        return [
            var for var in self.project["variables"]
            if var.get("scope", "global") == "global" or var.get("node_id") == node_id
        ]

    def refresh_node_variables(self, node: dict | None = None):
        self.choices_list.clear()
        self.local_vars_list.clear()
        self.global_vars_list.clear()
        if self.project is None:
            return
        target = node if node is not None else self.current_node()
        if target is not None:
            for choice in target.get("choices", []):
                row = QListWidgetItem(f"choice is \"{choice['text']}\"")
                row.setData(Qt.ItemDataRole.UserRole, choice["id"])
                self.choices_list.addItem(row)
            for var in self.project["variables"]:
                if var.get("scope") == "local" and var.get("node_id") == target["id"]:
                    row = QListWidgetItem(f"{var['name']} ({var['type']}) = {var['initial_value']}")
                    row.setData(Qt.ItemDataRole.UserRole, var["id"])
                    self.local_vars_list.addItem(row)
        for var in self.project["variables"]:
            if var.get("scope", "global") == "global":
                row = QListWidgetItem(f"{var['name']} ({var['type']}) = {var['initial_value']}")
                row.setData(Qt.ItemDataRole.UserRole, var["id"])
                self.global_vars_list.addItem(row)
        self.item_inspector.set_variables(self.project.get("variables", []))

    def _on_item_row_changed(self, row: int = -1):
        node = self.current_node()
        if node is not None and self.project is not None and 0 <= row < len(node["items"]):
            self.item_inspector.load_item(
                node["items"][row],
                self.project.get("characters", []),
                self.project.get("assets", []),
                root=self.root,
                variables=self.project.get("variables", []),
            )
        else:
            self.item_inspector.load_item(
                None,
                self.project.get("characters", []) if self.project else [],
                self.project.get("assets", []) if self.project else [],
                root=self.root,
                variables=self.project.get("variables", []) if self.project else [],
            )
        self.update_live_preview()

    def _on_inspector_item_modified(self, item_id: str):
        node = self.current_node()
        if node is None:
            return
        for idx, entry in enumerate(node["items"]):
            if entry["id"] == item_id:
                self._refresh_block_row(idx, entry)
                break
        coalesce_key = getattr(self.item_inspector, "last_change_key", None)
        self.mark_dirty(coalesce_key=coalesce_key)
        self.update_live_preview()

    def _on_stage_sprite_selected(self, slot: str, item_id: str):
        node = self.current_node()
        if node is None or not item_id:
            return
        for idx, entry in enumerate(node["items"]):
            if entry["id"] == item_id:
                if self.items_list.currentRow() != idx:
                    self.items_list.setCurrentRow(idx)
                break

    def _on_stage_sprite_moved(self, slot: str, item_id: str, placement: dict):
        node = self.current_node()
        if node is None or self.project is None:
            return
        target = None
        if item_id:
            target = next((it for it in node["items"] if it["id"] == item_id), None)
        if target is None:
            # Fallback to the latest show_sprite in this slot up to current step.
            row_idx = self.items_list.currentRow()
            limit = len(node["items"]) if row_idx < 0 else row_idx + 1
            for it in reversed(node["items"][:limit]):
                if it["type"] == "show_sprite" and it.get("slot") == slot:
                    target = it
                    break
        if target is None:
            return
        target["placement"] = dict(placement)
        self.mark_dirty(coalesce_key=f"stage_move:{target['id']}")
        # Keep inspector spinboxes synced if this sprite item is currently selected.
        row = self.items_list.currentRow()
        if 0 <= row < len(node["items"]) and node["items"][row]["id"] == target["id"]:
            self._refresh_block_row(row, target)
            self.item_inspector.load_item(
                target,
                self.project.get("characters", []),
                self.project.get("assets", []),
                root=self.root,
                variables=self.project.get("variables", []),
            )
        self.update_live_preview()

    def _on_stage_dialogue_activated(self):
        self.item_inspector.focus_text_editor()

    def _on_block_double_clicked(self, _item=None):
        node = self.current_node()
        row = self.items_list.currentRow()
        if node is None or not 0 <= row < len(node["items"]):
            return
        entry = node["items"][row]
        if entry["type"] in {"dialogue", "narration"}:
            self.item_inspector.focus_text_editor()
        else:
            self.edit_item()

    def _on_debugger_op_scrubbed(self, row: int):
        if 0 <= row < self.items_list.count() and self.items_list.currentRow() != row:
            self.items_list.setCurrentRow(row)

    def _on_debug_variables_changed(self, overrides: dict):
        self.debug_var_overrides = dict(overrides)
        self.update_live_preview()

    def _playtest_with_overrides(self, overrides: dict):
        if not self.require_project():
            return
        node = self.current_node()
        if node is None:
            QMessageBox.information(self, "调试试玩", "请先选择一个剧情节点")
            return
        try:
            game = compile_game(self.project, self.root, branch_cache=self.branch_cache)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "无法预览", str(error))
            return
        inherit = self.inherit_prior_btn.isChecked() if hasattr(self, "inherit_prior_btn") else True
        state = resolve_stage_state(
            self.project,
            node["id"],
            limit=0,
            inherit_prior=inherit,
            var_overrides=overrides,
        )
        initial_pres = {
            "background_asset_id": state.background_id,
            "sprites": deepcopy(state.sprites),
            "bgm": deepcopy(state.bgm),
        }
        self.preview_window = PlayerWindow(
            game,
            self.root,
            start_node_id=node["id"],
            initial_variables=state.variables,
            auto_start=True,
            autosave=False,
            allow_manual_save=False,
            initial_presentation=initial_pres,
        )
        self.preview_window.show()

    def open_quick_insert_palette(self):
        if not self.require_project():
            return
        row = self.items_list.currentRow()
        dialog = QuickInsertPaletteDialog(has_selection=row >= 0, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.selected_action_id:
            return
        action_id = dialog.selected_action_id
        if action_id == "add_node":
            self.add_node()
            return
        if action_id == "add_choice":
            self.add_choice()
            return
        if action_id == "connect_nodes":
            self.connect_nodes()
            return
        if action_id == "batch_script":
            self.open_batch_script_dialog()
            return
        if self.current_node() is None:
            node = self.editor.add_node("开场")
            self.refresh_story(node["id"])
        pos = dialog.insert_position()
        insert_idx: int | None = None
        if row >= 0:
            if pos == "before":
                insert_idx = row
            elif pos == "after":
                insert_idx = row + 1
        self.add_item(index=insert_idx, preset_kind=action_id)

    def _on_quick_line_submitted(self, character_id: str | None, text: str):
        if not self.require_project():
            return
        node = self.current_node()
        if node is None:
            node = self.editor.add_node("开场")
            self.refresh_story(node["id"])
        if character_id:
            self.editor.add_item(node["id"], "dialogue", character_id=character_id, text=text)
        else:
            self.editor.add_item(node["id"], "narration", text=text)
        self.mark_dirty()
        new_row = len(node["items"]) - 1
        self.on_node_selected(None, None, item_row=new_row)
        self.draw_graph()

    def _on_quick_action(self, action_id: str):
        if not self.require_project():
            return
        if action_id == "batch_script":
            self.open_batch_script_dialog()
            return
        if self.current_node() is None:
            node = self.editor.add_node("开场")
            self.refresh_story(node["id"])
        self.add_item(preset_kind=action_id)

    def open_batch_script_dialog(self):
        if not self.require_project():
            return
        node = self.current_node()
        if node is None:
            node = self.editor.add_node("开场")
            self.refresh_story(node["id"])
        dialog = BatchScriptDialog(self.project.get("characters", []), parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        lines = dialog.parsed_lines()
        if not lines:
            return
        insert_at = None
        if dialog.insert_after_check.isChecked() and self.items_list.currentRow() >= 0:
            insert_at = self.items_list.currentRow() + 1
        created_items, created_chars = apply_quick_script(
            self.editor,
            node["id"],
            lines,
            create_missing_characters=dialog.auto_create_check.isChecked(),
            insert_at=insert_at,
        )
        if not created_items:
            return
        self.mark_dirty()
        if created_chars:
            self.character_panel.refresh()
        self.quick_composer.refresh_characters(self.project.get("characters", []))
        target_row = (insert_at + len(created_items) - 1) if insert_at is not None else (len(node["items"]) - 1)
        self.on_node_selected(None, None, item_row=target_row)
        self.draw_graph()

    def update_live_preview(self, *_):
        node = self.current_node()
        if node is None or self.project is None:
            self.live_preview.set_state(self.root, self.project, None, {})
            self.embedded_preview.set_state(self.root, self.project, None, {})
            self.live_preview_window.step_label.setText("未选中节点")
            self.embedded_step_label.setText("舞台预览 · 未选中节点")
            self.active_node_badge.setText("未选中节点")
            self.stage_debugger.clear()
            return
        items = node["items"]
        row_idx = self.items_list.currentRow()
        limit = len(items) if row_idx < 0 or row_idx >= len(items) else row_idx + 1
        inherit = self.inherit_prior_btn.isChecked() if hasattr(self, "inherit_prior_btn") else True
        state = resolve_stage_state(
            self.project,
            node["id"],
            limit=limit,
            inherit_prior=inherit,
            var_overrides=self.debug_var_overrides,
        )
        node_flags = []
        if node["id"] == self.project.get("start_node_id"):
            node_flags.append("开场")
        if node.get("ending") is not None:
            node_flags.append("结局")
        flag_str = f" · {' / '.join(node_flags)}" if node_flags else ""
        self.active_node_badge.setText(f"{node['name']}{flag_str} ({len(items)} 块)")

        hint = f"节点「{node['name']}」· 第 {limit}/{len(items)} 步"
        if not items:
            hint = f"节点「{node['name']}」（暂无演出条目）"
        self.live_preview_window.step_label.setText(hint)
        self.embedded_step_label.setText(f"舞台预览 · {hint}")
        self.live_preview.set_state(
            self.root,
            self.project,
            state.background_id,
            state.sprites,
            speaker=state.speaker,
            dialogue_text=state.dialogue_text,
            status_hint=hint,
            choices=state.choices,
            curtain=state.curtain,
            camera=state.camera,
            particle=state.particle,
            screen_filter=state.screen_filter,
            active_character_id=state.active_character_id,
        )
        self.embedded_preview.set_state(
            self.root,
            self.project,
            state.background_id,
            deepcopy(state.sprites),
            speaker=state.speaker,
            dialogue_text=state.dialogue_text,
            status_hint=hint,
            choices=state.choices,
            curtain=deepcopy(state.curtain),
            camera=deepcopy(state.camera),
            particle=deepcopy(state.particle),
            screen_filter=deepcopy(state.screen_filter),
            active_character_id=state.active_character_id,
        )
        self.stage_debugger.update_state(
            state,
            self.project,
            inherit_prior=inherit,
            branch_status_text=self.branch_status_label.text(),
        )

    def refresh_edges(self, node: dict):
        selected = self.current_edge()
        selected_id = selected["id"] if selected else None
        self.edges_list.clear()
        names = {entry["id"]: entry["name"] for entry in self.project["nodes"]}
        for edge in self.project["edges"]:
            if edge["from_node_id"] != node["id"]:
                continue
            condition = edge["condition"]
            try:
                expression = (
                    format_condition(condition, self.project["variables"], node.get("choices", []))
                    if condition is not None else "自动衔接"
                )
            except (KeyError, TypeError, ValueError):
                expression = "条件引用失效"
            effect_count = len(edge.get("effects", []))
            suffix = f" · {effect_count} 项变量变化" if effect_count else ""
            row = QListWidgetItem(
                f"{names.get(edge['to_node_id'], '缺失节点')} · {expression}{suffix}"
            )
            row.setData(Qt.ItemDataRole.UserRole, edge["id"])
            self.edges_list.addItem(row)
            if edge["id"] == selected_id:
                self.edges_list.setCurrentItem(row)
        if self.edges_list.count() == 0 and node.get("ending") is None:
            self.leaf_hint.setText(
                "提示：此节点暂无后继（终点节点），可点「设为/取消结局」设为结局，或从节点右侧橙点拖线连接下一节点。"
            )
        elif node.get("ending") is not None:
            self.leaf_hint.setText("当前节点已设为结局（播完演出后结束故事或播放片尾）。")
        else:
            self.leaf_hint.clear()

    def current_edge(self) -> dict | None:
        row = self.edges_list.currentItem()
        if row is None or self.project is None:
            return None
        edge_id = row.data(Qt.ItemDataRole.UserRole)
        return next(
            (edge for edge in self.project["edges"] if edge["id"] == edge_id), None,
        )

    def add_node(self):
        if not self.require_project():
            return
        name, accepted = QInputDialog.getText(self, "新建节点", "节点名称")
        if accepted and name.strip():
            node = self.editor.add_node(name.strip())
            self.mark_dirty()
            self.refresh_story(node["id"])

    def copy_node(self):
        node = self.current_node()
        if node is None:
            return
        duplicate = self.editor.copy_node(node["id"])
        positions = self.project.setdefault("editor", {}).setdefault("node_positions", {})
        orig_pos = positions.get(node["id"])
        if orig_pos is None and hasattr(self, "_node_shapes") and node["id"] in self._node_shapes:
            shape = self._node_shapes[node["id"]]
            orig_pos = {"x": round(shape.x()), "y": round(shape.y())}
        if orig_pos is not None:
            positions[duplicate["id"]] = {"x": orig_pos["x"] + 250, "y": orig_pos["y"] + 40}
        self.mark_dirty()
        self.refresh_story(duplicate["id"])
        if hasattr(self, "_node_shapes") and duplicate["id"] in self._node_shapes:
            self.graph.ensureVisible(self._node_shapes[duplicate["id"]])

    def rename_node(self):
        node = self.current_node()
        if node is None:
            return
        name, accepted = QInputDialog.getText(
            self, "节点改名", "名称", text=node["name"],
        )
        if accepted and name.strip():
            node["name"] = name.strip()
            self.mark_dirty()
            self.refresh_story(node["id"])

    def delete_node(self):
        node = self.current_node()
        if node is None:
            return
        answer = QMessageBox.question(
            self, "删除节点", f"删除「{node['name']}」及连接？",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        node_id = node["id"]
        self.project["nodes"].remove(node)
        self.project["edges"] = [
            edge for edge in self.project["edges"]
            if edge["from_node_id"] != node_id and edge["to_node_id"] != node_id
        ]
        if self.project["start_node_id"] == node_id:
            self.project["start_node_id"] = None
        self.project.get("editor", {}).get("node_positions", {}).pop(node_id, None)
        self.mark_dirty()
        self.refresh_story()
        self.text_panel.refresh()

    def quick_connect_nodes(self, source_id: str, target_id: str):
        if self.project is None or self.editor is None:
            return
        source = self.editor.node(source_id)
        target = self.editor.node(target_id)
        if source.get("ending") is not None:
            QMessageBox.warning(self, "无法连接", "结局节点不能有后继")
            return
        available_vars = self._available_variables_for_node(source["id"])
        dialog = ConditionDialog(
            f"连接条件：{source['name']} → {target['name']}",
            "",
            available_vars,
            source.get("choices", []),
            allow_empty=True,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        expression = dialog.expression()
        try:
            condition = None
            if expression.strip():
                condition = parse_condition(
                    expression, available_vars, source.get("choices", []),
                )
            edge = self.editor.add_edge(source["id"], target["id"], condition)
        except ValueError as error:
            QMessageBox.warning(self, "无法连接", str(error))
            return
        self.mark_dirty()
        self.draw_graph()
        self.select_node(source["id"])
        self.refresh_edges(source)
        for index in range(self.edges_list.count()):
            row = self.edges_list.item(index)
            if row.data(Qt.ItemDataRole.UserRole) == edge["id"]:
                self.edges_list.setCurrentItem(row)
                break
        self.update_live_preview()

    def connect_nodes(self):
        source = self.current_node()
        if source is None:
            return
        if source.get("ending") is not None:
            QMessageBox.warning(self, "无法连接", "结局节点不能有后继")
            return
        targets = [node for node in self.project["nodes"] if node["id"] != source["id"]]
        if not targets:
            return
        labels = [f"{node['name']} [{node['id'][:8]}]" for node in targets]
        selected, accepted = QInputDialog.getItem(self, "连接节点", "目标节点", labels, editable=False)
        if not accepted:
            return
        target = targets[labels.index(selected)]
        self.quick_connect_nodes(source["id"], target["id"])

    def edit_edge_condition(self):
        node = self.current_node()
        edge = self.current_edge()
        if node is None or edge is None:
            return
        try:
            current = (
                format_condition(edge["condition"], self.project["variables"], node.get("choices", []))
                if edge["condition"] is not None else ""
            )
        except (KeyError, TypeError, ValueError):
            current = ""
        expression, accepted = QInputDialog.getText(
            self, "连接条件", "条件表达式", text=current,
        )
        if not accepted:
            return
        try:
            condition = (
                parse_condition(expression, self.project["variables"], node.get("choices", []))
                if expression.strip() else None
            )
        except ValueError as error:
            QMessageBox.warning(self, "条件错误", str(error))
            return
        edge["condition"] = condition
        self.mark_dirty()
        self.refresh_edges(node)
        self.update_live_preview()

    def add_edge_effect(self):
        node = self.current_node()
        edge = self.current_edge()
        if node is None or edge is None:
            return
        variables = self.project["variables"]
        if not variables:
            QMessageBox.information(self, "变量", "请先创建变量")
            return
        labels = [f"{variable['name']} [{variable['id'][:8]}]" for variable in variables]
        selected, accepted = QInputDialog.getItem(
            self, "连接变量变化", "变量", labels, editable=False,
        )
        if not accepted:
            return
        variable = variables[labels.index(selected)]
        operations = ["set", "add", "subtract"] if variable["type"] == "int" else ["set"]
        operation, accepted = QInputDialog.getItem(
            self, "连接变量变化", "操作", operations, editable=False,
        )
        if not accepted:
            return
        if variable["type"] == "int":
            value, accepted = self.integer_input("连接变量变化", "值")
        else:
            selected, accepted = QInputDialog.getItem(
                self, "连接变量变化", "值", ["false", "true"], editable=False,
            )
            value = selected == "true"
        if accepted:
            edge.setdefault("effects", []).append({
                "variable_id": variable["id"], "op": operation, "value": value,
            })
            self.mark_dirty()
            self.refresh_edges(node)
            self.update_live_preview()

    def remove_edge_effect(self):
        node = self.current_node()
        edge = self.current_edge()
        if node is None or edge is None or not edge.get("effects"):
            return
        names = {variable["id"]: variable["name"] for variable in self.project["variables"]}
        labels = [
            f"{index + 1}. {names.get(effect['variable_id'], '缺失变量')} "
            f"{effect['op']} {effect['value']}"
            for index, effect in enumerate(edge["effects"])
        ]
        selected, accepted = QInputDialog.getItem(
            self, "移除变量变化", "变更", labels, editable=False,
        )
        if accepted:
            edge["effects"].pop(labels.index(selected))
            self.mark_dirty()
            self.refresh_edges(node)
            self.update_live_preview()

    def delete_edge(self):
        node = self.current_node()
        edge = self.current_edge()
        if node is None or edge is None:
            return
        self.project["edges"].remove(edge)
        self.mark_dirty()
        self.refresh_edges(node)
        self.draw_graph()
        self.update_live_preview()

    def set_start(self):
        node = self.current_node()
        if node:
            self.project["start_node_id"] = node["id"]
            self.mark_dirty()
            self.refresh_story(node["id"])

    def set_ending(self):
        node = self.current_node()
        if node is None:
            return
        if node.get("ending") is not None:
            answer = QMessageBox.question(
                self, "取消结局", f"取消「{node['name']}」的结局标记？",
            )
            if answer == QMessageBox.StandardButton.Yes:
                node["ending"] = None
                self.mark_dirty()
                self.refresh_story(node["id"])
            return
        if any(edge["from_node_id"] == node["id"] for edge in self.project["edges"]):
            QMessageBox.warning(self, "无法设置结局", "结局节点不能有后继")
            return
        if node.get("choices"):
            QMessageBox.warning(self, "无法设置结局", "结局节点不能有选项")
            return
        node["ending"] = {"credits_video_asset_id": None}
        self.mark_dirty()
        self.refresh_story(node["id"])

    def set_credits_video(self):
        node = self.current_node()
        if node is None:
            return
        if node.get("ending") is None:
            QMessageBox.information(self, "片尾", "请先将叶节点设为结局")
            return
        labels, assets = self._asset_options("video")
        options = ["不播放片尾", *labels]
        selected, accepted = QInputDialog.getItem(
            self, "片尾视频", "素材", options, editable=False,
        )
        if accepted:
            node["ending"]["credits_video_asset_id"] = (
                None if selected == "不播放片尾" else assets[labels.index(selected)]["id"]
            )
            self.mark_dirty()

    def manage_variables(self):
        if not self.require_project():
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("变量管理")
        dialog.resize(460, 360)
        layout = QVBoxLayout(dialog)
        listing = QListWidget()
        layout.addWidget(listing, 1)

        def reload_list():
            listing.clear()
            node_names = {n["id"]: n["name"] for n in self.project["nodes"]}
            for var in self.project["variables"]:
                scope = var.get("scope", "global")
                tag = (
                    f"[局部 · {node_names.get(var.get('node_id'), '未知节点')}]"
                    if scope == "local" else "[全局]"
                )
                row = QListWidgetItem(
                    f"{tag} {var['name']} ({var['type']}) = {var['initial_value']}"
                )
                row.setData(Qt.ItemDataRole.UserRole, var["id"])
                listing.addItem(row)

        def selected_var() -> dict | None:
            row = listing.currentItem()
            if row is None:
                return None
            vid = row.data(Qt.ItemDataRole.UserRole)
            return next((v for v in self.project["variables"] if v["id"] == vid), None)

        def on_add():
            self.add_variable()
            reload_list()

        def on_edit():
            var = selected_var()
            if var is None:
                return
            name, accepted = QInputDialog.getText(dialog, "编辑变量", "名称", text=var["name"])
            if not accepted or not name.strip():
                return
            cleaned = name.strip()
            if not cleaned.isidentifier() or cleaned in {"choice", "true", "false"}:
                QMessageBox.warning(dialog, "变量", "变量名须是可用于条件表达式的标识符")
                return
            if any(v["name"] == cleaned and v["id"] != var["id"] for v in self.project["variables"]):
                QMessageBox.warning(dialog, "变量", "变量名称已存在")
                return
            if var["type"] == "int":
                raw, accepted = QInputDialog.getText(
                    dialog, "初始值", cleaned, text=str(var["initial_value"]),
                )
                if not accepted:
                    return
                try:
                    value: int | bool = int(raw)
                except ValueError:
                    QMessageBox.warning(dialog, "初始值", "请输入整数")
                    return
            else:
                selected, accepted = QInputDialog.getItem(
                    dialog, "初始值", cleaned, ["false", "true"],
                    1 if var["initial_value"] else 0, editable=False,
                )
                if not accepted:
                    return
                value = selected == "true"
            var["name"] = cleaned
            var["initial_value"] = value
            self.mark_dirty()
            if self.current_node() is not None:
                self.refresh_edges(self.current_node())
            reload_list()

        def on_delete():
            var = selected_var()
            if var is None:
                return
            vid = var["id"]
            refs: list[str] = []
            node_names = {n["id"]: n["name"] for n in self.project["nodes"]}
            for edge in self.project["edges"]:
                source_name = node_names.get(edge["from_node_id"], edge["from_node_id"])
                if vid in referenced_variable_ids(edge.get("condition")):
                    refs.append(f"节点 {source_name} 连接条件")
                if any(eff.get("variable_id") == vid for eff in edge.get("effects", [])):
                    refs.append(f"节点 {source_name} 连接变量变化")
            if refs:
                QMessageBox.warning(dialog, "变量仍在使用", "\n".join(refs))
                return
            self.project["variables"].remove(var)
            self.mark_dirty()
            self.refresh_node_variables()
            reload_list()

        buttons = QHBoxLayout()
        for caption, handler in (("新建", on_add), ("编辑", on_edit), ("删除", on_delete)):
            btn = QPushButton(caption)
            btn.clicked.connect(handler)
            buttons.addWidget(btn)
        layout.addLayout(buttons)
        close_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close_box.rejected.connect(dialog.accept)
        layout.addWidget(close_box)
        reload_list()
        dialog.exec()

    def add_variable(self):
        if not self.require_project():
            return
        name, accepted = QInputDialog.getText(self, "新建变量", "变量名称")
        if not accepted or not name.strip():
            return
        if not name.isidentifier() or name in {"choice", "true", "false"}:
            QMessageBox.warning(self, "变量", "变量名须是可用于条件表达式的标识符")
            return
        if any(variable["name"] == name for variable in self.project["variables"]):
            QMessageBox.warning(self, "变量", "变量名称已存在")
            return
        kind, accepted = QInputDialog.getItem(self, "变量类型", "类型", ["int", "bool"], editable=False)
        if not accepted:
            return
        if kind == "int":
            value, accepted = self.integer_input("初始值", name)
        else:
            selected, accepted = QInputDialog.getItem(
                self, "初始值", name, ["false", "true"], editable=False,
            )
            value = selected == "true"
        if accepted:
            from .project import new_id
            self.project["variables"].append({
                "id": new_id(), "name": name.strip(), "type": kind,
                "initial_value": value, "scope": "global",
            })
            self.mark_dirty()
            self.refresh_node_variables()

    def add_local_variable(self):
        node = self.current_node()
        if node is None:
            return
        name, accepted = QInputDialog.getText(self, "新建节点局部变量", "变量名称")
        if not accepted or not name.strip():
            return
        cleaned = name.strip()
        if not cleaned.isidentifier() or cleaned in {"choice", "true", "false"}:
            QMessageBox.warning(self, "局部变量", "变量名须是可用于条件表达式的标识符")
            return
        if any(v["name"] == cleaned for v in self.project["variables"]):
            QMessageBox.warning(self, "局部变量", "变量名称已存在")
            return
        kind, accepted = QInputDialog.getItem(self, "变量类型", "类型", ["int", "bool"], editable=False)
        if not accepted:
            return
        if kind == "int":
            value, accepted = self.integer_input("初始值", cleaned)
        else:
            selected, accepted = QInputDialog.getItem(
                self, "初始值", cleaned, ["false", "true"], editable=False,
            )
            value = selected == "true"
        if accepted:
            from .project import new_id
            self.project["variables"].append({
                "id": new_id(), "name": cleaned, "type": kind,
                "initial_value": value, "scope": "local", "node_id": node["id"],
            })
            self.mark_dirty()
            self.refresh_node_variables(node)
            self.update_live_preview()

    def edit_local_variable(self):
        node = self.current_node()
        row = self.local_vars_list.currentItem()
        if node is None or row is None:
            return
        vid = row.data(Qt.ItemDataRole.UserRole)
        var = next((v for v in self.project["variables"] if v["id"] == vid), None)
        if var is None:
            return
        name, accepted = QInputDialog.getText(self, "编辑局部变量", "名称", text=var["name"])
        if not accepted or not name.strip():
            return
        cleaned = name.strip()
        if not cleaned.isidentifier() or cleaned in {"choice", "true", "false"}:
            QMessageBox.warning(self, "局部变量", "变量名须是可用于条件表达式的标识符")
            return
        if any(v["name"] == cleaned and v["id"] != var["id"] for v in self.project["variables"]):
            QMessageBox.warning(self, "局部变量", "变量名称已存在")
            return
        if var["type"] == "int":
            raw, accepted = QInputDialog.getText(self, "初始值", cleaned, text=str(var["initial_value"]))
            if not accepted:
                return
            try:
                value: int | bool = int(raw)
            except ValueError:
                QMessageBox.warning(self, "初始值", "请输入整数")
                return
        else:
            selected, accepted = QInputDialog.getItem(
                self, "初始值", cleaned, ["false", "true"],
                1 if var["initial_value"] else 0, editable=False,
            )
            if not accepted:
                return
            value = selected == "true"
        var["name"] = cleaned
        var["initial_value"] = value
        self.mark_dirty()
        self.refresh_node_variables(node)
        self.refresh_edges(node)
        self.update_live_preview()

    def delete_local_variable(self):
        node = self.current_node()
        row = self.local_vars_list.currentItem()
        if node is None or row is None:
            return
        vid = row.data(Qt.ItemDataRole.UserRole)
        var = next((v for v in self.project["variables"] if v["id"] == vid), None)
        if var is None:
            return
        refs: list[str] = []
        for edge in self.project["edges"]:
            if vid in referenced_variable_ids(edge.get("condition")):
                refs.append("连接条件")
            if any(eff.get("variable_id") == vid for eff in edge.get("effects", [])):
                refs.append("连接变量变化")
        if refs:
            QMessageBox.warning(self, "变量仍在使用", "该局部变量正被以下位置引用：\n" + "\n".join(set(refs)))
            return
        self.project["variables"].remove(var)
        self.mark_dirty()
        self.refresh_node_variables(node)
        self.update_live_preview()

    def integer_input(self, title: str, prompt: str) -> tuple[int, bool]:
        raw, accepted = QInputDialog.getText(self, title, prompt, text="0")
        if not accepted:
            return 0, False
        try:
            return int(raw), True
        except ValueError:
            QMessageBox.warning(self, title, "请输入整数")
            return 0, False

    def add_choice(self):
        node = self.current_node()
        if node is None:
            return
        if node.get("ending") is not None:
            QMessageBox.warning(self, "选项", "结局节点不能有选项")
            return
        text, accepted = QInputDialog.getText(self, "添加选项", "选项文字")
        if accepted and text.strip():
            from .project import new_id
            node.setdefault("choices", []).append({"id": new_id(), "text": text.strip()})
            self.mark_dirty()
            self.refresh_node_variables(node)
            self.draw_graph()
            self.update_live_preview()

    def edit_choice(self):
        node = self.current_node()
        row = self.choices_list.currentItem()
        if node is None or row is None:
            return
        choice_id = row.data(Qt.ItemDataRole.UserRole)
        choice = next((c for c in node.get("choices", []) if c["id"] == choice_id), None)
        if choice is None:
            return
        text, accepted = QInputDialog.getText(self, "编辑选项", "选项文字", text=choice["text"])
        if accepted and text.strip():
            choice["text"] = text.strip()
            self.mark_dirty()
            self.refresh_node_variables(node)
            self.refresh_edges(node)
            self.draw_graph()
            self.update_live_preview()

    def remove_choice(self):
        node = self.current_node()
        row = self.choices_list.currentItem()
        if node is None or row is None:
            return
        choice_id = row.data(Qt.ItemDataRole.UserRole)
        choices = node.get("choices", [])
        node["choices"] = [choice for choice in choices if choice["id"] != choice_id]
        if len(node["choices"]) != len(choices):
            self.mark_dirty()
            self.refresh_node_variables(node)
            self.draw_graph()
            self.update_live_preview()

    def _asset_options(self, kind: str) -> tuple[list[str], list[dict]]:
        assets = [asset for asset in self.project["assets"] if asset["kind"] == kind]
        return [f"{asset['name']} [{asset['id'][:8]}]" for asset in assets], assets

    def _pick_asset(
        self,
        required_kind: str,
        title: str,
        default_tag: str | None = None,
        allow_none_label: str | None = None,
        current_asset_id: str | None = None,
        *,
        sprite_variants: bool = False,
    ) -> tuple[str | None, bool]:
        kinds = MUSIC_KINDS if required_kind == "bgm" else (required_kind,)
        has_any = any(asset["kind"] in kinds for asset in self.project["assets"])
        if not has_any and allow_none_label is None:
            QMessageBox.information(self, "素材", f"请先在素材页导入 {required_kind} 类型的素材")
            return None, False
        dialog = AssetPickerDialog(
            self.project, self.root, required_kind,
            title=title, default_tag=default_tag,
            allow_none_label=allow_none_label,
            current_asset_id=current_asset_id,
            parent=self,
            sprite_variants=sprite_variants,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None, False
        return dialog.selected_asset_id, True

    def generate_credits(self):
        if not self.require_project():
            return
        from .maker_credits import CreditsDialog

        dialog = CreditsDialog(self, self.root, self.project)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.mark_dirty()
        self.tabs.setCurrentWidget(self.asset_panel)
        self.asset_panel.select_asset(dialog.asset_id, "video")

    def configure_item_asset(self, item_type, field, kind, title, **picker_options):
        node = self.current_node()
        row = self.items_list.currentRow()
        if node is None or row < 0:
            return
        item = node["items"][row]
        if item["type"] != item_type:
            QMessageBox.information(self, title, f"请先选中「{ITEM_TYPE_LABELS[item_type]}」条目")
            return
        asset_id, accepted = self._pick_asset(
            kind, title, current_asset_id=item.get(field), **picker_options,
        )
        if not accepted:
            return
        if asset_id is None:
            if item_type == "set_background" and field == "asset_id":
                item[field] = None
            else:
                item.pop(field, None)
        else:
            item[field] = asset_id
        self.mark_dirty()
        self._refresh_block_row(row, item)
        self.item_inspector.load_item(
            item,
            self.project.get("characters", []),
            self.project.get("assets", []),
            root=self.root,
            variables=self.project.get("variables", []),
        )
        self.update_live_preview()

    def set_dialogue_voice(self):
        self.configure_item_asset(
            "dialogue", "voice_asset_id", "voice", "关联对白语音",
            allow_none_label="无语音",
        )

    def switch_sprite(self):
        self.configure_item_asset(
            "show_sprite", "asset_id", "image", "切换立绘", sprite_variants=True,
        )

    def pick_background_asset(self):
        self.configure_item_asset(
            "set_background", "asset_id", "image", "更换场景背景",
            default_tag="背景", allow_none_label="清除背景",
        )

    def clear_background_asset(self):
        node = self.current_node()
        row = self.items_list.currentRow()
        if node is None or row < 0:
            return
        item = node["items"][row]
        if item["type"] != "set_background":
            return
        item["asset_id"] = None
        self.mark_dirty()
        self._refresh_block_row(row, item)
        self.item_inspector.load_item(
            item,
            self.project.get("characters", []),
            self.project.get("assets", []),
            root=self.root,
            variables=self.project.get("variables", []),
        )
        self.update_live_preview()

    def pick_audio_asset(self):
        node = self.current_node()
        row = self.items_list.currentRow()
        if node is None or row < 0:
            return
        item = node["items"][row]
        if item["type"] == "play_bgm":
            self.configure_item_asset("play_bgm", "asset_id", "bgm", "更换背景音乐")
        elif item["type"] == "play_sfx":
            self.configure_item_asset("play_sfx", "asset_id", "sfx", "更换音效")

    def preview_selected_item_audio(self):
        node = self.current_node()
        row = self.items_list.currentRow()
        if node is None or self.project is None or self.root is None or not 0 <= row < len(node["items"]):
            return
        item = node["items"][row]
        kind = item["type"]
        if kind == "dialogue":
            aid = item.get("voice_asset_id")
            vol = 100
        elif kind in {"play_bgm", "play_sfx"}:
            aid = item.get("asset_id")
            vol = int(item.get("volume_pct", 100))
        else:
            return
        if not aid:
            return
        asset = next((a for a in self.project.get("assets", []) if a["id"] == aid), None)
        if asset is None:
            return
        try:
            path = resolve_asset_path(self.root, asset["path"])
        except (OSError, ValueError):
            return
        self.inline_audio_player.stop()
        self.inline_audio_output.setVolume(max(0.0, min(1.0, vol / 100.0)))
        self.inline_audio_player.setSource(QUrl.fromLocalFile(str(path)))
        self.inline_audio_player.play()

    def replay_selected_block(self):
        self.update_live_preview()
        node = self.current_node()
        row = self.items_list.currentRow()
        if node is None or not 0 <= row < len(node["items"]):
            return
        item = node["items"][row]
        if item["type"] in {"play_bgm", "play_sfx"} or (
            item["type"] == "dialogue" and item.get("voice_asset_id")
        ):
            self.preview_selected_item_audio()
        elif item["type"] in {"curtain", "camera", "reset_camera", "particle"}:
            self.embedded_preview.trigger_replay_effect(item)
            if self.live_preview_window.isVisible():
                self.live_preview.trigger_replay_effect(item)

    def insert_item(self, offset: int):
        row = self.items_list.currentRow()
        if row < 0:
            QMessageBox.information(self, "插入演出", "请先选中一条演出。空节点可用「添加」。")
            return
        self.add_item(index=row + offset)

    def add_item(self, *, index: int | None = None, preset_kind: str | None = None):
        node = self.current_node()
        if node is None:
            return
        kinds = [
            "dialogue", "narration", "set_background", "show_sprite",
            "hide_sprite", "curtain", "camera", "reset_camera",
            "particle", "filter", "play_bgm", "stop_bgm", "play_sfx", "wait",
        ]
        if preset_kind in kinds:
            kind = preset_kind
        else:
            kind_labels = [f"{ITEM_TYPE_LABELS[k]} ({k})" for k in kinds]
            selected_label, accepted = QInputDialog.getItem(
                self, "添加演出", "类型", kind_labels, editable=False,
            )
            if not accepted:
                return
            kind = kinds[kind_labels.index(selected_label)]
        fields = {}
        if kind in {"dialogue", "narration"}:
            text, accepted = QInputDialog.getMultiLineText(self, "文本", "正文")
            if not accepted or not text:
                return
            fields["text"] = text
            if kind == "dialogue":
                characters = self.project["characters"]
                if not characters:
                    QMessageBox.information(self, "角色", "请先创建角色")
                    return
                labels = [character["name"] for character in characters]
                selected, accepted = QInputDialog.getItem(
                    self, "发言角色", "角色", labels, editable=False,
                )
                if not accepted:
                    return
                fields["character_id"] = characters[labels.index(selected)]["id"]
        if kind in {"set_background", "show_sprite", "play_bgm", "play_sfx"}:
            required_kind = "image" if kind in {"set_background", "show_sprite"} else (
                "bgm" if kind == "play_bgm" else "sfx"
            )
            default_tag = "背景" if kind == "set_background" else ("立绘" if kind == "show_sprite" else None)
            allow_none = "清除背景" if kind == "set_background" else None
            asset_id, accepted = self._pick_asset(
                required_kind, f"选择{ITEM_TYPE_LABELS[kind]}素材",
                default_tag=default_tag, allow_none_label=allow_none,
                sprite_variants=kind == "show_sprite",
            )
            if not accepted:
                return
            fields["asset_id"] = asset_id
            if kind == "play_bgm":
                loop_choice, accepted = QInputDialog.getItem(
                    self, "循环播放", "模式", ["循环", "单次"], editable=False,
                )
                if not accepted:
                    return
                volume, accepted = QInputDialog.getInt(self, "音量", "音量百分比", 100, 0, 100)
                if not accepted:
                    return
                fields["loop"] = loop_choice == "循环"
                fields["volume_pct"] = volume
            elif kind == "play_sfx":
                volume, accepted = QInputDialog.getInt(self, "音效音量", "音量百分比", 100, 0, 100)
                if not accepted:
                    return
                fields["volume_pct"] = volume
        if kind in {"show_sprite", "hide_sprite"}:
            slot, accepted = QInputDialog.getItem(
                self, "立绘槽位", "槽位", ["left", "center", "right"], editable=False,
            )
            if not accepted:
                return
            fields["slot"] = slot
            if kind == "show_sprite":
                scale, accepted = QInputDialog.getInt(
                    self, "立绘缩放", "百分比", 100, 25, 200,
                )
                if not accepted:
                    return
                defaults = {"left": (480, 1), "center": (960, 2), "right": (1440, 3)}
                x, z = defaults[slot]
                fields["placement"] = {
                    "x": x, "y": 1040, "scale_pct": scale, "z": z,
                }
        if kind in PERFORMANCE_ITEM_TYPES:
            fields.update(default_performance_fields(kind))
        self.editor.add_item(node["id"], kind, index=index, **fields)
        self.mark_dirty()
        self.on_node_selected(None, None, item_row=index)
        self.draw_graph()

    def edit_item(self):
        node = self.current_node()
        row = self.items_list.currentItem()
        if node is None or row is None:
            return
        item_id = row.data(Qt.ItemDataRole.UserRole)
        item = next((entry for entry in node["items"] if entry["id"] == item_id), None)
        if item is None:
            return
        kind = item["type"]
        if kind in {"dialogue", "narration"}:
            text, accepted = QInputDialog.getMultiLineText(
                self, "编辑文本", "正文", item["text"],
            )
            if not accepted or not text:
                return
            if kind == "dialogue" and self.project["characters"]:
                characters = self.project["characters"]
                labels = [character["name"] for character in characters]
                current_idx = next(
                    (i for i, c in enumerate(characters) if c["id"] == item.get("character_id")),
                    0,
                )
                selected, accepted = QInputDialog.getItem(
                    self, "发言角色", "角色", labels, current_idx, editable=False,
                )
                if not accepted:
                    return
                item["character_id"] = characters[labels.index(selected)]["id"]
            item["text"] = text
            self.text_panel.refresh()
        elif kind in {"set_background", "show_sprite", "play_bgm", "play_sfx"}:
            asset_kind = "image" if kind in {"set_background", "show_sprite"} else (
                "bgm" if kind == "play_bgm" else "sfx"
            )
            default_tag = "背景" if kind == "set_background" else ("立绘" if kind == "show_sprite" else None)
            allow_none = "清除背景" if kind == "set_background" else None
            asset_id, accepted = self._pick_asset(
                asset_kind, f"更换{ITEM_TYPE_LABELS[kind]}素材",
                default_tag=default_tag, allow_none_label=allow_none,
                current_asset_id=item.get("asset_id"),
                sprite_variants=kind == "show_sprite",
            )
            if not accepted:
                return
            if kind == "show_sprite":
                slots = ["left", "center", "right"]
                slot_idx = slots.index(item["slot"]) if item.get("slot") in slots else 1
                slot, accepted = QInputDialog.getItem(
                    self, "立绘槽位", "槽位", slots, slot_idx, editable=False,
                )
                if not accepted:
                    return
                placement = item.get("placement") or {}
                scale, accepted = QInputDialog.getInt(
                    self, "立绘缩放", "百分比", placement.get("scale_pct", 100), 25, 200,
                )
                if not accepted:
                    return
                defaults = {"left": (480, 1), "center": (960, 2), "right": (1440, 3)}
                x, z = defaults[slot]
                item["slot"] = slot
                item["placement"] = {"x": x, "y": 1040, "scale_pct": scale, "z": z}
            elif kind == "play_bgm":
                loop_choice, accepted = QInputDialog.getItem(
                    self, "循环播放", "模式", ["循环", "单次"],
                    0 if item.get("loop", True) else 1, editable=False,
                )
                if not accepted:
                    return
                volume, accepted = QInputDialog.getInt(
                    self, "音量", "音量百分比", item.get("volume_pct", 100), 0, 100,
                )
                if not accepted:
                    return
                item["loop"] = loop_choice == "循环"
                item["volume_pct"] = volume
            elif kind == "play_sfx":
                volume, accepted = QInputDialog.getInt(
                    self, "音效音量", "音量百分比", item.get("volume_pct", 100), 0, 100,
                )
                if not accepted:
                    return
                item["volume_pct"] = volume
            item["asset_id"] = asset_id
        elif kind == "hide_sprite":
            selected, accepted = QInputDialog.getItem(
                self, "立绘槽位", "槽位", ["left", "center", "right"],
                ["left", "center", "right"].index(item["slot"]), editable=False,
            )
            if not accepted:
                return
            item["slot"] = selected
        elif kind in PERFORMANCE_ITEM_TYPES:
            self.item_inspector.setFocus()
            return
        else:
            return
        self.mark_dirty()
        self.on_node_selected(None, None)

    def _on_items_reordered(self, ordered_ids: list[str]) -> None:
        node = self.current_node()
        if node is None:
            return
        items = node.get("items", [])
        if len(ordered_ids) != len(items) or set(ordered_ids) != {it["id"] for it in items}:
            self.on_node_selected(None, None)
            return
        if [it["id"] for it in items] == ordered_ids:
            return
        by_id = {it["id"]: it for it in items}
        node["items"] = [by_id[iid] for iid in ordered_ids]
        self.mark_dirty()
        self.items_list.viewport().update()
        self.update_live_preview()

    def _on_duplicate_shortcut(self) -> None:
        if getattr(self, "tabs", None) is not None and self.tabs.currentWidget() is not self.story_tab:
            return
        focus = QApplication.focusWidget()
        if focus is not None and (
            isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox))
            or (isinstance(focus, QComboBox) and focus.isEditable())
            or (hasattr(self, "story_tab") and not (focus is self.story_tab or self.story_tab.isAncestorOf(focus)))
        ):
            return
        self.duplicate_item()

    def duplicate_item(self) -> None:
        node = self.current_node()
        row = self.items_list.currentRow()
        if node is None or not 0 <= row < len(node.get("items", [])):
            return
        cloned = deepcopy(node["items"][row])
        cloned["id"] = new_id()
        node["items"].insert(row + 1, cloned)
        self.mark_dirty()
        self.on_node_selected(None, None, item_row=row + 1)
        self.draw_graph()

    def move_item(self, offset: int):
        node = self.current_node()
        row = self.items_list.currentItem()
        if node is None or row is None:
            return
        item_id = row.data(Qt.ItemDataRole.UserRole)
        if any(item["id"] == item_id for item in node["items"]):
            self.editor.move_item(node["id"], item_id, offset)
            self.mark_dirty()
            self.on_node_selected(None, None)

    def delete_item(self):
        node = self.current_node()
        row = self.items_list.currentItem()
        if node is None or row is None:
            return
        item_id = row.data(Qt.ItemDataRole.UserRole)
        before = len(node["items"])
        node["items"] = [item for item in node["items"] if item["id"] != item_id]
        if len(node["items"]) != before:
            self.mark_dirty()
            self.on_node_selected(None, None)
            self.text_panel.refresh()

    def preview(self):
        if not self.require_project():
            return
        try:
            game = compile_game(self.project, self.root, branch_cache=self.branch_cache)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "无法预览", str(error))
            return
        self.preview_window = PlayerWindow(game, self.root, autosave=False)
        self.preview_window.show()

    def preview_from_current_node(self):
        """LetsGal-style Shift+F5 instant playtest starting from the selected node."""
        if not self.require_project():
            return
        node = self.current_node()
        if node is None:
            QMessageBox.information(self, "试玩预览", "请先选择一个剧情节点")
            return
        try:
            game = compile_game(self.project, self.root, branch_cache=self.branch_cache)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "无法预览", str(error))
            return
        self.preview_window = PlayerWindow(
            game,
            self.root,
            start_node_id=node["id"],
            auto_start=True,
            autosave=False,
        )
        self.preview_window.show()

    def preview_debug(self):
        if not self.require_project():
            return
        if not self.project["nodes"]:
            QMessageBox.information(self, "调试预览", "请先创建剧情节点")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("调试预览设置")
        form = QFormLayout(dialog)
        node_box = QComboBox()
        current = self.current_node()
        current_idx = 0
        for index, node in enumerate(self.project["nodes"]):
            node_box.addItem(node["name"], node["id"])
            if current is not None and node["id"] == current["id"]:
                current_idx = index
        node_box.setCurrentIndex(current_idx)
        form.addRow("起始节点", node_box)
        inherit = self.inherit_prior_btn.isChecked() if hasattr(self, "inherit_prior_btn") else True
        seeded_state = (
            resolve_stage_state(
                self.project,
                current["id"],
                limit=0,
                inherit_prior=inherit,
                var_overrides=self.debug_var_overrides,
            )
            if current is not None
            else None
        )
        var_widgets: dict[str, tuple[str, QWidget]] = {}
        for var in self.project["variables"]:
            default_val = (
                seeded_state.variables.get(var["id"], var["initial_value"])
                if seeded_state is not None
                else self.debug_var_overrides.get(var["id"], var["initial_value"])
            )
            if var["type"] == "int":
                spin = QSpinBox()
                spin.setRange(-1000000, 1000000)
                spin.setValue(int(default_val))
                form.addRow(f"变量 {var['name']}", spin)
                var_widgets[var["id"]] = ("int", spin)
            else:
                box = QCheckBox("true")
                box.setChecked(bool(default_val))
                form.addRow(f"变量 {var['name']}", box)
                var_widgets[var["id"]] = ("bool", box)

        def _refresh_var_defaults() -> None:
            nid = node_box.currentData()
            st = (
                resolve_stage_state(
                    self.project,
                    nid,
                    limit=0,
                    inherit_prior=inherit,
                    var_overrides=self.debug_var_overrides,
                )
                if nid
                else None
            )
            for var in self.project["variables"]:
                vid = var["id"]
                val = (
                    st.variables.get(vid, var["initial_value"])
                    if st is not None
                    else self.debug_var_overrides.get(vid, var["initial_value"])
                )
                kind, widget = var_widgets[vid]
                if kind == "int":
                    widget.setValue(int(val))
                else:
                    widget.setChecked(bool(val))

        node_box.currentIndexChanged.connect(lambda _idx: _refresh_var_defaults())
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        start_id = node_box.currentData()
        test_vars: dict[str, int | bool] = {}
        for vid, (kind, widget) in var_widgets.items():
            test_vars[vid] = widget.value() if kind == "int" else widget.isChecked()
        start_state = resolve_stage_state(
            self.project,
            start_id,
            limit=0,
            inherit_prior=inherit,
            var_overrides=test_vars,
        )
        initial_pres = {
            "background_asset_id": start_state.background_id,
            "sprites": deepcopy(start_state.sprites),
            "bgm": deepcopy(start_state.bgm),
        }
        try:
            game = compile_game(self.project, self.root, branch_cache=self.branch_cache)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "无法预览", str(error))
            return
        self.preview_window = PlayerWindow(
            game, self.root,
            start_node_id=start_id,
            initial_variables=test_vars,
            auto_start=True,
            autosave=False,
            allow_manual_save=False,
            initial_presentation=initial_pres,
        )
        self.preview_window.show()

    def export(self):
        if not self.require_project():
            return
        target = QFileDialog.getExistingDirectory(self, "选择导出目录的上级文件夹")
        if not target:
            return
        name, accepted = QInputDialog.getText(
            self, "导出游戏", "导出目录名称", text=self.project["title"],
        )
        if not accepted or not name.strip() or name in {".", ".."} or Path(name).name != name:
            return
        if getattr(sys, "frozen", False):
            player = Path(sys._MEIPASS) / "player_bundle"
        else:
            player = Path(__file__).resolve().parent.parent / "dist" / "GalGamePlayer"
        try:
            export_game(
                self.project, self.root, Path(target) / name, player,
                branch_cache=self.branch_cache,
            )
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "导出失败", str(error))
            return
        QMessageBox.information(self, "导出完成", str(Path(target) / name))

    def closeEvent(self, event):
        if self._change_project():
            self.autosave_timer.stop()
            self.inline_audio_player.stop()
            if not self.inline_audio_player.source().isEmpty():
                self.inline_audio_player.setSource(QUrl())
            self._stop_branch_worker()
            if self.editor is not None:
                self.editor.close()
            self.asset_panel.stop_media()
            self.live_preview_window.close()
            event.accept()
        else:
            event.ignore()


def main() -> int:
    app = QApplication(sys.argv)
    window = MakerWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
