import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class BuildSafetyTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows batch")
    def test_refuses_portable_data_before_preparation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copyfile(ROOT / "BUILD_EXE.bat", root / "BUILD_EXE.bat")
            (root / "PREPARE_PROJECT.bat").write_text("@echo invoked > prepared.flag\nexit /b 1\n")
            for name in ("data/queue.json", "models/local/model.bin"):
                with self.subTest(name=name):
                    user_file = root / "dist/Audiotext" / name
                    user_file.parent.mkdir(parents=True)
                    user_file.write_bytes(b"user file")
                    run = subprocess.run(["cmd.exe", "/d", "/c", "BUILD_EXE.bat", "--no-pause"],
                                         cwd=root, capture_output=True, timeout=10)
                    self.assertNotEqual(run.returncode, 0)
                    self.assertFalse((root / "prepared.flag").exists())
                    self.assertEqual(user_file.read_bytes(), b"user file")
                    user_file.unlink()

    def test_installer_does_not_take_arbitrary_files_from_portable_root(self):
        script = (ROOT / "installer/Audiotext.iss").read_text(encoding="utf-8")
        sources = [line.split('"')[1] for line in script.splitlines() if line.startswith("Source:")]
        self.assertNotIn(r"..\dist\Audiotext\*", sources)
        for required in ("Audiotext.exe", "THIRD_PARTY_NOTICES.md", "LICENSE.txt", r"_internal\*"):
            self.assertIn("..\\dist\\Audiotext\\" + required, sources)
