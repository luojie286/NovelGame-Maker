import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QMessageBox

from galgame_maker.engine import StoryEngine
from galgame_maker.maker import MakerWindow
from galgame_maker.maker_publish import analyze_publish_readiness
from galgame_maker.maker_replace import (
    SearchReplaceDialog,
    apply_replace_matches,
    find_replace_matches,
)
from galgame_maker.maker_stage import LiveStagePreview
from galgame_maker.player import PlayerWindow
from galgame_maker.project import create_project, import_asset, new_id, verify_assets
from galgame_maker.rich_text import (
    RichSpan,
    extract_variable_names,
    has_rich_markup,
    interpolate_variables,
    parse_rich_spans,
    slice_rich_spans,
    spans_to_qt_html,
    strip_rich_tags,
)
from galgame_maker.runtime_data import compile_game
from galgame_maker.stage_debugger import resolve_stage_state


def _make_png(path: Path, color: str) -> None:
    img = QImage(48, 48, QImage.Format.Format_ARGB32)
    img.fill(QColor(color))
    assert img.save(str(path))


class RichTextReplacePublishTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _build_project(self, root: Path) -> tuple[dict, str, str, str, str]:
        project = create_project(root, "富文本与发布工程")
        char_id = new_id()
        project["characters"] = [
            {"id": char_id, "name": "林晓", "description": "天文社", "reference_art_id": None}
        ]
        var_score = new_id()
        var_flag = new_id()
        project["variables"] = [
            {"id": var_score, "name": "好感度", "type": "int", "initial_value": 12},
            {"id": var_flag, "name": "约定完成", "type": "bool", "initial_value": True},
        ]

        src_dir = root.parent / f"src_{new_id()[:8]}"
        src_dir.mkdir(parents=True, exist_ok=True)
        bg_path = src_dir / "bg.png"
        v1_path = src_dir / "smile.png"
        v2_path = src_dir / "shy.png"
        unused_path = src_dir / "unused.png"
        _make_png(bg_path, "#1D3557")
        _make_png(v1_path, "#E76F51")
        _make_png(v2_path, "#F4A261")
        _make_png(unused_path, "#2A9D8F")

        bg = import_asset(root, project, bg_path, "image", "夜晚天台")
        v1 = import_asset(root, project, v1_path, "image", "林晓微笑")
        v1["sprite_variant"] = {
            "character_id": char_id,
            "expression": "微笑",
            "outfit": "校服",
            "action": "站立",
        }
        v2 = import_asset(root, project, v2_path, "image", "林晓害羞")
        v2["sprite_variant"] = {
            "character_id": char_id,
            "expression": "害羞",
            "outfit": "校服",
            "action": "抬手",
        }
        unused = import_asset(root, project, unused_path, "image", "设定概念图")

        n1 = new_id()
        n2 = new_id()
        c1 = new_id()
        project["start_node_id"] = n1
        project["nodes"] = [
            {
                "id": n1,
                "name": "星空夜话",
                "items": [
                    {"id": new_id(), "type": "set_background", "asset_id": bg["id"]},
                    {
                        "id": new_id(),
                        "type": "show_sprite",
                        "slot": "center",
                        "asset_id": v1["id"],
                        "placement": {"x": 960, "y": 1040, "scale_pct": 100, "z": 1},
                    },
                    {
                        "id": new_id(),
                        "type": "dialogue",
                        "character_id": char_id,
                        "text": "当前好感[b]{{好感度}}[/b]！看[ruby=ほし]星[/ruby][color=#FF5500]<特写>[/color]",
                    },
                ],
                "choices": [{"id": c1, "text": "继续聊星象"}],
                "ending": None,
            },
            {
                "id": n2,
                "name": "温柔告别",
                "items": [
                    {
                        "id": new_id(),
                        "type": "show_sprite",
                        "slot": "center",
                        "asset_id": v2["id"],
                        "placement": {"x": 960, "y": 1040, "scale_pct": 100, "z": 1},
                    },
                    {"id": new_id(), "type": "narration", "text": "天台的风停了，我们明天再见。"},
                ],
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
        project["documents"] = [
            {"id": new_id(), "title": "天台设定", "kind": "设定", "text": "天台可以看到夏季大三角。"}
        ]
        return project, char_id, v1["id"], v2["id"], unused["id"]

    def test_rich_text_parsing_interpolation_slicing_and_html_escaping(self):
        raw = "你好[b]世界[/b][i][color=#d92d20]<script>[/color][/i]与[ruby=ほし]星[/ruby]·{{好感度}}·{{未知}}"
        interp = interpolate_variables(raw, {"好感度": 99, "标志": False})
        self.assertIn("·99·{{未知}}", interp)
        self.assertEqual(extract_variable_names(raw), ["好感度", "未知"])

        spans = parse_rich_spans(interp)
        plain = strip_rich_tags(interp)
        self.assertEqual(plain, "你好世界<script>与星·99·{{未知}}")
        self.assertTrue(has_rich_markup(interp))
        self.assertFalse(has_rich_markup("普通纯文本"))

        partial = slice_rich_spans(spans, 0, 5)
        html_partial = spans_to_qt_html(partial)
        self.assertIn("<b>世界</b>", html_partial)
        self.assertIn("&lt;", html_partial)
        self.assertNotIn("<script>", html_partial)

        full_html = spans_to_qt_html(spans)
        self.assertIn('星<sup style="font-size:65%;">ほし</sup>', full_html)
        self.assertIn('style="color:#D92D20;"', full_html)

        # Malformed unclosed ruby/tag degrades gracefully
        self.assertEqual(strip_rich_tags("保留[ruby=bad未闭合"), "保留[ruby=bad未闭合")

    def test_engine_player_and_stage_render_rich_text_and_variables(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "工程"
            project, _, _, _, _ = self._build_project(root)
            game = compile_game(project, root)

            engine = StoryEngine(game)
            self.assertEqual(engine.current_page(), "当前好感12！看星<特写>")
            plain, spans, is_rich = engine.current_page_rich()
            self.assertTrue(is_rich)
            self.assertEqual(plain, "当前好感12！看星<特写>")
            self.assertTrue(any(s.bold and s.text == "12" for s in spans))

            # Verify save/restore preserves interpolated dialogue cleanly
            snap = engine.snapshot()
            restored = StoryEngine(game)
            restored.take_commands()
            restored.restore(snap)
            self.assertEqual(restored.current_page(), "当前好感12！看星<特写>")

            # Debugger resolves {{好感度}} live with var_overrides
            var_score_id = project["variables"][0]["id"]
            n1_id = project["nodes"][0]["id"]
            state = resolve_stage_state(project, n1_id, var_overrides={var_score_id: 88})
            self.assertEqual(state.dialogue_text, "当前好感[b]88[/b]！看[ruby=ほし]星[/ruby][color=#FF5500]<特写>[/color]")

            # LiveStagePreview paints QTextDocument rich text offscreen cleanly
            stage = LiveStagePreview(interactive=True)
            stage.resize(640, 360)
            try:
                stage.set_state(
                    root,
                    project,
                    state.background_id,
                    state.sprites,
                    speaker=state.speaker,
                    dialogue_text=state.dialogue_text,
                )
                img = stage.grab().toImage()
                self.assertEqual(img.width(), 640)
            finally:
                stage.close()
                stage.deleteLater()

            # PlayerWindow renders RichText & reveals step by step
            player = PlayerWindow(game, root, auto_start=True, autosave=False)
            player.resize(640, 360)
            try:
                self.assertTrue(player.current_page_has_rich)
                player.reveal_character()
                self.assertEqual(player.text.textFormat(), Qt.TextFormat.RichText)
                player.advance()
                self.assertIn("<b>12</b>", player.text.text())
                self.assertIn("&lt;特写&gt;", player.text.text())
            finally:
                player.close()
                player.deleteLater()
                self.app.processEvents()

    def test_global_search_replace_plain_regex_and_atomic_undo(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg_path = base / "studio_config.json"
            root = base / "工程目录"
            project, _, _, _, _ = self._build_project(root)

            matches = find_replace_matches(project, "天台", "屋顶")
            self.assertGreaterEqual(len(matches), 2)  # narration + document
            with self.assertRaises(ValueError):
                find_replace_matches(project, "[未闭合(", "x", use_regex=True)

            window = MakerWindow(config_path=cfg_path)
            try:
                window.set_project(root, project)
                node2 = project["nodes"][1]
                window.select_node(node2["id"])

                dlg = SearchReplaceDialog(project, parent=window)
                dlg.find_input.setText("天台")
                dlg.replace_input.setText("星空天台")
                dlg.refresh_matches()
                self.assertGreaterEqual(dlg.matches_list.count(), 2)
                self.assertIn("【替换后】", dlg.diff_preview.toPlainText())

                def _fake_exec(d):
                    d.find_input.setText("天台")
                    d.replace_input.setText("屋顶")
                    d.refresh_matches()
                    count = d.apply_selected()
                    return QDialog.DialogCode.Accepted if count > 0 else QDialog.DialogCode.Rejected

                with patch.object(SearchReplaceDialog, "exec", _fake_exec):
                    window.open_search_replace_dialog()

                self.assertIn("屋顶的风停了", window.project["nodes"][1]["items"][1]["text"])
                self.assertIn("屋顶可以看到", window.project["documents"][0]["text"])

                # Single atomic Undo reverts both node narration AND document edit together!
                self.assertTrue(window.undo_history.can_undo)
                window.undo()
                self.assertIn("天台的风停了", window.project["nodes"][1]["items"][1]["text"])
                self.assertIn("天台可以看到", window.project["documents"][0]["text"])
            finally:
                window.dirty = False
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def test_character_variant_quick_switcher_in_inspector(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg_path = base / "studio_config.json"
            root = base / "工程目录"
            project, _, v1_id, v2_id, _ = self._build_project(root)

            window = MakerWindow(config_path=cfg_path)
            try:
                window.set_project(root, project)
                n1 = project["nodes"][0]
                window.select_node(n1["id"])
                window.items_list.setCurrentRow(1)  # show_sprite

                self.assertEqual(window.item_inspector.stack.currentIndex(), 2)
                self.assertEqual(window.item_inspector.sprite_variant_combo.count(), 2)
                idx_v2 = window.item_inspector.sprite_variant_combo.findData(v2_id)
                self.assertGreaterEqual(idx_v2, 0)
                window.item_inspector.sprite_variant_combo.setCurrentIndex(idx_v2)

                self.assertEqual(n1["items"][1]["asset_id"], v2_id)
                self.assertEqual(window.embedded_preview.sprites["center"]["asset_id"], v2_id)

                # Rich-text toolbar wraps dialogue text & inserts variable placeholder
                window.items_list.setCurrentRow(2)
                self.assertEqual(window.item_inspector.stack.currentIndex(), 1)
                self.assertGreaterEqual(window.item_inspector.rt_var_combo.count(), 2)
                window.item_inspector.text_edit.selectAll()
                window.item_inspector.wrap_selection_with_tag("[i]", "[/i]", "斜体")
                self.assertTrue(n1["items"][2]["text"].startswith("[i]"))
                self.assertTrue(n1["items"][2]["text"].endswith("[/i]"))
            finally:
                window.dirty = False
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def test_publish_readiness_hub_stats_checks_and_ui(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg_path = base / "studio_config.json"
            root = base / "工程目录"
            fake_player = base / "player_bundle"
            fake_player.mkdir()
            project, _, v1_id, _, unused_id = self._build_project(root)

            report = analyze_publish_readiness(project, root, player_bundle=fake_player)
            self.assertTrue(report.ready)
            self.assertEqual(report.stats.node_count, 2)
            self.assertEqual(report.stats.ending_count, 1)
            self.assertEqual(report.unused_asset_ids, [unused_id])
            self.assertGreater(report.stats.total_words, 10)
            checks_map = {c.key: c for c in report.checks}
            self.assertEqual(checks_map["start_node"].status, "pass")
            self.assertEqual(checks_map["compile"].status, "pass")
            self.assertEqual(checks_map["assets_sha256"].status, "pass")
            self.assertEqual(checks_map["unused_assets"].status, "warning")
            self.assertEqual(checks_map["player_bundle"].status, "pass")

            # Tampering an asset on disk blocks readiness with SHA-256 error
            v1_asset = next(a for a in project["assets"] if a["id"] == v1_id)
            (root / v1_asset["path"]).write_bytes(b"corrupted")
            tampered_report = analyze_publish_readiness(project, root, player_bundle=fake_player)
            self.assertFalse(tampered_report.ready)
            self.assertEqual(
                {c.key: c.status for c in tampered_report.checks}["assets_sha256"],
                "error",
            )

            # Fix file hash & verify UI PublishPanel
            data_bytes = b"restored"
            (root / v1_asset["path"]).write_bytes(data_bytes)
            v1_asset["sha256"] = hashlib.sha256(data_bytes).hexdigest()

            window = MakerWindow(config_path=cfg_path)
            try:
                window.set_project(root, project)
                window.tabs.setCurrentWidget(window.publish_panel)
                self.assertIn("发布体检通过", window.publish_panel.readiness_banner.text())
                self.assertIn("2 节点", window.publish_panel.kpi_nodes_val.text())
                self.assertEqual(window.publish_panel.checks_list.count(), 5)
            finally:
                window.dirty = False
                window.close()
                window.deleteLater()
                self.app.processEvents()


class PR7ReviewRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _sample_project(self, root: Path):
        return RichTextReplacePublishTests._build_project(self, root)

    def test_regex_unknown_group_and_markup_warning(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "replace_err"
            project, _, _, _, _ = self._sample_project(root)

            # Matching case with unknown named group must raise ValueError (not IndexError)
            with self.assertRaises(ValueError):
                find_replace_matches(project, "天台", r"\g<missing>", use_regex=True)
            # Zero-match case with unknown named group must also raise ValueError upfront
            with self.assertRaises(ValueError):
                find_replace_matches(project, "绝对不存在的词", r"\g<missing>", use_regex=True)
            with self.assertRaises(ValueError):
                find_replace_matches(project, "(天台)", r"\2", use_regex=True)

            # Replacing inside markup triggers touches_markup flag
            markup_matches = find_replace_matches(project, "ほし", "そら")
            self.assertEqual(len(markup_matches), 1)
            self.assertTrue(markup_matches[0].touches_markup)

    def test_lazy_publish_refresh_hash_cache_unused_asset_warning_and_unresolved_vars(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg_path = base / "cfg.json"
            root = base / "pub_proj"
            fake_player = base / "player_bundle"
            fake_player.mkdir()
            project, _, _, _, unused_id = self._sample_project(root)

            # Tamper ONLY the unused asset -> readiness warning, ready remains True
            unused_asset = next(a for a in project["assets"] if a["id"] == unused_id)
            (root / unused_asset["path"]).write_bytes(b"unused-tampered")
            # Add an unresolved variable reference in narration
            project["nodes"][1]["items"][1]["text"] += "{{未定义变量}}"

            rep = analyze_publish_readiness(project, root, player_bundle=fake_player)
            checks = {c.key: c for c in rep.checks}
            self.assertEqual(checks["assets_sha256"].status, "warning")
            self.assertEqual(checks["unresolved_vars"].status, "warning")
            self.assertIn("未定义变量", checks["unresolved_vars"].detail)
            self.assertTrue(rep.ready)

            # SHA-256 cache prevents re-hashing unchanged files
            cache: dict[tuple[str, int, int], str] = {}
            _ = verify_assets(root, project, hash_cache=cache)
            self.assertGreaterEqual(len(cache), 4)
            with patch("hashlib.sha256", side_effect=AssertionError("should use cache")):
                _ = verify_assets(root, project, hash_cache=cache)

            # OSError during asset read reports 'unreadable' instead of crashing
            with patch("pathlib.Path.open", side_effect=OSError("disk locked")):
                err_issues = verify_assets(root, project)
            self.assertTrue(all(i["issue"] == "unreadable" for i in err_issues))

            # MakerWindow set_project must NOT run analyze_publish_readiness while on Story tab
            window = MakerWindow(config_path=cfg_path)
            try:
                with patch(
                    "galgame_maker.maker_publish.analyze_publish_readiness",
                    wraps=analyze_publish_readiness,
                ) as spy:
                    window.set_project(root, project)
                    self.assertEqual(spy.call_count, 0)
                    window.tabs.setCurrentWidget(window.publish_panel)
                    self.assertEqual(spy.call_count, 1)
            finally:
                window.dirty = False
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def test_ruby_validation_and_rich_legacy_save_offset_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg_path = base / "cfg.json"
            root = base / "ruby_proj"
            project, _, _, _, _ = self._sample_project(root)

            window = MakerWindow(config_path=cfg_path)
            try:
                window.set_project(root, project)
                window.select_node(project["nodes"][0]["id"])
                window.items_list.setCurrentRow(2)
                orig_text = project["nodes"][0]["items"][2]["text"]

                with (
                    patch.object(QInputDialog, "getText", return_value=("bad]reading", True)),
                    patch.object(QMessageBox, "warning") as warn_spy,
                ):
                    window.item_inspector._insert_ruby_tag()
                    self.assertEqual(warn_spy.call_count, 1)
                self.assertEqual(project["nodes"][0]["items"][2]["text"], orig_text)
            finally:
                window.dirty = False
                window.close()
                window.deleteLater()
                self.app.processEvents()

            game = compile_game(project, root)
            engine = StoryEngine(game)
            snap = engine.snapshot()
            snap["page_start_offset"] = 9999  # stale out-of-range offset on rich/interpolated line
            engine.restore(snap)
            self.assertEqual(engine.page_start_offset, 0)


if __name__ == "__main__":
    unittest.main()
