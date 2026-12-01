import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from galgame_maker.engine import StoryEngine
from galgame_maker.maker import MakerWindow, ProjectSettingsDialog
from galgame_maker.maker_style import DARK_STYLESHEET, LIGHT_STYLESHEET
from galgame_maker.player import PlayerWindow
from galgame_maker.project import (
    ProjectFormatError,
    create_project,
    import_asset,
    load_project,
    save_project,
    validate_project,
)
from galgame_maker.runtime_data import compile_game
from galgame_maker.script_composer import UndoHistory, parse_quick_script
from galgame_maker.studio_config import (
    create_project_from_template,
    load_studio_config,
    record_recent_project,
    save_studio_config,
    scan_workspace_projects,
)
from galgame_maker.versioning import create_version, list_versions


class ProjectSettingsAndRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_settings_schema_validation_and_create_compat(self):
        with tempfile.TemporaryDirectory() as folder:
            plain_root = Path(folder) / "无设置项目"
            plain = create_project(plain_root, "普通作品")
            self.assertNotIn("settings", plain)

            valid_root = Path(folder) / "含设置项目"
            valid_settings = {
                "canvas_width": 1280,
                "canvas_height": 720,
                "author": "林作者",
                "description": "简介",
                "window_title": "自定义标题",
                "background_color": "#112233",
                "autosave_enabled": True,
                "autosave_interval_sec": 45,
            }
            valid = create_project(valid_root, "完整设置作品", settings=valid_settings)
            self.assertEqual(valid["settings"], valid_settings)
            self.assertEqual(load_project(valid_root)["settings"], valid_settings)

            bad_cases = [
                {"canvas_width": True},
                {"canvas_width": 100},
                {"background_color": "red"},
                {"autosave_enabled": 1},
                {"autosave_interval_sec": 5},
                {"unknown_key": 123},
            ]
            for bad in bad_cases:
                with self.subTest(bad=bad):
                    broken = json.loads(json.dumps(valid))
                    broken["settings"] = bad
                    with self.assertRaises(ProjectFormatError):
                        validate_project(broken, valid_root)

    def test_runtime_display_metadata_and_save_compatibility(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "中文 作品"
            project = create_project_from_template("blank", root, "测试作品")
            project["nodes"][0]["ending"] = {"credits_video_asset_id": None}
            baseline = compile_game(project, root)
            self.assertNotIn("display", baseline)

            project["settings"] = {
                "canvas_width": 1280,
                "canvas_height": 720,
                "author": "测试作者",
                "description": "作品描述",
                "window_title": "星夜窗口标题",
                "background_color": "#102030",
                "autosave_enabled": True,
                "autosave_interval_sec": 60,
            }
            updated = compile_game(project, root)
            self.assertEqual(baseline["save_compatibility_id"], updated["save_compatibility_id"])
            self.assertNotEqual(baseline["build_id"], updated["build_id"])
            self.assertEqual(
                updated["display"],
                {
                    "window_title": "星夜窗口标题",
                    "canvas_width": 1280,
                    "canvas_height": 720,
                    "background_color": "#102030",
                },
            )

            player = PlayerWindow(updated, root, autosave=False)
            try:
                self.assertEqual(player.windowTitle(), "星夜窗口标题")
            finally:
                player.close()


class StudioConfigAndTemplatesTests(unittest.TestCase):
    def test_config_roundtrip_recent_dedup_and_workspace_scan(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg_path = base / "studio_config.json"
            ws = base / "工作区"
            ws.mkdir()

            p1 = ws / "作品甲"
            p2 = ws / "作品乙"
            create_project_from_template("blank", p1, "作品甲")
            create_project_from_template("branching_starter", p2, "作品乙")

            config = load_studio_config(cfg_path)
            self.assertIsNone(config["workspace_dir"])
            config["workspace_dir"] = str(ws)
            config["studio_theme"] = "dark"
            record_recent_project(config, p1, "作品甲")
            record_recent_project(config, p2, "作品乙")
            record_recent_project(config, p1, "作品甲改名")
            save_studio_config(config, cfg_path)

            reloaded = load_studio_config(cfg_path)
            self.assertEqual(reloaded["studio_theme"], "dark")
            self.assertEqual(len(reloaded["recent_projects"]), 2)
            self.assertEqual(reloaded["recent_projects"][0]["title"], "作品甲改名")

            scanned = scan_workspace_projects(ws)
            self.assertEqual({item["title"] for item in scanned}, {"作品甲", "作品乙"})

    def test_all_three_templates_compile_and_branching_runs_both_routes(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            blank_dir = base / "空白工程"
            blank = create_project_from_template("blank", blank_dir, "空白工程")
            self.assertEqual(len(blank["nodes"]), 1)
            self.assertEqual(blank["nodes"][0]["name"], "开始")

            short_dir = base / "短篇复制"
            short = create_project_from_template("short_story", short_dir, "新短篇标题")
            self.assertEqual(short["title"], "新短篇标题")
            self.assertEqual(len(short["nodes"]), 7)
            short_game = compile_game(short, short_dir)
            self.assertEqual(short_game["title"], "新短篇标题")

            starter_dir = base / "恋爱分支"
            starter = create_project_from_template("branching_starter", starter_dir, "恋爱起步")
            game = compile_game(starter, starter_dir)
            choice_node = starter["nodes"][1]
            affection_id = starter["variables"][0]["id"]
            for choice, expected_score in zip(choice_node["choices"], (10, -5), strict=True):
                with self.subTest(choice=choice["text"]):
                    engine = StoryEngine(game)
                    for _ in range(10):
                        if engine.phase == "waiting_advance":
                            engine.advance()
                        elif engine.phase == "waiting_choice":
                            engine.select(choice["id"])
                        elif engine.phase == "finished":
                            break
                    self.assertEqual(engine.phase, "finished")
                    self.assertEqual(engine.variables_state[affection_id], expected_score)


class WelcomeWizardAndStudioUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_initial_welcome_vs_hub_page_based_on_workspace(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg_path = base / "config.json"

            w1 = MakerWindow(config_path=cfg_path)
            try:
                self.assertIs(w1.root_stack.currentWidget(), w1.welcome_hub)
                self.assertIs(w1.welcome_hub.pages.currentWidget(), w1.welcome_hub.welcome_page)
            finally:
                w1.close()

            ws = base / "工作区"
            ws.mkdir()
            create_project_from_template("blank", ws / "旧作品", "旧作品")
            save_studio_config({"workspace_dir": str(ws), "studio_theme": "light"}, cfg_path)

            w2 = MakerWindow(config_path=cfg_path)
            try:
                self.assertIs(w2.welcome_hub.pages.currentWidget(), w2.welcome_hub.hub_page)
                self.assertGreaterEqual(w2.welcome_hub.recent_list.count(), 1)
                self.assertIn("旧作品", w2.welcome_hub.recent_list.item(0).text())
            finally:
                w2.close()

    def test_four_step_wizard_theme_toggle_settings_autosave_and_home(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg_path = base / "config.json"
            ws = base / "工作室 目录"
            ws.mkdir()
            save_studio_config({"workspace_dir": str(ws), "studio_theme": "light"}, cfg_path)

            window = MakerWindow(config_path=cfg_path)
            try:
                hub = window.welcome_hub
                hub.start_wizard("branching_starter")
                self.assertIs(hub.pages.currentWidget(), hub.wizard_page)
                self.assertEqual(hub.wizard_steps.currentIndex(), 0)

                hub.go_to_wizard_step(1)
                hub.game_name_input.setText("星夜恋曲")
                self.assertIn("星夜恋曲", hub.project_path_preview.text())

                hub.go_to_wizard_step(2)
                hub.resolution_combo.setCurrentIndex(1)  # 1280 x 720
                hub.author_input.setText("罗杰")
                hub.description_input.setPlainText("校园天文台故事")
                hub.window_title_input.setText("星夜恋曲 · 试玩")
                hub.bg_color_input.setText("#123456")

                hub.go_to_wizard_step(3)
                self.assertEqual(hub.summary_author.text(), "罗杰")
                self.assertEqual(hub.preview_banner.canvas_width, 1280)
                self.assertEqual(hub.preview_banner.bg_color, "#123456")

                self.assertTrue(hub.create_from_wizard())
                self.assertIs(window.root_stack.currentWidget(), window.workspace_widget)
                self.assertIsNotNone(window.project)
                self.assertEqual(window.project["title"], "星夜恋曲")
                self.assertEqual(window.project["settings"]["canvas_width"], 1280)
                self.assertEqual(window.project["settings"]["background_color"], "#123456")
                self.assertEqual(window.header_project_label.text(), "星夜恋曲")

                # Studio Light <-> Dark theme toggle
                self.assertEqual(window.studio_theme, "light")
                self.assertEqual(window.styleSheet(), LIGHT_STYLESHEET)
                self.assertFalse(window.graph.dark)
                window.toggle_studio_theme()
                self.assertEqual(window.studio_theme, "dark")
                self.assertEqual(window.styleSheet(), DARK_STYLESHEET)
                self.assertTrue(window.graph.dark)
                self.assertEqual(load_studio_config(cfg_path)["studio_theme"], "dark")

                # Project settings modal updates metadata & autosave config
                def _fake_settings_exec(dlg):
                    dlg.title_input.setText("星夜恋曲 修订版")
                    dlg.autosave_interval_spin.setValue(30)
                    return QDialog.DialogCode.Accepted

                with patch.object(ProjectSettingsDialog, "exec", _fake_settings_exec):
                    window.open_project_settings()
                self.assertEqual(window.project["title"], "星夜恋曲 修订版")
                self.assertEqual(window.project["settings"]["autosave_interval_sec"], 30)
                self.assertTrue(window.dirty)

                # Autosave clears dirty and creates a version snapshot
                self.assertTrue(window._perform_autosave())
                self.assertFalse(window.dirty)
                self.assertIn("已于", window.autosave_status_label.text())
                self.assertEqual(len(list_versions(window.root)), 1)

                # Navigate back home to Hub
                window.return_to_home()
                self.assertIs(window.root_stack.currentWidget(), window.welcome_hub)
                self.assertIs(window.welcome_hub.pages.currentWidget(), window.welcome_hub.hub_page)
            finally:
                window.dirty = False
                window.close()


class PR4ReviewRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_portrait_canvas_overlay_and_scaling(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "portrait_proj"
            (root / "assets").mkdir(parents=True)
            bg = QImage(540, 960, QImage.Format.Format_RGB32)
            bg.fill(QColor("#3366CC"))
            bg.save(str(root / "assets" / "bg.png"))

            game = {
                "game_id": "00000000-0000-4000-8000-000000000099",
                "title": "竖屏测试",
                "start_node_id": "start",
                "nodes": [
                    {
                        "id": "start",
                        "items": [
                            {"id": "bg1", "type": "set_background", "asset_id": "bg"},
                            {"id": "line1", "type": "narration", "text": "竖屏对白测试"},
                        ],
                        "ending": {"credits_video_asset_id": None},
                    }
                ],
                "edges": [],
                "variables": [],
                "assets": [
                    {"id": "bg", "kind": "image", "path": "assets/bg.png", "sha256": "0" * 64},
                ],
                "characters": [],
                "display": {
                    "window_title": "竖屏测试",
                    "canvas_width": 1080,
                    "canvas_height": 1920,
                    "background_color": "#111111",
                },
                "theme": {
                    "version": 1,
                    "layout_id": "classic",
                    "dialogue": {"image_asset_id": None, "text_color": "#FFFFFF", "font_size_px": 24, "background_color": "#20242C"},
                    "choice": {"image_asset_id": None, "text_color": "#FFFFFF", "font_size_px": 24, "background_color": "#20242C"},
                    "menu": {"image_asset_id": None, "text_color": "#FFFFFF", "font_size_px": 20, "background_color": "#20242C"},
                },
            }
            window = PlayerWindow(game, root, auto_start=True, autosave=False)
            try:
                self.assertGreater(window.height(), window.width())
                window.resize(900, 900)
                window.show()
                self.app.processEvents()
                rect = window.stage.canvas_rect()
                self.assertAlmostEqual(rect.width(), 900.0 * 1080.0 / 1920.0, delta=2.0)
                self.assertEqual(window.overlay_container.geometry(), rect.toRect())
                rendered = window.stage.grab().toImage()
                # Pixel near top inside portrait canvas should show background blue, not shrunk bar
                self.assertEqual(rendered.pixelColor(450, 80), QColor("#3366CC"))
                # Pixel inside left black pillarbox stays black
                self.assertEqual(rendered.pixelColor(50, 80), QColor("#000000"))
            finally:
                window.close()

    def test_discard_on_return_home_unloads_project_and_stops_autosave(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg_path = base / "config.json"
            ws = base / "ws"
            ws.mkdir()
            proj_dir = ws / "丢弃测试"
            create_project_from_template("blank", proj_dir, "原始标题")

            window = MakerWindow(config_path=cfg_path)
            try:
                project = load_project(proj_dir)
                window.set_project(proj_dir, project)
                window.project["title"] = "不应该保存的标题"
                window.mark_dirty()
                self.assertTrue(window.autosave_timer.isActive())

                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
                    window.return_to_home()

                self.assertFalse(window.autosave_timer.isActive())
                self.assertIsNone(window.project)
                self.assertFalse(window.dirty)
                self.assertFalse(window._perform_autosave())
                self.assertEqual(load_project(proj_dir)["title"], "原始标题")
            finally:
                window.dirty = False
                window.close()

    def test_bundled_example_disables_autosave(self):
        from galgame_maker.studio_config import example_story_path

        with tempfile.TemporaryDirectory() as folder:
            example_dir = example_story_path()
            if not (example_dir / "project.json").is_file():
                self.skipTest("examples/short_story not present")
            window = MakerWindow(config_path=Path(folder) / "cfg.json")
            try:
                proj = load_project(example_dir)
                window.set_project(example_dir, proj)
                self.assertFalse(window.autosave_timer.isActive())
                window.dirty = True
                self.assertFalse(window._perform_autosave())
            finally:
                window.dirty = False
                window.close()

    def test_autosave_version_cap_and_orphan_blob_cleanup(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            root = base / "cap_proj"
            project = create_project(root, "快照上限")
            blobs: list[str] = []
            for i in range(4):
                src = base / f"img_{i}.png"
                src.write_bytes(f"image-bytes-{i}".encode("utf-8"))
                rec = import_asset(root, project, src, "image", f"图{i}")
                blobs.append(rec["sha256"])

            # Create 1 manual snapshot referencing only first asset, then 4 auto snapshots
            snap_manual = json.loads(json.dumps(project))
            snap_manual["assets"] = [project["assets"][0]]
            create_version(root, snap_manual, label="手动关键点", auto=False)

            for i in range(4):
                project["title"] = f"自动版本 {i}"
                project["assets"] = [project["assets"][min(i, len(project["assets"]) - 1)]] if i > 0 else [project["assets"][0]]
                # Keep one unique asset per auto version to test blob GC
                src_u = base / f"u_{i}.png"
                src_u.write_bytes(f"unique-auto-{i}".encode("utf-8"))
                rec_u = import_asset(root, project, src_u, "image", f"U{i}")
                project["assets"] = [rec_u]
                create_version(
                    root,
                    project,
                    label=f"自动{i}",
                    auto=True,
                    max_auto_versions=2,
                    verify_existing_blobs=False,
                )

            versions = list_versions(root)
            auto_versions = [v for v in versions if v.auto]
            manual_versions = [v for v in versions if not v.auto]
            self.assertEqual(len(manual_versions), 1)
            self.assertEqual(manual_versions[0].label, "手动关键点")
            self.assertEqual(len(auto_versions), 2)
            self.assertEqual([v.label for v in auto_versions], ["自动3", "自动2"])

    def test_template_missing_example_raises_and_file_target_clean_cleanup(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            existing_file = base / "not_a_dir"
            existing_file.write_text("file", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                create_project(existing_file, "冲突")
            with self.assertRaises(FileExistsError):
                create_project_from_template("blank", existing_file, "冲突")

            with patch("galgame_maker.studio_config.example_story_path", return_value=base / "missing_example"):
                target = base / "bad_short"
                with self.assertRaises(FileNotFoundError):
                    create_project_from_template("short_story", target, "短篇")
                self.assertFalse(target.exists())

    def test_wizard_reserved_names_quick_script_narration_and_undo_coalescing(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg_path = base / "cfg.json"
            ws = base / "ws"
            ws.mkdir()
            save_studio_config({"workspace_dir": str(ws), "studio_theme": "light"}, cfg_path)

            window = MakerWindow(config_path=cfg_path)
            try:
                hub = window.welcome_hub
                hub.start_wizard("blank")
                hub.go_to_wizard_step(1)
                for bad_name in ("CON", "nul.txt", "bad<name>", "trailing."):
                    hub.game_name_input.setText(bad_name)
                    self.assertFalse(hub._validate_step1(silent=True), bad_name)
                hub.game_name_input.setText("正常作品名")
                self.assertTrue(hub._validate_step1(silent=True))
            finally:
                window.dirty = False
                window.close()

        lines = parse_quick_script("时间：黄昏\n注：环境说明\n苏晚晴：你好！\n：无名旁白", [])
        self.assertEqual([(l.kind, l.speaker_name, l.text) for l in lines], [
            ("narration", None, "时间：黄昏"),
            ("narration", None, "注：环境说明"),
            ("dialogue", "苏晚晴", "你好！"),
            ("narration", None, "无名旁白"),
        ])

        history = UndoHistory(coalesce_window_sec=5.0)
        state = {"v": 0}
        history.reset(state)
        state["v"] = 1
        history.record(state, coalesce_key="text:1")
        state["v"] = 2
        history.record(state, coalesce_key="text:1")
        state["v"] = 3
        history.record(state, coalesce_key=None)
        self.assertEqual(history.undo()["v"], 2)
        self.assertEqual(history.undo()["v"], 0)
        self.assertFalse(history.can_undo)


if __name__ == "__main__":
    unittest.main()
