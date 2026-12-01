import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QKeyEvent
from PySide6.QtWidgets import QApplication

from galgame_maker.maker import MakerWindow
from galgame_maker.player import PlayerSettingsDialog, PlayerWindow
from galgame_maker.player_settings import (
    DEFAULT_PLAYER_SETTINGS,
    load_player_settings,
    normalize_player_settings,
    save_player_settings,
)
from galgame_maker.project import create_project, import_asset, new_id
from galgame_maker.runtime_data import compile_game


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


if __name__ == "__main__":
    unittest.main()
