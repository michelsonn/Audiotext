import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from audiotext import engine

try:
    from audiotext import app
except ModuleNotFoundError as exc:
    if exc.name != "PySide6":
        raise
    app = None


class OutputTests(unittest.TestCase):
    def test_invalid_json_shapes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "call.segments.json"
            for data in ([], None, {"segments": [{}]}, {"segments": [{"start": 5, "end": 1, "text": "x"}]}):
                with self.subTest(data=data):
                    path.write_text(json.dumps(data))
                    self.assertFalse(engine.is_valid_json(path))

    def test_auto_and_word_times_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "sample.wav"
            source.touch()
            task = engine.Task(source, source.with_suffix(""), source.with_suffix(".txt"),
                               source.with_suffix(".srt"), source.with_suffix(".segments.json"),
                               True, True, True, "transcribe", source.name, None, None)
            runtime = engine.ModelRuntime({"transcription": {"language": "auto", "word_timestamps": True}}, 1, False)
            class ModelFloat(float):
                pass
            word = SimpleNamespace(word=" Привет", start=ModelFloat(0.2), end=ModelFloat(0.8), probability=0.9)
            segment = SimpleNamespace(text=" Привет", start=0, end=1, words=[word])
            info = SimpleNamespace(duration=1, language="ru", duration_after_vad=1)
            with patch.object(runtime, "model") as model:
                model.transcribe.return_value = (iter([segment]), info)
                result = runtime.transcribe(task)
            self.assertEqual(result.status, "success", result.message)
            self.assertIsNone(model.transcribe.call_args.kwargs["language"])
            self.assertTrue(model.transcribe.call_args.kwargs["word_timestamps"])
            segments, payload = engine.segments_from_json(task.json_path)
            self.assertEqual(payload["schema_version"], 2)
            self.assertEqual(payload["transcription"]["detected_language"], "ru")
            self.assertEqual(segments[0].words[0]["start"], 0.2)


@unittest.skipIf(app is None, "PySide6 required for GUI queue tests")
class QueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.qt = app.QApplication.instance() or app.QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.rows = []
        for name in ("call.client.wav", "call.manager.wav", "other.wav"):
            source = self.root / name
            source.touch()
            self.rows.append(app.QueueItem(source, source.with_suffix("")))
        self.worker = app.ProcessingThread(self.rows, {}, 1, False, dict(txt=True, srt=False, json=False), False)

    def test_dotted_names_and_empty_text(self):
        task = self.worker._task(self.rows[0])
        self.assertEqual(task.txt_path.name, "call.client.txt")
        task.txt_path.touch()
        self.assertEqual(self.worker._task(self.rows[0]).action, "transcribe")

    def test_restore_text_from_verified_json(self):
        task = self.worker._task(self.rows[0])
        payload = engine.build_json_payload(task, [engine.SegmentData(1, 0, 1, "Да")], {}, "transcription")
        engine.write_json(task.json_path, payload)
        self.assertEqual(self.worker._task(self.rows[0]).action, "regenerate_from_json")

    def test_stop_only_finishes_active_job(self):
        started = []
        entered = threading.Event()
        finish = threading.Event()

        def process(task, *_args):
            started.append(task.source)
            entered.set()
            finish.wait(3)
            return engine.TaskResult(task.source, task.output_base, "success", "transcribe", 0)
        with patch.object(engine, "process_task", side_effect=process):
            self.worker.start()
            try:
                self.assertTrue(entered.wait(3))
                # The worker has submitted the active file and is waiting for capacity.
                time.sleep(0.05)
                self.worker.request_soft_stop()
            finally:
                finish.set()
                self.assertTrue(self.worker.wait(3000))
        self.assertEqual(started, [self.rows[0].source])

    def window(self):
        for name in ("data_root", "models_root"):
            context = patch.object(app, name, return_value=self.root)
            context.start()
            self.addCleanup(context.stop)
        settings = app.QSettings(str(self.root / "settings.ini"), app.QSettings.IniFormat)
        context = patch.object(app, "portable_settings", return_value=settings)
        context.start()
        self.addCleanup(context.stop)
        self.win = app.MainWindow()
        self.addCleanup(self.win.tray.hide)
        return self.win

    def pump(self, predicate):
        timeout = time.monotonic() + 5
        while not predicate() and time.monotonic() < timeout:
            self.qt.processEvents()
            time.sleep(0.005)
        self.assertTrue(predicate())

    def test_clear_while_running_addresses_source(self):
        window = self.window()
        window.items = self.rows
        self.rows[0].status = "done"
        window.refresh_table()
        window.txt.setChecked(True)
        window.workers.setValue(1)
        finish = threading.Event()
        def process(task, *_args):
            finish.wait(3)
            return engine.TaskResult(task.source, task.output_base, "success", "transcribe", 0, task.source.name)
        with patch.object(window, "_windows_runtime_ready_or_install", return_value=True), patch.object(
            engine, "process_task", side_effect=process):
            window.start_btn.click()
            try:
                self.pump(lambda: self.rows[1].status == "running")
                window.clear_done_btn.click()
            finally:
                finish.set()
            self.pump(window.start_btn.isEnabled)
        self.assertEqual([(q.status, q.message) for q in window.items],
                         [("done", q.source.name) for q in self.rows[1:]])

    def test_invalid_file_does_not_block_json_recovery_or_require_gpu(self):
        w = self.window()
        w.items = self.rows[:2]
        for q in w.items:
            task = self.worker._task(q)
            engine.write_json(task.json_path, engine.build_json_payload(task, [], {}, "transcription"))
        engine.output_path(w.items[0].output_base, ".segments.json").write_text("[]")
        w.txt.setChecked(True)
        w.js.setChecked(True)
        w.refresh_table()
        with patch.object(w, "_windows_runtime_ready_or_install") as gpu, patch.object(app.QMessageBox,"warning"):
            w.start_btn.click()
            self.pump(w.start_btn.isEnabled)
        gpu.assert_not_called()
        self.assertEqual([q.status for q in w.items], ["error","done"])
        valid = w.items[1]
        self.assertEqual(engine.output_path(valid.output_base, ".txt").read_bytes(), b"")
        self.assertEqual(self.worker._task(valid).action, "skip")
        w.table.selectRow(1)
        with patch.object(w, "launch") as launch:
            w.retry_selected.click()
            self.assertEqual(launch.call_args.args[0], [valid])
            w.retry_errors.click()
            self.assertEqual(launch.call_args.args[0], [w.items[0]])
        w.clear_done()
        self.assertEqual([q.status for q in w.items], ["error"])

    def test_collision_even_with_completed_row_and_empty_folder_controls(self):
        w = self.window()
        a = self.rows[0]
        b = a.source.with_suffix(".mp3")
        b.touch()
        w.enqueue_paths([a.source, b])
        w.items[0].status = "done"
        w.txt.setChecked(True)
        with patch.object(app.QMessageBox, "warning") as warn:
            w.start_btn.click()
            text = warn.call_args.args[-1]
            self.assertIn(a.source.name, text)
            self.assertIn(b.name, text)
            self.assertIsNone(w.worker_thread)
            w.items = []
            w.source_edit.clear()
            w.scan_btn.click()
            w.source_edit.setText(str(self.root))
            w.output_mode.setCurrentIndex(1)
            w.output_edit.clear()
            w.scan_btn.click()
            self.assertFalse(w.items)
            self.assertEqual(warn.call_count, 3)

    def test_declined_runtime_leaves_waiting_queue(self):
        w = self.window()
        w.items = self.rows
        w.refresh_table()
        w.txt.setChecked(True)
        with patch.object(w, "_windows_runtime_ready_or_install", return_value=False), patch.object(engine, "process_task") as process:
            w.start_btn.click()
            self.pump(w.start_btn.isEnabled)
        process.assert_not_called()
        self.assertTrue(all(q.status == "waiting" for q in w.items))

    def test_legacy_queue_restore_and_overwrite_ready(self):
        w = self.window()
        rows = self.rows[:2]
        path = engine.output_path(rows[0].output_base, ".txt")
        path.write_text("ready", encoding="utf-8")
        legacy = [{"source": str(q.source), "output_base": str(q.output_base), "status": s}
                  for q, s in zip(rows, ("done", "running"))]
        (self.root / "queue.json").write_text(json.dumps(legacy), encoding="utf-8")
        with patch.object(app.QMessageBox, "question", return_value=app.QMessageBox.Yes):
            w.restore_state()
        self.assertEqual([q.status for q in w.items], ["done", "waiting"])
        self.assertEqual(w._default_items(), [w.items[1]])
        w.force.setChecked(True)
        self.assertEqual(w._default_items(), w.items)
        w.save_queue()
        self.assertEqual(path.read_text(encoding="utf-8"), "ready")

    def test_mirror_model_selection_and_word_controls(self):
        w = self.window()
        w.source_edit.setText(str(self.root))
        w.output_mode.setCurrentIndex(1)
        w.output_edit.setText(str(self.root / "вывод"))
        w.scan_folder()
        self.assertEqual(w.items[0].output_base.parent, self.root / "вывод")
        self.assertFalse(w.words.isChecked())
        w.words.click()
        self.assertFalse(w.js.isChecked())
        w.txt.click()
        self.assertTrue(w.build_config()["transcription"]["word_timestamps"])
        self.assertIn(".words.txt", w.plan_label.text())
        w.js.click()
        w.js.click()
        self.assertTrue(w.words.isChecked())
        w.items[0].status = "done"
        self.assertIn(w.items[0], w._default_items())
        w.items[0].word_times = True
        self.assertNotIn(w.items[0], w._default_items())
        w.settings.setValue("model_path", str(self.root))
        w.load_main_models()
        self.assertEqual(w.build_config()["model"]["local_path"], str(self.root))
        w.model.setCurrentIndex(w.model.findData("small"))
        self.assertEqual(w.build_config()["model"]["name"], "small")
        self.assertFalse(w.build_config()["model"]["local_path"])
        self.assertIn("small", w.plan_label.text())

    def test_portable_queue_and_settings(self):
        w = self.window()
        old = self.root / "old"
        new = self.root / "переехали"
        outside = self.rows[1].source
        old.mkdir()
        with patch.object(engine, "APP_DIR", old), patch.object(app, "app_root", return_value=old):
            app.relocate_settings(w.settings)
            w.settings.setValue("last_source", str(outside.parent))
            w.settings.setValue("model_path", str(old / "models" / "local"))
            w.items = [app.QueueItem(old / "a.wav", old / "out" / "a", "done", 100, "", True)]
            w.items[0].source.touch()
            engine.atomic_write_text(old / "out" / "a.words.txt", "ready")
            w.save_queue()
        old.rename(new)
        with patch.object(engine, "APP_DIR", new), patch.object(app, "app_root", return_value=new):
            app.relocate_settings(w.settings)
            self.assertEqual(w.settings.value("last_source"), str(outside.parent))
            self.assertEqual(w.settings.value("model_path"), str(new / "models" / "local"))
            w.restore_state()
            self.assertEqual(w.items[0].source, new / "a.wav")
            self.assertEqual(w.items[0].output_base, new / "out" / "a")
            self.assertTrue(w.items[0].word_times)
            with self.assertRaises(ValueError):
                app.restore_path("@app/../outside.wav")

    def test_queue_atomic_write_and_bad_snapshot_recovery(self):
        w = self.window()
        path = self.root / "queue.json"
        w.items = self.rows
        w.save_queue()
        before = path.read_bytes()
        with patch("audiotext.engine.os.replace", side_effect=OSError("disk full")):
            w.save_queue()
        self.assertEqual(path.read_bytes(), before)
        path.write_text("[{")
        with patch.object(app.QMessageBox, "warning") as warn:
            w.restore_state()
        warn.assert_called_once()
        self.assertEqual(next(self.root.glob("queue.recovery-*.json")).read_text(), "[{")

    def test_legacy_words_upgrade_and_foreign_owner(self):
        row = self.rows[0]
        task = self.worker._task(row)
        payload = engine.build_json_payload(task, [], {}, "transcription")
        engine.write_json(task.json_path, payload)
        self.worker.outputs["json"] = True
        self.worker.config["transcription"] = {"word_timestamps": True}
        separate = self.worker._task(row)
        self.assertNotEqual(separate.json_path, task.json_path)
        self.assertEqual(separate.action, "transcribe")
        engine.write_json(separate.json_path, payload)
        with self.assertRaisesRegex(ValueError, "пословных"):
            self.worker._task(row)
        self.worker.force = True
        self.assertTrue(self.worker._task(row).needs_json)
        payload["source"]["path"] = str(self.rows[1].source)
        engine.write_json(separate.json_path, payload)
        with self.assertRaisesRegex(ValueError, "другому"):
            self.worker._task(row)



    def test_restore_after_disconnect_and_missing_output(self):
        w = self.window()
        missing, ready, lost = self.rows
        ready.status = lost.status = "done"
        engine.atomic_write_text(engine.output_path(ready.output_base, ".txt"), "text")
        w.items = self.rows
        w.save_queue()
        missing.source.unlink()
        with patch.object(app.QMessageBox, "question", return_value=app.QMessageBox.Yes):
            w.restore_state()
            self.assertEqual([(q.source, q.status) for q in w.items], [
                (missing.source, "error"), (ready.source, "done"), (lost.source, "waiting")])
            self.assertIn(missing.source.name, w.items[0].message)
            w.save_queue()
            missing.source.touch()
            w.restore_state()
            self.assertEqual(w.items[0].source, missing.source)
            self.assertIn(w.items[0], w._default_items())

    def test_stop_during_preparation_never_starts_next_task(self):
        plan = engine.plan_outputs
        def prepare(*args):
            task = plan(*args)
            self.worker.request_soft_stop()
            return task
        with patch.object(engine, "plan_outputs", prepare), patch.object(engine, "process_task") as process:
            self.worker.run()
        process.assert_not_called()

    def test_declined_retry_preserves_error(self):
        w = self.window()
        row = self.rows[0]
        row.status, row.message, row.progress = "error", "previous failure", 100
        w.items = [row]
        w.refresh_table()
        w.txt.setChecked(True)
        with patch.object(w, "_windows_runtime_ready_or_install", return_value=False), patch.object(
                app.QMessageBox, "warning") as warning:
            w.retry_errors.click()
            self.pump(w.start_btn.isEnabled)
        self.assertEqual((row.status, row.message), ("error", "previous failure"))
        warning.assert_not_called()

    def test_runtime_recheck_failure_unblocks_worker(self):
        w = self.window()
        w.worker_thread = self.worker
        with patch.object(app.QMessageBox, "critical"), patch.object(app.QMessageBox, "information") as info, patch.object(
                engine, "cuda_runtime_load_report", side_effect=OSError("cannot load")):
            w._runtime_install_done("")
        self.assertTrue(self.worker.runtime_ready.is_set())
        self.assertFalse(self.worker.runtime_allowed)
        info.assert_not_called()

    def test_bad_numeric_preferences_do_not_prevent_startup(self):
        settings = app.QSettings(str(self.root / "settings.ini"), app.QSettings.IniFormat)
        settings.setValue("workers", "oops")
        settings.setValue("table_column_0", "oops")
        settings.setValue("table_column_1", 210)
        settings.sync()
        w = self.window()
        self.assertEqual(w.workers.value(), 2)
        self.assertEqual(w.table.columnWidth(0), 360)
        self.assertEqual(w.table.columnWidth(1), 210)

    def test_saving_language_keeps_current_model(self):
        w = self.window()
        w.model.setCurrentIndex(w.model.findData("small"))
        def save(dialog):
            dialog.ui_lang.setCurrentIndex(1)
            dialog.save()
            return dialog.result()
        with patch.object(app.SettingsDialog, "exec", save):
            w.open_settings()
        self.assertEqual(w.lang, "en")
        self.assertEqual(w.build_config()["model"]["name"], "small")
        dialog = app.SettingsDialog(w.settings, w)
        self.assertEqual(dialog.tabs.tabText(2), "Diagnostics")

    def test_log_of_restored_error_belongs_to_failed_run(self):
        w = self.window()
        w.items = self.rows[:1]
        w.refresh_table()
        w.txt.setChecked(True)
        original = self.root / "logs" / "original.log"
        original.parent.mkdir()
        original.touch()
        with patch.object(app, "CURRENT_LOG_PATH", original), patch.object(
                w, "_windows_runtime_ready_or_install", return_value=True), patch.object(
                engine, "process_task", return_value=engine.TaskResult(
                    w.items[0].source, w.items[0].output_base, "error", "transcribe", 0, "test")), patch.object(
                app.QMessageBox, "warning"):
            w.start_processing()
            self.pump(w.start_btn.isEnabled)
        with patch.object(app.QMessageBox, "question", return_value=app.QMessageBox.Yes), patch.object(
                app, "latest_log_path", return_value=self.root / "different.log"):
            w.restore_state()
            dialog = app.ErrorDetailsDialog(w.items[0], w)
            self.assertIn(str(original), dialog.findChild(app.QPlainTextEdit).toPlainText())

    def test_restore_unusual_stems_never_changes_destination(self):
        w = self.window()
        for name in ("..wav", "...wav", "call.client.wav"):
            with self.subTest(name=name):
                path = self.root / name
                path.touch()
                w.items = [app.QueueItem(path, path.with_suffix(""))]
                w.save_queue()
                with patch.object(app.QMessageBox, "question", return_value=app.QMessageBox.Yes):
                    w.restore_state()
                self.assertEqual(engine.output_path(w.items[0].output_base, ".txt"), path.with_suffix(".txt"))

    def test_json_only_has_no_words_text_collision(self):
        a = self.root / "x.wav"
        b = self.root / "x.words.wav"
        for p in (a, b):
            p.touch()
            task = engine.plan_outputs(p, p.with_suffix(""), {"txt": False, "srt": False, "json": True}, False)
            engine.write_json(task.json_path, engine.build_json_payload(task, [], {}, "transcription"))
        w = self.window()
        w.enqueue_paths([a, b])
        w.js.click()
        with patch.object(app.QMessageBox, "warning") as warning:
            w.start_processing()
            self.pump(w.start_btn.isEnabled)
            warning.assert_not_called()
        self.assertEqual([q.status for q in w.items], ["done", "done"])

    def test_english_dialog_labels_and_error_details(self):
        w = self.window()
        w.lang = "en"
        dialog = app.SettingsDialog(w.settings, w)
        self.assertEqual(dialog.download_btn.text(), "Download selected model")
        error = app.ErrorDetailsDialog(self.rows[0], w)
        self.assertIn("Error", error.windowTitle())
        self.assertIn("File:", error.findChild(app.QPlainTextEdit).toPlainText())

    def test_quit_waits_for_model_download(self):
        w = self.window()
        dialog = app.SettingsDialog(w.settings, w)
        done = threading.Event()
        with patch.object(app.ModelDownloadThread, "run", lambda _: done.wait(3)), patch.object(
                app.QApplication, "quit") as quit_app:
            dialog.download_model()
            try:
                w.quit_safely()
                quit_app.assert_not_called()
            finally:
                done.set()
                dialog.dl.wait(3000)
            self.pump(lambda: quit_app.called)
