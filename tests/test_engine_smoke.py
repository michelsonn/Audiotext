import tempfile
import unittest
from pathlib import Path

from audiotext.engine import SegmentData, atomic_write_text, parse_srt, segments_to_srt


class EngineSmokeTests(unittest.TestCase):
    def test_srt_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "sample.srt"
            atomic_write_text(
                path,
                segments_to_srt([SegmentData(1, 0.0, 1.2, "Привет")]),
            )
            segments = parse_srt(path)
            self.assertEqual(len(segments), 1)
            self.assertEqual(segments[0].text, "Привет")


if __name__ == "__main__":
    unittest.main()
