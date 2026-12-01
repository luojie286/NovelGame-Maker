"""LetsGal-inspired Welcome Screen, Project Hub, and 4-Step New Project Wizard."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .maker_style import repolish
from .project import CANVAS_PRESETS, HEX_COLOR_PATTERN, load_project
from .studio_config import (
    PROJECT_TEMPLATES,
    create_project_from_template,
    example_story_path,
    scan_workspace_projects,
)

_WIN_ILLEGAL_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WIN_RESERVED_STEMS = {
    "CON", "PRN", "AUX", "NUL",
    *{f"COM{i}" for i in range(1, 10)},
    *{f"LPT{i}" for i in range(1, 10)},
}


class _TemplateCoverPreview(QWidget):
    """Painted card thumbnail matching LetsGal's template cards."""

    def __init__(self, template: dict[str, str], parent=None):
        super().__init__(parent)
        self.template = template
        self.setFixedHeight(108)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        tid = self.template["id"]
        if tid == "blank":
            painter.setBrush(QColor("#F2F4F7"))
            painter.setPen(QPen(QColor("#E4E7EC"), 1))
            painter.drawRoundedRect(rect, 8, 8)
            painter.setPen(QColor("#98A2B3"))
            font = QFont()
            font.setPixelSize(24)
            painter.setFont(font)
            painter.drawText(rect.adjusted(0, -10, 0, -10), Qt.AlignmentFlag.AlignCenter, "✦")
            sub = QFont()
            sub.setPixelSize(11)
            painter.setFont(sub)
            painter.drawText(rect.adjusted(0, 28, 0, 0), Qt.AlignmentFlag.AlignCenter, "空白画布")
        else:
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            if tid == "short_story":
                grad.setColorAt(0.0, QColor("#182238"))
                grad.setColorAt(0.55, QColor("#2C4570"))
                grad.setColorAt(1.0, QColor("#534375"))
            else:
                grad.setColorAt(0.0, QColor("#2D1E4F"))
                grad.setColorAt(0.55, QColor("#6941C6"))
                grad.setColorAt(1.0, QColor("#D92D20"))
            painter.setBrush(grad)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, 8, 8)
            painter.setPen(QColor("#FFFFFF"))
            font = QFont()
            font.setPixelSize(14)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(rect.adjusted(10, 0, -10, -14), Qt.AlignmentFlag.AlignCenter, self.template["subtitle"])
            badge_rect = QRectF(rect.right() - 78, rect.bottom() - 28, 70, 20)
            painter.setBrush(QColor(16, 24, 40, 190))
            painter.drawRoundedRect(badge_rect, 4, 4)
            badge_font = QFont()
            badge_font.setPixelSize(10)
            painter.setFont(badge_font)
            painter.setPen(QColor("#F2F4F7"))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, self.template["badge"])


class TemplateCard(QFrame):
    """Selectable template card in Step 1 of the 4-step wizard."""

    selected = Signal(str)

    def __init__(self, template: dict[str, str], parent=None):
        super().__init__(parent)
        self.template = template
        self.template_id = template["id"]
        self.setProperty("wizardCard", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedWidth(238)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 12)
        layout.setSpacing(8)
        layout.addWidget(_TemplateCoverPreview(template, self))

        title = QLabel(template["name"])
        title.setStyleSheet("font-weight: bold; font-size: 13px;")
        layout.addWidget(title)

        desc = QLabel(template["description"])
        desc.setWordWrap(True)
        desc.setProperty("muted", True)
        desc.setMinimumHeight(46)
        layout.addWidget(desc)

    def set_selected(self, is_selected: bool) -> None:
        self.setProperty("wizardCard", not is_selected)
        self.setProperty("wizardCardSelected", is_selected)
        repolish(self)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self.template_id)
        super().mousePressEvent(event)


class CanvasPreviewBanner(QWidget):
    """Step 4 visual stage-ratio & title preview matching LetsGal screenshot 04."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.canvas_width = 1920
        self.canvas_height = 1080
        self.bg_color = "#000000"
        self.title_text = "我的视觉小说"
        self.setMinimumHeight(210)
        self.setMaximumHeight(260)

    def set_preview(self, width: int, height: int, bg_color: str, title: str) -> None:
        self.canvas_width = width
        self.canvas_height = height
        self.bg_color = bg_color
        self.title_text = title or "未命名游戏"
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        avail = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        ratio = self.canvas_width / max(1, self.canvas_height)
        box_h = avail.height()
        box_w = min(avail.width(), box_h * ratio)
        if box_w < avail.width() * 0.45 and ratio >= 1.0:
            box_w = avail.width()
            box_h = box_w / ratio
        box = QRectF(
            avail.left(),
            avail.top() + (avail.height() - box_h) / 2.0,
            max(140.0, box_w),
            max(120.0, box_h),
        )
        fill = QColor(self.bg_color) if QColor.isValidColorName(self.bg_color) else QColor("#000000")
        if not fill.isValid():
            fill = QColor("#000000")
        painter.setBrush(fill)
        painter.setPen(QPen(QColor("#344054"), 1.5))
        painter.drawRoundedRect(box, 10, 10)

        # Resolution pill top-left
        badge = QRectF(box.left() + 12, box.top() + 12, 118, 24)
        painter.setBrush(QColor(30, 41, 59, 210))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(badge, 5, 5)
        badge_font = QFont()
        badge_font.setPixelSize(11)
        painter.setFont(badge_font)
        painter.setPen(QColor("#E2E8F0"))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, f"{self.canvas_width} × {self.canvas_height}")

        # Centered title with contrast-aware ink
        luminance = 0.299 * fill.red() + 0.587 * fill.green() + 0.114 * fill.blue()
        painter.setPen(QColor("#101828") if luminance > 160 else QColor("#FFFFFF"))
        title_font = QFont()
        title_font.setPixelSize(22)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.drawText(
            box.adjusted(20, 0, -20, 0),
            Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
            self.title_text,
        )


class _StepRow(QWidget):
    """Single clickable step row in the left vertical stepper."""

    clicked = Signal(int)

    def __init__(self, index: int, title: str, parent=None):
        super().__init__(parent)
        self.index = index
        self._state = "pending"
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        row = QHBoxLayout(self)
        row.setContentsMargins(4, 6, 4, 6)
        row.setSpacing(10)

        self.badge = QLabel(f"{index + 1:02d}")
        self.badge.setFixedSize(26, 26)
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.badge)

        self.label = QLabel(title)
        row.addWidget(self.label, 1)
        self.set_state("pending")

    def set_state(self, state: str) -> None:
        self._state = state
        if state == "active":
            self.badge.setText(f"{self.index + 1:02d}")
            self.badge.setStyleSheet(
                "background-color: #D92D20; color: #FFFFFF; border-radius: 13px; "
                "font-weight: bold; font-size: 11px;"
            )
            self.label.setStyleSheet("font-weight: bold; color: #D92D20;")
        elif state == "done":
            self.badge.setText("✓")
            self.badge.setStyleSheet(
                "background-color: #D92D20; color: #FFFFFF; border-radius: 13px; "
                "font-weight: bold; font-size: 12px;"
            )
            self.label.setStyleSheet("font-weight: 500;")
        else:
            self.badge.setText(f"{self.index + 1:02d}")
            self.badge.setStyleSheet(
                "background-color: #EAECF0; color: #667085; border-radius: 13px; "
                "font-weight: bold; font-size: 11px;"
            )
            self.label.setStyleSheet("color: #667085;")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.index)
        super().mousePressEvent(event)


class WelcomeHubWidget(QWidget):
    """LetsGal-inspired Welcome Screen -> Project Hub -> 4-Step New Project Wizard."""

    project_opened = Signal(object, dict)   # (Path, project dict)
    workspace_changed = Signal(str)
    theme_toggle_requested = Signal()

    def __init__(self, config: dict[str, Any], parent=None):
        super().__init__(parent)
        self.config = config
        self.selected_template_id = "blank"
        self.current_wizard_step = 0
        self._wizard_bg_color = "#000000"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.pages = QStackedWidget()
        outer.addWidget(self.pages, 1)

        self.welcome_page = self._build_welcome_page()
        self.hub_page = self._build_hub_page()
        self.wizard_page = self._build_wizard_page()
        self.pages.addWidget(self.welcome_page)
        self.pages.addWidget(self.hub_page)
        self.pages.addWidget(self.wizard_page)

        self.show_home()

    def _build_welcome_page(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(24, 18, 24, 24)

        top = QHBoxLayout()
        top.addStretch()
        self.welcome_theme_btn = QPushButton("🌙 深色模式")
        self.welcome_theme_btn.setProperty("pill", True)
        self.welcome_theme_btn.clicked.connect(self.theme_toggle_requested.emit)
        top.addWidget(self.welcome_theme_btn)
        root.addLayout(top)

        root.addStretch(2)
        center = QVBoxLayout()
        center.setSpacing(12)
        center.setAlignment(Qt.AlignmentFlag.AlignCenter)

        logo = QLabel("⚡")
        logo.setFixedSize(56, 56)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setStyleSheet(
            "background-color: #D92D20; color: #FFFFFF; font-size: 26px; "
            "font-weight: bold; border-radius: 14px;"
        )
        logo_row = QHBoxLayout()
        logo_row.addStretch()
        logo_row.addWidget(logo)
        logo_row.addStretch()
        center.addLayout(logo_row)

        heading = QLabel("欢迎使用 GalGame Maker")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        heading.setStyleSheet("font-size: 26px; font-weight: bold; margin-top: 6px;")
        center.addWidget(heading)

        sub = QLabel("首次启动，请选择工作区")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setProperty("muted", True)
        center.addWidget(sub)

        desc = QLabel(
            "工作区是存放你所有游戏项目的文件夹。\n"
            "每个游戏项目都会作为子目录保存在工作区里。"
        )
        desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        desc.setStyleSheet("margin-top: 8px; margin-bottom: 10px;")
        center.addWidget(desc)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.choose_workspace_btn = QPushButton("📁 选择工作区")
        self.choose_workspace_btn.setProperty("primaryCta", True)
        self.choose_workspace_btn.setMinimumWidth(164)
        self.choose_workspace_btn.setMinimumHeight(40)
        self.choose_workspace_btn.clicked.connect(self.pick_workspace)
        btn_row.addWidget(self.choose_workspace_btn)
        center.addLayout(btn_row)

        alt_row = QHBoxLayout()
        alt_row.addStretch()
        self.welcome_open_existing_btn = QPushButton("直接打开已有项目…")
        self.welcome_open_existing_btn.setProperty("pill", True)
        self.welcome_open_existing_btn.clicked.connect(self.open_existing_project)
        alt_row.addWidget(self.welcome_open_existing_btn)
        alt_row.addStretch()
        center.addLayout(alt_row)

        root.addLayout(center)
        root.addStretch(3)
        return page

    def _build_hub_page(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QFrame()
        header.setProperty("studioHeader", True)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 10, 20, 10)
        brand = QLabel("⚡ GalGame Maker")
        brand.setStyleSheet("font-size: 15px; font-weight: bold; color: #D92D20;")
        header_layout.addWidget(brand)
        header_layout.addSpacing(12)
        self.workspace_status_label = QLabel("工作区：未选择")
        self.workspace_status_label.setProperty("muted", True)
        header_layout.addWidget(self.workspace_status_label, 1)
        change_ws_btn = QPushButton("切换工作区")
        change_ws_btn.clicked.connect(self.pick_workspace)
        header_layout.addWidget(change_ws_btn)
        self.hub_theme_btn = QPushButton("🌙 深色模式")
        self.hub_theme_btn.setProperty("pill", True)
        self.hub_theme_btn.clicked.connect(self.theme_toggle_requested.emit)
        header_layout.addWidget(self.hub_theme_btn)
        root.addWidget(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(42, 24, 42, 28)
        body_layout.setSpacing(18)

        start_lbl = QLabel("开始")
        start_lbl.setProperty("heroTitle", True)
        body_layout.addWidget(start_lbl)

        hero = QFrame()
        hero.setProperty("heroCard", True)
        hero_outer = QVBoxLayout(hero)
        hero_outer.setContentsMargins(22, 18, 22, 16)
        hero_outer.setSpacing(14)

        hero_top = QHBoxLayout()
        hero_text = QVBoxLayout()
        hero_text.setSpacing(4)
        eyebrow = QLabel("开始你的第一个工程")
        eyebrow.setProperty("eyebrow", True)
        hero_text.addWidget(eyebrow)
        hero_title = QLabel("新建工程")
        hero_title.setProperty("heroTitle", True)
        hero_text.addWidget(hero_title)
        hero_sub = QLabel("从空白工程、内置短篇范例或恋爱分支模板开始")
        hero_sub.setProperty("muted", True)
        hero_text.addWidget(hero_sub)
        hero_top.addLayout(hero_text, 1)

        self.new_project_btn = QPushButton("+ 新建工程")
        self.new_project_btn.setProperty("primaryCta", True)
        self.new_project_btn.setMinimumHeight(40)
        self.new_project_btn.setMinimumWidth(128)
        self.new_project_btn.clicked.connect(lambda: self.start_wizard())
        hero_top.addWidget(self.new_project_btn)
        hero_outer.addLayout(hero_top)

        tiles_row = QHBoxLayout()
        tiles_row.setSpacing(10)
        for caption, handler in (
            ("📂 打开工程", self.open_existing_project),
            ("📖 打开示例项目", self.open_example_project),
            ("🗂 切换工作区", self.pick_workspace),
            ("✨ 从模板创建", lambda: self.start_wizard("branching_starter")),
        ):
            tile = QPushButton(caption)
            tile.setProperty("actionTile", True)
            tile.setMinimumHeight(46)
            tile.clicked.connect(handler)
            tiles_row.addWidget(tile, 1)
        hero_outer.addLayout(tiles_row)
        body_layout.addWidget(hero)

        recent_header = QHBoxLayout()
        recent_lbl = QLabel("最近打开与工作区工程")
        recent_lbl.setStyleSheet("font-size: 18px; font-weight: bold;")
        recent_header.addWidget(recent_lbl, 1)
        self.open_selected_recent_btn = QPushButton("打开选中工程")
        self.open_selected_recent_btn.clicked.connect(self._open_selected_list_project)
        recent_header.addWidget(self.open_selected_recent_btn)
        body_layout.addLayout(recent_header)

        self.recent_list = QListWidget()
        self.recent_list.setMinimumHeight(240)
        self.recent_list.itemDoubleClicked.connect(self._on_project_item_double_clicked)
        body_layout.addWidget(self.recent_list, 1)

        scroll.setWidget(body)
        root.addWidget(scroll, 1)
        return page

    def _build_wizard_page(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Header strip
        header = QFrame()
        header.setProperty("studioHeader", True)
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(20, 10, 20, 10)
        brand = QLabel("⚡ 新建视觉小说工程")
        brand.setStyleSheet("font-size: 14px; font-weight: bold;")
        h_layout.addWidget(brand)
        h_layout.addStretch()
        self.wizard_theme_btn = QPushButton("🌙 深色模式")
        self.wizard_theme_btn.setProperty("pill", True)
        self.wizard_theme_btn.clicked.connect(self.theme_toggle_requested.emit)
        h_layout.addWidget(self.wizard_theme_btn)
        outer.addWidget(header)

        content = QHBoxLayout()
        content.setContentsMargins(42, 28, 42, 28)
        content.setSpacing(36)

        # Left vertical stepper sidebar
        sidebar = QWidget()
        sidebar.setFixedWidth(210)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(0, 0, 0, 0)
        sb_layout.setSpacing(12)

        self.wizard_back_home_btn = QPushButton("< 返回")
        self.wizard_back_home_btn.setProperty("pill", True)
        self.wizard_back_home_btn.setFixedWidth(84)
        self.wizard_back_home_btn.clicked.connect(self.show_home)
        sb_layout.addWidget(self.wizard_back_home_btn)
        sb_layout.addSpacing(8)

        self._step_rows: list[_StepRow] = []
        for idx, name in enumerate(("选择模板", "命名游戏", "配置画布", "预览确认")):
            step_row = _StepRow(idx, name, self)
            step_row.clicked.connect(self._on_step_row_clicked)
            self._step_rows.append(step_row)
            sb_layout.addWidget(step_row)
        sb_layout.addStretch()
        content.addWidget(sidebar)

        # Right wizard steps
        self.wizard_steps = QStackedWidget()
        self.wizard_steps.addWidget(self._build_wizard_step0())
        self.wizard_steps.addWidget(self._build_wizard_step1())
        self.wizard_steps.addWidget(self._build_wizard_step2())
        self.wizard_steps.addWidget(self._build_wizard_step3())
        content.addWidget(self.wizard_steps, 1)

        outer.addLayout(content, 1)
        return page

    def _build_wizard_step0(self) -> QWidget:
        step = QWidget()
        layout = QVBoxLayout(step)
        layout.setSpacing(14)

        title = QLabel("选一个起点")
        title.setProperty("heroTitle", True)
        layout.addWidget(title)
        sub = QLabel("选一个模板作为起点。所有内置模板均可完全离线创建和编辑。")
        sub.setProperty("muted", True)
        layout.addWidget(sub)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(14)
        self._template_cards: dict[str, TemplateCard] = {}
        for tmpl in PROJECT_TEMPLATES:
            card = TemplateCard(tmpl, self)
            card.selected.connect(self._select_template)
            self._template_cards[tmpl["id"]] = card
            cards_row.addWidget(card)
        cards_row.addStretch()
        layout.addLayout(cards_row)
        layout.addStretch()

        footer = QHBoxLayout()
        footer.addStretch()
        self.step0_next_btn = QPushButton("下一步 >")
        self.step0_next_btn.setProperty("primaryCta", True)
        self.step0_next_btn.setMinimumWidth(116)
        self.step0_next_btn.clicked.connect(lambda: self.go_to_wizard_step(1))
        footer.addWidget(self.step0_next_btn)
        layout.addLayout(footer)
        return step

    def _build_wizard_step1(self) -> QWidget:
        step = QWidget()
        layout = QVBoxLayout(step)
        layout.setSpacing(12)

        title = QLabel("先给游戏取个名字")
        title.setProperty("heroTitle", True)
        layout.addWidget(title)
        sub = QLabel("这个名字会作为游戏窗口标题，也决定项目文件夹名。")
        sub.setProperty("muted", True)
        layout.addWidget(sub)

        name_lbl = QLabel("游戏名 *")
        name_lbl.setProperty("sectionTitle", True)
        layout.addWidget(name_lbl)
        self.game_name_input = QLineEdit()
        self.game_name_input.setPlaceholderText("例如：星夜物语")
        self.game_name_input.textChanged.connect(self._update_step1_preview)
        layout.addWidget(self.game_name_input)

        ws_lbl = QLabel("工作区")
        ws_lbl.setProperty("sectionTitle", True)
        layout.addWidget(ws_lbl)
        ws_row = QHBoxLayout()
        self.workspace_input = QLineEdit()
        self.workspace_input.setReadOnly(True)
        ws_row.addWidget(self.workspace_input, 1)
        self.change_ws_btn = QPushButton("更改")
        self.change_ws_btn.clicked.connect(self._pick_wizard_workspace)
        ws_row.addWidget(self.change_ws_btn)
        layout.addLayout(ws_row)

        path_lbl = QLabel("项目路径")
        path_lbl.setProperty("sectionTitle", True)
        layout.addWidget(path_lbl)
        self.project_path_preview = QLabel("")
        self.project_path_preview.setProperty("pathPreview", True)
        self.project_path_preview.setWordWrap(True)
        layout.addWidget(self.project_path_preview)

        self.name_error_label = QLabel("")
        self.name_error_label.setStyleSheet("color: #D92D20; font-size: 12px;")
        layout.addWidget(self.name_error_label)
        layout.addStretch()

        footer = QHBoxLayout()
        footer.addStretch()
        prev_btn = QPushButton("上一步")
        prev_btn.clicked.connect(lambda: self.go_to_wizard_step(0))
        footer.addWidget(prev_btn)
        self.step1_next_btn = QPushButton("下一步 >")
        self.step1_next_btn.setProperty("primaryCta", True)
        self.step1_next_btn.setMinimumWidth(116)
        self.step1_next_btn.clicked.connect(lambda: self.go_to_wizard_step(2))
        footer.addWidget(self.step1_next_btn)
        layout.addLayout(footer)
        return step

    def _build_wizard_step2(self) -> QWidget:
        step = QWidget()
        layout = QVBoxLayout(step)
        layout.setSpacing(10)

        title = QLabel("配置画布")
        title.setProperty("heroTitle", True)
        layout.addWidget(title)
        sub = QLabel("选择分辨率和一些可选元数据。创建后仍可在项目设置中更改。")
        sub.setProperty("muted", True)
        layout.addWidget(sub)

        res_lbl = QLabel("画布分辨率")
        res_lbl.setProperty("sectionTitle", True)
        layout.addWidget(res_lbl)
        self.resolution_combo = QComboBox()
        for key, width, height, label in CANVAS_PRESETS:
            self.resolution_combo.addItem(label, (width, height))
        layout.addWidget(self.resolution_combo)

        res_hint = QLabel("提示：创建后仍可在「项目设置」中更改")
        res_hint.setProperty("muted", True)
        layout.addWidget(res_hint)

        author_lbl = QLabel("作者")
        author_lbl.setProperty("sectionTitle", True)
        layout.addWidget(author_lbl)
        self.author_input = QLineEdit()
        self.author_input.setPlaceholderText("(可选)")
        layout.addWidget(self.author_input)

        desc_lbl = QLabel("描述")
        desc_lbl.setProperty("sectionTitle", True)
        layout.addWidget(desc_lbl)
        self.description_input = QTextEdit()
        self.description_input.setMaximumHeight(82)
        self.description_input.setPlaceholderText("(可选) 一段简短的介绍")
        layout.addWidget(self.description_input)

        self.advanced_toggle_btn = QPushButton("▾ 高级设置")
        self.advanced_toggle_btn.setCheckable(True)
        self.advanced_toggle_btn.setChecked(True)
        self.advanced_toggle_btn.setProperty("pill", True)
        self.advanced_toggle_btn.setFixedWidth(120)
        self.advanced_toggle_btn.toggled.connect(self._toggle_advanced_settings)
        layout.addWidget(self.advanced_toggle_btn)

        self.advanced_panel = QFrame()
        self.advanced_panel.setProperty("studioCard", True)
        adv_form = QFormLayout(self.advanced_panel)
        adv_form.setContentsMargins(12, 10, 12, 10)
        self.window_title_input = QLineEdit()
        self.window_title_input.setPlaceholderText("留空则使用游戏名作为窗口标题")
        adv_form.addRow("窗口标题", self.window_title_input)

        bg_row = QHBoxLayout()
        self.bg_color_swatch = QPushButton()
        self.bg_color_swatch.setFixedSize(28, 28)
        self.bg_color_swatch.clicked.connect(self._pick_wizard_bg_color)
        bg_row.addWidget(self.bg_color_swatch)
        self.bg_color_input = QLineEdit("#000000")
        self.bg_color_input.setMaximumWidth(120)
        self.bg_color_input.textChanged.connect(self._sync_bg_swatch)
        bg_row.addWidget(self.bg_color_input)
        pick_color_btn = QPushButton("选择颜色")
        pick_color_btn.clicked.connect(self._pick_wizard_bg_color)
        bg_row.addWidget(pick_color_btn)
        bg_row.addStretch()
        adv_form.addRow("背景色", bg_row)
        layout.addWidget(self.advanced_panel)
        self._sync_bg_swatch("#000000")

        layout.addStretch()
        footer = QHBoxLayout()
        footer.addStretch()
        prev_btn = QPushButton("上一步")
        prev_btn.clicked.connect(lambda: self.go_to_wizard_step(1))
        footer.addWidget(prev_btn)
        self.step2_next_btn = QPushButton("下一步 >")
        self.step2_next_btn.setProperty("primaryCta", True)
        self.step2_next_btn.setMinimumWidth(116)
        self.step2_next_btn.clicked.connect(lambda: self.go_to_wizard_step(3))
        footer.addWidget(self.step2_next_btn)
        layout.addLayout(footer)
        return step

    def _build_wizard_step3(self) -> QWidget:
        step = QWidget()
        layout = QVBoxLayout(step)
        layout.setSpacing(12)

        title = QLabel("确认并创建")
        title.setProperty("heroTitle", True)
        layout.addWidget(title)
        sub = QLabel("检查信息无误后点击“创建”。")
        sub.setProperty("muted", True)
        layout.addWidget(sub)

        self.preview_banner = CanvasPreviewBanner(self)
        layout.addWidget(self.preview_banner)

        summary_card = QFrame()
        summary_card.setProperty("studioCard", True)
        form = QFormLayout(summary_card)
        form.setContentsMargins(14, 12, 14, 12)
        form.setSpacing(8)
        self.summary_path = QLabel("")
        self.summary_path.setWordWrap(True)
        self.summary_template = QLabel("")
        self.summary_author = QLabel("")
        self.summary_desc = QLabel("")
        self.summary_desc.setWordWrap(True)
        self.summary_window_title = QLabel("")
        form.addRow("路径", self.summary_path)
        form.addRow("模板", self.summary_template)
        form.addRow("作者", self.summary_author)
        form.addRow("描述", self.summary_desc)
        form.addRow("窗口标题", self.summary_window_title)
        layout.addWidget(summary_card)
        layout.addStretch()

        footer = QHBoxLayout()
        footer.addStretch()
        prev_btn = QPushButton("上一步")
        prev_btn.clicked.connect(lambda: self.go_to_wizard_step(2))
        footer.addWidget(prev_btn)
        self.wizard_create_btn = QPushButton("创建 ✓")
        self.wizard_create_btn.setProperty("primaryCta", True)
        self.wizard_create_btn.setMinimumWidth(116)
        self.wizard_create_btn.clicked.connect(self.create_from_wizard)
        footer.addWidget(self.wizard_create_btn)
        layout.addLayout(footer)
        return step

    def set_theme_label(self, theme: str) -> None:
        text = "☀ 浅色模式" if theme == "dark" else "🌙 深色模式"
        for btn in (self.welcome_theme_btn, self.hub_theme_btn, self.wizard_theme_btn):
            btn.setText(text)

    def show_home(self) -> None:
        ws = self.config.get("workspace_dir")
        if isinstance(ws, str) and ws and Path(ws).is_dir():
            self.refresh_projects(self.config)
            self.pages.setCurrentWidget(self.hub_page)
        else:
            self.pages.setCurrentWidget(self.welcome_page)

    def refresh_projects(self, config: dict[str, Any] | None = None) -> None:
        if config is not None:
            self.config = config
        ws = self.config.get("workspace_dir")
        if ws:
            self.workspace_status_label.setText(f"工作区：{ws}")
        else:
            self.workspace_status_label.setText("工作区：未选择")

        self.recent_list.clear()
        seen_paths: set[str] = set()

        for proj in scan_workspace_projects(ws):
            norm = str(Path(proj["path"]).resolve()).casefold()
            seen_paths.add(norm)
            dt_str = datetime.fromtimestamp(proj["modified_at"]).strftime("%Y-%m-%d %H:%M")
            caption = (
                f"{proj['title']}    ·    {proj['node_count']} 节点 / {proj['asset_count']} 素材"
                f"    ·    {dt_str}\n{proj['path']}"
            )
            item = QListWidgetItem(caption)
            item.setData(Qt.ItemDataRole.UserRole, proj["path"])
            self.recent_list.addItem(item)

        for recent in self.config.get("recent_projects", []):
            p_str = recent.get("path", "")
            if not p_str:
                continue
            p_path = Path(p_str)
            if not (p_path / "project.json").is_file():
                continue
            norm = str(p_path.resolve()).casefold()
            if norm in seen_paths:
                continue
            seen_paths.add(norm)
            title = recent.get("title") or p_path.name
            caption = f"{title}    ·    最近打开\n{p_str}"
            item = QListWidgetItem(caption)
            item.setData(Qt.ItemDataRole.UserRole, str(p_path.resolve()))
            self.recent_list.addItem(item)

        if self.recent_list.count() == 0:
            placeholder = QListWidgetItem("工作区中暂无工程，点击右上角「+ 新建工程」开始你的第一个作品。")
            placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
            self.recent_list.addItem(placeholder)

    def pick_workspace(self) -> None:
        initial = self.config.get("workspace_dir") or str(Path.home())
        directory = QFileDialog.getExistingDirectory(self, "选择工作区文件夹", initial)
        if not directory:
            return
        resolved = str(Path(directory).resolve())
        self.config["workspace_dir"] = resolved
        self.workspace_changed.emit(resolved)
        self.refresh_projects(self.config)
        self.pages.setCurrentWidget(self.hub_page)

    def open_existing_project(self) -> None:
        initial = self.config.get("workspace_dir") or str(Path.home())
        folder = QFileDialog.getExistingDirectory(self, "打开工程文件夹", initial)
        if not folder:
            return
        self._open_project_path(Path(folder))

    def open_example_project(self) -> None:
        example_dir = example_story_path()
        if not (example_dir / "project.json").is_file():
            QMessageBox.information(self, "示例项目", "未找到内置示例项目 examples/short_story")
            return
        self._open_project_path(example_dir)

    def _open_selected_list_project(self) -> None:
        item = self.recent_list.currentItem()
        if item is None:
            return
        path_str = item.data(Qt.ItemDataRole.UserRole)
        if path_str:
            self._open_project_path(Path(path_str))

    def _on_project_item_double_clicked(self, item: QListWidgetItem) -> None:
        path_str = item.data(Qt.ItemDataRole.UserRole)
        if path_str:
            self._open_project_path(Path(path_str))

    def _open_project_path(self, folder: Path) -> None:
        try:
            project = load_project(folder)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "打开失败", str(error))
            return
        self.project_opened.emit(folder.resolve(), project)

    def start_wizard(self, template_id: str | None = None) -> None:
        self._select_template(template_id or "blank")
        ws = self.config.get("workspace_dir") or ""
        self.workspace_input.setText(ws)
        if not self.game_name_input.text().strip():
            self.game_name_input.setText("新的视觉小说")
        self.author_input.clear()
        self.description_input.clear()
        self.window_title_input.clear()
        self.bg_color_input.setText("#000000")
        self.resolution_combo.setCurrentIndex(0)
        self.go_to_wizard_step(0)
        self.pages.setCurrentWidget(self.wizard_page)

    def _select_template(self, template_id: str) -> None:
        self.selected_template_id = template_id
        for tid, card in self._template_cards.items():
            card.set_selected(tid == template_id)

    def _on_step_row_clicked(self, target_step: int) -> None:
        if target_step <= self.current_wizard_step:
            self.go_to_wizard_step(target_step)
        elif target_step == 1 or self._validate_step1(silent=True):
            self.go_to_wizard_step(target_step)

    def go_to_wizard_step(self, index: int) -> None:
        index = max(0, min(3, index))
        if index >= 2 and not self._validate_step1(silent=False):
            return
        self.current_wizard_step = index
        self.wizard_steps.setCurrentIndex(index)
        for idx, row in enumerate(self._step_rows):
            if idx < index:
                row.set_state("done")
            elif idx == index:
                row.set_state("active")
            else:
                row.set_state("pending")
        if index == 1:
            self._update_step1_preview()
        elif index == 3:
            self._update_step3_summary()

    def _pick_wizard_workspace(self) -> None:
        initial = self.workspace_input.text() or self.config.get("workspace_dir") or str(Path.home())
        directory = QFileDialog.getExistingDirectory(self, "选择项目工作区", initial)
        if not directory:
            return
        resolved = str(Path(directory).resolve())
        self.workspace_input.setText(resolved)
        self.config["workspace_dir"] = resolved
        self.workspace_changed.emit(resolved)
        self._update_step1_preview()

    def _target_project_dir(self) -> Path | None:
        ws = self.workspace_input.text().strip()
        name = self.game_name_input.text().strip()
        if not ws or not name:
            return None
        if name in {".", ".."} or any(sep in name for sep in ("/", "\\", ":")):
            return None
        return Path(ws) / name

    def _validate_step1(self, *, silent: bool = True) -> bool:
        ws = self.workspace_input.text().strip()
        raw_name = self.game_name_input.text()
        name = raw_name.strip()
        err = ""
        if not ws or not Path(ws).is_dir():
            err = "请先选择一个有效的工作区文件夹"
        elif not name:
            err = "请输入游戏名称"
        elif (
            name in {".", ".."}
            or _WIN_ILLEGAL_NAME_RE.search(name)
            or Path(name).name != name
        ):
            err = "游戏名称不能包含路径分隔符或非法文件名字符 (<>:\"/\\|?*)"
        elif name.endswith(".") or name.split(".", 1)[0].strip().upper() in _WIN_RESERVED_STEMS:
            err = "游戏名称不能以句点结尾或使用 Windows 系统保留名称"
        else:
            target = Path(ws) / name
            if target.exists():
                if not target.is_dir():
                    err = f"目标路径已存在且不是文件夹：{target}"
                elif any(target.iterdir()):
                    err = f"目录已存在且非空：{target}"
        self.name_error_label.setText(err)
        self.step1_next_btn.setEnabled(not err)
        if err and not silent:
            QMessageBox.warning(self, "信息不完整", err)
        return not err

    def _update_step1_preview(self) -> None:
        ws = self.workspace_input.text().strip()
        name = self.game_name_input.text().strip()
        if ws and name:
            self.project_path_preview.setText(str(Path(ws) / name))
        elif ws:
            self.project_path_preview.setText(f"{ws}\\<游戏名>")
        else:
            self.project_path_preview.setText("请选择工作区并输入游戏名")
        self._validate_step1(silent=True)

    def _toggle_advanced_settings(self, checked: bool) -> None:
        self.advanced_panel.setVisible(checked)
        self.advanced_toggle_btn.setText("▾ 高级设置" if checked else "▸ 高级设置")

    def _sync_bg_swatch(self, text: str) -> None:
        cleaned = text.strip()
        if HEX_COLOR_PATTERN.fullmatch(cleaned):
            self._wizard_bg_color = cleaned.upper()
            self.bg_color_swatch.setStyleSheet(
                f"background-color: {self._wizard_bg_color}; border: 1px solid #98A2B3; border-radius: 5px;"
            )

    def _pick_wizard_bg_color(self) -> None:
        initial = QColor(self._wizard_bg_color)
        chosen = QColorDialog.getColor(initial, self, "选择画布背景色")
        if chosen.isValid():
            self.bg_color_input.setText(chosen.name().upper())

    def _wizard_settings(self) -> dict[str, Any]:
        width, height = self.resolution_combo.currentData() or (1920, 1080)
        bg = self.bg_color_input.text().strip()
        if not HEX_COLOR_PATTERN.fullmatch(bg):
            bg = "#000000"
        return {
            "canvas_width": int(width),
            "canvas_height": int(height),
            "author": self.author_input.text().strip(),
            "description": self.description_input.toPlainText().strip(),
            "window_title": self.window_title_input.text().strip(),
            "background_color": bg.upper(),
            "autosave_enabled": True,
            "autosave_interval_sec": 60,
        }

    def _update_step3_summary(self) -> None:
        target = self._target_project_dir()
        settings = self._wizard_settings()
        title = self.game_name_input.text().strip()
        tmpl_name = next(
            (t["name"] for t in PROJECT_TEMPLATES if t["id"] == self.selected_template_id),
            self.selected_template_id,
        )
        self.preview_banner.set_preview(
            settings["canvas_width"],
            settings["canvas_height"],
            settings["background_color"],
            settings["window_title"] or title,
        )
        self.summary_path.setText(str(target) if target else "-")
        self.summary_template.setText(tmpl_name)
        self.summary_author.setText(settings["author"] or "未填写")
        self.summary_desc.setText(settings["description"] or "未填写")
        self.summary_window_title.setText(settings["window_title"] or "(等于游戏名)")

    def create_from_wizard(self) -> bool:
        if not self._validate_step1(silent=False):
            return False
        target = self._target_project_dir()
        if target is None:
            return False
        title = self.game_name_input.text().strip()
        settings = self._wizard_settings()
        try:
            project = create_project_from_template(
                self.selected_template_id,
                target,
                title,
                settings=settings,
            )
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "创建失败", str(error))
            return False
        self.project_opened.emit(target.resolve(), project)
        return True
