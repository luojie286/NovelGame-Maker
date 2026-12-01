import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMimeData, QPoint, Qt
from PySide6.QtGui import QColor, QDropEvent, QImage, QKeyEvent
from PySide6.QtWidgets import QApplication

from galgame_maker.maker import MakerWindow
from galgame_maker.player import PlayerSettingsDialog, PlayerWindow
from galgame_maker.player_settings import (
    DEFAULT_PLAYER_SETTINGS,
    load_player_settings,
    normalize_player_settings,
    player_settings_path,
    save_player_settings,
)
from galgame_maker.project import create_project, import_asset, new_id
from galgame_maker.runtime_data import compile_game
from galgame_maker.saves import save_path


def _make_png(path: Path, color: str) -> None:
    img = QImage(32, 32, QImage.Format.Format_ARGB32)
    img.fill(QColor(color))
    assert img.save(str(path))


class PlayerSettingsHideUIAndWorkbenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_game(self, root: Path) -> tuple[dict, str]:
        project = create_project(root, "播放器设置测试")
        char_id = new_id()
        project["characters"] = [
            {"id": char_id, "name": "林晓", "description": "", "reference_art_id": None}
        ]
        src = root.parent / f"src_{new_id()[:8]}"
        src.mkdir(parents=True, exist_ok=True)
        used_img = src / "used.png"
        unused_img = src / "unused.png"
        _make_png(used_img, "#264653")
        _make_png(unused_img, "#E76F51")
        a_used = import_asset(root, project, used_img, "image", "夜晚天台")
        a_unused = import_asset(root, project, unused_img, "image", "草稿线稿")

        n1 = new_id()
        n2 = new_id()
        c1 = new_id()
        project["start_node_id"] = n1
        project["nodes"] = [
            {
                "id": n1,
                "name": "开场",
                "items": [
                    {"id": new_id(), "type": "set_background", "asset_id": a_used["id"]},
                    {"id": new_id(), "type": "narration", "text": "第一句旁白"},
                    {"id": new_id(), "type": "dialogue", "character_id": char_id, "text": "第二句对白"},
                ],
                "choices": [{"id": c1, "text": "前往下一节点"}],
                "ending": None,
            },
            {
                "id": n2,
                "name": "终章",
                "items": [{"id": new_id(), "type": "narration", "text": "完结"}],
                "choices": [],
                "ending": {"credits_video_asset_id": None},
            },
        ]
        project["edges"] = [
            {
                "id": new_id(),
                "from_node_id": n1,
                "to_node_id": n2,
                "condition": {"kind": "choice", "op": "eq", "choice_id": c1},
                "effects": [],
            }
        ]
        return project, a_unused["id"]

    def test_player_settings_roundtrip_clamping_and_dialog_live_apply(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            appdata = base / "appdata"
            root = base / "工程"
            project, _ = self._make_game(root)
            game = compile_game(project, root)

            clamped = normalize_player_settings({
                "bgm_volume_pct": 150,
                "sfx_volume_pct": -20,
                "voice_volume_pct": 75,
                "text_speed_ms": 5,
                "auto_delay_ms": 99999,
            })
            self.assertEqual(clamped["bgm_volume_pct"], 100)
            self.assertEqual(clamped["sfx_volume_pct"], 0)
            self.assertEqual(clamped["voice_volume_pct"], 75)
            self.assertEqual(clamped["text_speed_ms"], 10)
            self.assertEqual(clamped["auto_delay_ms"], 4000)

            save_player_settings(
                game["game_id"],
                {"bgm_volume_pct": 45, "sfx_volume_pct": 80, "voice_volume_pct": 60, "text_speed_ms": 15, "auto_delay_ms": 2000},
                appdata,
            )
            reloaded = load_player_settings(game["game_id"], appdata)
            self.assertEqual(reloaded["bgm_volume_pct"], 45)
            self.assertEqual(reloaded["text_speed_ms"], 15)

            player = PlayerWindow(game, root, auto_start=True, autosave=False, local_appdata=appdata)
            try:
                self.assertEqual(player.player_settings["bgm_volume_pct"], 45)
                self.assertEqual(player.timer.interval(), 15)
                dlg = PlayerSettingsDialog(player.player_settings, parent=player)
                dlg.settings_changed.connect(lambda s: player.apply_player_settings(s, persist=True))
                dlg.bgm_slider.setValue(30)
                dlg.speed_slider.setValue(22)
                self.assertEqual(player.player_settings["bgm_volume_pct"], 30)
                self.assertEqual(player.timer.interval(), 22)
                dlg.reset_defaults()
                self.assertEqual(player.player_settings, DEFAULT_PLAYER_SETTINGS)
                dlg.close()
                dlg.deleteLater()
            finally:
                player.close()
                player.deleteLater()
                self.app.processEvents()

    def test_player_hide_ui_blocks_advance_and_restores_cleanly(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            root = base / "工程"
            project, _ = self._make_game(root)
            game = compile_game(project, root)

            player = PlayerWindow(game, root, auto_start=True, autosave=False)
            player.show()
            try:
                self.assertFalse(player.ui_hidden)
                self.assertFalse(player.dialogue_panel.isHidden())

                # Key H toggles hide UI mode
                h_press = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_H, Qt.KeyboardModifier.NoModifier)
                player.keyPressEvent(h_press)
                self.assertTrue(player.ui_hidden)
                self.assertTrue(player.dialogue_panel.isHidden())

                # Advancing while UI is hidden restores UI without skipping dialogue text!
                prev_index = player.engine.item_index
                player.advance()
                self.assertFalse(player.ui_hidden)
                self.assertFalse(player.dialogue_panel.isHidden())
                self.assertEqual(player.engine.item_index, prev_index)

                # Hide via button and advance cleanly once restored
                player.toggle_ui_hidden()
                self.assertTrue(player.ui_hidden)
                esc_press = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
                player.keyPressEvent(esc_press)
                self.assertFalse(player.ui_hidden)

                player.advance()  # reveal full first line
                player.advance()  # advance to second line
                self.assertEqual(player.engine.item_index, 2)

                # Hide UI on choice screen hides both dialogue_panel & choice_area, then restores both
                player.advance()  # reveal full second line
                player.advance()  # move to waiting_choice
                self.assertEqual(player.engine.phase, "waiting_choice")
                self.assertTrue(player.choice_area.isVisible())
                player.set_ui_hidden(True)
                self.assertTrue(player.choice_area.isHidden())
                player.advance()
                self.assertFalse(player.ui_hidden)
                self.assertTrue(player.choice_area.isVisible())
            finally:
                player.close()
                player.deleteLater()
                self.app.processEvents()

    def test_script_block_reorder_duplicate_and_collapsible_panes(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg = base / "studio.json"
            root = base / "工程"
            project, _ = self._make_game(root)

            window = MakerWindow(config_path=cfg)
            try:
                window.set_project(root, project)
                node = project["nodes"][0]
                window.select_node(node["id"])
                ids = [it["id"] for it in node["items"]]
                self.assertEqual(len(ids), 3)

                # Reorder items (swap item 1 & 2) + verify Undo
                reordered = [ids[0], ids[2], ids[1]]
                window._on_items_reordered(reordered)
                self.assertEqual([it["id"] for it in node["items"]], reordered)
                self.assertTrue(window.undo_history.can_undo)
                window.undo()
                self.assertEqual([it["id"] for it in window.current_node()["items"]], ids)

                # Duplicate selected block (row 1) -> fresh ID inserted right after + Undo
                window.items_list.setCurrentRow(1)
                orig_text = window.current_node()["items"][1]["text"]
                orig_id = window.current_node()["items"][1]["id"]
                window.duplicate_item()
                items_after = window.current_node()["items"]
                self.assertEqual(len(items_after), 4)
                self.assertEqual(items_after[2]["text"], orig_text)
                self.assertNotEqual(items_after[2]["id"], orig_id)
                window.undo()
                self.assertEqual(len(window.current_node()["items"]), 3)

                # Collapsible outline & inspector panes
                window.show()
                self.assertTrue(window.outline_col.isVisible())
                self.assertTrue(window.inspector_col.isVisible())
                window.toggle_outline_btn.setChecked(False)
                self.assertFalse(window.outline_col.isVisible())
                window.toggle_inspector_btn.setChecked(False)
                self.assertFalse(window.inspector_col.isVisible())
                window.toggle_outline_btn.setChecked(True)
                window.toggle_inspector_btn.setChecked(True)
                self.assertTrue(window.outline_col.isVisible())
                self.assertTrue(window.inspector_col.isVisible())
            finally:
                window.dirty = False
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def test_asset_panel_unused_filter_and_virtual_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg = base / "studio.json"
            root = base / "工程"
            project, unused_id = self._make_game(root)

            window = MakerWindow(config_path=cfg)
            try:
                window.set_project(root, project)
                panel = window.asset_panel
                self.assertEqual(panel.list.count(), 2)

                # Toggle unused-only filter checkbox
                panel.unused_only_check.setChecked(True)
                self.assertEqual(panel.list.count(), 1)
                self.assertEqual(panel.list.item(0).data(Qt.ItemDataRole.UserRole), unused_id)

                panel.unused_only_check.setChecked(False)
                self.assertEqual(panel.list.count(), 2)

                # Select virtual "未使用素材" top-level folder
                unused_tree_item = panel.folder_tree.topLevelItem(1)
                self.assertEqual(unused_tree_item.data(0, Qt.ItemDataRole.UserRole), ("__unused__", None))
                panel.folder_tree.setCurrentItem(unused_tree_item)
                self.assertEqual(panel.list.count(), 1)
                self.assertEqual(panel.list.item(0).data(Qt.ItemDataRole.UserRole), unused_id)
            finally:
                window.dirty = False
                window.close()
                window.deleteLater()
                self.app.processEvents()


class PR8ReviewRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_sample_project(self, root: Path, *, width: int = 1920, height: int = 1080) -> tuple[dict, str, str]:
        project = create_project(root, "PR8回归测试")
        project.setdefault("settings", {}).update({"canvas_width": width, "canvas_height": height})
        char_id = new_id()
        project["characters"] = [
            {"id": char_id, "name": "林晓", "description": "", "reference_art_id": None}
        ]
        src = root.parent / f"src_{new_id()[:8]}"
        src.mkdir(parents=True, exist_ok=True)
        used_img = src / "used.png"
        unused_img = src / "unused.png"
        _make_png(used_img, "#264653")
        _make_png(unused_img, "#E76F51")
        a_used = import_asset(root, project, used_img, "image", "走廊背景")
        a_unused = import_asset(root, project, unused_img, "image", "备用背景")
        n1 = new_id()
        project["start_node_id"] = n1
        project["nodes"] = [
            {
                "id": n1,
                "name": "开场",
                "items": [
                    {"id": new_id(), "type": "set_background", "asset_id": a_used["id"]},
                    {"id": new_id(), "type": "narration", "text": "第一句"},
                    {"id": new_id(), "type": "dialogue", "character_id": char_id, "text": "第二句"},
                ],
                "choices": [],
                "ending": {"credits_video_asset_id": None},
            }
        ]
        project["edges"] = []
        return project, a_used["id"], a_unused["id"]

    def test_game_id_validation_and_local_appdata_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for bad in ("", ".", "..", "../escape", "..\\escape", "a/b", "a\\b", "c:drive", "bad id"):
                with self.assertRaises(ValueError, msg=bad):
                    player_settings_path(bad, root)
                with self.assertRaises(ValueError, msg=bad):
                    save_path({"game_id": bad}, 1, root)

            env_without_local = {k: v for k, v in os.environ.items() if k.upper() != "LOCALAPPDATA"}
            with patch.dict(os.environ, env_without_local, clear=True):
                settings_p = player_settings_path("valid-game_1.0")
                save_p = save_path({"game_id": "valid-game_1.0"}, 1)
                expected_base = Path.home() / ".local" / "share" / "GalGameMaker"
                self.assertEqual(settings_p, expected_base / "Settings" / "valid-game_1.0.json")
                self.assertEqual(save_p, expected_base / "Saves" / "valid-game_1.0" / "1.json")

            with patch.dict(os.environ, {}, clear=True):
                fallback_settings = player_settings_path("valid-game_1.0")
                self.assertEqual(fallback_settings.name, "valid-game_1.0.json")

    def test_slider_persist_deferred_until_release_and_esc_exits_fullscreen(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            appdata = base / "appdata"
            root = base / "工程"
            project, _, _ = self._make_sample_project(root)
            game = compile_game(project, root)

            player = PlayerWindow(game, root, auto_start=True, autosave=False, local_appdata=appdata)
            player.show()
            try:
                with patch("galgame_maker.player.save_player_settings") as mock_save:
                    dlg = PlayerSettingsDialog(player.player_settings, parent=player)
                    dlg.settings_changed.connect(lambda s: player.apply_player_settings(s, persist=False))
                    dlg.settings_committed.connect(lambda s: player.apply_player_settings(s, persist=True))

                    dlg.bgm_slider.setSliderDown(True)
                    dlg.bgm_slider.setValue(25)
                    self.assertEqual(player.player_settings["bgm_volume_pct"], 25)
                    self.assertEqual(mock_save.call_count, 0)

                    dlg.bgm_slider.setSliderDown(False)
                    dlg.bgm_slider.sliderReleased.emit()
                    self.assertEqual(mock_save.call_count, 1)
                    self.assertEqual(mock_save.call_args.args[1]["bgm_volume_pct"], 25)

                    dlg.speed_slider.setValue(35)
                    self.assertEqual(mock_save.call_count, 1)
                    dlg.close()
                    self.assertEqual(mock_save.call_count, 2)
                    self.assertEqual(mock_save.call_args.args[1]["text_speed_ms"], 35)
                    dlg.deleteLater()

                # Failing write during apply_player_settings reports to status bar instead of raising
                with patch("galgame_maker.player.save_player_settings", side_effect=OSError("read-only")):
                    player.apply_player_settings({**player.player_settings, "bgm_volume_pct": 40}, persist=True)
                self.assertIn("保存设置失败", player.statusBar().currentMessage())

                # Esc exits fullscreen when UI is visible
                player.showFullScreen()
                self.app.processEvents()
                self.assertTrue(player.isFullScreen())
                esc_press = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
                player.keyPressEvent(esc_press)
                self.app.processEvents()
                self.assertFalse(player.isFullScreen())
            finally:
                player.close()
                player.deleteLater()
                self.app.processEvents()

    def test_portrait_player_includes_hide_ui_and_settings_buttons(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            root = base / "工程_竖屏"
            project, _, _ = self._make_sample_project(root, width=720, height=1280)
            game = compile_game(project, root)
            player = PlayerWindow(game, root, auto_start=True, autosave=False)
            player.show()
            try:
                self.assertTrue(player.hide_ui_button.isVisibleTo(player.dialogue_panel))
                self.assertTrue(player.settings_button.isVisibleTo(player.dialogue_panel))
                self.assertEqual(player.stage.canvas_dimensions(), (720, 1280))
            finally:
                player.close()
                player.deleteLater()
                self.app.processEvents()

    def test_ctrl_d_scope_qt_dnd_reorder_and_invalid_id_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg = base / "studio.json"
            root = base / "工程"
            project, _, _ = self._make_sample_project(root)

            window = MakerWindow(config_path=cfg)
            window.show()
            try:
                window.set_project(root, project)
                node = project["nodes"][0]
                window.select_node(node["id"])
                orig_ids = [it["id"] for it in node["items"]]

                # Ctrl+D ignored while text input has focus
                window.quick_composer.line_input.setFocus()
                self.app.processEvents()
                window.items_list.setCurrentRow(1)
                window._on_duplicate_shortcut()
                self.assertEqual(len(node["items"]), 3)

                # Ctrl+D ignored on non-story tab
                window.tabs.setCurrentWidget(window.asset_panel)
                window.asset_panel.list.setFocus()
                self.app.processEvents()
                window._on_duplicate_shortcut()
                self.assertEqual(len(node["items"]), 3)

                # Ctrl+D works on story_tab when items_list has focus
                window.tabs.setCurrentWidget(window.story_tab)
                window.items_list.setFocus()
                self.app.processEvents()
                window._on_duplicate_shortcut()
                self.assertEqual(len(node["items"]), 4)
                window.undo()
                self.assertEqual([it["id"] for it in window.current_node()["items"]], orig_ids)

                # Qt row-move + ScriptBlockListWidget.dropEvent reorders model items
                moved = window.items_list.takeItem(2)
                window.items_list.insertItem(1, moved)
                drop = QDropEvent(
                    QPoint(5, 5),
                    Qt.DropAction.MoveAction,
                    QMimeData(),
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                )
                window.items_list.dropEvent(drop)
                self.assertEqual(
                    [it["id"] for it in window.current_node()["items"]],
                    [orig_ids[0], orig_ids[2], orig_ids[1]],
                )

                # Corrupted ordered_ids forces list rebuild back to current model
                window.items_list.item(0).setData(Qt.ItemDataRole.UserRole, "corrupted-id")
                window._on_items_reordered(["corrupted-id"])
                self.assertEqual(
                    window.items_list.item(0).data(Qt.ItemDataRole.UserRole),
                    window.current_node()["items"][0]["id"],
                )
            finally:
                window.dirty = False
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def test_select_asset_clears_unused_filters_and_syncs_tree(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg = base / "studio.json"
            root = base / "工程"
            project, used_id, unused_id = self._make_sample_project(root)

            window = MakerWindow(config_path=cfg)
            try:
                window.set_project(root, project)
                panel = window.asset_panel

                unused_tree_item = panel.folder_tree.topLevelItem(1)
                panel.folder_tree.setCurrentItem(unused_tree_item)
                panel.unused_only_check.setChecked(True)
                self.assertTrue(panel._unused_folder_active)
                self.assertEqual(panel.list.count(), 1)
                self.assertEqual(panel.list.item(0).data(Qt.ItemDataRole.UserRole), unused_id)

                panel.select_asset(used_id, "image")
                self.assertFalse(panel._unused_folder_active)
                self.assertFalse(panel.unused_only_check.isChecked())
                self.assertEqual(
                    panel.folder_tree.currentItem().data(0, Qt.ItemDataRole.UserRole),
                    ("全部", None),
                )
                self.assertEqual(panel.list.count(), 2)
                self.assertEqual(panel.selected_asset()["id"], used_id)
            finally:
                window.dirty = False
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
