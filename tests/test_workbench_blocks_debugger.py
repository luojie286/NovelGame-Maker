import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QModelIndex, QPoint, QRect, Qt
from PySide6.QtGui import QImage, QKeyEvent, QPainter
from PySide6.QtWidgets import QApplication, QDialog, QStyleOptionViewItem

from galgame_maker.maker import MakerWindow
from galgame_maker.maker_blocks import (
    BLOCK_META_ROLE,
    QuickInsertPaletteDialog,
    ScriptBlockDelegate,
)
from galgame_maker.project import create_project, import_asset, new_id
from galgame_maker.stage_debugger import (
    compute_dag_layout,
    find_ancestor_path,
    resolve_stage_state,
)


class StageDebuggerCoreTests(unittest.TestCase):
    def test_inherit_prior_state_sources_and_variable_overrides(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "调试 测试"
            project = create_project(root, "舞台推演")

            bg_file = Path(folder) / "bg.png"
            bg_file.write_bytes(b"bg-bytes")
            sp_left = Path(folder) / "left.png"
            sp_left.write_bytes(b"left-bytes")
            sp_right = Path(folder) / "right.png"
            sp_right.write_bytes(b"right-bytes")
            bgm_file = Path(folder) / "bgm.mp3"
            bgm_file.write_bytes(b"bgm-bytes")

            bg_rec = import_asset(root, project, bg_file, "image", "黄昏教室")
            left_rec = import_asset(root, project, sp_left, "image", "林晓立绘")
            right_rec = import_asset(root, project, sp_right, "image", "晚晴立绘")
            bgm_rec = import_asset(root, project, bgm_file, "bgm", "主题曲")

            hero_id = new_id()
            project["characters"].append({
                "id": hero_id, "name": "林晓", "description": "", "reference_art_id": None,
            })
            var_id = new_id()
            project["variables"].append({
                "id": var_id, "name": "好感度", "type": "int", "initial_value": 1, "scope": "global",
            })

            n1_id = new_id()
            n2_id = new_id()
            bg_item_id = new_id()
            bgm_item_id = new_id()
            left_item_id = new_id()
            right_item_id = new_id()
            line_item_id = new_id()

            project["start_node_id"] = n1_id
            project["nodes"] = [
                {
                    "id": n1_id,
                    "name": "走廊",
                    "items": [
                        {"id": bg_item_id, "type": "set_background", "asset_id": bg_rec["id"]},
                        {"id": bgm_item_id, "type": "play_bgm", "asset_id": bgm_rec["id"], "loop": True, "volume_pct": 80},
                        {"id": left_item_id, "type": "show_sprite", "asset_id": left_rec["id"], "slot": "left"},
                    ],
                    "choices": [],
                    "ending": None,
                },
                {
                    "id": n2_id,
                    "name": "天台",
                    "items": [
                        {"id": right_item_id, "type": "show_sprite", "asset_id": right_rec["id"], "slot": "right"},
                        {"id": line_item_id, "type": "dialogue", "character_id": hero_id, "text": "风真舒服。"},
                    ],
                    "choices": [{"id": new_id(), "text": "继续看风景"}],
                    "ending": None,
                },
            ]
            project["edges"] = [{
                "id": new_id(),
                "from_node_id": n1_id,
                "to_node_id": n2_id,
                "condition": None,
                "effects": [{"variable_id": var_id, "op": "add", "value": 4}],
            }]

            self.assertEqual(find_ancestor_path(project, n2_id), [n1_id, n2_id])

            # With inherit_prior=True at OP #1 of n2 (before dialogue)
            state_inherited = resolve_stage_state(project, n2_id, limit=1, inherit_prior=True)
            self.assertEqual(state_inherited.background_id, bg_rec["id"])
            self.assertEqual(state_inherited.bgm["asset_id"], bgm_rec["id"])
            self.assertEqual(set(state_inherited.sprites), {"left", "right"})
            self.assertEqual(state_inherited.variables[var_id], 5)
            self.assertEqual(state_inherited.choices, [])

            sources_by_slot = {s.slot_key: s for s in state_inherited.sources}
            self.assertEqual(sources_by_slot["bg"].node_id, n1_id)
            self.assertEqual(sources_by_slot["bg"].item_index, 1)
            self.assertEqual(sources_by_slot["bg"].item_id, bg_item_id)
            self.assertEqual(sources_by_slot["sprite:left"].node_id, n1_id)
            self.assertEqual(sources_by_slot["sprite:left"].item_index, 3)
            self.assertEqual(sources_by_slot["sprite:right"].node_id, n2_id)
            self.assertEqual(sources_by_slot["sprite:right"].item_index, 1)

            # At final OP of n2 with override
            state_final = resolve_stage_state(
                project, n2_id, limit=2, inherit_prior=True, var_overrides={var_id: 99}
            )
            self.assertEqual(state_final.speaker, "林晓")
            self.assertEqual(state_final.dialogue_text, "风真舒服。")
            self.assertEqual(state_final.choices, ["继续看风景"])
            self.assertEqual(state_final.variables[var_id], 99)

            # With inherit_prior=False -> no upstream bg, bgm, left sprite, or edge effect
            state_local_only = resolve_stage_state(project, n2_id, limit=2, inherit_prior=False)
            self.assertIsNone(state_local_only.background_id)
            self.assertIsNone(state_local_only.bgm)
            self.assertEqual(set(state_local_only.sprites), {"right"})
            self.assertEqual(state_local_only.variables[var_id], 1)

    def test_dag_auto_layout_orders_columns_left_to_right(self):
        n1, n2, n3, n4 = new_id(), new_id(), new_id(), new_id()
        project = {
            "start_node_id": n1,
            "nodes": [
                {"id": n1, "name": "序章"},
                {"id": n2, "name": "分支A"},
                {"id": n3, "name": "分支B"},
                {"id": n4, "name": "汇合"},
            ],
            "edges": [
                {"id": new_id(), "from_node_id": n1, "to_node_id": n2},
                {"id": new_id(), "from_node_id": n1, "to_node_id": n3},
                {"id": new_id(), "from_node_id": n2, "to_node_id": n4},
                {"id": new_id(), "from_node_id": n3, "to_node_id": n4},
            ],
        }
        pos = compute_dag_layout(project)
        self.assertLess(pos[n1]["x"], pos[n2]["x"])
        self.assertEqual(pos[n2]["x"], pos[n3]["x"])
        self.assertNotEqual(pos[n2]["y"], pos[n3]["y"])
        self.assertLess(pos[n2]["x"], pos[n4]["x"])


class BlockCardsAndPaletteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_palette_filters_and_selects_command(self):
        dlg = QuickInsertPaletteDialog(has_selection=True)
        try:
            total = dlg.commands_list.count()
            self.assertGreaterEqual(total, 10)
            dlg.search_input.setText("背景音乐")
            self.assertEqual(dlg.commands_list.count(), 2)
            dlg.search_input.setText("play_bgm")
            self.assertEqual(dlg.commands_list.count(), 1)
            dlg._accept_current()
            self.assertEqual(dlg.selected_action_id, "play_bgm")
            self.assertEqual(dlg.insert_position(), "after")
        finally:
            dlg.close()

    def test_block_delegate_paints_all_item_types_in_light_and_dark(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            create_project(root, "绘制测试")
            img_path = Path(folder) / "bg.png"
            img = QImage(32, 18, QImage.Format.Format_RGB32)
            img.fill(0x336699)
            img.save(str(img_path))

            from PySide6.QtWidgets import QListWidget, QListWidgetItem

            lst = QListWidget()
            delegate = ScriptBlockDelegate(parent=lst)
            samples = [
                {"id": "1", "type": "dialogue", "speaker": "林晓", "text": "你好", "has_voice": True, "root": root},
                {"id": "2", "type": "narration", "text": "旁白内容", "root": root},
                {"id": "3", "type": "set_background", "asset_id": "a1", "asset_name": "教室", "asset_path": str(img_path), "root": root},
                {"id": "4", "type": "show_sprite", "slot": "left", "scale_pct": 110, "asset_name": "立绘", "root": root},
                {"id": "5", "type": "hide_sprite", "slot": "left", "root": root},
                {"id": "6", "type": "play_bgm", "asset_name": "BGM", "loop": True, "volume_pct": 75, "root": root},
                {"id": "7", "type": "stop_bgm", "root": root},
                {"id": "8", "type": "play_sfx", "asset_name": "SFX", "volume_pct": 90, "root": root},
            ]
            for meta in samples:
                it = QListWidgetItem(meta["type"])
                it.setData(BLOCK_META_ROLE, meta)
                lst.addItem(it)

            canvas = QImage(420, 62, QImage.Format.Format_ARGB32)
            for dark in (False, True):
                delegate.dark = dark
                painter = QPainter(canvas)
                try:
                    for row in range(lst.count()):
                        idx = lst.model().index(row, 0, QModelIndex())
                        opt = QStyleOptionViewItem()
                        opt.rect = QRect(0, 0, 420, 62)
                        hint = delegate.sizeHint(opt, idx)
                        self.assertGreaterEqual(hint.height(), 44)
                        delegate.paint(painter, opt, idx)
                finally:
                    painter.end()
            lst.close()


class WorkbenchIteration2UITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_workbench_4_columns_scrubber_source_jump_inspector_and_narrative_map(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "工作台 测试"
            project = create_project(root, "工作台作品")

            bg_file = Path(folder) / "bg.png"
            bg_file.write_bytes(b"bg")
            sp_file = Path(folder) / "sp.png"
            sp_file.write_bytes(b"sp")
            bgm_file = Path(folder) / "bgm.mp3"
            bgm_file.write_bytes(b"bgm")

            bg_rec = import_asset(root, project, bg_file, "image", "校门")
            sp_rec = import_asset(root, project, sp_file, "image", "林晓立绘")
            bgm_rec = import_asset(root, project, bgm_file, "bgm", "放学曲")

            window = MakerWindow()
            window.set_project(root, project)
            try:
                self.assertEqual(window.story_splitter.count(), 4)
                self.assertGreaterEqual(window.tabs.indexOf(window.narrative_map_tab), 0)

                char = window.editor.add_character("林晓")
                n1 = window.editor.add_node("校门口")
                n2 = window.editor.add_node("教室内")
                bg_item = window.editor.add_item(n1["id"], "set_background", asset_id=bg_rec["id"])
                window.editor.add_item(n1["id"], "play_bgm", asset_id=bgm_rec["id"], loop=True, volume_pct=85)
                sp_item = window.editor.add_item(
                    n2["id"], "show_sprite", asset_id=sp_rec["id"], slot="center",
                    placement={"x": 960, "y": 1040, "scale_pct": 100, "z": 2},
                )
                hide_item = window.editor.add_item(n2["id"], "hide_sprite", slot="right")
                window.editor.add_item(n2["id"], "dialogue", character_id=char["id"], text="大家早安！")
                window.editor.add_edge(n1["id"], n2["id"], None)
                window.mark_dirty()
                window.refresh_story(n2["id"])

                # Outline filter hides non-matching nodes while keeping count intact
                self.assertEqual(window.nodes_list.count(), 2)
                window.node_filter_input.setText("教室")
                self.assertTrue(window.nodes_list.item(0).isHidden())
                self.assertFalse(window.nodes_list.item(1).isHidden())
                window.node_filter_input.clear()
                self.assertFalse(window.nodes_list.item(0).isHidden())

                # Inherit-prior toggle propagates n1's background into n2 preview
                self.assertTrue(window.inherit_prior_btn.isChecked())
                self.assertEqual(window.embedded_preview.background_id, bg_rec["id"])
                window.inherit_prior_btn.setChecked(False)
                self.assertIsNone(window.embedded_preview.background_id)
                window.inherit_prior_btn.setChecked(True)
                self.assertEqual(window.embedded_preview.background_id, bg_rec["id"])

                # OP scrubber changes selected row and debugger text
                window.stage_debugger.op_slider.setValue(0)
                self.assertEqual(window.items_list.currentRow(), 0)
                self.assertIn("OP 1 / 3", window.stage_debugger.op_label.text())

                # Rich inspector: sprite preset moves center -> left
                window.item_inspector._apply_sprite_preset("left", 480, 1)
                self.assertEqual(sp_item["slot"], "left")
                self.assertEqual(sp_item["placement"]["x"], 480)

                # Rich inspector: hide_sprite slot editor
                window.items_list.setCurrentRow(1)
                self.assertEqual(hide_item["slot"], "right")
                window.item_inspector.hide_slot_combo.setCurrentIndex(0)  # left
                self.assertEqual(hide_item["slot"], "left")

                # Rich inspector: play_bgm volume & loop live edit
                window.select_node(n1["id"])
                window.items_list.setCurrentRow(1)
                window.item_inspector.audio_volume_spin.setValue(45)
                window.item_inspector.audio_loop_check.setChecked(False)
                self.assertEqual(n1["items"][1]["volume_pct"], 45)
                self.assertFalse(n1["items"][1]["loop"])

                # State source trace jumps from n2 back to n1's background block
                window.select_node(n2["id"])
                window.items_list.setCurrentRow(2)
                window.stage_debugger.source_activated.emit(n1["id"], bg_item["id"])
                self.assertEqual(window.current_node()["id"], n1["id"])
                self.assertEqual(window.items_list.currentRow(), 0)

                # Tab key on ScriptBlockListWidget opens palette & inserts narration
                with (
                    patch.object(QuickInsertPaletteDialog, "exec", return_value=QDialog.DialogCode.Accepted),
                    patch.object(QuickInsertPaletteDialog, "insert_position", return_value="after"),
                    patch("galgame_maker.maker.QInputDialog.getMultiLineText", return_value=("Tab插入的旁白", True)),
                ):
                    orig_init = QuickInsertPaletteDialog.__init__

                    def _select_narration(self_dlg, *args, **kwargs):
                        orig_init(self_dlg, *args, **kwargs)
                        self_dlg.selected_action_id = "narration"

                    with patch.object(QuickInsertPaletteDialog, "__init__", _select_narration):
                        tab_ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier)
                        window.items_list.event(tab_ev)
                self.assertEqual(n1["items"][1]["type"], "narration")
                self.assertEqual(n1["items"][1]["text"], "Tab插入的旁白")

                # Narrative map auto-layout & double-click jump back to script tab
                window.tabs.setCurrentWidget(window.narrative_map_tab)
                self.assertIs(window.tabs.currentWidget(), window.narrative_map_tab)
                window.auto_layout_graph()
                pos = project["editor"]["node_positions"]
                self.assertLess(pos[n1["id"]]["x"], pos[n2["id"]]["x"])
                window.open_node_in_script_editor(n2["id"])
                self.assertIs(window.tabs.currentWidget(), window.story_tab)
                self.assertEqual(window.current_node()["id"], n2["id"])
            finally:
                window.dirty = False
                window.close()


class PR5ReviewRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_conditional_parallel_edges_disconnected_and_warnings(self):
        n1, n2, n_disc, v_id = new_id(), new_id(), new_id(), new_id()
        e1_id, e2_id = new_id(), new_id()
        project = {
            "schema_version": 2,
            "project_id": new_id(),
            "title": "条件路径测试",
            "start_node_id": n1,
            "nodes": [
                {"id": n1, "name": "起点", "items": [], "choices": [], "ending": None},
                {"id": n2, "name": "终点", "items": [], "choices": [], "ending": None},
                {"id": n_disc, "name": "孤立节点", "items": [], "choices": [], "ending": None},
            ],
            "edges": [
                {
                    "id": e1_id,
                    "from_node_id": n1,
                    "to_node_id": n2,
                    "condition": {"kind": "variable", "variable_id": v_id, "op": "ge", "value": 10},
                    "effects": [{"variable_id": v_id, "op": "set", "value": 100}],
                },
                {
                    "id": e2_id,
                    "from_node_id": n1,
                    "to_node_id": n2,
                    "condition": {"kind": "variable", "variable_id": v_id, "op": "lt", "value": 10},
                    "effects": [{"variable_id": v_id, "op": "set", "value": 5}],
                },
            ],
            "variables": [
                {"id": v_id, "name": "好感", "type": "int", "initial_value": 0, "scope": "global"}
            ],
            "assets": [],
            "characters": [],
        }

        state_low = resolve_stage_state(project, n2, limit=0)
        self.assertTrue(state_low.path_is_representative)
        self.assertFalse(state_low.path_is_disconnected)
        self.assertTrue(any("并行连接" in w for w in state_low.path_warnings))
        self.assertEqual(state_low.variables[v_id], 5)
        edge_sources = [s for s in state_low.sources if s.source_kind == "edge"]
        self.assertEqual(len(edge_sources), 1)
        self.assertEqual(edge_sources[0].edge_id, e2_id)

        state_high = resolve_stage_state(project, n2, limit=0, var_overrides={v_id: 15})
        edge_sources_high = [s for s in state_high.sources if s.source_kind == "edge"]
        self.assertEqual(edge_sources_high[0].edge_id, e1_id)

        disc_state = resolve_stage_state(project, n_disc, limit=0)
        self.assertTrue(disc_state.path_is_disconnected)
        self.assertTrue(any("无法从开场节点连通" in w for w in disc_state.path_warnings))

    def test_set_project_clears_overrides_shift_tab_edge_jump_and_debug_playtest(self):
        from galgame_maker.player import PlayerWindow
        from galgame_maker.runtime_data import compile_game

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "pr5_proj"
            project = create_project(root, "调试联动")
            bg_file = Path(folder) / "bg.png"
            bg_file.write_bytes(b"bg-bytes")
            bgm_file = Path(folder) / "bgm.mp3"
            bgm_file.write_bytes(b"bgm-bytes")
            bg_rec = import_asset(root, project, bg_file, "image", "背景")
            bgm_rec = import_asset(root, project, bgm_file, "bgm", "配乐")

            window = MakerWindow()
            window.set_project(root, project)
            try:
                var = {
                    "id": new_id(), "name": "flag", "type": "bool",
                    "initial_value": False, "scope": "global",
                }
                project["variables"].append(var)
                n1 = window.editor.add_node("开场")
                n2 = window.editor.add_node("第二章")
                n2["ending"] = {"credits_video_asset_id": None}
                window.editor.add_item(n1["id"], "set_background", asset_id=bg_rec["id"])
                window.editor.add_item(n1["id"], "play_bgm", asset_id=bgm_rec["id"], loop=True, volume_pct=70)
                window.editor.add_item(n2["id"], "narration", text="继承舞台")
                edge = window.editor.add_edge(n1["id"], n2["id"], None)
                edge["effects"] = [{"variable_id": var["id"], "op": "set", "value": True}]
                window.refresh_story(n2["id"])

                # Shift+Tab / Backtab must not trigger the Tab block palette
                tab_called = []
                window.items_list.tab_palette_requested.connect(lambda: tab_called.append(True))
                shift_tab = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
                backtab = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
                window.items_list.event(shift_tab)
                window.items_list.event(backtab)
                self.assertEqual(tab_called, [])

                # Edge source double click jumps to 后继连接 tab and selects edge
                window.inspector_tabs.setCurrentIndex(0)
                window.stage_debugger.edge_source_activated.emit(n1["id"], edge["id"])
                self.assertIs(window.inspector_tabs.currentWidget(), window.edges_tab)
                self.assertEqual(window.current_edge()["id"], edge["id"])

                # Debug playtest inherits presentation (bg + bgm) and disables manual saves
                window.select_node(n2["id"])
                with patch.object(PlayerWindow, "show", lambda self: None):
                    window._playtest_with_overrides({var["id"]: True})
                pw = window.preview_window
                self.assertIsNotNone(pw)
                try:
                    self.assertEqual(pw.engine.presentation["background_asset_id"], bg_rec["id"])
                    self.assertEqual(pw.current_bgm_asset_id, bgm_rec["id"])
                    self.assertFalse(pw.allow_manual_save)
                    self.assertFalse(pw.save_button.isEnabled())
                    with patch("galgame_maker.player.save_game") as mock_save:
                        pw.save_slot(1)
                        mock_save.assert_not_called()
                finally:
                    pw.close()

                # Unload closes preview_window and clears caches cleanly
                window._unload_project()
                self.assertIsNone(window.preview_window)

                # Re-load project and verify overrides reset cleanly on set_project & clear when deselected
                window.set_project(root, project)
                window.refresh_story(n2["id"])
                window.stage_debugger.set_variable_override(var["id"], True)
                self.assertTrue(window.stage_debugger.variable_overrides())
                window.nodes_list.setCurrentRow(-1)
                self.assertIn("未选中剧情节点", window.stage_debugger.overview_text.toPlainText())

                root2 = Path(folder) / "pr5_proj2"
                project2 = create_project(root2, "第二个项目")
                window.set_project(root2, project2)
                self.assertEqual(window.stage_debugger.variable_overrides(), {})
                self.assertEqual(window.debug_var_overrides, {})
            finally:
                window.dirty = False
                window.close()


if __name__ == "__main__":
    unittest.main()
