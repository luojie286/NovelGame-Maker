import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from galgame_maker.maker import MakerWindow
from galgame_maker.maker_assets import AssetPickerDialog, asset_references
from galgame_maker.project import create_project, import_asset, new_id


class AssetPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_filters_and_locates_references(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "中文 项目"
            project = create_project(root, "短篇")
            source = Path(folder) / "background.png"
            source.write_bytes(b"synthetic")
            asset = import_asset(root, project, source, "image", "夜景背景")
            node_id = new_id()
            project["nodes"] = [{
                "id": node_id, "name": "开场",
                "items": [{"id": new_id(), "type": "set_background", "asset_id": asset["id"]}],
            }]
            self.assertEqual(asset_references(project, asset["id"]), ["节点 开场 演出"])
            window = MakerWindow()
            window.set_project(root, project)
            window.asset_panel.query.setText("夜景")
            self.assertEqual(window.asset_panel.list.count(), 1)
            window.asset_panel.kind.setCurrentText("bgm")
            self.assertEqual(window.asset_panel.list.count(), 0)
            window.close()

    def test_music_picker_separates_categories_and_preserves_reclassified_asset(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "项目"
            project = create_project(root, "测试")
            source = Path(folder) / "music.mp3"
            source.write_bytes(b"synthetic audio")
            bgm = import_asset(root, project, source, "bgm", "背景曲")
            song = import_asset(root, project, source, "song", "有歌词的歌曲")
            window = MakerWindow()
            window.set_project(root, project)
            try:
                picker = AssetPickerDialog(project, root, "bgm", current_asset_id=bgm["id"])
                self.assertEqual(picker.listing.count(), 1)
                self.assertEqual(picker.current_choice(), bgm["id"])
                picker.category.setCurrentIndex(picker.category.findData("song"))
                self.assertEqual(picker.listing.count(), 1)
                self.assertEqual(picker.current_choice(), song["id"])
                picker.close()

                window.asset_panel.select_asset(bgm["id"], "bgm")
                with patch("galgame_maker.maker_assets.QInputDialog.getItem", return_value=("人声歌曲", True)):
                    window.asset_panel.edit_music_kind()
                self.assertEqual(bgm["kind"], "song")
                self.assertEqual(window.asset_panel.selected_asset()["id"], bgm["id"])
                self.assertEqual(window.asset_panel.list.count(), 2)
            finally:
                window.dirty = False
                window.close()

    def test_removing_credits_music_requires_removing_the_generated_video_first(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "项目"
            project = create_project(root, "制作人名单")
            music_path = Path(folder) / "music.wav"
            video_path = Path(folder) / "credits.mp4"
            music_path.write_bytes(b"synthetic audio")
            video_path.write_bytes(b"synthetic video")
            music = import_asset(root, project, music_path, "song", "片尾曲")
            video = import_asset(root, project, video_path, "video", "制作人报幕")
            records = project.setdefault("editor", {}).setdefault("generated_credits", {})
            records[video["id"]] = {"music_asset_id": music["id"]}
            records[new_id()] = {"music_asset_id": music["id"]}

            window = MakerWindow()
            window.set_project(root, project)
            try:
                with patch("galgame_maker.maker_assets.QMessageBox.warning") as warning:
                    window.asset_panel.select_asset(music["id"], "song")
                    window.asset_panel.remove_asset()
                    self.assertIn(music, project["assets"])
                    self.assertIn("制作人报幕", warning.call_args.args[2])

                    window.asset_panel.select_asset(video["id"], "video")
                    window.asset_panel.remove_asset()
                    self.assertNotIn(video, project["assets"])
                    self.assertNotIn(video["id"], records)

                    window.asset_panel.select_asset(music["id"], "song")
                    window.asset_panel.remove_asset()
                    self.assertNotIn(music, project["assets"])
                    warning.assert_called_once()
            finally:
                window.dirty = False
                window.close()

    def test_batch_import_and_category_picker_filters_by_kind(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "中文 项目"
            project = create_project(root, "批量导入")
            f1 = Path(folder) / "bg_room.png"
            f2 = Path(folder) / "char_hero.png"
            f3 = Path(folder) / "bgm_theme.mp3"
            f1.write_bytes(b"img1")
            f2.write_bytes(b"img2")
            f3.write_bytes(b"mp3")
            window = MakerWindow()
            window.set_project(root, project)
            with (
                patch(
                    "galgame_maker.maker_assets.QFileDialog.getOpenFileNames",
                    return_value=([str(f1), str(f2), str(f3)], ""),
                ),
                patch(
                    "galgame_maker.maker_assets.QInputDialog.getItem",
                    return_value=("自动识别", True),
                ),
                patch("galgame_maker.maker_assets.QMessageBox.information"),
            ):
                window.asset_panel.import_file()
            self.assertEqual(len(project["assets"]), 3)
            bg = next(a for a in project["assets"] if a["name"] == "bg_room")
            ch = next(a for a in project["assets"] if a["name"] == "char_hero")
            self.assertEqual(bg.get("tags"), ["背景"])
            self.assertEqual(ch.get("tags"), ["立绘"])

            # Image picker with default_tag="背景" only shows background image, never mp3
            picker = AssetPickerDialog(project, root, "image", default_tag="背景")
            self.assertEqual(picker.listing.count(), 1)
            self.assertEqual(picker.current_choice(), bg["id"])
            picker.close()
            # Audio asset enables built-in media preview controls
            for idx in range(window.asset_panel.list.count()):
                row = window.asset_panel.list.item(idx)
                if row.text().startswith("bgm_theme"):
                    window.asset_panel.list.setCurrentItem(row)
                    break
            self.assertFalse(window.asset_panel.media_controls.isHidden())
            window.dirty = False
            window.close()


if __name__ == "__main__":
    unittest.main()
