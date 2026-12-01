"""Global Search & Replace (Ctrl+H) across dialogue, narration, choices, and documents."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)


_MARKUP_SPAN_RE = re.compile(r"\[/?(?:b|i|color=[^\]]*|ruby=[^\]]*)\]|\{\{[^}]*\}\}")


def _validate_regex_replacement(pattern: re.Pattern[str], replacement: str) -> None:
    """Validate regex backreferences upfront even if 0 matches occur."""
    i = 0
    n = len(replacement)
    while i < n:
        ch = replacement[i]
        if ch != "\\":
            i += 1
            continue
        if i + 1 >= n:
            raise ValueError("替换模板无效：末尾存在孤立的反斜杠")
        nxt = replacement[i + 1]
        if nxt == "\\":
            i += 2
            continue
        if nxt == "g":
            if i + 2 >= n or replacement[i + 2] != "<":
                raise ValueError("替换模板无效：\\g 缺少分组尖括号")
            end = replacement.find(">", i + 3)
            if end == -1:
                raise ValueError("替换模板无效：\\g<...> 未闭合")
            grp = replacement[i + 3 : end]
            if not grp:
                raise ValueError("替换模板无效：\\g<> 分组名不能为空")
            if grp.isdigit():
                if int(grp) > pattern.groups:
                    raise ValueError(f"替换模板无效：不存在分组 \\g<{grp}>")
            elif grp not in pattern.groupindex:
                raise ValueError(f"替换模板无效：未知命名分组 \\g<{grp}>")
            i = end + 1
            continue
        if nxt.isdigit() and nxt != "0":
            j = i + 2
            if j < n and replacement[j].isdigit():
                j += 1
            num = int(replacement[i + 1 : j])
            if num > pattern.groups:
                raise ValueError(f"替换模板无效：不存在分组 \\{num}")
            i = j
            continue
        i += 2


def _matches_touch_markup(pattern: re.Pattern[str], before: str, replacement: str) -> bool:
    markup_spans = [m.span() for m in _MARKUP_SPAN_RE.finditer(before)]
    if not markup_spans:
        return bool(_MARKUP_SPAN_RE.search(replacement) or any(ch in replacement for ch in "[]{}"))
    for match in pattern.finditer(before):
        s, e = match.span()
        for ms, me in markup_spans:
            if s < me and e > ms:
                return True
    return False


@dataclass(frozen=True)
class ReplaceMatch:
    """One candidate replacement with precomputed diff preview."""

    match_id: str
    scope: str          # "node_item" | "choice" | "document"
    node_id: str | None
    entity_id: str
    location_label: str
    before_text: str
    after_text: str
    match_count: int
    touches_markup: bool = False


def find_replace_matches(
    project: dict[str, Any],
    query: str,
    replacement: str,
    *,
    case_sensitive: bool = False,
    use_regex: bool = False,
    scopes: set[str] | None = None,
) -> list[ReplaceMatch]:
    """Find all matching text entries and compute replacement previews."""
    if not query:
        return []
    flags = 0 if case_sensitive else re.IGNORECASE
    try:
        pattern = re.compile(query if use_regex else re.escape(query), flags)
    except re.error as error:
        raise ValueError(f"正则表达式无效：{error}") from error
    if use_regex:
        _validate_regex_replacement(pattern, replacement)

    active_scopes = scopes or {"node_item", "choice", "document"}
    chars = {c["id"]: c["name"] for c in project.get("characters", [])}
    matches: list[ReplaceMatch] = []

    def _substitute(text: str) -> tuple[str, int]:
        try:
            if use_regex:
                return pattern.subn(replacement, text)
            return pattern.subn(lambda _m: replacement, text)
        except (re.error, IndexError) as error:
            raise ValueError(f"替换模板无效：{error}") from error

    for node in project.get("nodes", []):
        node_id = node["id"]
        node_name = node.get("name", node_id[:8])
        if "node_item" in active_scopes:
            for op_idx, item in enumerate(node.get("items", []), start=1):
                if item.get("type") not in {"dialogue", "narration"}:
                    continue
                before = item.get("text", "")
                after, count = _substitute(before)
                if count > 0 and after != before:
                    who = (
                        chars.get(item.get("character_id"), "角色")
                        if item.get("type") == "dialogue"
                        else "旁白"
                    )
                    matches.append(
                        ReplaceMatch(
                            match_id=f"item:{item['id']}",
                            scope="node_item",
                            node_id=node_id,
                            entity_id=item["id"],
                            location_label=f"[{node_name}] OP #{op_idx} · {who}",
                            before_text=before,
                            after_text=after,
                            match_count=count,
                            touches_markup=_matches_touch_markup(pattern, before, replacement),
                        )
                    )
        if "choice" in active_scopes:
            for choice_idx, choice in enumerate(node.get("choices", []), start=1):
                before = choice.get("text", "")
                after, count = _substitute(before)
                if count > 0 and after != before:
                    matches.append(
                        ReplaceMatch(
                            match_id=f"choice:{choice['id']}",
                            scope="choice",
                            node_id=node_id,
                            entity_id=choice["id"],
                            location_label=f"[{node_name}] 选项 #{choice_idx}",
                            before_text=before,
                            after_text=after,
                            match_count=count,
                            touches_markup=_matches_touch_markup(pattern, before, replacement),
                        )
                    )

    if "document" in active_scopes:
        for doc in project.get("documents", []):
            field = "text" if "text" in doc else ("content" if "content" in doc else "text")
            before = doc.get(field, "")
            after, count = _substitute(before)
            if count > 0 and after != before:
                matches.append(
                    ReplaceMatch(
                        match_id=f"doc:{doc['id']}",
                        scope="document",
                        node_id=None,
                        entity_id=doc["id"],
                        location_label=f"[文档] {doc.get('title', '未命名')}",
                        before_text=before,
                        after_text=after,
                        match_count=count,
                        touches_markup=_matches_touch_markup(pattern, before, replacement),
                    )
                )

    return matches


def apply_replace_matches(
    project: dict[str, Any],
    matches: list[ReplaceMatch],
    selected_ids: set[str] | None = None,
) -> int:
    """Apply selected replacement entries to ``project`` in place and return match count."""
    targets = {
        m.match_id: m
        for m in matches
        if selected_ids is None or m.match_id in selected_ids
    }
    if not targets:
        return 0

    replaced = 0
    for node in project.get("nodes", []):
        for item in node.get("items", []):
            key = f"item:{item['id']}"
            if key in targets:
                m = targets[key]
                item["text"] = m.after_text
                replaced += m.match_count
        for choice in node.get("choices", []):
            key = f"choice:{choice['id']}"
            if key in targets:
                m = targets[key]
                choice["text"] = m.after_text
                replaced += m.match_count
    for doc in project.get("documents", []):
        key = f"doc:{doc['id']}"
        if key in targets:
            m = targets[key]
            field = "text" if "text" in doc else ("content" if "content" in doc else "text")
            doc[field] = m.after_text
            replaced += m.match_count
    return replaced


class SearchReplaceDialog(QDialog):
    """LetsGal-style Ctrl+H global search & replace modal with live diff preview."""

    def __init__(self, project: dict[str, Any], *, parent=None):
        super().__init__(parent)
        self.project = project
        self._matches: list[ReplaceMatch] = []
        self.applied_count = 0
        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(250)
        self._debounce_timer.timeout.connect(self.refresh_matches)

        self.setWindowTitle("全局查找与替换 · Ctrl+H")
        self.resize(720, 540)

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        form = QFormLayout()
        form.setSpacing(6)
        self.find_input = QLineEdit()
        self.find_input.setPlaceholderText("输入要查找的词句、人名或正则表达式…")
        self.find_input.textChanged.connect(self._debounce_timer.start)
        form.addRow("查找内容", self.find_input)

        self.replace_input = QLineEdit()
        self.replace_input.setPlaceholderText("输入替换后的文本（留空则删除匹配片段）…")
        self.replace_input.textChanged.connect(self._debounce_timer.start)
        form.addRow("替换为", self.replace_input)
        layout.addLayout(form)

        opts_row = QHBoxLayout()
        self.case_check = QCheckBox("区分大小写")
        self.regex_check = QCheckBox("正则表达式")
        self.scope_items_check = QCheckBox("剧本对白/旁白")
        self.scope_items_check.setChecked(True)
        self.scope_choices_check = QCheckBox("分支选项")
        self.scope_choices_check.setChecked(True)
        self.scope_docs_check = QCheckBox("设定文档")
        self.scope_docs_check.setChecked(True)
        for chk in (
            self.case_check,
            self.regex_check,
            self.scope_items_check,
            self.scope_choices_check,
            self.scope_docs_check,
        ):
            chk.toggled.connect(self.refresh_matches)
            opts_row.addWidget(chk)
        opts_row.addStretch()
        layout.addLayout(opts_row)

        self.summary_label = QLabel("输入查找内容即可实时预览所有匹配项")
        self.summary_label.setProperty("muted", True)
        layout.addWidget(self.summary_label)

        self.matches_list = QListWidget()
        self.matches_list.currentItemChanged.connect(self._update_diff_preview)
        layout.addWidget(self.matches_list, 1)

        diff_label = QLabel("改前 / 改后对比预览")
        diff_label.setProperty("sectionTitle", True)
        layout.addWidget(diff_label)

        self.diff_preview = QTextEdit()
        self.diff_preview.setReadOnly(True)
        self.diff_preview.setMaximumHeight(120)
        layout.addWidget(self.diff_preview)

        actions = QHBoxLayout()
        self.select_all_btn = QPushButton("全选")
        self.select_all_btn.setProperty("pill", True)
        self.select_all_btn.clicked.connect(lambda: self._set_all_checked(True))
        actions.addWidget(self.select_all_btn)

        self.clear_all_btn = QPushButton("全不选")
        self.clear_all_btn.setProperty("pill", True)
        self.clear_all_btn.clicked.connect(lambda: self._set_all_checked(False))
        actions.addWidget(self.clear_all_btn)
        actions.addStretch()

        self.close_btn = QPushButton("关闭")
        self.close_btn.clicked.connect(self.reject)
        actions.addWidget(self.close_btn)

        self.apply_btn = QPushButton("应用选中替换（支持 Ctrl+Z 撤销）")
        self.apply_btn.setProperty("primaryCta", True)
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(self._on_apply_clicked)
        actions.addWidget(self.apply_btn)
        layout.addLayout(actions)

    def _active_scopes(self) -> set[str]:
        scopes: set[str] = set()
        if self.scope_items_check.isChecked():
            scopes.add("node_item")
        if self.scope_choices_check.isChecked():
            scopes.add("choice")
        if self.scope_docs_check.isChecked():
            scopes.add("document")
        return scopes

    def refresh_matches(self) -> None:
        self._debounce_timer.stop()
        self.matches_list.clear()
        self.diff_preview.clear()
        self._matches = []
        query = self.find_input.text()
        if not query:
            self.summary_label.setText("输入查找内容即可实时预览所有匹配项")
            self.apply_btn.setEnabled(False)
            return
        try:
            self._matches = find_replace_matches(
                self.project,
                query,
                self.replace_input.text(),
                case_sensitive=self.case_check.isChecked(),
                use_regex=self.regex_check.isChecked(),
                scopes=self._active_scopes(),
            )
        except ValueError as error:
            self.summary_label.setText(str(error))
            self.apply_btn.setEnabled(False)
            return

        total_hits = sum(m.match_count for m in self._matches)
        markup_hits = sum(1 for m in self._matches if m.touches_markup)
        if self._matches:
            summary = f"共匹配 {len(self._matches)} 条记录（{total_hits} 处变更）"
            if markup_hits:
                summary += f"  ⚠️ {markup_hits} 条涉及 [富文本]/{{变量}} 标记"
            self.summary_label.setText(summary)
        else:
            self.summary_label.setText("未找到需要替换的匹配项")
        for m in self._matches:
            snippet = m.after_text.replace("\n", " ")[:48]
            warn = " ⚠️含标记" if m.touches_markup else ""
            row = QListWidgetItem(f"{m.location_label}{warn} ({m.match_count} 处) → {snippet}")
            row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            row.setCheckState(Qt.CheckState.Checked)
            row.setData(Qt.ItemDataRole.UserRole, m.match_id)
            row.setData(Qt.ItemDataRole.UserRole + 1, m)
            self.matches_list.addItem(row)
        self.apply_btn.setEnabled(bool(self._matches))
        if self.matches_list.count() > 0:
            self.matches_list.setCurrentRow(0)

    def _update_diff_preview(self, current: QListWidgetItem | None, _previous=None) -> None:
        if current is None:
            self.diff_preview.clear()
            return
        match = current.data(Qt.ItemDataRole.UserRole + 1)
        if not isinstance(match, ReplaceMatch):
            self.diff_preview.clear()
            return
        note = "\n⚠️ 注意：本次替换会修改富文本标签 [..] 或变量占位符 {{..}}，请仔细核对。" if match.touches_markup else ""
        self.diff_preview.setPlainText(
            f"【位置】{match.location_label}{note}\n"
            f"【替换前】{match.before_text}\n"
            f"【替换后】{match.after_text}"
        )

    def _set_all_checked(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for idx in range(self.matches_list.count()):
            self.matches_list.item(idx).setCheckState(state)

    def selected_match_ids(self) -> set[str]:
        selected: set[str] = set()
        for idx in range(self.matches_list.count()):
            row = self.matches_list.item(idx)
            if row.checkState() == Qt.CheckState.Checked:
                selected.add(str(row.data(Qt.ItemDataRole.UserRole)))
        return selected

    def apply_selected(self) -> int:
        """Apply checked replacements to ``self.project`` and return total replaced count."""
        selected_ids = self.selected_match_ids()
        if not selected_ids:
            return 0
        # Prevent leaving empty mandatory text in dialogue / narration / choices
        for m in self._matches:
            if m.match_id in selected_ids and m.scope in {"node_item", "choice"} and not m.after_text.strip():
                QMessageBox.warning(
                    self,
                    "替换中止",
                    f"{m.location_label} 替换后将为空文本，已阻止本次批量替换。",
                )
                return 0
        count = apply_replace_matches(self.project, self._matches, selected_ids)
        self.applied_count = count
        return count

    def _on_apply_clicked(self) -> None:
        count = self.apply_selected()
        if count > 0:
            self.accept()
