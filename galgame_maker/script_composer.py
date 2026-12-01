"""LetsGal-style quick script parser ("writing is creating") and Undo/Redo history."""

from __future__ import annotations

import json
import re
import time
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .editing import ProjectEditor

# Matches "角色名：对白" or "角色名: 对白" (Chinese or ASCII colon).
# Leading colon "：旁白" or ": 旁白" explicitly denotes narration.
_SPEAKER_LINE_RE = re.compile(r"^([^:：\r\n]{0,32})[:：]\s*(.+)$")
_NARRATION_PREFIXES = {"旁白", "时间", "地点", "注", "备注", "提示", "场景"}
_URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_NON_SPEAKER_RE = re.compile(r"^[\d\s.,/+_-]+$")


@dataclass(frozen=True)
class ParsedScriptLine:
    kind: str                  # "dialogue" | "narration"
    speaker_name: str | None   # None for narration
    character_id: str | None   # Matched existing character ID, or None if new/narration
    text: str


def parse_quick_script(
    raw_text: str,
    characters: list[dict[str, Any]],
) -> list[ParsedScriptLine]:
    """Parse natural visual-novel script lines into structured dialogue/narration entries.

    Syntax rules:
    - Blank lines and lines starting with ``#`` or ``//`` are ignored.
    - ``：旁白内容`` or ``: 旁白内容`` creates a ``narration`` item.
    - ``角色名：对白内容`` or ``角色名: 对白内容`` creates a ``dialogue`` item; if
      ``角色名`` matches an existing character's name (trimmed), its ``character_id``
      is linked automatically. If the speaker is ``旁白``, it becomes ``narration``.
    - Any other non-empty line creates a ``narration`` item.
    """
    char_by_name = {
        str(c.get("name", "")).strip(): c["id"]
        for c in characters
        if str(c.get("name", "")).strip()
    }
    parsed: list[ParsedScriptLine] = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        match = _SPEAKER_LINE_RE.match(line)
        if match:
            speaker = match.group(1).strip()
            body = match.group(2).strip()
            if not body:
                continue
            if not speaker or speaker == "旁白":
                parsed.append(ParsedScriptLine("narration", None, None, body))
            elif (
                speaker in _NARRATION_PREFIXES
                or _URL_SCHEME_RE.match(line)
                or _NON_SPEAKER_RE.fullmatch(speaker)
            ) and speaker not in char_by_name:
                parsed.append(ParsedScriptLine("narration", None, None, line))
            else:
                parsed.append(
                    ParsedScriptLine(
                        "dialogue",
                        speaker,
                        char_by_name.get(speaker),
                        body,
                    )
                )
        else:
            parsed.append(ParsedScriptLine("narration", None, None, line))
    return parsed


def apply_quick_script(
    editor: ProjectEditor,
    node_id: str,
    lines: list[ParsedScriptLine],
    *,
    create_missing_characters: bool = True,
    insert_at: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Append or insert parsed script lines into ``node_id``.

    Returns ``(created_items, created_characters)``.
    """
    node = editor.node(node_id)
    char_by_name = {
        str(c.get("name", "")).strip(): c["id"]
        for c in editor.project.get("characters", [])
        if str(c.get("name", "")).strip()
    }
    created_chars: list[dict[str, Any]] = []
    created_items: list[dict[str, Any]] = []

    cursor = insert_at
    if cursor is not None:
        cursor = max(0, min(len(node["items"]), cursor))

    for entry in lines:
        if entry.kind == "dialogue" and entry.speaker_name:
            char_id = entry.character_id or char_by_name.get(entry.speaker_name)
            if char_id is None and create_missing_characters:
                new_char = editor.add_character(entry.speaker_name)
                char_id = new_char["id"]
                char_by_name[entry.speaker_name] = char_id
                created_chars.append(new_char)
            if char_id is not None:
                item = editor.add_item(
                    node_id,
                    "dialogue",
                    character_id=char_id,
                    text=entry.text,
                )
            else:
                item = editor.add_item(
                    node_id,
                    "narration",
                    text=f"{entry.speaker_name}：{entry.text}",
                )
        else:
            item = editor.add_item(node_id, "narration", text=entry.text)

        if cursor is not None:
            # Move newly appended item into requested insertion slot.
            node["items"].pop()
            node["items"].insert(cursor, item)
            cursor += 1
        created_items.append(item)

    if created_items or created_chars:
        editor.bump_version()
    return created_items, created_chars


def _fingerprint(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class UndoHistory:
    """Bounded snapshot-based Undo/Redo history for visual-novel project editing."""

    def __init__(self, limit: int = 60, coalesce_window_sec: float = 1.5):
        self.limit = max(2, int(limit))
        self.coalesce_window_sec = max(0.0, float(coalesce_window_sec))
        self._past: list[tuple[str, dict[str, Any]]] = []
        self._future: list[tuple[str, dict[str, Any]]] = []
        self._current_fp: str | None = None
        self._current_snapshot: dict[str, Any] | None = None
        self._last_coalesce_key: str | None = None
        self._last_record_ts: float = 0.0

    def reset(self, project: dict[str, Any] | None) -> None:
        """Initialize history from a freshly loaded/restored project."""
        self._past.clear()
        self._future.clear()
        self._last_coalesce_key = None
        self._last_record_ts = 0.0
        if project is None:
            self._current_fp = None
            self._current_snapshot = None
        else:
            self._current_fp = _fingerprint(project)
            self._current_snapshot = deepcopy(project)

    def record(self, project: dict[str, Any], *, coalesce_key: str | None = None) -> bool:
        """Record a new project state after an edit. Returns True if state changed."""
        fp = _fingerprint(project)
        now = time.monotonic()
        if self._current_fp is None:
            self._current_fp = fp
            self._current_snapshot = deepcopy(project)
            self._last_coalesce_key = coalesce_key
            self._last_record_ts = now
            return False
        if fp == self._current_fp:
            return False
        assert self._current_snapshot is not None
        if (
            coalesce_key is not None
            and coalesce_key == self._last_coalesce_key
            and self._past
            and not self._future
            and (now - self._last_record_ts) <= self.coalesce_window_sec
        ):
            self._current_fp = fp
            self._current_snapshot = deepcopy(project)
            self._last_record_ts = now
            return True
        self._past.append((self._current_fp, self._current_snapshot))
        if len(self._past) > self.limit:
            self._past.pop(0)
        self._future.clear()
        self._current_fp = fp
        self._current_snapshot = deepcopy(project)
        self._last_coalesce_key = coalesce_key
        self._last_record_ts = now
        return True

    @property
    def can_undo(self) -> bool:
        return bool(self._past)

    @property
    def can_redo(self) -> bool:
        return bool(self._future)

    def undo(self) -> dict[str, Any] | None:
        if not self._past:
            return None
        if self._current_fp is not None and self._current_snapshot is not None:
            self._future.append((self._current_fp, self._current_snapshot))
        prev_fp, prev_snap = self._past.pop()
        self._current_fp = prev_fp
        self._current_snapshot = prev_snap
        self._last_coalesce_key = None
        return deepcopy(prev_snap)

    def redo(self) -> dict[str, Any] | None:
        if not self._future:
            return None
        if self._current_fp is not None and self._current_snapshot is not None:
            self._past.append((self._current_fp, self._current_snapshot))
        next_fp, next_snap = self._future.pop()
        self._current_fp = next_fp
        self._current_snapshot = next_snap
        self._last_coalesce_key = None
        return deepcopy(next_snap)
