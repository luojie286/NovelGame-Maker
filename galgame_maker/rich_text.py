"""Pure-Python rich-text tag parser, variable interpolation, and Qt HTML renderer."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Any

HEX_COLOR_RE = re.compile(r"#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})\Z")
VAR_PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}\s]+)\s*\}\}")
_TAG_RE = re.compile(
    r"\[(b|/b|i|/i|color=#[0-9A-Fa-f]+|/color|ruby=[^\]\n]+|/ruby)\]",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RichSpan:
    """Styled plain-text slice parsed from dialogue/narration markup."""

    text: str
    bold: bool = False
    italic: bool = False
    color: str | None = None
    ruby: str | None = None


def interpolate_variables(
    text: str,
    variables_by_name: dict[str, int | bool] | None,
) -> str:
    """Replace ``{{var_name}}`` placeholders with current variable values."""
    if not text or not variables_by_name or "{{" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in variables_by_name:
            return match.group(0)
        value = variables_by_name[name]
        if type(value) is bool:
            return "true" if value else "false"
        return str(value)

    return VAR_PLACEHOLDER_RE.sub(_replace, text)


def extract_variable_names(text: str) -> list[str]:
    """Return referenced ``{{var_name}}`` names in first-seen order."""
    if not text or "{{" not in text:
        return []
    seen: list[str] = []
    seen_set: set[str] = set()
    for match in VAR_PLACEHOLDER_RE.finditer(text):
        name = match.group(1)
        if name not in seen_set:
            seen_set.add(name)
            seen.append(name)
    return seen


def _append_span(spans: list[RichSpan], candidate: RichSpan) -> None:
    if not candidate.text:
        return
    if (
        spans
        and candidate.ruby is None
        and spans[-1].ruby is None
        and spans[-1].bold == candidate.bold
        and spans[-1].italic == candidate.italic
        and spans[-1].color == candidate.color
    ):
        prev = spans[-1]
        spans[-1] = RichSpan(
            text=prev.text + candidate.text,
            bold=prev.bold,
            italic=prev.italic,
            color=prev.color,
            ruby=None,
        )
        return
    spans.append(candidate)


def parse_rich_spans(text: str) -> list[RichSpan]:
    """Parse ``[b]``, ``[i]``, ``[color=#HEX]``, and ``[ruby=...]...[/ruby]`` safely."""
    if not text:
        return []
    if "[" not in text:
        return [RichSpan(text=text)]

    spans: list[RichSpan] = []
    bold_depth = 0
    italic_depth = 0
    color_stack: list[str] = []
    pos = 0
    length = len(text)

    while pos < length:
        match = _TAG_RE.search(text, pos)
        if match is None:
            _append_span(
                spans,
                RichSpan(
                    text=text[pos:],
                    bold=bold_depth > 0,
                    italic=italic_depth > 0,
                    color=color_stack[-1] if color_stack else None,
                ),
            )
            break

        if match.start() > pos:
            _append_span(
                spans,
                RichSpan(
                    text=text[pos:match.start()],
                    bold=bold_depth > 0,
                    italic=italic_depth > 0,
                    color=color_stack[-1] if color_stack else None,
                ),
            )

        raw_tag = match.group(1)
        lower_tag = raw_tag.casefold()
        consumed_end = match.end()

        if lower_tag == "b":
            bold_depth += 1
        elif lower_tag == "/b":
            bold_depth = max(0, bold_depth - 1)
        elif lower_tag == "i":
            italic_depth += 1
        elif lower_tag == "/i":
            italic_depth = max(0, italic_depth - 1)
        elif lower_tag.startswith("color="):
            hex_val = raw_tag[6:].strip()
            if HEX_COLOR_RE.fullmatch(hex_val):
                color_stack.append(hex_val.upper())
            else:
                _append_span(
                    spans,
                    RichSpan(
                        text=match.group(0),
                        bold=bold_depth > 0,
                        italic=italic_depth > 0,
                        color=color_stack[-1] if color_stack else None,
                    ),
                )
        elif lower_tag == "/color":
            if color_stack:
                color_stack.pop()
        elif lower_tag.startswith("ruby="):
            reading = raw_tag[5:].strip()
            close_idx = text.casefold().find("[/ruby]", consumed_end)
            nested_open = text.casefold().find("[ruby=", consumed_end)
            if reading and close_idx != -1 and (nested_open == -1 or close_idx < nested_open):
                inner_raw = text[consumed_end:close_idx]
                inner_plain = "".join(s.text for s in parse_rich_spans(inner_raw)) if "[" in inner_raw else inner_raw
                if inner_plain:
                    _append_span(
                        spans,
                        RichSpan(
                            text=inner_plain,
                            bold=bold_depth > 0,
                            italic=italic_depth > 0,
                            color=color_stack[-1] if color_stack else None,
                            ruby=reading,
                        ),
                    )
                consumed_end = close_idx + len("[/ruby]")
            else:
                _append_span(
                    spans,
                    RichSpan(
                        text=match.group(0),
                        bold=bold_depth > 0,
                        italic=italic_depth > 0,
                        color=color_stack[-1] if color_stack else None,
                    ),
                )
        else:
            _append_span(
                spans,
                RichSpan(
                    text=match.group(0),
                    bold=bold_depth > 0,
                    italic=italic_depth > 0,
                    color=color_stack[-1] if color_stack else None,
                ),
            )
        pos = consumed_end

    return spans


def strip_rich_tags(text: str) -> str:
    """Return the visible plain text with formatting tags stripped."""
    if not text or "[" not in text:
        return text
    return "".join(span.text for span in parse_rich_spans(text))


def has_rich_markup(text: str) -> bool:
    """Return True if parsing ``text`` yields any styled or ruby span."""
    if not text or "[" not in text:
        return False
    return any(
        span.bold or span.italic or span.color is not None or span.ruby is not None
        for span in parse_rich_spans(text)
    )


def slice_rich_spans(spans: list[RichSpan], start: int, end: int) -> list[RichSpan]:
    """Slice ``spans`` to visible codepoint range ``[start, end)`` preserving styles."""
    if end <= start or not spans:
        return []
    result: list[RichSpan] = []
    cursor = 0
    for span in spans:
        span_len = len(span.text)
        span_end = cursor + span_len
        if span_end > start and cursor < end:
            lo = max(0, start - cursor)
            hi = min(span_len, end - cursor)
            piece = span.text[lo:hi]
            if piece:
                ruby = span.ruby if (span.ruby and hi >= span_len) else None
                _append_span(
                    result,
                    RichSpan(
                        text=piece,
                        bold=span.bold,
                        italic=span.italic,
                        color=span.color,
                        ruby=ruby,
                    ),
                )
        cursor = span_end
        if cursor >= end:
            break
    return result


def spans_to_qt_html(spans: list[RichSpan]) -> str:
    """Convert styled spans into safe Qt RichText HTML."""
    parts: list[str] = []
    for span in spans:
        segment = html.escape(span.text, quote=False).replace("\n", "<br/>")
        if span.ruby:
            escaped_ruby = html.escape(span.ruby, quote=False)
            segment = f'{segment}<sup style="font-size:65%;">{escaped_ruby}</sup>'
        if span.color:
            segment = f'<span style="color:{span.color};">{segment}</span>'
        if span.italic:
            segment = f"<i>{segment}</i>"
        if span.bold:
            segment = f"<b>{segment}</b>"
        parts.append(segment)
    return "".join(parts)
