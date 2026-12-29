import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from audiotext import engine, nvidia_runtime


class RuntimeAndPathTests(unittest.TestCase):
    def test_gui_local_path_is_accepted_by_engine(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            model = Path(temp_dir) / "model"
            model.mkdir()
            (model / "model.bin").write_bytes(b"x")
            (model / "config.json").write_text("{}", encoding="utf-8")
            resolved, origin = engine.resolve_model(
                {"model": {"name": "ignored", "local_path": str(model), "source": "auto"}}
            )
            self.assertEqual(Path(resolved), model.resolve())
            self.assertEqual(origin, "custom")

    def test_model_identity_is_exact_even_under_small_project(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve() / "small project" / "models"
            def create(folder):
                path = root / folder
                path.mkdir(parents=True)
                (path / "model.bin").touch()
                (path / "config.json").touch()
                return path
            large = create("Systran--faster-whisper-large-v3")
            create("faster-whisper-medium.en")
            config = {"model": {"download_root": str(root), "search_buzz_cache": False}}
            with mock.patch.object(engine, "common_buzz_model_roots", return_value=[]) as buzz:
                for name, result in (("small", "small"), ("medium", "medium"),
                                     ("Systran/faster-whisper-large-v3", str(large))):
                    with self.subTest(name=name):
                        config["model"]["name"] = name
                        self.assertEqual(engine.resolve_model(config)[0], result)
                small = create("models--Systran--faster-whisper-small/snapshots/abc")
                config["model"]["name"] = "small"
                self.assertEqual(engine.resolve_model(config)[0], str(small))
                buzz.assert_not_called()

    @unittest.skipUnless(engine.os.name == "nt", "Windows DLL search")
    def test_repeated_diagnostics_reuse_paths_and_load_reported_dlls(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            runtime = root / "runtime" / "cuda"
            runtime.mkdir(parents=True)
            for name in engine.CUDA_REQUIRED_DLLS:
                (runtime / name).touch()
            with mock.patch.object(engine, "APP_DIR", root), mock.patch.dict(
                engine.os.environ, PATH=str(root)), mock.patch.object(
                engine.ctypes, "WinDLL") as load, mock.patch.object(engine.os, "add_dll_directory") as register:
                report = engine.cuda_runtime_load_report({})
                before = engine.os.environ["PATH"], register.call_count, load.call_count
                for _ in range(5):
                    engine.cuda_runtime_load_report({})
                self.assertEqual(before, (engine.os.environ["PATH"], register.call_count, load.call_count))
                self.assertEqual([c.args[0] for c in load.call_args_list], list(report["found"].values()))

    def test_managed_runtime_is_first_search_path(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            runtime = root / "runtime" / "cuda"
            runtime.mkdir(parents=True)
            with mock.patch.object(engine, "APP_DIR", root):
                paths = engine.candidate_cuda_dirs({})
            self.assertTrue(paths)
            self.assertEqual(paths[0].resolve(), runtime.resolve())

    def test_runtime_report_finds_required_base_dlls(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            runtime = root / "runtime" / "cuda"
            runtime.mkdir(parents=True)
            for name in engine.CUDA_REQUIRED_DLLS:
                (runtime / name).write_bytes(b"fake")
            with mock.patch.object(engine, "APP_DIR", root):
                report = engine.cuda_runtime_report({})
            self.assertTrue(report["ok"])
            self.assertEqual(report["missing"], [])


    def test_extract_package_copies_bin_dlls_and_license(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            archive = root / "fake.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("package/bin/cublas64_12.dll", b"dll-a")
                zf.writestr("package/bin/helper.dll", b"dll-b")
                zf.writestr("package/include/ignored.dll", b"ignored")
                zf.writestr("package/LICENSE.txt", b"license")
            package = nvidia_runtime.RuntimePackage(
                key="test", version="1", relative_path="fake.zip",
                sha256="0" * 64, size=archive.stat().st_size, base_url="https://example.invalid/"
            )
            cuda = root / "cuda"
            licenses = root / "licenses"
            names = nvidia_runtime._extract_package(package, archive, cuda, licenses, None, None)
            self.assertEqual(names, ["cublas64_12.dll", "helper.dll"])
            self.assertTrue((cuda / "cublas64_12.dll").is_file())
            self.assertFalse((cuda / "ignored.dll").exists())
            self.assertEqual((licenses / "NVIDIA_test_1_LICENSE.txt").read_bytes(), b"license")

    def test_bootstrap_uses_complete_pinned_pair(self) -> None:
        self.assertEqual(
            nvidia_runtime.package_keys_for_missing(["cublas64_12.dll"]),
            ["cublas", "cudnn"],
        )
        self.assertEqual(nvidia_runtime.package_keys_for_missing([]), [])


if __name__ == "__main__":
    unittest.main()
