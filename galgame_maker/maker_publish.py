"""LetsGal-style Publish Readiness checker, project statistics, and export hub."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .branch_check import BranchCheckCache
from .effects import PERFORMANCE_ITEM_TYPES
from .project import normalized_project_settings, resolve_asset_path, verify_assets
from .rich_text import extract_variable_names, strip_rich_tags
from .runtime_data import CompileError, compile_game


@dataclass(frozen=True)
class ReadinessCheck:
    """Single pre-flight health check in the Publish Hub."""

    key: str
    title: str
    status: str  # "pass" | "warning" | "error"
    detail: str


@dataclass(frozen=True)
class ProjectStats:
    """Summary metrics computed across the editable project snapshot."""

    node_count: int
    edge_count: int
    ending_count: int
    choice_count: int
    character_count: int
    variable_count: int
    dialogue_count: int
    narration_count: int
    effect_block_count: int
    total_words: int
    total_assets: int
    used_assets: int
    unused_assets: int
    estimated_media_bytes: int


@dataclass(frozen=True)
class PublishReport:
    """Complete pre-flight readiness & statistics snapshot for the Publish Hub."""

    ready: bool
    checks: list[ReadinessCheck]
    stats: ProjectStats
    unused_asset_ids: list[str]


def resolve_default_player_bundle() -> Path:
    """Return the packaged or local Windows standalone player directory path."""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "player_bundle"
    return Path(__file__).resolve().parent.parent / "dist" / "GalGamePlayer"


def format_byte_size(num_bytes: int) -> str:
    """Format byte size using human-readable units."""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024.0:.1f} KB"
    return f"{num_bytes / (1024.0 * 1024.0):.2f} MB"


def _fallback_used_asset_ids(project: dict[str, Any]) -> set[str]:
    used: set[str] = set()
    for node in project.get("nodes", []):
        ending = node.get("ending")
        if isinstance(ending, dict) and ending.get("credits_video_asset_id"):
            used.add(ending["credits_video_asset_id"])
        for item in node.get("items", []):
            for field in ("asset_id", "voice_asset_id"):
                val = item.get(field)
                if isinstance(val, str) and val:
                    used.add(val)
    theme = project.get("theme") or {}
    for part in ("dialogue", "choice", "menu"):
        img = (theme.get(part) or {}).get("image_asset_id")
        if isinstance(img, str) and img:
            used.add(img)
    return used


def analyze_publish_readiness(
    project: dict[str, Any],
    root: Path | str,
    *,
    branch_cache: BranchCheckCache | None = None,
    player_bundle: Path | str | None = None,
    hash_cache: dict[tuple[str, int, int], str] | None = None,
) -> PublishReport:
    """Run compilation, SHA-256 verification, unused-asset audit, and compute statistics."""
    root_path = Path(root)
    nodes = project.get("nodes", [])
    edges = project.get("edges", [])
    assets = project.get("assets", [])

    outgoing_counts = {n["id"]: 0 for n in nodes}
    for edge in edges:
        src = edge.get("from_node_id")
        if src in outgoing_counts:
            outgoing_counts[src] += 1

    ending_count = sum(1 for n in nodes if n.get("ending") is not None)
    choice_count = sum(len(n.get("choices", [])) for n in nodes)
    dialogue_count = 0
    narration_count = 0
    effect_block_count = 0
    total_words = 0
    declared_vars = {str(v.get("name", "")) for v in project.get("variables", [])}
    unresolved_vars: set[str] = set()

    for node in nodes:
        for item in node.get("items", []):
            kind = item.get("type")
            if kind == "dialogue":
                dialogue_count += 1
                raw_text = item.get("text", "")
                total_words += len(re.sub(r"\s+", "", strip_rich_tags(raw_text)))
                unresolved_vars.update(
                    name for name in extract_variable_names(raw_text) if name not in declared_vars
                )
            elif kind == "narration":
                narration_count += 1
                raw_text = item.get("text", "")
                total_words += len(re.sub(r"\s+", "", strip_rich_tags(raw_text)))
                unresolved_vars.update(
                    name for name in extract_variable_names(raw_text) if name not in declared_vars
                )
            elif kind in PERFORMANCE_ITEM_TYPES:
                effect_block_count += 1
        for choice in node.get("choices", []):
            total_words += len(re.sub(r"\s+", "", choice.get("text", "")))

    checks: list[ReadinessCheck] = []

    # 1. Start node check
    start_id = project.get("start_node_id")
    start_node = next((n for n in nodes if n["id"] == start_id), None)
    if start_node is not None:
        checks.append(
            ReadinessCheck("start_node", "开场节点", "pass", f"已设置开场节点：{start_node['name']}")
        )
    else:
        checks.append(
            ReadinessCheck("start_node", "开场节点", "error", "尚未设置有效的开场剧情节点")
        )

    # 2. Compile & Z3 branch verification
    compiled: dict[str, Any] | None = None
    unended_count = sum(
        1 for n in nodes if n.get("ending") is None and outgoing_counts.get(n["id"], 0) == 0
    )
    try:
        compiled = compile_game(project, root_path, branch_cache=branch_cache)
    except (CompileError, ValueError, OSError) as error:
        checks.append(ReadinessCheck("compile", "剧本与分支编译检查", "error", str(error)))
    else:
        if unended_count > 0:
            checks.append(
                ReadinessCheck(
                    "compile",
                    "剧本与分支编译检查",
                    "warning",
                    f"编译与 Z3 检查通过；注意有 {unended_count} 个终点节点未标记为结局",
                )
            )
        else:
            checks.append(
                ReadinessCheck(
                    "compile",
                    "剧本与分支编译检查",
                    "pass",
                    f"全部 {len(nodes)} 个节点、Z3 分支条件与资产引用检查通过",
                )
            )

    # 3. Used / unused asset determination (clamped to defined project assets)
    known_asset_ids = {a["id"] for a in assets}
    if compiled is not None:
        used_ids = {a["id"] for a in compiled.get("assets", [])} & known_asset_ids
    else:
        used_ids = _fallback_used_asset_ids(project) & known_asset_ids
    unused_asset_ids = [a["id"] for a in assets if a["id"] not in used_ids]

    # 4. Asset SHA-256 verification (used assets block export; unused mismatch warns only)
    issues = verify_assets(root_path, project, hash_cache=hash_cache)
    used_issues = [issue for issue in issues if issue.get("asset_id") in used_ids]
    if used_issues:
        first = used_issues[0]
        checks.append(
            ReadinessCheck(
                "assets_sha256",
                "素材 SHA-256 完整性",
                "error",
                f"发现 {len(used_issues)} 项在用素材异常，首个异常：{first['name']} ({first['issue']})",
            )
        )
    elif issues:
        first = issues[0]
        checks.append(
            ReadinessCheck(
                "assets_sha256",
                "素材 SHA-256 完整性",
                "warning",
                f"检测到 {len(issues)} 个未引用素材校验异常（不影响导出）：{first['name']} ({first['issue']})",
            )
        )
    else:
        checks.append(
            ReadinessCheck(
                "assets_sha256",
                "素材 SHA-256 完整性",
                "pass",
                f"全部 {len(assets)} 个工程素材文件存在且 SHA-256 一致",
            )
        )

    # 5. Unused asset audit
    if unused_asset_ids:
        checks.append(
            ReadinessCheck(
                "unused_assets",
                "素材裁剪分析",
                "warning",
                f"检测到 {len(unused_asset_ids)} 个未在剧情/主题中引用的素材，导出时将自动裁剪",
            )
        )
    else:
        checks.append(
            ReadinessCheck(
                "unused_assets",
                "素材裁剪分析",
                "pass",
                "工程内所有素材均已被剧情或界面主题使用",
            )
        )

    if unresolved_vars:
        preview = ", ".join(sorted(unresolved_vars)[:5])
        checks.append(
            ReadinessCheck(
                "unresolved_vars",
                "文本变量插值检查",
                "warning",
                f"存在 {len(unresolved_vars)} 个未定义变量占位符：{preview}",
            )
        )

    # 5. Standalone player bundle presence
    bundle_path = Path(player_bundle) if player_bundle is not None else resolve_default_player_bundle()
    if bundle_path.is_dir():
        checks.append(
            ReadinessCheck("player_bundle", "独立播放器包", "pass", f"已就绪：{bundle_path}")
        )
    else:
        checks.append(
            ReadinessCheck(
                "player_bundle",
                "独立播放器包",
                "warning",
                f"未检测到 {bundle_path}，可正常校验工程但导出前需打包独立播放器",
            )
        )

    media_bytes = 0
    for asset in assets:
        if asset["id"] not in used_ids:
            continue
        try:
            file_path = resolve_asset_path(root_path, asset["path"])
            if file_path.is_file():
                media_bytes += file_path.stat().st_size
        except (OSError, ValueError):
            pass

    stats = ProjectStats(
        node_count=len(nodes),
        edge_count=len(edges),
        ending_count=ending_count,
        choice_count=choice_count,
        character_count=len(project.get("characters", [])),
        variable_count=len(project.get("variables", [])),
        dialogue_count=dialogue_count,
        narration_count=narration_count,
        effect_block_count=effect_block_count,
        total_words=total_words,
        total_assets=len(assets),
        used_assets=len(used_ids),
        unused_assets=len(unused_asset_ids),
        estimated_media_bytes=media_bytes,
    )
    ready = all(check.status != "error" for check in checks)
    return PublishReport(ready=ready, checks=checks, stats=stats, unused_asset_ids=unused_asset_ids)


class PublishPanel(QWidget):
    """Dedicated LetsGal-style '发布游戏' pre-flight readiness checklist and export hub."""

    def __init__(self, maker):
        super().__init__()
        self.maker = maker
        self._hash_cache: dict[tuple[str, int, int], str] = {}
        self._stale = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)

        top = QHBoxLayout()
        title_box = QVBoxLayout()
        heading = QLabel("发布准备与构建导出中心")
        heading.setStyleSheet("font-size: 18px; font-weight: bold;")
        title_box.addWidget(heading)
        sub = QLabel("在导出独立游玩包之前自动校验开场节点、Z3 分支逻辑、素材 SHA-256 哈希与未用资源裁剪。")
        sub.setProperty("muted", True)
        title_box.addWidget(sub)
        top.addLayout(title_box, 1)

        self.refresh_btn = QPushButton("🔄 重新体检")
        self.refresh_btn.setProperty("pill", True)
        self.refresh_btn.clicked.connect(self.refresh)
        top.addWidget(self.refresh_btn)

        self.settings_btn = QPushButton("⚙ 项目设置")
        self.settings_btn.setProperty("pill", True)
        self.settings_btn.clicked.connect(self.maker.open_project_settings)
        top.addWidget(self.settings_btn)
        outer.addLayout(top)

        self.readiness_banner = QLabel("尚未打开项目")
        self.readiness_banner.setProperty("sectionTitle", True)
        outer.addWidget(self.readiness_banner)

        # 4 KPI Cards
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(10)
        self.kpi_nodes_val = self._make_kpi_card(kpi_grid, 0, "剧情结构")
        self.kpi_words_val = self._make_kpi_card(kpi_grid, 1, "剧本与演出")
        self.kpi_endings_val = self._make_kpi_card(kpi_grid, 2, "角色与结局")
        self.kpi_size_val = self._make_kpi_card(kpi_grid, 3, "导出素材体检")
        outer.addLayout(kpi_grid)

        checks_title = QLabel("发布前检查清单")
        checks_title.setProperty("sectionTitle", True)
        outer.addWidget(checks_title)

        self.checks_list = QListWidget()
        outer.addWidget(self.checks_list, 1)

        meta_card = QFrame()
        meta_card.setProperty("studioCard", True)
        meta_layout = QVBoxLayout(meta_card)
        meta_layout.setContentsMargins(12, 10, 12, 10)
        self.meta_summary_label = QLabel("")
        self.meta_summary_label.setWordWrap(True)
        meta_layout.addWidget(self.meta_summary_label)
        outer.addWidget(meta_card)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.credits_btn = QPushButton("🎬 生成片尾报幕 MP4")
        self.credits_btn.clicked.connect(self.maker.generate_credits)
        actions.addWidget(self.credits_btn)

        self.playtest_btn = QPushButton("▶ 完整试玩检验 (F5)")
        self.playtest_btn.clicked.connect(self.maker.preview)
        actions.addWidget(self.playtest_btn)

        actions.addStretch()

        self.export_btn = QPushButton("📦 导出独立游戏目录")
        self.export_btn.setProperty("primaryCta", True)
        self.export_btn.clicked.connect(self.maker.export)
        actions.addWidget(self.export_btn)
        outer.addLayout(actions)

    def _make_kpi_card(self, grid: QGridLayout, col: int, label_text: str) -> QLabel:
        card = QFrame()
        card.setProperty("studioCard", True)
        box = QVBoxLayout(card)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(4)
        cap = QLabel(label_text)
        cap.setProperty("muted", True)
        box.addWidget(cap)
        val = QLabel("-")
        val.setStyleSheet("font-size: 16px; font-weight: bold;")
        val.setWordWrap(True)
        box.addWidget(val)
        grid.addWidget(card, 0, col)
        return val

    def mark_stale(self) -> None:
        self._stale = True
        self._hash_cache.clear()
        if self.maker.project is None or self.maker.root is None:
            self.checks_list.clear()
            self.readiness_banner.setText("尚未打开项目")
            for lbl in (
                self.kpi_nodes_val,
                self.kpi_words_val,
                self.kpi_endings_val,
                self.kpi_size_val,
            ):
                lbl.setText("-")
            self.meta_summary_label.setText("")
        else:
            self.readiness_banner.setText("⏳ 工程已变更，点击「重新体检」或切换到此页时自动刷新")

    def refresh(self) -> PublishReport | None:
        self._stale = False
        self.checks_list.clear()
        if self.maker.project is None or self.maker.root is None:
            self.readiness_banner.setText("尚未打开项目")
            for lbl in (
                self.kpi_nodes_val,
                self.kpi_words_val,
                self.kpi_endings_val,
                self.kpi_size_val,
            ):
                lbl.setText("-")
            self.meta_summary_label.setText("")
            return None

        report = analyze_publish_readiness(
            self.maker.project,
            self.maker.root,
            branch_cache=self.maker.branch_cache,
            hash_cache=self._hash_cache,
        )
        s = report.stats
        self.kpi_nodes_val.setText(f"{s.node_count} 节点 · {s.edge_count} 连线")
        self.kpi_words_val.setText(
            f"{s.total_words} 字 · {s.dialogue_count + s.narration_count} 台词 · {s.effect_block_count} 特效"
        )
        self.kpi_endings_val.setText(f"{s.ending_count} 结局 · {s.character_count} 角色 · {s.choice_count} 选项")
        self.kpi_size_val.setText(
            f"{format_byte_size(s.estimated_media_bytes)} ({s.used_assets}/{s.total_assets} 素材)"
        )

        if report.ready:
            self.readiness_banner.setText("✅ 发布体检通过：工程已满足编译与导出要求")
        else:
            self.readiness_banner.setText("❌ 发现阻断问题：请先修复下方标红项再导出游戏")

        icon_map = {"pass": "✅", "warning": "⚠️", "error": "❌"}
        for chk in report.checks:
            row = QListWidgetItem(f"{icon_map.get(chk.status, '•')} {chk.title} — {chk.detail}")
            self.checks_list.addItem(row)

        settings = normalized_project_settings(self.maker.project)
        title = self.maker.project.get("title", "")
        win_title = settings["window_title"] or title
        author = settings["author"] or "未填写"
        highlight_str = "开启" if settings.get("highlight_speaker", True) else "关闭"
        self.meta_summary_label.setText(
            f"作品：{title}   |   作者：{author}   |   窗口标题：{win_title}\n"
            f"画布分辨率：{settings['canvas_width']} × {settings['canvas_height']}   |   "
            f"发言立绘高亮：{highlight_str}   |   变量总数：{s.variable_count}"
        )
        return report
