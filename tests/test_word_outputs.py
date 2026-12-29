import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audiotext import engine


class WordExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "Мой.звонок.wav"
        self.source.write_bytes(b"test")
        self.base = self.source.with_suffix("")
        self.outputs = dict(txt=True, srt=True, json=True)
        self.config = {"transcription": {"word_timestamps": True}}
        self.segments = [engine.SegmentData(1, 0, 3, "Да, точно!", words=[
            dict(word=" Да,", start=0.125, end=0.38, probability=0.85),
            dict(word=" точно!", start=1.22, end=2.1, probability=0.99)])]

    def plan(self, words=True, force=False):
        return engine.plan_outputs(self.source, self.base, self.outputs, force, words)

    def test_all_seven_output_combinations(self):
        for mask in range(1, 8):
            with self.subTest(mask=mask):
                self.base = self.root / f"Тест.{mask}"
                self.outputs = {key: bool(mask & (1 << i)) for i, key in enumerate(("txt", "srt", "json"))}
                task = self.plan()
                payload = engine.build_json_payload(task, self.segments, self.config, "transcription")
                engine.write_requested_outputs(task, self.segments, payload)
                for ext, enabled in self.outputs.items():
                    self.assertEqual(engine.output_path(self.base, ".words."+ext).exists(), enabled)
                if mask & 1:
                    self.assertEqual(task.txt_path.read_text(encoding="utf8").splitlines(), [
                        "[00:00:00.125 --> 00:00:00.380] Да,",
                        "[00:00:01.220 --> 00:00:02.100] точно!"])
                if mask & 2:
                    self.assertEqual([(s.start, s.end, s.text) for s in engine.parse_srt(task.srt_path)],
                                     [(0.125, 0.38, "Да,"), (1.22, 2.1, "точно!")])
                if mask & 4:
                    self.assertEqual(engine.segments_from_json(task.json_path)[0], self.segments)
                self.assertEqual(self.plan().action, "skip")

    def test_plain_and_word_modes_coexist(self):
        normal = self.plan(False)
        payload = engine.build_json_payload(normal, self.segments, {}, "transcription")
        engine.write_requested_outputs(normal, self.segments, payload)
        original = [p.read_bytes() for p in (normal.txt_path, normal.srt_path, normal.json_path)]
        timed = self.plan()
        self.assertEqual(timed.action, "transcribe")
        data = engine.build_json_payload(timed, self.segments, self.config, "transcription")
        engine.write_requested_outputs(timed, self.segments, data)
        self.assertEqual(original, [p.read_bytes() for p in (normal.txt_path, normal.srt_path, normal.json_path)])
        self.assertEqual(normal.txt_path.read_text(encoding="utf8"), "Да, точно!")
        self.assertEqual(len(engine.parse_srt(normal.srt_path)), 1)
        timed.srt_path.unlink()
        self.assertEqual(self.plan().action, "regenerate_from_json")
        self.assertEqual(engine.process_task(self.plan(), None, self.config).status, "success")
        self.assertEqual(len(engine.parse_srt(timed.srt_path)), 2)

    def test_old_schema_two_can_recover_both_modes(self):
        normal = self.plan(False)
        payload = engine.build_json_payload(normal, self.segments, self.config, "transcription")
        engine.write_json(normal.json_path, payload)
        for mode in (False, True):
            task = self.plan(mode)
            self.assertEqual(task.action, "regenerate_from_json")
            self.assertEqual(engine.process_task(task, None, self.config).status, "success")
            self.assertEqual(len(engine.parse_srt(task.srt_path)), 2 if mode else 1)

    def test_missing_words_rejected_before_any_export(self):
        for bad in (None, [], [dict(word=" ", start=0, end=1)], [dict(word="x", start=1, end=0)]):
            task = self.plan()
            with self.assertRaises(ValueError):
                engine.write_requested_outputs(task, [engine.SegmentData(1, 0, 1, "a", words=bad)], {})
            self.assertFalse(task.txt_path.exists())

    def test_verified_silence(self):
        task = self.plan()
        engine.write_requested_outputs(task, [], engine.build_json_payload(task, [], self.config, "transcription"))
        self.assertEqual(task.txt_path.read_bytes(), b"")
        self.assertEqual(task.srt_path.read_bytes(), b"")
        self.assertEqual(self.plan().action, "skip")

    def test_portable_json_owner_moves_with_project(self):
        first = self.root / "one"
        second = self.root / "другое место"
        first.mkdir()
        self.source = first / "test.wav"
        self.source.touch()
        self.base = self.source.with_suffix("")
        with patch.object(engine, "APP_DIR", first):
            task = self.plan()
            engine.write_json(task.json_path, engine.build_json_payload(task, self.segments, self.config, "transcription"))
        first.rename(second)
        self.source = second / "test.wav"
        self.base = self.source.with_suffix("")
        with patch.object(engine, "APP_DIR", second):
            self.assertEqual(self.plan().action, "regenerate_from_json")
            other = second / "other.wav"
            other.touch()
            with self.assertRaisesRegex(ValueError, "другому"):
                engine.plan_outputs(other, self.base, self.outputs, True, True)

    def test_unrecognized_nonempty_output_requires_overwrite(self):
        for suffix, data in (
                (".words.srt", b"personal notes"),
                (".words.srt", b"1\n00:00:02,100 --> 00:00:01,000\nword"),
                (".words.srt", b"1\n00:00:00,100 --> 00:00:01,000\nword\n\n2\ninvalid"),
                (".words.txt", b"personal notes"),
                (".words.txt", b"\xff\xfeT\x00")):
            with self.subTest(suffix=suffix):
                path = engine.output_path(self.base, suffix)
                path.write_bytes(data)
                with self.assertRaisesRegex(ValueError, "перезапис"):
                    self.plan()
                self.assertEqual(path.read_bytes(), data)
                self.assertEqual(self.plan(force=True).action, "transcribe")
                path.unlink()

    def test_changes_during_processing_abort_export(self):
        for change in ("source", "new_result", "edited_result"):
            with self.subTest(change=change):
                self.base = self.root / change
                target = engine.output_path(self.base, ".words.srt")
                if change == "edited_result":
                    target.write_bytes(b"before")
                task = self.plan(force=change == "edited_result")
                if change == "source":
                    self.source.write_bytes(b"replacement recording")
                else:
                    target.write_bytes(b"my edits")
                data = engine.build_json_payload(task, self.segments, self.config, "transcription")
                with self.assertRaisesRegex(ValueError, "измен"):
                    engine.write_requested_outputs(task, self.segments, data)
                self.assertFalse(task.txt_path.exists())
                self.assertFalse(task.json_path.exists())
                if change != "source":
                    self.assertEqual(target.read_bytes(), b"my edits")
                    target.unlink()

    def test_long_valid_output_name(self):
        path = self.root / ("a" * 218 + ".txt")
        engine.atomic_write_text(path, "ok")
        self.assertEqual(path.read_bytes(), b"ok")

    def test_invalid_owner_is_not_a_path(self):
        task = self.plan()
        engine.write_json(task.json_path, {"source": {"path": 13}, "segments": []})
        with self.assertRaisesRegex(ValueError, "перезапис"):
            self.plan()
        self.assertEqual(self.plan(force=True).action, "transcribe")
