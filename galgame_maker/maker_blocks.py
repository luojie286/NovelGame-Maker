"""LetsGal-style visual block cards, custom list widget, and Tab command palette."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
)

from .effects import (
    CURTAIN_ACTION_LABELS,
    CURTAIN_MODE_LABELS,
    FILTER_PRESET_LABELS,
    PARTICLE_PRESET_LABELS,
    normalize_camera,
    normalize_curtain,
    normalize_filter,
    normalize_particle,
    normalize_reset_camera,
    normalize_wait,
)
from .project import resolve_asset_path
from .rich_text import strip_rich_tags

BLOCK_META_ROLE = Qt.ItemDataRole.UserRole + 1

PALETTE_COMMANDS: list[tuple[str, str, str, str]] = [
    ("dialogue", "基础", "角色对白", "插入角色说话台词 (dialogue)"),
    ("narration", "基础", "旁白文本", "插入剧情旁白或心理描写 (narration)"),
    ("batch_script", "基础", "批量剧本写作", "按「角色：台词」批量导入多行剧本"),
    ("set_background", "演出", "设置背景", "切换或清除当前舞台背景图 (set_background)"),
    ("show_sprite", "演出", "显示立绘", "在左/中/右槽位显示角色立绘 (show_sprite)"),
    ("hide_sprite", "演出", "隐藏立绘", "移除指定槽位上的立绘 (hide_sprite)"),
    ("curtain", "演出", "幕布转场", "合上或打开全屏、电影上下黑边等幕布效果 (curtain)"),
    ("camera", "演出", "镜头运镜", "控制镜头缩放、平移、旋转、震动与暗角 (camera)"),
    ("reset_camera", "演出", "复位摄像机", "平滑恢复镜头位置、缩放与暗角 (reset_camera)"),
    ("particle", "演出", "粒子特效", "飘雪、细雨、樱花瓣、星尘或关闭粒子 (particle)"),
    ("filter", "演出", "画面滤镜", "暖阳、怀旧、清冷、夜幕、黑白回忆等画面滤镜 (filter)"),
    ("play_bgm", "音频", "播放背景音乐", "播放循环或单次背景音乐/歌曲 (play_bgm)"),
    ("stop_bgm", "音频", "停止背景音乐", "停止当前背景音乐 (stop_bgm)"),
    ("play_sfx", "音频", "播放音效", "播放一次性动作或环境音效 (play_sfx)"),
    ("wait", "流程", "等待", "暂停指定毫秒数以控制演出节奏 (wait)"),
    ("add_choice", "流程", "添加分支选项", "为当前节点增加一个分支选项"),
    ("connect_nodes", "流程", "连接后继节点", "设置到下一节点的条件连接"),
    ("add_node", "流程", "新建剧情节点", "在剧本中创建一个新节点"),
]


class ScriptBlockDelegate(QStyledItemDelegate):
    """Paints each playback item as a LetsGal Studio visual block card."""

    def __init__(self, window=None, parent=None):
        super().__init__(parent)
        self.window = window
        self.dark = False
        self._thumb_cache: dict[tuple[str, str, int, int], QPixmap] = {}

    def clear_cache(self) -> None:
        self._thumb_cache.clear()

    def _load_thumbnail(self, meta: dict[str, Any], width: int, height: int) -> QPixmap:
        asset_id = meta.get("asset_id")
        asset_path = meta.get("asset_path")
        root = meta.get("root") or (self.window.root if self.window is not None else None)
        if not asset_id or not asset_path or root is None:
            return QPixmap()
        sha = str(meta.get("asset_sha", ""))
        key = (str(asset_id), sha, width, height)
        if key not in self._thumb_cache:
            try:
                resolved = resolve_asset_path(Path(root), str(asset_path))
                img = QImage(str(resolved))
                if img.isNull():
                    self._thumb_cache[key] = QPixmap()
                else:
                    pix = QPixmap.fromImage(img).scaled(
                        width,
                        height,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    self._thumb_cache[key] = pix
            except (OSError, ValueError):
                self._thumb_cache[key] = QPixmap()
        return self._thumb_cache[key]

    def sizeHint(self, option, index) -> QSize:
        meta = index.data(BLOCK_META_ROLE)
        width = max(240, option.rect.width() if option.rect.width() > 0 else 360)
        if not isinstance(meta, dict):
            return QSize(width, 44)
        kind = meta.get("type", "")
        if kind in {"set_background", "show_sprite"}:
            return QSize(width, 62)
        if kind in {"dialogue", "narration"}:
            return QSize(width, 56)
        return QSize(width, 46)

    def _draw_pill(
        self,
        painter: QPainter,
        x: float,
        y: float,
        text: str,
        bg: QColor,
        fg: QColor,
        *,
        border: QColor | None = None,
    ) -> float:
        font = QFont(painter.font())
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        tw = painter.fontMetrics().horizontalAdvance(text) + 14
        rect = QRectF(x, y, tw, 20)
        painter.setBrush(bg)
        painter.setPen(QPen(border, 1) if border else Qt.PenStyle.NoPen)
        painter.drawRoundedRect(rect, 5, 5)
        painter.setPen(fg)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        return x + tw + 6

    def paint(self, painter: QPainter, option, index) -> None:
        meta = index.data(BLOCK_META_ROLE)
        if not isinstance(meta, dict):
            super().paint(painter, option, index)
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(option.rect)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        if self.dark:
            card_bg = QColor("#1F2A38") if selected else (QColor("#1E2430") if hovered else QColor("#171B24"))
            card_border = QColor("#4EA8DE") if selected else QColor("#2A3244")
            text_color = QColor("#E6EDF7")
            muted_color = QColor("#94A3B8")
            gutter_color = QColor("#60A5FA") if selected else QColor("#64748B")
            cursor_color = QColor("#4EA8DE")
        else:
            card_bg = QColor("#FFF5F5") if selected else (QColor("#F9FAFB") if hovered else QColor("#FFFFFF"))
            card_border = QColor("#D92D20") if selected else QColor("#E4E7EC")
            text_color = QColor("#182230")
            muted_color = QColor("#667085")
            gutter_color = QColor("#D92D20") if selected else QColor("#98A2B3")
            cursor_color = QColor("#D92D20")

        # Line number gutter on the left
        gutter_rect = QRectF(rect.left() + 2, rect.top(), 24, rect.height() - 4)
        gutter_font = QFont(painter.font())
        gutter_font.setPixelSize(11)
        gutter_font.setBold(selected)
        painter.setFont(gutter_font)
        painter.setPen(gutter_color)
        painter.drawText(gutter_rect, Qt.AlignmentFlag.AlignCenter, str(index.row() + 1))

        # Card box
        card_rect = QRectF(rect.left() + 28, rect.top() + 3, max(80.0, rect.width() - 34), rect.height() - 9)
        card_path = QPainterPath()
        card_path.addRoundedRect(card_rect, 8, 8)
        painter.fillPath(card_path, card_bg)
        painter.setPen(QPen(card_border, 1.8 if selected else 1.0))
        painter.drawPath(card_path)

        kind = meta.get("type", "")
        inner_x = card_rect.left() + 10
        inner_y = card_rect.top() + 7
        right_edge = card_rect.right() - 10

        body_font = QFont(painter.font())
        body_font.setPixelSize(12)
        body_font.setBold(False)

        if kind == "dialogue":
            speaker = str(meta.get("speaker") or "角色")
            avatar_rect = QRectF(inner_x, card_rect.center().y() - 14, 28, 28)
            painter.setBrush(QColor("#D92D20") if not self.dark else QColor("#2563EB"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(avatar_rect)
            av_font = QFont(painter.font())
            av_font.setPixelSize(12)
            av_font.setBold(True)
            painter.setFont(av_font)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(avatar_rect, Qt.AlignmentFlag.AlignCenter, speaker[:1])

            nx = inner_x + 36
            nx = self._draw_pill(
                painter,
                nx,
                inner_y,
                speaker,
                QColor("#FEF3F2") if not self.dark else QColor("#263B52"),
                QColor("#B42318") if not self.dark else QColor("#7CC4FA"),
            )
            if meta.get("has_voice"):
                self._draw_pill(
                    painter,
                    nx,
                    inner_y,
                    "🔊 语音",
                    QColor("#EEF4FF") if not self.dark else QColor("#1F3A52"),
                    QColor("#155EEF") if not self.dark else QColor("#93C5FD"),
                )
            painter.setFont(body_font)
            painter.setPen(text_color)
            text_rect = QRectF(inner_x + 36, inner_y + 22, max(40.0, right_edge - (inner_x + 36)), 20)
            elided = painter.fontMetrics().elidedText(
                strip_rich_tags(str(meta.get("text", ""))).replace("\n", " "),
                Qt.TextElideMode.ElideRight,
                int(text_rect.width()),
            )
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

        elif kind == "narration":
            bar_rect = QRectF(card_rect.left() + 8, card_rect.top() + 8, 3, card_rect.height() - 16)
            painter.setBrush(QColor("#98A2B3") if not self.dark else QColor("#64748B"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(bar_rect, 1.5, 1.5)
            nx = self._draw_pill(
                painter,
                inner_x + 8,
                inner_y,
                "旁白",
                QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                muted_color,
            )
            _ = nx
            painter.setFont(body_font)
            painter.setPen(text_color)
            text_rect = QRectF(inner_x + 8, inner_y + 22, max(40.0, right_edge - (inner_x + 8)), 20)
            elided = painter.fontMetrics().elidedText(
                strip_rich_tags(str(meta.get("text", ""))).replace("\n", " "),
                Qt.TextElideMode.ElideRight,
                int(text_rect.width()),
            )
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

        elif kind == "set_background":
            thumb_rect = QRectF(inner_x, card_rect.top() + 6, 78, card_rect.height() - 12)
            pix = self._load_thumbnail(meta, 78, 42)
            if not pix.isNull():
                tx = thumb_rect.left() + (thumb_rect.width() - pix.width()) / 2.0
                ty = thumb_rect.top() + (thumb_rect.height() - pix.height()) / 2.0
                painter.drawPixmap(int(tx), int(ty), pix)
            else:
                painter.setBrush(QColor("#1D2939"))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRoundedRect(thumb_rect, 5, 5)
            cx = thumb_rect.right() + 10
            cx = self._draw_pill(painter, cx, card_rect.center().y() - 10, "场景", QColor("#1D2939"), QColor("#F2F4F7"))
            painter.setFont(body_font)
            painter.setPen(text_color)
            title_rect = QRectF(cx, card_rect.top() + 6, max(40.0, right_edge - cx), card_rect.height() - 12)
            elided = painter.fontMetrics().elidedText(
                str(meta.get("asset_name") or "清除背景"),
                Qt.TextElideMode.ElideRight,
                int(title_rect.width()),
            )
            painter.drawText(title_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

        elif kind == "show_sprite":
            thumb_rect = QRectF(inner_x, card_rect.top() + 6, 42, card_rect.height() - 12)
            pix = self._load_thumbnail(meta, 42, 42)
            if not pix.isNull():
                tx = thumb_rect.left() + (thumb_rect.width() - pix.width()) / 2.0
                ty = thumb_rect.top() + (thumb_rect.height() - pix.height()) / 2.0
                painter.drawPixmap(int(tx), int(ty), pix)
            else:
                painter.setBrush(QColor("#E0EAFF") if not self.dark else QColor("#25364F"))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRoundedRect(thumb_rect, 5, 5)
            cx = thumb_rect.right() + 10
            cx = self._draw_pill(
                painter,
                cx,
                inner_y,
                "立绘",
                QColor("#EFF8FF") if not self.dark else QColor("#1E3A5F"),
                QColor("#175CD3") if not self.dark else QColor("#7CC4FA"),
            )
            cx = self._draw_pill(
                painter,
                cx,
                inner_y,
                str(meta.get("slot", "center")),
                QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                muted_color,
            )
            scale_pct = meta.get("scale_pct", 100)
            self._draw_pill(
                painter,
                cx,
                inner_y,
                f"{scale_pct}%",
                QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                muted_color,
            )
            painter.setFont(body_font)
            painter.setPen(text_color)
            name_rect = QRectF(thumb_rect.right() + 10, inner_y + 22, max(40.0, right_edge - (thumb_rect.right() + 10)), 20)
            elided = painter.fontMetrics().elidedText(
                str(meta.get("asset_name") or "立绘"),
                Qt.TextElideMode.ElideRight,
                int(name_rect.width()),
            )
            painter.drawText(name_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

        elif kind == "hide_sprite":
            cx = self._draw_pill(
                painter,
                inner_x,
                card_rect.center().y() - 10,
                "隐立绘",
                QColor("#F2F4F7") if not self.dark else QColor("#2A303E"),
                muted_color,
            )
            self._draw_pill(
                painter,
                cx,
                card_rect.center().y() - 10,
                f"[{meta.get('slot', 'center')}]",
                QColor("#FEF3F2") if not self.dark else QColor("#3B2428"),
                QColor("#B42318") if not self.dark else QColor("#FCA5A5"),
            )

        elif kind == "play_bgm":
            cx = self._draw_pill(
                painter,
                inner_x,
                card_rect.center().y() - 10,
                "♪ 背景音乐",
                QColor("#F4F3FF") if not self.dark else QColor("#2E234A"),
                QColor("#5925DC") if not self.dark else QColor("#C4B5FD"),
            )
            loop_label = "循环" if meta.get("loop", True) else "单次"
            cx = self._draw_pill(
                painter,
                cx,
                card_rect.center().y() - 10,
                f"{loop_label} · {meta.get('volume_pct', 100)}%",
                QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                muted_color,
            )
            painter.setFont(body_font)
            painter.setPen(text_color)
            name_rect = QRectF(cx, card_rect.top() + 4, max(30.0, right_edge - cx), card_rect.height() - 8)
            elided = painter.fontMetrics().elidedText(
                str(meta.get("asset_name") or "音乐"),
                Qt.TextElideMode.ElideRight,
                int(name_rect.width()),
            )
            painter.drawText(name_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

        elif kind == "stop_bgm":
            self._draw_pill(
                painter,
                inner_x,
                card_rect.center().y() - 10,
                "⏹ 停止背景音乐",
                QColor("#FEF3F2") if not self.dark else QColor("#3B2326"),
                QColor("#B42318") if not self.dark else QColor("#FCA5A5"),
            )

        elif kind == "play_sfx":
            cx = self._draw_pill(
                painter,
                inner_x,
                card_rect.center().y() - 10,
                "🔊 音效",
                QColor("#ECFEFF") if not self.dark else QColor("#18363B"),
                QColor("#0E7490") if not self.dark else QColor("#67E8F9"),
            )
            cx = self._draw_pill(
                painter,
                cx,
                card_rect.center().y() - 10,
                f"{meta.get('volume_pct', 100)}%",
                QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                muted_color,
            )
            painter.setFont(body_font)
            painter.setPen(text_color)
            name_rect = QRectF(cx, card_rect.top() + 4, max(30.0, right_edge - cx), card_rect.height() - 8)
            elided = painter.fontMetrics().elidedText(
                str(meta.get("asset_name") or "音效"),
                Qt.TextElideMode.ElideRight,
                int(name_rect.width()),
            )
            painter.drawText(name_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

        elif kind == "curtain":
            norm = normalize_curtain(meta)
            swatch = QRectF(inner_x, card_rect.center().y() - 9, 18, 18)
            painter.setBrush(QColor(norm["color"]))
            painter.setPen(QPen(QColor("#98A2B3") if not self.dark else QColor("#64748B"), 1))
            painter.drawRoundedRect(swatch, 4, 4)
            cx = self._draw_pill(
                painter,
                swatch.right() + 8,
                card_rect.center().y() - 10,
                "🎭 幕布",
                QColor("#1D2939") if not self.dark else QColor("#312E81"),
                QColor("#F8FAFC"),
            )
            cx = self._draw_pill(
                painter,
                cx,
                card_rect.center().y() - 10,
                CURTAIN_MODE_LABELS[norm["mode"]],
                QColor("#FEF3F2") if not self.dark else QColor("#382329"),
                QColor("#B42318") if not self.dark else QColor("#FCA5A5"),
            )
            cx = self._draw_pill(
                painter,
                cx,
                card_rect.center().y() - 10,
                CURTAIN_ACTION_LABELS[norm["action"]],
                QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                text_color,
            )
            self._draw_pill(
                painter,
                cx,
                card_rect.center().y() - 10,
                f"{norm['duration_ms']}ms",
                QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                muted_color,
            )

        elif kind == "camera":
            norm = normalize_camera(meta)
            cx = self._draw_pill(
                painter,
                inner_x,
                card_rect.center().y() - 10,
                "🎥 镜头",
                QColor("#EEF4FF") if not self.dark else QColor("#1E3A5F"),
                QColor("#155EEF") if not self.dark else QColor("#93C5FD"),
            )
            cx = self._draw_pill(
                painter,
                cx,
                card_rect.center().y() - 10,
                f"缩放 {norm['zoom_pct']}%",
                QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                text_color,
            )
            if norm["shake_intensity"] > 0 and cx + 65 < right_edge:
                cx = self._draw_pill(
                    painter,
                    cx,
                    card_rect.center().y() - 10,
                    f"震动 {norm['shake_intensity']}",
                    QColor("#FFFAEB") if not self.dark else QColor("#422C13"),
                    QColor("#B54708") if not self.dark else QColor("#FDBA74"),
                )
            if norm["vignette_pct"] > 0 and cx + 65 < right_edge:
                cx = self._draw_pill(
                    painter,
                    cx,
                    card_rect.center().y() - 10,
                    f"暗角 {norm['vignette_pct']}%",
                    QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                    muted_color,
                )
            self._draw_pill(
                painter,
                cx,
                card_rect.center().y() - 10,
                f"{norm['duration_ms']}ms",
                QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                muted_color,
            )

        elif kind == "reset_camera":
            norm = normalize_reset_camera(meta)
            cx = self._draw_pill(
                painter,
                inner_x,
                card_rect.center().y() - 10,
                "🎥 复位摄像机",
                QColor("#F0F9FF") if not self.dark else QColor("#1A3347"),
                QColor("#026AA2") if not self.dark else QColor("#7DD3FC"),
            )
            self._draw_pill(
                painter,
                cx,
                card_rect.center().y() - 10,
                f"{norm['duration_ms']}ms",
                QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                muted_color,
            )

        elif kind == "particle":
            norm = normalize_particle(meta)
            cx = self._draw_pill(
                painter,
                inner_x,
                card_rect.center().y() - 10,
                "✨ 粒子",
                QColor("#FDF2FA") if not self.dark else QColor("#3D1E38"),
                QColor("#C11574") if not self.dark else QColor("#F9A8D4"),
            )
            cx = self._draw_pill(
                painter,
                cx,
                card_rect.center().y() - 10,
                PARTICLE_PRESET_LABELS[norm["preset"]],
                QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                text_color,
            )
            extra = (
                f"淡出 {norm['fade_ms']}ms"
                if norm["preset"] == "none"
                else f"密度 {norm['density']}%"
            )
            self._draw_pill(
                painter,
                cx,
                card_rect.center().y() - 10,
                extra,
                QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                muted_color,
            )

        elif kind == "filter":
            norm = normalize_filter(meta)
            tint_map = {
                "none": "#CBD5E1",
                "warm": "#F59E0B",
                "sepia": "#A16207",
                "cool": "#3B82F6",
                "night": "#312E81",
                "grayscale": "#64748B",
            }
            swatch = QRectF(inner_x, card_rect.center().y() - 9, 18, 18)
            painter.setBrush(QColor(tint_map.get(norm["preset"], "#CBD5E1")))
            painter.setPen(QPen(QColor("#98A2B3") if not self.dark else QColor("#64748B"), 1))
            painter.drawRoundedRect(swatch, 4, 4)
            cx = self._draw_pill(
                painter,
                swatch.right() + 8,
                card_rect.center().y() - 10,
                "🎨 滤镜",
                QColor("#FFFBEB") if not self.dark else QColor("#3B2D16"),
                QColor("#B45309") if not self.dark else QColor("#FCD34D"),
            )
            cx = self._draw_pill(
                painter,
                cx,
                card_rect.center().y() - 10,
                FILTER_PRESET_LABELS[norm["preset"]],
                QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                text_color,
            )
            if norm["preset"] != "none":
                self._draw_pill(
                    painter,
                    cx,
                    card_rect.center().y() - 10,
                    f"强度 {norm['intensity_pct']}%",
                    QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                    muted_color,
                )

        elif kind == "wait":
            norm = normalize_wait(meta)
            cx = self._draw_pill(
                painter,
                inner_x,
                card_rect.center().y() - 10,
                "⏱ 等待",
                QColor("#EFF8FF") if not self.dark else QColor("#172C49"),
                QColor("#175CD3") if not self.dark else QColor("#7CC4FA"),
            )
            self._draw_pill(
                painter,
                cx,
                card_rect.center().y() - 10,
                f"{norm['duration_ms']}ms",
                QColor("#F2F4F7") if not self.dark else QColor("#232936"),
                muted_color,
            )

        # LetsGal-style preview cursor line at bottom of selected card
        if selected:
            line_y = card_rect.bottom() + 2.5
            painter.setPen(QPen(cursor_color, 1.5))
            painter.drawLine(
                QPointF(card_rect.left() + 4, line_y),
                QPointF(max(card_rect.left() + 10, card_rect.right() - 90), line_y),
            )
            badge_font = QFont(painter.font())
            badge_font.setPixelSize(10)
            badge_font.setBold(True)
            painter.setFont(badge_font)
            painter.setPen(cursor_color)
            painter.drawText(
                QRectF(card_rect.right() - 86, line_y - 7, 84, 14),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"• 预览 · OP {index.row() + 1}",
            )

        painter.restore()


class ScriptBlockListWidget(QListWidget):
    """QListWidget subclass supporting Tab quick-insert, Delete, Ctrl+D duplicate, and drag reorder."""

    tab_palette_requested = Signal()
    delete_requested = Signal()
    duplicate_requested = Signal()
    order_changed = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)

    def event(self, e: QEvent) -> bool:
        if e.type() == QEvent.Type.KeyPress:
            if e.key() == Qt.Key.Key_Tab and not (
                e.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
            ):
                self.tab_palette_requested.emit()
                e.accept()
                return True
        return super().event(e)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Delete:
            self.delete_requested.emit()
            event.accept()
            return
        if event.key() == Qt.Key.Key_D and (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self.duplicate_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def dropEvent(self, event) -> None:
        super().dropEvent(event)
        ordered_ids = [
            str(self.item(idx).data(Qt.ItemDataRole.UserRole))
            for idx in range(self.count())
            if self.item(idx) is not None and self.item(idx).data(Qt.ItemDataRole.UserRole)
        ]
        if ordered_ids:
            self.order_changed.emit(ordered_ids)


class QuickInsertPaletteDialog(QDialog):
    """LetsGal-inspired Tab quick-insert command palette with live filtering."""

    def __init__(self, *, has_selection: bool = False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("快捷插入指令 · Tab")
        self.resize(500, 420)
        self.selected_action_id: str | None = None

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        hint = QLabel("输入指令名称或分类过滤，按回车立即插入到当前剧本。")
        hint.setProperty("muted", True)
        layout.addWidget(hint)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜索：对白 / 旁白 / 幕布 / 镜头 / 粒子 / 滤镜 / 等待 / 音乐…")
        self.search_input.textChanged.connect(self._populate)
        self.search_input.installEventFilter(self)
        layout.addWidget(self.search_input)

        self.commands_list = QListWidget()
        self.commands_list.itemDoubleClicked.connect(lambda _item: self._accept_current())
        layout.addWidget(self.commands_list, 1)

        pos_row = QHBoxLayout()
        pos_row.addWidget(QLabel("插入位置"))
        self.insert_pos_combo = QComboBox()
        if has_selection:
            self.insert_pos_combo.addItem("插入到当前选中块之后", "after")
            self.insert_pos_combo.addItem("插入到当前选中块之前", "before")
            self.insert_pos_combo.addItem("追加到节点末尾", "end")
        else:
            self.insert_pos_combo.addItem("追加到节点末尾", "end")
        pos_row.addWidget(self.insert_pos_combo, 1)
        layout.addLayout(pos_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept_current)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._populate("")
        self.search_input.setFocus()

    def eventFilter(self, watched, event):
        if watched is self.search_input and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in {Qt.Key.Key_Down, Qt.Key.Key_Up}:
                count = self.commands_list.count()
                if count > 0:
                    curr = self.commands_list.currentRow()
                    nxt = (curr + 1) % count if key == Qt.Key.Key_Down else (curr - 1) % count
                    self.commands_list.setCurrentRow(nxt)
                return True
            if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
                self._accept_current()
                return True
        return super().eventFilter(watched, event)

    def _populate(self, query: str) -> None:
        needle = query.strip().casefold()
        self.commands_list.clear()
        for action_id, category, title, desc in PALETTE_COMMANDS:
            searchable = f"{action_id} {category} {title} {desc}".casefold()
            if needle and needle not in searchable:
                continue
            item = QListWidgetItem(f"[{category}] {title}  —  {desc}")
            item.setData(Qt.ItemDataRole.UserRole, action_id)
            self.commands_list.addItem(item)
        if self.commands_list.count() > 0:
            self.commands_list.setCurrentRow(0)

    def _accept_current(self) -> None:
        item = self.commands_list.currentItem()
        if item is None:
            return
        self.selected_action_id = item.data(Qt.ItemDataRole.UserRole)
        self.accept()

    def insert_position(self) -> str:
        return str(self.insert_pos_combo.currentData() or "end")
