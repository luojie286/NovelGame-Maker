import os
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QModelIndex, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem

from galgame_maker.effects import (
    CURTAIN_MODES,
    FILTER_PRESETS,
    PARTICLE_PRESETS,
    apply_curtain_state,
    default_performance_fields,
    normalize_particle,
)
from galgame_maker.engine import StoryEngine
from galgame_maker.maker import MakerWindow
from galgame_maker.maker_blocks import BLOCK_META_ROLE, ScriptBlockDelegate
from galgame_maker.maker_stage import LiveStagePreview
from galgame_maker.player import PlayerWindow
from galgame_maker.project import create_project, import_asset, new_id
from galgame_maker.runtime_data import CompileError, compile_game
from galgame_maker.stage_debugger import resolve_stage_state
from galgame_maker.stage_effects import should_dim_sprite


def _make_png(path: Path, color: str) -> None:
    img = QImage(64, 64, QImage.Format.Format_ARGB32)
    img.fill(QColor(color))
    assert img.save(str(path))


class CinematicPerformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _build_rich_project(self, root: Path) -> tuple[dict, str, str, str, str, str]:
        project = create_project(root, "演出测试工程")
        char_a = {"id": new_id(), "name": "林晓", "description": "", "reference_art_id": None}
        char_b = {"id": new_id(), "name": "苏晚晴", "description": "", "reference_art_id": None}
        project["characters"] = [char_a, char_b]

        src_dir = root.parent / f"src_{new_id()[:8]}"
        src_dir.mkdir(parents=True, exist_ok=True)
        bg_file = src_dir / "bg.png"
        sp_a_file = src_dir / "sp_a.png"
        sp_b_file = src_dir / "sp_b.png"
        _make_png(bg_file, "#264653")
        _make_png(sp_a_file, "#E76F51")
        _make_png(sp_b_file, "#2A9D8F")

        bg = import_asset(root, project, bg_file, "image", "天台")
        sp_a = import_asset(root, project, sp_a_file, "image", "林晓立绘")
        sp_a["sprite_variant"] = {
            "character_id": char_a["id"],
            "expression": "微笑",
            "outfit": "校服",
            "action": "站立",
        }
        sp_b = import_asset(root, project, sp_b_file, "image", "苏晚晴立绘")
        sp_b["sprite_variant"] = {
            "character_id": char_b["id"],
            "expression": "平静",
            "outfit": "校服",
            "action": "站立",
        }

        n1 = new_id()
        n2 = new_id()
        project["start_node_id"] = n1
        project["nodes"] = [
            {
                "id": n1,
                "name": "开场演出",
                "items": [
                    {"id": new_id(), "type": "set_background", "asset_id": bg["id"]},
                    {
                        "id": new_id(),
                        "type": "show_sprite",
                        "slot": "left",
                        "asset_id": sp_a["id"],
                        "placement": {"x": 480, "y": 1040, "scale_pct": 100, "z": 1},
                    },
                    {
                        "id": new_id(),
                        "type": "show_sprite",
                        "slot": "right",
                        "asset_id": sp_b["id"],
                        "placement": {"x": 1440, "y": 1040, "scale_pct": 100, "z": 2},
                    },
                    {
                        "id": new_id(),
                        "type": "curtain",
                        "action": "close",
                        "mode": "letterbox_tb",
                        "duration_ms": 500,
                        "color": "#000000",
                    },
                    {
                        "id": new_id(),
                        "type": "camera",
                        "zoom_pct": 125,
                        "offset_x": -40,
                        "offset_y": 20,
                        "rotation_deg": 3,
                        "shake_intensity": 8,
                        "vignette_pct": 35,
                        "duration_ms": 400,
                    },
                    {"id": new_id(), "type": "particle", "preset": "petals", "density": 60, "fade_ms": 400},
                    {"id": new_id(), "type": "filter", "preset": "warm", "intensity_pct": 55},
                    {"id": new_id(), "type": "wait", "duration_ms": 200},
                    {
                        "id": new_id(),
                        "type": "dialogue",
                        "character_id": char_a["id"],
                        "text": "今晚的风很温柔呢。",
                    },
                ],
                "choices": [],
                "ending": None,
            },
            {
                "id": n2,
                "name": "收尾清理",
                "items": [
                    {
                        "id": new_id(),
                        "type": "dialogue",
                        "character_id": char_b["id"],
                        "text": "我们回家吧。",
                    },
                    {
                        "id": new_id(),
                        "type": "curtain",
                        "action": "open",
                        "mode": "fullscreen",
                        "duration_ms": 300,
                        "color": "#000000",
                    },
                    {"id": new_id(), "type": "reset_camera", "duration_ms": 300},
                    {"id": new_id(), "type": "particle", "preset": "none", "density": 50, "fade_ms": 300},
                    {"id": new_id(), "type": "filter", "preset": "none", "intensity_pct": 0},
                    {"id": new_id(), "type": "narration", "text": "故事落幕。"},
                ],
                "choices": [],
                "ending": {"credits_video_asset_id": None},
            },
        ]
        project["edges"] = [
            {"id": new_id(), "from_node_id": n1, "to_node_id": n2, "condition": None, "effects": []},
        ]
        return project, char_a["id"], char_b["id"], sp_a["id"], sp_b["id"], bg["id"]

    def test_compile_validates_all_performance_blocks_and_rejects_bad_params(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "工程"
            project, _, _, _, _, _ = self._build_rich_project(root)
            compiled = compile_game(project, root)
            self.assertEqual(len(compiled["nodes"]), 2)

            # Toggling highlight_speaker preserves save_compatibility_id
            project["settings"] = {
                "canvas_width": 1920,
                "canvas_height": 1080,
                "author": "",
                "description": "",
                "window_title": "",
                "background_color": "#000000",
                "autosave_enabled": True,
                "autosave_interval_sec": 60,
                "highlight_speaker": True,
            }
            c_on = compile_game(project, root)
            project["settings"]["highlight_speaker"] = False
            c_off = compile_game(project, root)
            self.assertEqual(compiled["save_compatibility_id"], c_on["save_compatibility_id"])
            self.assertEqual(c_on["save_compatibility_id"], c_off["save_compatibility_id"])
            self.assertFalse(c_off["display"]["highlight_speaker"])

            bad_mutations = [
                (3, {"color": "not-hex"}),
                (3, {"duration_ms": True}),
                (4, {"zoom_pct": 500}),
                (5, {"preset": "meteors"}),
                (6, {"preset": "cyberpunk"}),
                (7, {"duration_ms": 10}),
            ]
            for item_idx, patch in bad_mutations:
                with self.subTest(item_idx=item_idx, patch=patch):
                    broken = deepcopy(project)
                    broken["nodes"][0]["items"][item_idx].update(patch)
                    with self.assertRaises(CompileError):
                        compile_game(broken, root)

    def test_engine_executes_effects_and_preserves_legacy_save_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "工程"
            project, _, _, _, _, _ = self._build_rich_project(root)
            game = compile_game(project, root)
            engine = StoryEngine(game)
            self.assertEqual(engine.phase, "waiting_advance")
            cmds = engine.take_commands()
            self.assertEqual(
                [c["type"] for c in cmds],
                ["set_background", "show_sprite", "show_sprite", "curtain", "camera", "particle", "filter", "wait"],
            )
            self.assertEqual(engine.presentation["curtain"]["mode"], "letterbox_tb")
            self.assertEqual(engine.presentation["camera"]["zoom_pct"], 125)
            self.assertEqual(engine.presentation["camera"]["shake_intensity"], 0)
            self.assertEqual(engine.presentation["particle"]["preset"], "petals")
            self.assertEqual(engine.presentation["filter"]["preset"], "warm")

            snap = engine.snapshot()
            restored = StoryEngine(game)
            restored.take_commands()
            restored.restore(snap)
            self.assertEqual(restored.presentation["camera"]["zoom_pct"], 125)
            self.assertEqual(restored.presentation["particle"]["preset"], "petals")

            # Backward-compatible restore of legacy save snapshot lacking effect keys
            legacy_snap = deepcopy(snap)
            for key in ("curtain", "camera", "particle", "filter"):
                legacy_snap["presentation"].pop(key, None)
            restored.restore(legacy_snap)
            self.assertNotIn("curtain", restored.presentation)

            # Advance into node 2: check second dialogue, then reset/open/none cleanup
            engine.advance()
            self.assertEqual(engine.node_id, project["nodes"][1]["id"])
            engine.advance()
            self.assertEqual(engine.phase, "waiting_advance")
            cleanup_cmds = [c["type"] for c in engine.take_commands()]
            self.assertEqual(cleanup_cmds, ["curtain", "reset_camera", "particle", "filter"])
            self.assertNotIn("curtain", engine.presentation)
            self.assertNotIn("camera", engine.presentation)
            self.assertNotIn("particle", engine.presentation)
            self.assertNotIn("filter", engine.presentation)

    def test_stage_debugger_resolves_inherited_effects_and_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "工程"
            project, char_a_id, char_b_id, _, _, _ = self._build_rich_project(root)
            n1_id = project["nodes"][0]["id"]
            n2_id = project["nodes"][1]["id"]

            # Stop on first item (dialogue) of node 2 while inheriting node 1
            state = resolve_stage_state(project, n2_id, limit=1, inherit_prior=True)
            self.assertEqual(state.active_character_id, char_b_id)
            self.assertEqual(state.curtain["mode"], "letterbox_tb")
            self.assertEqual(state.camera["zoom_pct"], 125)
            self.assertEqual(state.particle["preset"], "petals")
            self.assertEqual(state.screen_filter["preset"], "warm")

            src_keys = {src.slot_key: src for src in state.sources}
            for key in ("curtain", "camera", "particle", "filter"):
                self.assertIn(key, src_keys)
                self.assertEqual(src_keys[key].node_id, n1_id)

            # Without inheritance, active effects do not leak from ancestor
            isolated = resolve_stage_state(project, n2_id, limit=1, inherit_prior=False)
            self.assertIsNone(isolated.curtain)
            self.assertIsNone(isolated.camera)
            self.assertIsNone(isolated.particle)
            self.assertIsNone(isolated.screen_filter)

            # Advance to end of node 2 where curtain opens & reset_camera / none run
            cleared = resolve_stage_state(project, n2_id, limit=6, inherit_prior=True)
            self.assertIsNone(cleared.active_character_id)
            self.assertIsNone(cleared.curtain)
            self.assertIsNone(cleared.camera)
            self.assertIsNone(cleared.particle)
            self.assertIsNone(cleared.screen_filter)

            # Check node 1 dialogue active character matches char_a
            n1_end = resolve_stage_state(project, n1_id, inherit_prior=True)
            self.assertEqual(n1_end.active_character_id, char_a_id)

    def test_stage_effects_and_speaker_highlight_render_offscreen(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "工程"
            project, char_a_id, char_b_id, sp_a_id, sp_b_id, bg_id = self._build_rich_project(root)
            assets_by_id = {a["id"]: a for a in project["assets"]}

            # Speaker highlight logic
            sprite_a = {"asset_id": sp_a_id, "placement": {"x": 480, "y": 1040, "scale_pct": 100, "z": 1}}
            sprite_b = {"asset_id": sp_b_id, "placement": {"x": 1440, "y": 1040, "scale_pct": 100, "z": 2}}
            self.assertFalse(should_dim_sprite(sprite_a, assets_by_id[sp_a_id], char_a_id, highlight_speaker=True))
            self.assertTrue(should_dim_sprite(sprite_b, assets_by_id[sp_b_id], char_a_id, highlight_speaker=True))
            self.assertFalse(should_dim_sprite(sprite_b, assets_by_id[sp_b_id], char_a_id, highlight_speaker=False))

            stage = LiveStagePreview(interactive=True)
            stage.resize(640, 360)
            try:
                for mode in CURTAIN_MODES:
                    stage.set_state(
                        root,
                        project,
                        bg_id,
                        {"left": sprite_a, "right": sprite_b},
                        speaker="林晓",
                        dialogue_text="测试台词",
                        curtain={"action": "close", "mode": mode, "duration_ms": 500, "color": "#010203"},
                        camera={"zoom_pct": 120, "offset_x": 15, "offset_y": -10, "rotation_deg": 2, "vignette_pct": 40},
                        particle={"preset": "snow", "density": 60, "fade_ms": 400},
                        screen_filter={"preset": "warm", "intensity_pct": 50},
                        active_character_id=char_a_id,
                    )
                    rendered = stage.grab().toImage()
                    self.assertEqual(rendered.width(), 640)
                    if mode == "fullscreen":
                        self.assertEqual(rendered.pixelColor(320, 120), QColor("#010203"))

                for preset in PARTICLE_PRESETS:
                    for flt in FILTER_PRESETS:
                        stage.set_state(
                            root,
                            project,
                            bg_id,
                            {"left": sprite_a},
                            particle={"preset": preset, "density": 50, "fade_ms": 200},
                            screen_filter={"preset": flt, "intensity_pct": 60},
                        )
                        _ = stage.grab()
            finally:
                stage.close()

            game = compile_game(project, root)
            player = PlayerWindow(game, root, auto_start=True, autosave=False)
            player.resize(640, 360)
            player.show()
            try:
                self.assertEqual(player.stage.active_character_id, char_a_id)
                self.assertTrue(player._wait_timer.isActive())
                player.advance()
                self.assertFalse(player._wait_timer.isActive())
                self.assertEqual(player.text.text(), "今晚的风很温柔呢。")
                img = player.stage.grab().toImage()
                self.assertFalse(img.isNull())
            finally:
                player.close()
                self.assertFalse(player._effect_timer.isActive())
                self.assertFalse(player._wait_timer.isActive())
                player.deleteLater()
                self.app.processEvents()

    def test_maker_inserts_edits_and_paints_performance_blocks(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg_path = base / "studio_config.json"
            root = base / "工程目录"
            project, char_a_id, _, _, _, bg_id = self._build_rich_project(root)

            window = MakerWindow(config_path=cfg_path)
            try:
                window.set_project(root, project)
                node_id = project["nodes"][0]["id"]
                window.select_node(node_id)
                initial_count = window.items_list.count()

                for kind in ("curtain", "camera", "reset_camera", "particle", "filter", "wait"):
                    window.add_item(preset_kind=kind)

                self.assertEqual(window.items_list.count(), initial_count + 6)
                window.items_list.setCurrentRow(initial_count)  # select new curtain item
                curtain_item = window.current_node()["items"][initial_count]
                self.assertEqual(curtain_item["type"], "curtain")
                self.assertEqual(window.item_inspector.stack.currentIndex(), 7)

                window.item_inspector.curtain_mode_buttons["letterbox_tb"].click()
                window.item_inspector.curtain_duration_spin.setValue(900)
                window.item_inspector.curtain_color_input.setText("#112233")
                self.assertEqual(curtain_item["mode"], "letterbox_tb")
                self.assertEqual(curtain_item["duration_ms"], 900)
                self.assertEqual(curtain_item["color"], "#112233")
                self.assertEqual(window.embedded_preview.curtain["color"], "#112233")
                window.replay_selected_block()

                # Inspect & edit camera, reset_camera, particle, filter, wait
                window.items_list.setCurrentRow(initial_count + 1)
                self.assertEqual(window.item_inspector.stack.currentIndex(), 8)
                window.item_inspector.camera_zoom_spin.setValue(145)
                window.item_inspector.camera_shake_spin.setValue(12)
                window.item_inspector.camera_vignette_spin.setValue(45)
                cam_item = window.current_node()["items"][initial_count + 1]
                self.assertEqual(cam_item["zoom_pct"], 145)
                self.assertEqual(window.embedded_preview.camera["zoom_pct"], 145)
                window.replay_selected_block()

                window.items_list.setCurrentRow(initial_count + 2)
                self.assertEqual(window.item_inspector.stack.currentIndex(), 9)
                window.item_inspector.reset_cam_duration_spin.setValue(750)
                self.assertEqual(window.current_node()["items"][initial_count + 2]["duration_ms"], 750)

                window.items_list.setCurrentRow(initial_count + 3)
                self.assertEqual(window.item_inspector.stack.currentIndex(), 10)
                idx = window.item_inspector.particle_preset_combo.findData("sparkles")
                window.item_inspector.particle_preset_combo.setCurrentIndex(idx)
                window.item_inspector.particle_density_spin.setValue(80)
                self.assertEqual(window.embedded_preview.particle["preset"], "sparkles")
                self.assertEqual(window.embedded_preview.particle["density"], 80)

                window.items_list.setCurrentRow(initial_count + 4)
                self.assertEqual(window.item_inspector.stack.currentIndex(), 11)
                idx = window.item_inspector.filter_preset_combo.findData("night")
                window.item_inspector.filter_preset_combo.setCurrentIndex(idx)
                window.item_inspector.filter_intensity_spin.setValue(75)
                self.assertEqual(window.embedded_preview.screen_filter["preset"], "night")

                window.items_list.setCurrentRow(initial_count + 5)
                self.assertEqual(window.item_inspector.stack.currentIndex(), 12)
                window.item_inspector.wait_duration_spin.setValue(1500)
                self.assertEqual(window.current_node()["items"][initial_count + 5]["duration_ms"], 1500)

                # Verify delegate paints every single item type cleanly in light and dark themes
                all_kinds = [
                    {"id": new_id(), "type": "dialogue", "character_id": char_a_id, "text": "台词"},
                    {"id": new_id(), "type": "narration", "text": "旁白"},
                    {"id": new_id(), "type": "set_background", "asset_id": bg_id},
                    {"id": new_id(), "type": "show_sprite", "slot": "left", "asset_id": project["assets"][1]["id"]},
                    {"id": new_id(), "type": "hide_sprite", "slot": "left"},
                    {"id": new_id(), "type": "play_bgm", "asset_id": "bgm1", "loop": True, "volume_pct": 80},
                    {"id": new_id(), "type": "stop_bgm"},
                    {"id": new_id(), "type": "play_sfx", "asset_id": "sfx1", "volume_pct": 90},
                ] + [
                    {"id": new_id(), "type": k, **default_performance_fields(k)}
                    for k in ("curtain", "camera", "reset_camera", "particle", "filter", "wait")
                ]
                node = window.current_node()
                node["items"] = all_kinds
                window.on_node_selected(None, None)

                for dark_mode in (False, True):
                    window.apply_studio_theme("dark" if dark_mode else "light", persist=False)
                    delegate = ScriptBlockDelegate(window=window)
                    delegate.dark = dark_mode
                    canvas = QImage(420, 760, QImage.Format.Format_ARGB32)
                    canvas.fill(Qt.GlobalColor.transparent)
                    painter = QPainter(canvas)
                    try:
                        model = window.items_list.model()
                        y = 0
                        for row_idx in range(window.items_list.count()):
                            model_index: QModelIndex = model.index(row_idx, 0)
                            opt = QStyleOptionViewItem()
                            hint = delegate.sizeHint(opt, model_index)
                            opt.rect = QRect(0, y, 420, hint.height())
                            if row_idx == 0:
                                opt.state |= QStyle.StateFlag.State_Selected
                            delegate.paint(painter, opt, model_index)
                            y += hint.height()
                            self.assertIsInstance(model_index.data(BLOCK_META_ROLE), dict)
                    finally:
                        painter.end()
            finally:
                window.dirty = False
                window.close()
                window.deleteLater()
                self.app.processEvents()


class PR6ReviewRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_non_first_camera_and_reset_tween_preserve_from_ne_to(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "cam_tween"
            project = create_project(root, "镜头补间回归")
            n1 = new_id()
            project["start_node_id"] = n1
            project["nodes"] = [
                {
                    "id": n1,
                    "name": "主节",
                    "items": [
                        {"id": new_id(), "type": "narration", "text": "第一句"},
                        {
                            "id": new_id(),
                            "type": "camera",
                            "zoom_pct": 140,
                            "offset_x": 60,
                            "offset_y": -20,
                            "rotation_deg": 0,
                            "shake_intensity": 0,
                            "vignette_pct": 25,
                            "duration_ms": 400,
                        },
                        {"id": new_id(), "type": "narration", "text": "第二句"},
                        {"id": new_id(), "type": "reset_camera", "duration_ms": 350},
                        {"id": new_id(), "type": "narration", "text": "第三句"},
                    ],
                    "choices": [],
                    "ending": {"credits_video_asset_id": None},
                }
            ]
            game = compile_game(project, root)
            player = PlayerWindow(game, root, auto_start=True, autosave=False)
            try:
                self.assertIsNot(player.stage.presentation, player.engine.presentation)
                # Reveal first line then advance to second line (camera zooms to 140%)
                player.advance()
                player.advance()
                self.assertGreater(player.stage._cam_duration_ms, 0)
                self.assertIsNone(player.stage._cam_from)
                self.assertIsNotNone(player.stage._cam_to)
                self.assertEqual(player.stage._cam_to["zoom_pct"], 140)
                self.assertNotEqual(player.stage._cam_from, player.stage._cam_to)

                # Reveal second line then advance to third line (reset_camera from 140% -> None)
                player.advance()
                player.advance()
                self.assertGreater(player.stage._cam_duration_ms, 0)
                self.assertIsNotNone(player.stage._cam_from)
                self.assertEqual(player.stage._cam_from["zoom_pct"], 140)
                self.assertIsNone(player.stage._cam_to)
                self.assertNotEqual(player.stage._cam_from, player.stage._cam_to)

                player.stage.reset_effects()
                self.assertEqual(player.stage.presentation, {})
            finally:
                player.close()
                player.deleteLater()
                self.app.processEvents()

    def test_wait_before_choice_and_sequential_cameras(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "wait_choice"
            project = create_project(root, "选项等待")
            n1, n2 = new_id(), new_id()
            c1 = new_id()
            project["start_node_id"] = n1
            project["nodes"] = [
                {
                    "id": n1,
                    "name": "队列",
                    "items": [
                        {
                            "id": new_id(),
                            "type": "camera",
                            "zoom_pct": 120,
                            "offset_x": 0,
                            "offset_y": 0,
                            "rotation_deg": 0,
                            "shake_intensity": 0,
                            "vignette_pct": 0,
                            "duration_ms": 250,
                        },
                        {
                            "id": new_id(),
                            "type": "camera",
                            "zoom_pct": 150,
                            "offset_x": 0,
                            "offset_y": 0,
                            "rotation_deg": 0,
                            "shake_intensity": 0,
                            "vignette_pct": 0,
                            "duration_ms": 250,
                        },
                        {"id": new_id(), "type": "wait", "duration_ms": 300},
                    ],
                    "choices": [{"id": c1, "text": "继续"}],
                    "ending": None,
                },
                {
                    "id": n2,
                    "name": "结局",
                    "items": [{"id": new_id(), "type": "narration", "text": "完"}],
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
            game = compile_game(project, root)
            player = PlayerWindow(game, root, auto_start=True, autosave=False)
            try:
                # First camera queued sequentially before second camera & wait & choice
                self.assertEqual(player.engine.phase, "waiting_choice")
                self.assertTrue(player._wait_timer.isActive())
                self.assertEqual(player.stage._cam_to["zoom_pct"], 120)
                self.assertEqual([c["type"] for c in player._command_queue], ["camera", "wait"])
                self.assertEqual(player.choice_layout.count(), 0)

                # Clicking/advancing skips remaining queue and reveals choices immediately
                player.advance()
                self.assertFalse(player._wait_timer.isActive())
                self.assertEqual(len(player._command_queue), 0)
                self.assertEqual(player.choice_layout.count(), 1)
                self.assertEqual(player.stage.presentation["camera"]["zoom_pct"], 150)
            finally:
                player.close()
                player.deleteLater()
                self.app.processEvents()

    def test_particle_default_curtain_open_inherit_and_stage_camera_inversion(self):
        self.assertEqual(normalize_particle({})["preset"], "none")

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "curtain_inherit"
            project = create_project(root, "幕布继承")
            n1 = new_id()
            project["start_node_id"] = n1
            project["nodes"] = [
                {
                    "id": n1,
                    "name": "测试",
                    "items": [
                        {
                            "id": new_id(),
                            "type": "curtain",
                            "action": "close",
                            "mode": "letterbox_tb",
                            "duration_ms": 200,
                            "color": "#112233",
                        },
                        {"id": new_id(), "type": "narration", "text": "合上"},
                        {"id": new_id(), "type": "curtain", "action": "open", "duration_ms": 200},
                        {"id": new_id(), "type": "narration", "text": "打开"},
                    ],
                    "choices": [],
                    "ending": {"credits_video_asset_id": None},
                }
            ]
            game = compile_game(project, root)
            engine = StoryEngine(game)
            _ = engine.take_commands()
            engine.advance()
            open_cmds = [c for c in engine.take_commands() if c["type"] == "curtain"]
            self.assertEqual(len(open_cmds), 1)
            self.assertEqual(open_cmds[0]["mode"], "letterbox_tb")
            self.assertEqual(open_cmds[0]["color"], "#112233")

        stage = LiveStagePreview(interactive=True)
        try:
            stage.resize(1920, 1080)
            stage.camera = {
                "zoom_pct": 200,
                "offset_x": 0,
                "offset_y": 0,
                "rotation_deg": 0,
                "shake_intensity": 0,
                "vignette_pct": 0,
            }
            # Center stays at center; half-way to right edge (1920-960=960 -> +480 in world when zoomed 2x)
            mapped = stage.widget_to_stage(QPointF(960.0 + 480.0, 540.0))
            self.assertAlmostEqual(mapped.x(), 960.0 + 240.0, delta=1.0)
            self.assertAlmostEqual(mapped.y(), 540.0, delta=1.0)
        finally:
            stage.close()

    def test_curtain_close_holds_old_background_until_swap_and_camera_precedes_wait(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "curtain_bg_swap"
            project = create_project(root, "黑屏切景")
            src_dir = Path(folder) / "src"
            src_dir.mkdir(parents=True, exist_ok=True)
            bg1_file = src_dir / "bg1.png"
            bg2_file = src_dir / "bg2.png"
            _make_png(bg1_file, "#223344")
            _make_png(bg2_file, "#556677")
            bg1 = import_asset(root, project, bg1_file, "image", "背景一")
            bg2 = import_asset(root, project, bg2_file, "image", "背景二")

            n1 = new_id()
            project["start_node_id"] = n1
            project["nodes"] = [
                {
                    "id": n1,
                    "name": "转场节点",
                    "items": [
                        {"id": new_id(), "type": "set_background", "asset_id": bg1["id"]},
                        {"id": new_id(), "type": "narration", "text": "旧场景。"},
                        {
                            "id": new_id(),
                            "type": "curtain",
                            "action": "close",
                            "mode": "fullscreen",
                            "duration_ms": 300,
                            "color": "#000000",
                        },
                        {"id": new_id(), "type": "set_background", "asset_id": bg2["id"]},
                        {
                            "id": new_id(),
                            "type": "curtain",
                            "action": "open",
                            "mode": "fullscreen",
                            "duration_ms": 300,
                            "color": "#000000",
                        },
                        {
                            "id": new_id(),
                            "type": "camera",
                            "zoom_pct": 130,
                            "offset_x": 0,
                            "offset_y": 0,
                            "rotation_deg": 0,
                            "shake_intensity": 0,
                            "vignette_pct": 0,
                            "duration_ms": 300,
                        },
                        {"id": new_id(), "type": "wait", "duration_ms": 200},
                        {"id": new_id(), "type": "narration", "text": "新场景。"},
                    ],
                    "choices": [],
                    "ending": {"credits_video_asset_id": None},
                }
            ]
            game = compile_game(project, root)
            player = PlayerWindow(game, root, auto_start=True, autosave=False)
            player.resize(640, 360)
            player.show()
            try:
                self.assertEqual(player.stage.presentation.get("background_asset_id"), bg1["id"])
                # Reveal line 1, then advance past curtain(close)->set_background(bg2)->curtain(open)->camera->wait
                player.advance()
                player.advance()
                # During close animation, old background stays on stage and overlay is hidden
                self.assertTrue(player._wait_timer.isActive())
                self.assertEqual(player.stage.presentation.get("background_asset_id"), bg1["id"])
                self.assertFalse(player.overlay_container.isVisible())

                # After close finishes, set_background(bg2) + curtain(open) execute before camera & wait
                player._wait_timer.stop()
                player._on_wait_finished()
                self.assertTrue(player._wait_timer.isActive())
                self.assertEqual(player.stage.presentation.get("background_asset_id"), bg2["id"])
                self.assertTrue(player.overlay_container.isVisible())
                self.assertEqual([c["type"] for c in player._command_queue], ["camera", "wait"])

                # Curtain(open) completes -> camera starts and blocks before wait
                player._wait_timer.stop()
                player._on_wait_finished()
                self.assertTrue(player._wait_timer.isActive())
                self.assertEqual([c["type"] for c in player._command_queue], ["wait"])

                # Camera completes -> wait runs
                player._wait_timer.stop()
                player._on_wait_finished()
                self.assertTrue(player._wait_timer.isActive())
                self.assertEqual(list(player._command_queue), [])

                # Wait completes -> new narration revealed
                player._wait_timer.stop()
                player._on_wait_finished()
                self.assertFalse(player._wait_timer.isActive())
                self.assertEqual(player.current_text, "新场景。")
            finally:
                player.close()
                player.deleteLater()
                self.app.processEvents()

    def test_resting_fullscreen_curtain_keeps_choices_visible_and_auto_preserves_transitions(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "curtain_choice"
            project = create_project(root, "黑幕选项")
            n1, n2 = new_id(), new_id()
            c1 = new_id()
            project["start_node_id"] = n1
            project["nodes"] = [
                {
                    "id": n1,
                    "name": "闭幕选择",
                    "items": [
                        {
                            "id": new_id(),
                            "type": "curtain",
                            "action": "close",
                            "mode": "fullscreen",
                            "duration_ms": 250,
                            "color": "#000000",
                        },
                    ],
                    "choices": [{"id": c1, "text": "在黑幕中选择"}],
                    "ending": None,
                },
                {
                    "id": n2,
                    "name": "结局",
                    "items": [{"id": new_id(), "type": "narration", "text": "终"}],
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
            game = compile_game(project, root)
            player = PlayerWindow(game, root, auto_start=True, autosave=False)
            player.resize(640, 360)
            player.show()
            try:
                self.assertTrue(player._wait_timer.isActive())
                self.assertFalse(player.overlay_container.isVisible())
                player.advance()
                self.assertFalse(player._wait_timer.isActive())
                self.assertEqual(player.stage.presentation["curtain"]["mode"], "fullscreen")
                self.assertTrue(player.overlay_container.isVisible())
                self.assertTrue(player.choice_area.isVisible())
                self.assertEqual(player.choice_layout.count(), 1)
            finally:
                player.close()
                player.deleteLater()
                self.app.processEvents()

        # Verify auto mode keeps curtain/camera transitions animated while skip flushes them
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "auto_vs_skip"
            project = create_project(root, "自动与快进")
            n1 = new_id()
            project["start_node_id"] = n1
            project["nodes"] = [
                {
                    "id": n1,
                    "name": "对比",
                    "items": [
                        {"id": new_id(), "type": "narration", "text": "第一句"},
                        {
                            "id": new_id(),
                            "type": "curtain",
                            "action": "close",
                            "mode": "letterbox_tb",
                            "duration_ms": 300,
                            "color": "#000000",
                        },
                        {
                            "id": new_id(),
                            "type": "curtain",
                            "action": "open",
                            "mode": "letterbox_tb",
                            "duration_ms": 300,
                            "color": "#000000",
                        },
                        {"id": new_id(), "type": "narration", "text": "第二句"},
                    ],
                    "choices": [],
                    "ending": {"credits_video_asset_id": None},
                }
            ]
            game = compile_game(project, root)
            player = PlayerWindow(game, root, auto_start=True, autosave=False)
            try:
                player.set_mode("auto")
                player.advance_page()
                self.assertTrue(player._wait_timer.isActive())
                player._wait_timer.stop()
                player._flush_command_queue(reveal_immediately=False)

                player.start_new_game()
                player.set_mode("skip")
                player.advance_page()
                self.assertFalse(player._wait_timer.isActive())
                self.assertEqual(player.text.text(), "第二句")
            finally:
                player.close()
                player.deleteLater()
                self.app.processEvents()

    def test_curtain_open_inherits_with_default_mode_and_dialogue_dblclick_under_zoom(self):
        resting, resolved = apply_curtain_state(
            {"action": "close", "mode": "letterbox_tb", "color": "#112233", "duration_ms": 200},
            {"action": "open", "mode": "fullscreen", "color": "#000000", "duration_ms": 200},
        )
        self.assertIsNone(resting)
        self.assertEqual(resolved["mode"], "letterbox_tb")
        self.assertEqual(resolved["color"], "#112233")

        stage = LiveStagePreview(interactive=True)
        try:
            stage.resize(1920, 1080)
            stage.camera = {
                "zoom_pct": 250,
                "offset_x": 0,
                "offset_y": 200,
                "rotation_deg": 0,
                "shake_intensity": 0,
                "vignette_pct": 0,
            }
            hits: list[bool] = []
            stage.dialogue_activated.connect(lambda: hits.append(True))
            QTest.mouseDClick(
                stage,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                QPoint(160, 1000),
            )
            self.assertEqual(hits, [True])
        finally:
            stage.close()


if __name__ == "__main__":
    unittest.main()
