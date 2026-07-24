import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from audiotext.engine import ModelRuntime, Task


class _FakeModel:
    def transcribe(self, *_args, **_kwargs):
        segments = iter(
            [
                SimpleNamespace(
                    start=0.0,
                    end=10.0,
                    text=" Первая реплика",
                    avg_logprob=-0.1,
                    no_speech_prob=0.0,
                    compression_ratio=1.0,
                    temperature=0.0,
                ),
                SimpleNamespace(
                    start=10.0,
                    end=50.0,
                    text=" Вторая реплика",
                    avg_logprob=-0.1,
                    no_speech_prob=0.0,
                    compression_ratio=1.0,
                    temperature=0.0,
                ),
                SimpleNamespace(
                    start=50.0,
                    end=100.0,
                    text=" Третья реплика",
                    avg_logprob=-0.1,
                    no_speech_prob=0.0,
                    compression_ratio=1.0,
                    temperature=0.0,
                ),
            ]
        )
        info = SimpleNamespace(duration=100.0, duration_after_vad=100.0)
        return segments, info


class ProgressTests(unittest.TestCase):
    def test_transcription_progress_is_monotonic(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "sample.wav"
            source.write_bytes(b"fake")
            base = root / "sample"
            task = Task(
                source=source,
                output_base=base,
                txt_path=base.with_suffix(".txt"),
                srt_path=base.with_suffix(".srt"),
                json_path=base.with_suffix(".segments.json"),
                needs_txt=False,
                needs_srt=False,
                needs_json=False,
                action="transcribe",
                relative_path=source.name,
                batch_number=None,
                channel=None,
            )
            config = {
                "model": {"name": "fake", "device": "cuda", "compute_type": "float16"},
                "transcription": {
                    "language": "ru",
                    "task": "transcribe",
                    "beam_size": 5,
                    "best_of": 5,
                    "temperature": [0.0],
                    "condition_on_previous_text": True,
                    "vad": {"parameters": {}},
                },
            }
            runtime = ModelRuntime(config, workers=1, vad_enabled=False)
            runtime.model = _FakeModel()
            runtime.model_reference = "fake"
            observed: list[int] = []

            result = runtime.transcribe(task, observed.append)

            self.assertEqual(result.status, "success")
            self.assertEqual(observed, sorted(observed))
            self.assertGreater(len(observed), 3)
            self.assertEqual(observed[-1], 100)
            self.assertIn(95, observed)
            self.assertIn(97, observed)


if __name__ == "__main__":
    unittest.main()
