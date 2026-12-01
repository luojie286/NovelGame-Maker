import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QDialog

from galgame_maker.editing import ProjectEditor
from galgame_maker.maker import MakerWindow
from galgame_maker.project import create_project, import_asset
from galgame_maker.script_composer import (
    UndoHistory,
    apply_quick_script,
    parse_quick_script,
)


class ScriptComposerAndUndoTests(unittest.TestCase):
    def test_parse_and_apply_quick_script(self):
        project = {
            "start_node_id": None,
            "nodes": [],
            "edges": [],
            "variables": [],
            "assets": [],
            "characters": [],
        }
        editor = ProjectEditor(project)
        lin = editor.add_character("林晓")
        node = editor.add_node("天台")
        editor.add_item(node["id"], "narration", text="原首句")

        script = """
        # 注释会被忽略
        // 这也是注释

        ：黄昏的风轻轻吹过。
        林晓：今天能看到流星吗？
        苏晚晴: 一定可以的！
        旁白：两人并肩望向夜空。
        普通无冒号文本也作为旁白。
        """
        parsed = parse_quick_script(script, project["characters"])
        self.assertEqual(len(parsed), 5)
        self.assertEqual(parsed[0].kind, "narration")
        self.assertEqual(parsed[1].kind, "dialogue")
        self.assertEqual(parsed[1].character_id, lin["id"])
        self.assertEqual(parsed[2].kind, "dialogue")
        self.assertIsNone(parsed[2].character_id)
        self.assertEqual(parsed[2].speaker_name, "苏晚晴")
        self.assertEqual(parsed[3].kind, "narration")
        self.assertEqual(parsed[4].kind, "narration")

        items, new_chars = apply_quick_script(
            editor, node["id"], parsed, create_missing_characters=True, insert_at=1
        )
        self.assertEqual(len(items), 5)
        self.assertEqual([c["name"] for c in new_chars], ["苏晚晴"])
        self.assertEqual(node["items"][0]["text"], "原首句")
        self.assertEqual(node["items"][1]["text"], "黄昏的风轻轻吹过。")
        self.assertEqual(node["items"][2]["character_id"], lin["id"])
        self.assertEqual(node["items"][3]["character_id"], new_chars[0]["id"])
        editor.close()

    def test_undo_history_dedup_limit_and_branch_clear(self):
        history = UndoHistory(limit=3)
        history.reset({"title": "v0"})
        self.assertFalse(history.can_undo)
        self.assertFalse(history.record({"title": "v0"}))
        self.assertTrue(history.record({"title": "v1"}))
        self.assertTrue(history.record({"title": "v2"}))
        self.assertTrue(history.record({"title": "v3"}))
        self.assertTrue(history.record({"title": "v4"}))

        # Bounded to 3 undo steps: v3, v2, v1
        self.assertEqual(history.undo()["title"], "v3")
        self.assertEqual(history.undo()["title"], "v2")
        self.assertTrue(history.can_redo)
        self.assertEqual(history.redo()["title"], "v3")

        # Recording a new edit clears redo stack.
        self.assertTrue(history.record({"title": "v3_alt"}))
        self.assertFalse(history.can_redo)
        self.assertEqual(history.undo()["title"], "v3")


class StudioIntegrationUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_quick_composer_inline_inspector_and_undo_redo(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "工作室 测试"
            project = create_project(root, "星尘工作室")
            window = MakerWindow()
            window.set_project(root, project)
            try:
                char = window.editor.add_character("林晓")
                node = window.editor.add_node("序幕")
                window.mark_dirty()
                window.refresh_story(node["id"])

                # Quick composer appends narration directly with zero modals
                window.quick_composer.speaker_combo.setCurrentIndex(0)
                window.quick_composer.line_input.setText("微风吹过教室。")
                window.quick_composer._submit()
                self.assertEqual(len(node["items"]), 1)
                self.assertEqual(node["items"][0]["type"], "narration")
                self.assertEqual(window.embedded_preview.dialogue_text, "微风吹过教室。")
                self.assertEqual(window.live_preview.dialogue_text, "微风吹过教室。")

                # Switch speaker in quick composer and append dialogue
                idx = window.quick_composer.speaker_combo.findData(char["id"])
                window.quick_composer.speaker_combo.setCurrentIndex(idx)
                window.quick_composer.line_input.setText("早上好！")
                window.quick_composer._submit()
                self.assertEqual(len(node["items"]), 2)
                self.assertEqual(node["items"][1]["type"], "dialogue")
                self.assertEqual(node["items"][1]["character_id"], char["id"])
                self.assertEqual(window.embedded_preview.speaker, "林晓")

                # Inline ItemPropertyInspector edits text live & switches speaker to narration
                window.item_inspector.text_edit.setPlainText("早上好，新的一天！")
                self.assertEqual(node["items"][1]["text"], "早上好，新的一天！")
                self.assertEqual(window.live_preview.dialogue_text, "早上好，新的一天！")

                window.item_inspector.speaker_combo.setCurrentIndex(0)  # -> 旁白
                self.assertEqual(node["items"][1]["type"], "narration")
                self.assertNotIn("character_id", node["items"][1])

                # Undo reverts the speaker change; Redo reapplies it
                self.assertTrue(window.undo_history.can_undo)
                window.undo()
                self.assertEqual(window.project["nodes"][0]["items"][1]["type"], "dialogue")
                window.redo()
                self.assertEqual(window.project["nodes"][0]["items"][1]["type"], "narration")
            finally:
                window.dirty = False
                window.close()

    def test_wysiwyg_stage_drag_and_wheel_updates_sprite_placement(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "舞台 交互"
            project = create_project(root, "立绘拖拽测试")
            sp_file = Path(folder) / "hero.png"
            sp_file.write_bytes(b"synthetic-sprite")
            sp_rec = import_asset(root, project, sp_file, "image", "主角立绘")

            window = MakerWindow()
            window.set_project(root, project)
            try:
                node = window.editor.add_node("教室")
                sprite_item = window.editor.add_item(
                    node["id"],
                    "show_sprite",
                    asset_id=sp_rec["id"],
                    slot="center",
                    placement={"x": 960, "y": 1040, "scale_pct": 100, "z": 2},
                )
                window.mark_dirty()
                window.refresh_story(node["id"])

                stage = window.embedded_preview
                stage.resize(960, 540)  # Exact 0.5x scale of 1920x1080
                stage._recompute_sprite_rects()

                # Center of sprite at (960, 650) stage coords -> (480, 325) widget coords
                start_pt = QPointF(480.0, 325.0)
                end_pt = QPointF(530.0, 305.0)  # +100 X, -40 Y in stage coords

                press = QMouseEvent(
                    QEvent.Type.MouseButtonPress,
                    start_pt,
                    start_pt,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                )
                move = QMouseEvent(
                    QEvent.Type.MouseMove,
                    end_pt,
                    end_pt,
                    Qt.MouseButton.NoButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                )
                release = QMouseEvent(
                    QEvent.Type.MouseButtonRelease,
                    end_pt,
                    end_pt,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier,
                )
                stage.mousePressEvent(press)
                self.assertEqual(stage.selected_slot, "center")
                stage.mouseMoveEvent(move)
                stage.mouseReleaseEvent(release)

                self.assertEqual(sprite_item["placement"]["x"], 1060)
                self.assertEqual(sprite_item["placement"]["y"], 1000)
                self.assertEqual(window.item_inspector.x_spin.value(), 1060)
                self.assertEqual(window.item_inspector.y_spin.value(), 1000)

                # Wheel up scales sprite +5%
                wheel = QWheelEvent(
                    end_pt,
                    end_pt,
                    QPoint(0, 0),
                    QPoint(0, 120),
                    Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier,
                    Qt.ScrollPhase.NoScrollPhase,
                    False,
                )
                stage.wheelEvent(wheel)
                self.assertEqual(sprite_item["placement"]["scale_pct"], 105)
                self.assertEqual(window.item_inspector.scale_spin.value(), 105)
            finally:
                window.dirty = False
                window.close()

    def test_preview_from_current_node_and_quick_search_and_batch_dialog(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "快捷 测试"
            project = create_project(root, "快捷试玩")
            window = MakerWindow()
            window.set_project(root, project)
            try:
                n1 = window.editor.add_node("开场")
                n2 = window.editor.add_node("第二章")
                window.editor.add_item(n1["id"], "narration", text="第一章内容")
                window.editor.add_item(n2["id"], "narration", text="第二章内容")
                n2["ending"] = {"credits_video_asset_id": None}
                window.editor.add_edge(n1["id"], n2["id"], None)
                window.mark_dirty()
                window.refresh_story(n2["id"])

                # Shift+F5 starts playtest directly at selected non-start node n2
                window.preview_from_current_node()
                self.assertIsNotNone(window.preview_window)
                self.assertEqual(window.preview_window.engine.node_id, n2["id"])
                window.preview_window.close()

                # Ctrl+F switches to TextPanel search bar
                window.focus_quick_search()
                self.assertIs(window.tabs.currentWidget(), window.text_panel)

                # Toggle embedded preview visibility
                window.toggle_embedded_btn.setChecked(False)
                self.assertFalse(window.embedded_stage_box.isVisible())
                window.toggle_embedded_btn.setChecked(True)
                self.assertFalse(window.embedded_stage_box.isHidden())

                # BatchScriptDialog integration
                from galgame_maker.maker_inspector import BatchScriptDialog

                def _fake_exec(dlg):
                    dlg.editor.setPlainText("新角色：你好！\n：旁白补充。")
                    return QDialog.DialogCode.Accepted

                with patch.object(BatchScriptDialog, "exec", _fake_exec):
                    window.open_batch_script_dialog()
                self.assertEqual(len(n2["items"]), 3)
                self.assertEqual([c["name"] for c in project["characters"]], ["新角色"])
            finally:
                window.dirty = False
                window.close()


if __name__ == "__main__":
    unittest.main()
