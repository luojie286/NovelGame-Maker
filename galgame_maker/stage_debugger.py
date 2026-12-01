"""Pure-Python stage state resolver, source tracer, DAG auto-layout, and OP timeline debugger."""

from __future__ import annotations

from collections import defaultdict, deque
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import Qt, Signal

from .conditions import evaluate_condition
from PySide6.QtWidgets import (
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSlider,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .effects import (
    apply_curtain_state,
    format_performance_summary,
    normalize_filter,
    normalize_particle,
    resting_camera_state,
)
from .rich_text import interpolate_variables, strip_rich_tags


@dataclass(frozen=True)
class StateSource:
    """Traces an active stage property back to the exact node and OP block that set it."""

    slot_key: str
    label: str
    value_summary: str
    node_id: str
    node_name: str
    item_index: int  # 1-based OP block index within node (0 for edge variable effects)
    item_id: str
    source_kind: str = "item"  # "item" | "edge"
    edge_id: str | None = None


@dataclass
class ResolvedStageState:
    """Complete resolved presentation and variable state at an OP step."""

    node_id: str
    node_name: str
    step_index: int
    total_items: int
    inherited_path: list[str] = field(default_factory=list)
    inherited_path_names: list[str] = field(default_factory=list)
    background_id: str | None = None
    sprites: dict[str, dict[str, Any]] = field(default_factory=dict)
    bgm: dict[str, Any] | None = None
    speaker: str = ""
    dialogue_text: str = ""
    choices: list[str] = field(default_factory=list)
    variables: dict[str, int | bool] = field(default_factory=dict)
    sources: list[StateSource] = field(default_factory=list)
    active_character_id: str | None = None
    curtain: dict[str, Any] | None = None
    camera: dict[str, Any] | None = None
    particle: dict[str, Any] | None = None
    screen_filter: dict[str, Any] | None = None
    last_item: dict[str, Any] | None = None
    path_is_representative: bool = False
    path_is_disconnected: bool = False
    path_warnings: list[str] = field(default_factory=list)


def _references_choice(tree: dict[str, Any] | None) -> bool:
    if not isinstance(tree, dict):
        return False
    op = tree.get("op")
    if op == "not":
        return _references_choice(tree.get("arg"))
    if op in {"and", "or"}:
        return any(_references_choice(child) for child in tree.get("args", []))
    return tree.get("kind") == "choice"


def _edge_condition_matches(
    edge: dict[str, Any],
    variables: dict[str, int | bool],
) -> bool | None:
    """Return True/False for non-choice edge conditions, or None if choice-dependent."""
    cond = edge.get("condition")
    if cond is None:
        return True
    if _references_choice(cond):
        return None
    try:
        return bool(evaluate_condition(cond, variables, None))
    except (KeyError, TypeError, ValueError):
        return False


def _find_ancestor_path_with_meta(
    project: dict[str, Any],
    target_node_id: str,
    *,
    variables_hint: dict[str, int | bool] | None = None,
) -> tuple[list[str], bool]:
    """Return ``(path, is_disconnected)`` ending at ``target_node_id``."""
    nodes = project.get("nodes", [])
    nodes_by_id = {n["id"]: n for n in nodes}
    if target_node_id not in nodes_by_id:
        return [], True

    eval_vars = (
        dict(variables_hint)
        if variables_hint is not None
        else {v["id"]: v["initial_value"] for v in project.get("variables", [])}
    )

    outgoing: dict[str, list[dict[str, Any]]] = defaultdict(list)
    incoming: dict[str, list[str]] = defaultdict(list)
    for edge in project.get("edges", []):
        src = edge.get("from_node_id")
        dst = edge.get("to_node_id")
        if src in nodes_by_id and dst in nodes_by_id:
            outgoing[src].append(edge)
            incoming[dst].append(src)

    start_id = project.get("start_node_id")
    if start_id in nodes_by_id:
        if start_id == target_node_id:
            return [target_node_id], False
        queue: deque[str] = deque([start_id])
        parent: dict[str, str | None] = {start_id: None}
        while queue:
            curr = queue.popleft()
            if curr == target_node_id:
                path: list[str] = []
                cursor: str | None = target_node_id
                while cursor is not None:
                    path.append(cursor)
                    cursor = parent[cursor]
                path.reverse()
                return path, False
            # Prefer unconditioned or condition-matching edges first in BFS order.
            ordered_edges = sorted(
                outgoing.get(curr, ()),
                key=lambda e: 0 if _edge_condition_matches(e, eval_vars) is True else (1 if _edge_condition_matches(e, eval_vars) is None else 2),
            )
            for edge in ordered_edges:
                nxt = edge.get("to_node_id")
                if nxt not in parent:
                    parent[nxt] = curr
                    queue.append(nxt)

    # Fallback for disconnected/draft nodes: walk upstream via first incoming edge.
    chain = [target_node_id]
    seen = {target_node_id}
    curr = target_node_id
    while incoming.get(curr):
        prev = incoming[curr][0]
        if prev in seen:
            break
        seen.add(prev)
        chain.append(prev)
        curr = prev
    chain.reverse()
    return chain, True


def find_ancestor_path(project: dict[str, Any], target_node_id: str) -> list[str]:
    """Return a representative path ending at ``target_node_id`` from ``start_node_id`` or upstream."""
    path, _disconnected = _find_ancestor_path_with_meta(project, target_node_id)
    return path


def resolve_stage_state(
    project: dict[str, Any],
    node_id: str,
    limit: int | None = None,
    *,
    inherit_prior: bool = True,
    var_overrides: dict[str, int | bool] | None = None,
) -> ResolvedStageState:
    """Simulate stage state up to ``limit`` items in ``node_id`` with source tracing."""
    nodes_by_id = {n["id"]: n for n in project.get("nodes", [])}
    if node_id not in nodes_by_id:
        raise ValueError(f"unknown node: {node_id}")

    assets_by_id = {a["id"]: a for a in project.get("assets", [])}
    chars_by_id = {c["id"]: c for c in project.get("characters", [])}
    vars_by_id = {v["id"]: v for v in project.get("variables", [])}
    target_node = nodes_by_id[node_id]
    total_items = len(target_node.get("items", []))
    clamped_limit = total_items if limit is None else max(0, min(total_items, int(limit)))

    vars_hint: dict[str, int | bool] = {vid: v["initial_value"] for vid, v in vars_by_id.items()}
    if var_overrides:
        for vid, val in var_overrides.items():
            if vid in vars_by_id:
                expected = int if vars_by_id[vid]["type"] == "int" else bool
                if type(val) is expected:
                    vars_hint[vid] = val

    if inherit_prior:
        path, path_is_disconnected = _find_ancestor_path_with_meta(
            project, node_id, variables_hint=vars_hint
        )
    else:
        path, path_is_disconnected = [node_id], False
    if not path:
        path = [node_id]

    edges_by_pair: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    outgoing_counts: dict[str, int] = defaultdict(int)
    for edge in project.get("edges", []):
        src = edge.get("from_node_id", "")
        dst = edge.get("to_node_id", "")
        if src in nodes_by_id and dst in nodes_by_id:
            edges_by_pair[(src, dst)].append(edge)
            outgoing_counts[src] += 1

    path_is_representative = False
    path_warnings: list[str] = []
    if path_is_disconnected:
        path_warnings.append("当前节点无法从开场节点连通，已按局部逆向回溯路径推演")

    variables_state: dict[str, int | bool] = {
        vid: v["initial_value"] for vid, v in vars_by_id.items()
    }
    background_id: str | None = None
    sprites: dict[str, dict[str, Any]] = {}
    bgm: dict[str, Any] | None = None
    speaker = ""
    dialogue_text = ""
    active_character_id: str | None = None
    curtain: dict[str, Any] | None = None
    camera: dict[str, Any] | None = None
    particle: dict[str, Any] | None = None
    screen_filter: dict[str, Any] | None = None
    last_item: dict[str, Any] | None = None
    source_map: dict[str, StateSource] = {}

    def _asset_name(aid: str | None) -> str:
        if not aid:
            return "清除"
        return assets_by_id.get(aid, {}).get("name", aid[:8])

    for path_idx, cur_id in enumerate(path):
        cur_node = nodes_by_id[cur_id]
        is_target = path_idx == len(path) - 1
        items = cur_node.get("items", [])
        slice_items = items[:clamped_limit] if is_target else items
        if is_target:
            speaker = ""
            dialogue_text = ""
            active_character_id = None

        for op_idx, item in enumerate(slice_items, start=1):
            if is_target:
                last_item = item
            kind = item.get("type")
            if kind == "set_background":
                aid = item.get("asset_id")
                background_id = aid
                if aid is None:
                    source_map.pop("bg", None)
                else:
                    source_map["bg"] = StateSource(
                        slot_key="bg",
                        label="场景背景",
                        value_summary=_asset_name(aid),
                        node_id=cur_id,
                        node_name=cur_node["name"],
                        item_index=op_idx,
                        item_id=item["id"],
                    )
            elif kind == "show_sprite":
                slot = item.get("slot", "center")
                aid = item.get("asset_id")
                sprites[slot] = {
                    "item_id": item["id"],
                    "asset_id": aid,
                    "placement": deepcopy(item.get("placement")),
                    "node_id": cur_id,
                }
                source_map[f"sprite:{slot}"] = StateSource(
                    slot_key=f"sprite:{slot}",
                    label=f"立绘 [{slot}]",
                    value_summary=_asset_name(aid),
                    node_id=cur_id,
                    node_name=cur_node["name"],
                    item_index=op_idx,
                    item_id=item["id"],
                )
            elif kind == "hide_sprite":
                slot = item.get("slot", "center")
                sprites.pop(slot, None)
                source_map.pop(f"sprite:{slot}", None)
            elif kind == "play_bgm":
                aid = item.get("asset_id")
                bgm = {
                    "asset_id": aid,
                    "loop": bool(item.get("loop", True)),
                    "volume_pct": int(item.get("volume_pct", 100)),
                    "item_id": item["id"],
                    "node_id": cur_id,
                }
                source_map["bgm"] = StateSource(
                    slot_key="bgm",
                    label="背景音乐",
                    value_summary=_asset_name(aid),
                    node_id=cur_id,
                    node_name=cur_node["name"],
                    item_index=op_idx,
                    item_id=item["id"],
                )
            elif kind == "stop_bgm":
                bgm = None
                source_map.pop("bgm", None)
            elif kind == "curtain":
                next_curtain, _cmd = apply_curtain_state(curtain, item)
                curtain = next_curtain
                if curtain is not None:
                    source_map["curtain"] = StateSource(
                        slot_key="curtain",
                        label="幕布效果",
                        value_summary=format_performance_summary(item),
                        node_id=cur_id,
                        node_name=cur_node["name"],
                        item_index=op_idx,
                        item_id=item["id"],
                    )
                else:
                    source_map.pop("curtain", None)
            elif kind == "camera":
                resting = resting_camera_state(item)
                if resting is None:
                    camera = None
                    source_map.pop("camera", None)
                else:
                    camera = resting
                    source_map["camera"] = StateSource(
                        slot_key="camera",
                        label="镜头运镜",
                        value_summary=format_performance_summary(item),
                        node_id=cur_id,
                        node_name=cur_node["name"],
                        item_index=op_idx,
                        item_id=item["id"],
                    )
            elif kind == "reset_camera":
                camera = None
                source_map.pop("camera", None)
            elif kind == "particle":
                state = normalize_particle(item)
                if state["preset"] == "none":
                    particle = None
                    source_map.pop("particle", None)
                else:
                    particle = state
                    source_map["particle"] = StateSource(
                        slot_key="particle",
                        label="粒子特效",
                        value_summary=format_performance_summary(item),
                        node_id=cur_id,
                        node_name=cur_node["name"],
                        item_index=op_idx,
                        item_id=item["id"],
                    )
            elif kind == "filter":
                state = normalize_filter(item)
                if state["preset"] == "none":
                    screen_filter = None
                    source_map.pop("filter", None)
                else:
                    screen_filter = state
                    source_map["filter"] = StateSource(
                        slot_key="filter",
                        label="画面滤镜",
                        value_summary=format_performance_summary(item),
                        node_id=cur_id,
                        node_name=cur_node["name"],
                        item_index=op_idx,
                        item_id=item["id"],
                    )
            elif kind == "dialogue" and is_target:
                active_character_id = item.get("character_id")
                speaker = chars_by_id.get(active_character_id, {}).get("name", "")
                dialogue_text = item.get("text", "")
            elif kind == "narration" and is_target:
                active_character_id = None
                speaker = ""
                dialogue_text = item.get("text", "")

        if not is_target and path_idx + 1 < len(path):
            next_id = path[path_idx + 1]
            next_name = nodes_by_id[next_id]["name"]
            candidates = edges_by_pair.get((cur_id, next_id), [])
            if outgoing_counts.get(cur_id, 0) > 1 or len(candidates) > 1:
                path_is_representative = True
            if len(candidates) > 1:
                path_warnings.append(
                    f"路径 {cur_node['name']} → {next_name} 存在 {len(candidates)} 条并行连接"
                )
            eval_vars = {**variables_state, **(var_overrides or {})}
            edge: dict[str, Any] | None = None
            for cand in candidates:
                if _edge_condition_matches(cand, eval_vars) is True:
                    edge = cand
                    break
            if edge is None and candidates:
                edge = candidates[0]
                path_is_representative = True
                cond = edge.get("condition")
                if _references_choice(cond):
                    path_warnings.append(
                        f"路径 {cur_node['name']} → {next_name} 依赖分支选项，按代表路径推演"
                    )
                else:
                    path_warnings.append(
                        f"路径 {cur_node['name']} → {next_name} 条件在当前变量下未满足，按代表路径近似"
                    )
            if edge is not None:
                for eff in edge.get("effects", []):
                    vid = eff.get("variable_id")
                    if vid not in vars_by_id:
                        continue
                    vdef = vars_by_id[vid]
                    expected = int if vdef["type"] == "int" else bool
                    val = eff.get("value")
                    op = eff.get("op")
                    if type(val) is not expected:
                        continue
                    if op == "set":
                        variables_state[vid] = val
                    elif op == "add" and expected is int:
                        variables_state[vid] = int(variables_state[vid]) + val
                    elif op == "subtract" and expected is int:
                        variables_state[vid] = int(variables_state[vid]) - val
                    else:
                        continue
                    source_map[f"var:{vid}"] = StateSource(
                        slot_key=f"var:{vid}",
                        label=f"变量 · {vdef['name']}",
                        value_summary=str(variables_state[vid]),
                        node_id=cur_id,
                        node_name=cur_node["name"],
                        item_index=0,
                        item_id=edge["id"],
                        source_kind="edge",
                        edge_id=edge["id"],
                    )

    if var_overrides:
        for vid, val in var_overrides.items():
            if vid not in vars_by_id:
                continue
            expected = int if vars_by_id[vid]["type"] == "int" else bool
            if type(val) is expected:
                variables_state[vid] = val

    if dialogue_text:
        vars_by_name = {
            vars_by_id[vid]["name"]: val
            for vid, val in variables_state.items()
            if vid in vars_by_id and vars_by_id[vid].get("name")
        }
        dialogue_text = interpolate_variables(dialogue_text, vars_by_name)

    ordered_keys: list[str] = []
    if "bg" in source_map:
        ordered_keys.append("bg")
    ordered_keys.extend(sorted(k for k in source_map if k.startswith("sprite:")))
    if "bgm" in source_map:
        ordered_keys.append("bgm")
    for eff_key in ("curtain", "camera", "particle", "filter"):
        if eff_key in source_map:
            ordered_keys.append(eff_key)
    ordered_keys.extend(sorted(k for k in source_map if k.startswith("var:")))
    sources = [source_map[k] for k in ordered_keys]

    choices = [c["text"] for c in target_node.get("choices", [])] if clamped_limit == total_items else []

    return ResolvedStageState(
        node_id=node_id,
        node_name=target_node["name"],
        step_index=clamped_limit,
        total_items=total_items,
        inherited_path=path,
        inherited_path_names=[nodes_by_id[nid]["name"] for nid in path],
        background_id=background_id,
        sprites=sprites,
        bgm=bgm,
        speaker=speaker,
        dialogue_text=dialogue_text,
        choices=choices,
        variables=variables_state,
        sources=sources,
        active_character_id=active_character_id,
        curtain=curtain,
        camera=camera,
        particle=particle,
        screen_filter=screen_filter,
        last_item=last_item,
        path_is_representative=path_is_representative,
        path_is_disconnected=path_is_disconnected,
        path_warnings=path_warnings,
    )


def compute_dag_layout(
    project: dict[str, Any],
    *,
    col_spacing: int = 310,
    row_spacing: int = 150,
) -> dict[str, dict[str, int]]:
    """Compute clean left-to-right layered coordinates for the story node graph."""
    nodes = project.get("nodes", [])
    if not nodes:
        return {}
    node_order = [n["id"] for n in nodes]
    nodes_set = set(node_order)
    start_id = project.get("start_node_id")

    outgoing: dict[str, list[str]] = defaultdict(list)
    indegree = {nid: 0 for nid in node_order}
    for edge in project.get("edges", []):
        src = edge.get("from_node_id")
        dst = edge.get("to_node_id")
        if src in nodes_set and dst in nodes_set:
            outgoing[src].append(dst)
            indegree[dst] += 1

    roots = [nid for nid in node_order if indegree[nid] == 0]
    if start_id in roots:
        roots.remove(start_id)
        roots.insert(0, start_id)

    depth = {nid: 0 for nid in node_order}
    queue: deque[str] = deque(roots)
    visited: list[str] = []
    while queue:
        curr = queue.popleft()
        visited.append(curr)
        for nxt in outgoing.get(curr, ()):
            depth[nxt] = max(depth[nxt], depth[curr] + 1)
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)

    # Cycle-safe fallback for any unvisited nodes
    if len(visited) < len(node_order):
        max_d = max(depth.values(), default=0)
        visited_set = set(visited)
        for nid in node_order:
            if nid not in visited_set:
                max_d += 1
                depth[nid] = max_d

    columns: dict[int, list[str]] = defaultdict(list)
    for nid in node_order:
        columns[depth[nid]].append(nid)
    if start_id and start_id in columns.get(depth.get(start_id, -1), []):
        col = columns[depth[start_id]]
        col.remove(start_id)
        col.insert(0, start_id)

    positions: dict[str, dict[str, int]] = {}
    for col_idx, col_nodes in sorted(columns.items()):
        count = len(col_nodes)
        for row_idx, nid in enumerate(col_nodes):
            x = 60 + col_idx * col_spacing
            y = round((row_idx - (count - 1) / 2.0) * row_spacing + 240)
            positions[nid] = {"x": int(x), "y": int(y)}
    return positions


class StageDebuggerPanel(QWidget):
    """LetsGal-style OP timeline scrubber & live state inspector (概览 / 变量 / 演出状态 / 状态来源)."""

    op_scrubbed = Signal(int)
    source_activated = Signal(str, str)
    edge_source_activated = Signal(str, str)
    variable_override_changed = Signal(dict)
    playtest_with_overrides_requested = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loading = False
        self._state: ResolvedStageState | None = None
        self._project: dict[str, Any] | None = None
        self._var_overrides: dict[str, int | bool] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        # OP Timeline Scrubber bar
        scrubber = QHBoxLayout()
        scrubber.setSpacing(6)
        self.op_label = QLabel("OP 0 / 0")
        self.op_label.setProperty("sectionTitle", True)
        self.op_label.setMinimumWidth(84)
        scrubber.addWidget(self.op_label)

        self.op_prev_btn = QPushButton("◀")
        self.op_prev_btn.setProperty("pill", True)
        self.op_prev_btn.setFixedWidth(30)
        self.op_prev_btn.clicked.connect(lambda: self._step_slider(-1))
        scrubber.addWidget(self.op_prev_btn)

        self.op_slider = QSlider(Qt.Orientation.Horizontal)
        self.op_slider.setRange(0, 0)
        self.op_slider.setEnabled(False)
        self.op_slider.valueChanged.connect(self._on_slider_changed)
        scrubber.addWidget(self.op_slider, 1)

        self.op_next_btn = QPushButton("▶")
        self.op_next_btn.setProperty("pill", True)
        self.op_next_btn.setFixedWidth(30)
        self.op_next_btn.clicked.connect(lambda: self._step_slider(1))
        scrubber.addWidget(self.op_next_btn)
        outer.addLayout(scrubber)

        # 4 Debugger Tabs
        self.debug_tabs = QTabWidget()
        outer.addWidget(self.debug_tabs, 1)

        # Tab 0: 概览
        self.overview_text = QTextEdit()
        self.overview_text.setReadOnly(True)
        self.debug_tabs.addTab(self.overview_text, "概览")

        # Tab 1: 变量
        vars_tab = QWidget()
        vars_layout = QVBoxLayout(vars_tab)
        vars_layout.setContentsMargins(6, 6, 6, 6)
        vars_layout.setSpacing(6)
        self.vars_list = QListWidget()
        self.vars_list.itemDoubleClicked.connect(self._on_var_double_clicked)
        vars_layout.addWidget(self.vars_list, 1)
        vars_actions = QHBoxLayout()
        self.edit_var_btn = QPushButton("修改调试值")
        self.edit_var_btn.setProperty("pill", True)
        self.edit_var_btn.clicked.connect(self._edit_selected_variable)
        vars_actions.addWidget(self.edit_var_btn)
        self.reset_vars_btn = QPushButton("重置覆写")
        self.reset_vars_btn.setProperty("pill", True)
        self.reset_vars_btn.clicked.connect(self.clear_variable_overrides)
        vars_actions.addWidget(self.reset_vars_btn)
        vars_actions.addStretch()
        self.playtest_vars_btn = QPushButton("以此变量试玩")
        self.playtest_vars_btn.setProperty("accent", True)
        self.playtest_vars_btn.clicked.connect(
            lambda: self.playtest_with_overrides_requested.emit(dict(self._var_overrides))
        )
        vars_actions.addWidget(self.playtest_vars_btn)
        vars_layout.addLayout(vars_actions)
        self.debug_tabs.addTab(vars_tab, "变量")

        # Tab 2: 演出状态
        self.stage_state_list = QListWidget()
        self.debug_tabs.addTab(self.stage_state_list, "演出状态")

        # Tab 3: 状态来源
        sources_tab = QWidget()
        src_layout = QVBoxLayout(sources_tab)
        src_layout.setContentsMargins(6, 6, 6, 6)
        src_layout.setSpacing(4)
        src_hint = QLabel("双击任意来源即可跳转定位到对应节点的原始指令块。")
        src_hint.setProperty("muted", True)
        src_layout.addWidget(src_hint)
        self.sources_list = QListWidget()
        self.sources_list.itemDoubleClicked.connect(self._on_source_double_clicked)
        src_layout.addWidget(self.sources_list, 1)
        self.debug_tabs.addTab(sources_tab, "状态来源")

    def _step_slider(self, delta: int) -> None:
        if not self.op_slider.isEnabled():
            return
        target = max(self.op_slider.minimum(), min(self.op_slider.maximum(), self.op_slider.value() + delta))
        if target != self.op_slider.value():
            self.op_slider.setValue(target)

    def _on_slider_changed(self, value: int) -> None:
        if self._loading:
            return
        self.op_scrubbed.emit(value)

    def set_variable_override(self, var_id: str, value: int | bool) -> None:
        self._var_overrides[var_id] = value
        self.variable_override_changed.emit(dict(self._var_overrides))

    def clear_variable_overrides(self) -> None:
        if not self._var_overrides:
            return
        self._var_overrides.clear()
        self.variable_override_changed.emit({})

    def variable_overrides(self) -> dict[str, int | bool]:
        return dict(self._var_overrides)

    def _edit_selected_variable(self) -> None:
        item = self.vars_list.currentItem()
        if item is not None:
            self._on_var_double_clicked(item)

    def _on_var_double_clicked(self, item: QListWidgetItem) -> None:
        if self._project is None or self._state is None:
            return
        vid = item.data(Qt.ItemDataRole.UserRole)
        vdef = next((v for v in self._project.get("variables", []) if v["id"] == vid), None)
        if vdef is None:
            return
        current_val = self._state.variables.get(vid, vdef["initial_value"])
        if vdef["type"] == "bool":
            self.set_variable_override(vid, not bool(current_val))
            return
        new_val, accepted = QInputDialog.getInt(
            self,
            f"调试变量 · {vdef['name']}",
            "临时调试值（用于实时预览与调试试玩）",
            int(current_val),
            -1000000,
            1000000,
        )
        if accepted:
            self.set_variable_override(vid, int(new_val))

    def _on_source_double_clicked(self, item: QListWidgetItem) -> None:
        payload = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(payload, tuple):
            if len(payload) == 3:
                kind, node_id, target_id = payload
                if kind == "edge":
                    self.edge_source_activated.emit(node_id, target_id)
                else:
                    self.source_activated.emit(node_id, target_id)
            elif len(payload) == 2:
                self.source_activated.emit(payload[0], payload[1])

    def clear(self) -> None:
        self._loading = True
        try:
            self._state = None
            self._project = None
            self.op_label.setText("OP 0 / 0")
            self.op_slider.setRange(0, 0)
            self.op_slider.setValue(0)
            self.op_slider.setEnabled(False)
            self.overview_text.setPlainText("未选中剧情节点")
            self.vars_list.clear()
            self.stage_state_list.clear()
            self.sources_list.clear()
        finally:
            self._loading = False

    def update_state(
        self,
        state: ResolvedStageState | None,
        project: dict[str, Any] | None,
        *,
        inherit_prior: bool = True,
        branch_status_text: str = "",
    ) -> None:
        self._loading = True
        try:
            self._state = state
            self._project = project
            if state is None or project is None:
                self.clear()
                return

            total = state.total_items
            self.op_label.setText(f"OP {state.step_index} / {total}")
            if total > 0:
                self.op_slider.setEnabled(True)
                self.op_slider.setRange(0, total - 1)
                self.op_slider.setValue(max(0, min(total - 1, state.step_index - 1)))
            else:
                self.op_slider.setRange(0, 0)
                self.op_slider.setValue(0)
                self.op_slider.setEnabled(False)

            assets = {a["id"]: a for a in project.get("assets", [])}
            bg_name = (
                assets.get(state.background_id, {}).get("name", state.background_id[:8])
                if state.background_id
                else "无"
            )
            bgm_name = (
                assets.get(state.bgm["asset_id"], {}).get("name", "音乐")
                if state.bgm
                else "无"
            )
            path_line = " → ".join(state.inherited_path_names) if state.inherited_path_names else state.node_name
            mode_label = "继承前文" if inherit_prior else "仅当前节点"
            overview_lines = [
                f"节点：{state.node_name}",
                f"定位块：{state.step_index} / {total}",
                f"预览范围：{mode_label}",
                f"推演路径：{path_line}",
                f"当前背景：{bg_name}",
                f"在场立绘：{len(state.sprites)} 个",
                f"背景音乐：{bgm_name}",
            ]
            if state.curtain:
                overview_lines.append(
                    f"幕布：{format_performance_summary({'type': 'curtain', **state.curtain})}"
                )
            if state.camera:
                overview_lines.append(
                    f"镜头：{format_performance_summary({'type': 'camera', **state.camera})}"
                )
            if state.particle:
                overview_lines.append(
                    f"粒子：{format_performance_summary({'type': 'particle', **state.particle})}"
                )
            if state.screen_filter:
                overview_lines.append(
                    f"滤镜：{format_performance_summary({'type': 'filter', **state.screen_filter})}"
                )
            if state.path_is_disconnected:
                overview_lines.append("路径性质：未连通节点（回溯路径）")
            elif state.path_is_representative:
                overview_lines.append("路径性质：代表路径（分支/多边近似）")
            if state.path_warnings:
                overview_lines.append("推演提示：" + "；".join(state.path_warnings))
            if branch_status_text:
                overview_lines.append(f"分支检查：{branch_status_text}")
            self.overview_text.setPlainText("\n".join(overview_lines))

            # Tab 1: 变量
            self.vars_list.clear()
            node_names = {n["id"]: n["name"] for n in project.get("nodes", [])}
            for v in project.get("variables", []):
                vid = v["id"]
                scope = v.get("scope", "global")
                if scope == "local" and v.get("node_id") not in set(state.inherited_path):
                    continue
                val = state.variables.get(vid, v["initial_value"])
                scope_tag = (
                    f"[局部·{node_names.get(v.get('node_id'), '?')}]"
                    if scope == "local"
                    else "[全局]"
                )
                override_tag = "  ★ 已覆写" if vid in self._var_overrides else ""
                row = QListWidgetItem(
                    f"{scope_tag} {v['name']} ({v['type']}) = {val}{override_tag}"
                )
                row.setData(Qt.ItemDataRole.UserRole, vid)
                self.vars_list.addItem(row)
            if self.vars_list.count() == 0:
                empty = QListWidgetItem("当前项目/节点暂无变量")
                empty.setFlags(Qt.ItemFlag.NoItemFlags)
                self.vars_list.addItem(empty)

            # Tab 2: 演出状态
            self.stage_state_list.clear()
            self.stage_state_list.addItem(f"背景：{bg_name}")
            if state.sprites:
                for slot, sp in sorted(state.sprites.items()):
                    sp_name = assets.get(sp["asset_id"], {}).get("name", "立绘")
                    pl = sp.get("placement") or {}
                    self.stage_state_list.addItem(
                        f"立绘 [{slot}]：{sp_name} · ({pl.get('x', '-')}, {pl.get('y', '-')}) · "
                        f"{pl.get('scale_pct', 100)}% · z={pl.get('z', '-')}"
                    )
            else:
                self.stage_state_list.addItem("立绘：无")
            if state.bgm:
                loop_txt = "循环" if state.bgm.get("loop", True) else "单次"
                self.stage_state_list.addItem(
                    f"BGM：{bgm_name} · {loop_txt} · 音量 {state.bgm.get('volume_pct', 100)}%"
                )
            else:
                self.stage_state_list.addItem("BGM：无")
            if state.curtain:
                self.stage_state_list.addItem(
                    f"幕布：{format_performance_summary({'type': 'curtain', **state.curtain})}"
                )
            if state.camera:
                self.stage_state_list.addItem(
                    f"镜头：{format_performance_summary({'type': 'camera', **state.camera})}"
                )
            if state.particle:
                self.stage_state_list.addItem(
                    f"粒子：{format_performance_summary({'type': 'particle', **state.particle})}"
                )
            if state.screen_filter:
                self.stage_state_list.addItem(
                    f"滤镜：{format_performance_summary({'type': 'filter', **state.screen_filter})}"
                )
            if state.speaker or state.dialogue_text:
                preview = strip_rich_tags(state.dialogue_text).replace("\n", " ")[:36]
                spk = f"{state.speaker}：" if state.speaker else ""
                self.stage_state_list.addItem(f"台词：{spk}{preview}")
            if state.choices:
                self.stage_state_list.addItem(f"分支选项：{len(state.choices)} 项")

            # Tab 3: 状态来源
            self.sources_list.clear()
            for src in state.sources:
                op_str = f"OP #{src.item_index}" if src.item_index > 0 else "连线变更"
                row = QListWidgetItem(
                    f"{src.label}：{src.value_summary}  ←  [{src.node_name}] {op_str}"
                )
                row.setData(
                    Qt.ItemDataRole.UserRole,
                    (src.source_kind, src.node_id, src.edge_id or src.item_id),
                )
                self.sources_list.addItem(row)
            if self.sources_list.count() == 0:
                empty_src = QListWidgetItem("当前位置暂无从前文或本节点继承的舞台状态")
                empty_src.setFlags(Qt.ItemFlag.NoItemFlags)
                self.sources_list.addItem(empty_src)
        finally:
            self._loading = False
