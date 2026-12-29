import os
import subprocess
import tempfile
import unittest
import venv
from pathlib import Path

from tools import portable_project


class PortableTests(unittest.TestCase):
    def test_external_and_project_paths(self):
        old = Path.cwd() / "one"
        new = Path.cwd() / "two"
        self.assertEqual(portable_project.rebased(old / "models" / "test", old, new), new / "models" / "test")
        other = old.with_name("one-other") / "external"
        self.assertEqual(portable_project.rebased(other, old, new), other)

    @unittest.skipUnless(os.name == "nt", "Windows Python launchers")
    def test_move_with_spaces_and_non_latin_name_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "original"
            venv.EnvBuilder(with_pip=True).create(root / ".buildenv")
            for folder in ("Другой каталог", "final"):
                dest = root.with_name(folder)
                root.rename(dest)
                root = dest.resolve()
                portable_project.prepare(root)
                env = root / ".buildenv"
                files = [env / name for name in ("pyvenv.cfg", "Scripts/activate.bat", "Scripts/pip.exe")]
                snapshot = [p.read_bytes() for p in files]
                portable_project.prepare(root)
                self.assertEqual(snapshot, [p.read_bytes() for p in files])
                self.assertIn(str(env).encode(), snapshot[1])
                self.assertIn(str(env).encode(), snapshot[2])
                pip = subprocess.run([env / "Scripts/pip.exe", "--version"], check=True,
                                     env=dict(os.environ, PYTHONIOENCODING="utf-8"), stdout=subprocess.PIPE)
                self.assertIn(str(env).encode(), pip.stdout)
                subprocess.run([env / "Scripts/python.exe", "-c",
                                "import sys;assert sys.prefix==sys.argv[1]", str(env)], check=True)
