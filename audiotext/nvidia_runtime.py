from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

# Pinned NVIDIA redistributables. Keeping these versions fixed makes a release
# reproducible and avoids silently changing the CUDA runtime under users.
NVIDIA_BASE_CUDA = "https://developer.download.nvidia.com/compute/cuda/redist/"
NVIDIA_BASE_CUDNN = "https://developer.download.nvidia.com/compute/cudnn/redist/"


@dataclass(frozen=True)
class RuntimePackage:
    key: str
    version: str
    relative_path: str
    sha256: str
    size: int
    base_url: str

    @property
    def url(self) -> str:
        return self.base_url + self.relative_path

    @property
    def filename(self) -> str:
        return Path(self.relative_path).name


PACKAGES = {
    "cublas": RuntimePackage(
        key="cublas",
        version="12.8.4.1",
        relative_path="libcublas/windows-x86_64/libcublas-windows-x86_64-12.8.4.1-archive.zip",
        sha256="57a470112cec7e112c95253dde8b3c7184d795dbd92b0bde77a4cb7f8c94c8aa",
        size=563_660_944,
        base_url=NVIDIA_BASE_CUDA,
    ),
    "cudnn": RuntimePackage(
        key="cudnn",
        version="9.10.2.21",
        relative_path="cudnn/windows-x86_64/cudnn-windows-x86_64-9.10.2.21_cuda12-archive.zip",
        sha256="c1a4567d822ebda7373fa1f19255dff4942302de741f830160b6c7d1fb31af23",
        size=683_336_095,
        base_url=NVIDIA_BASE_CUDNN,
    ),
}

CUBLAS_DLLS = (
    "cublas64_12.dll",
    "cublasLt64_12.dll",
)

# cuDNN 9 is split into several DLLs on Windows. Keeping the whole set together
# prevents a misleading situation where cudnn64_9.dll exists but one of its
# runtime components is missing.
CUDNN_DLLS = (
    "cudnn64_9.dll",
    "cudnn_adv64_9.dll",
    "cudnn_cnn64_9.dll",
    "cudnn_engines_precompiled64_9.dll",
    "cudnn_engines_runtime_compiled64_9.dll",
    "cudnn_graph64_9.dll",
    "cudnn_heuristic64_9.dll",
    "cudnn_ops64_9.dll",
)

REQUIRED_DLLS = CUBLAS_DLLS + ("cudnn64_9.dll",)
VC_REDIST_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"

ProgressCallback = Callable[[int, int], None]
StatusCallback = Callable[[str], None]
CancelCallback = Callable[[], bool]


class RuntimeInstallCancelled(RuntimeError):
    pass


def package_keys_for_missing(missing: Iterable[str]) -> list[str]:
    # If Audiotext needs to bootstrap its own runtime, install both pinned
    # components together. Mixing a managed cuBLAS with an unrelated system
    # cuDNN (or vice versa) is exactly the kind of version drift this manager
    # is intended to eliminate.
    return ["cublas", "cudnn"] if list(missing) else []


def visual_cpp_runtime_available() -> bool:
    if os.name != "nt":
        return True
    import ctypes

    for dll in ("vcruntime140.dll", "msvcp140.dll"):
        try:
            ctypes.WinDLL(dll)
        except OSError:
            return False
    return True


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _download_with_resume(
    package: RuntimePackage,
    target: Path,
    completed_before: int,
    total_all: int,
    progress: ProgressCallback | None,
    status: StatusCallback | None,
    cancelled: CancelCallback | None,
) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    existing = part.stat().st_size if part.exists() else 0
    if existing > package.size:
        part.unlink(missing_ok=True)
        existing = 0

    if status:
        status(f"Скачивание NVIDIA {package.key} {package.version}…")

    headers = {"User-Agent": "Audiotext/1.3.0"}
    if existing:
        headers["Range"] = f"bytes={existing}-"

    request = urllib.request.Request(package.url, headers=headers)
    try:
        response = urllib.request.urlopen(request, timeout=60)
    except urllib.error.HTTPError as exc:
        # Some mirrors may ignore/deny Range. Retry cleanly once.
        if existing and exc.code in (400, 404, 416):
            part.unlink(missing_ok=True)
            existing = 0
            request = urllib.request.Request(package.url, headers={"User-Agent": "Audiotext/1.3.0"})
            response = urllib.request.urlopen(request, timeout=60)
        else:
            raise

    with response:
        # If the server ignored Range and sent HTTP 200, restart the partial file.
        if existing and getattr(response, "status", None) == 200:
            existing = 0
            part.unlink(missing_ok=True)
        mode = "ab" if existing else "wb"
        downloaded = existing
        with part.open(mode) as fh:
            while True:
                if cancelled and cancelled():
                    raise RuntimeInstallCancelled("Установка CUDA runtime отменена пользователем")
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                downloaded += len(chunk)
                if progress:
                    progress(min(completed_before + downloaded, total_all), total_all)

    if part.stat().st_size != package.size:
        raise RuntimeError(
            f"Неверный размер {package.filename}: {part.stat().st_size} байт, ожидалось {package.size}"
        )
    if status:
        status(f"Проверка SHA-256 NVIDIA {package.key}…")
    digest = sha256_file(part)
    if digest.casefold() != package.sha256.casefold():
        part.unlink(missing_ok=True)
        raise RuntimeError(
            f"Контрольная сумма {package.filename} не совпала. Файл удалён; повторите загрузку."
        )
    os.replace(part, target)


def _extract_package(
    package: RuntimePackage,
    archive: Path,
    staging_cuda: Path,
    staging_licenses: Path,
    status: StatusCallback | None,
    cancelled: CancelCallback | None,
) -> list[str]:
    if status:
        status(f"Распаковка NVIDIA {package.key}…")
    extracted: list[str] = []
    license_written = False
    with zipfile.ZipFile(archive) as zf:
        for member in zf.infolist():
            if cancelled and cancelled():
                raise RuntimeInstallCancelled("Установка CUDA runtime отменена пользователем")
            if member.is_dir():
                continue
            normalized = member.filename.replace("\\", "/")
            lower = normalized.casefold()
            basename = Path(normalized).name
            if lower.endswith(".dll") and "/bin/" in lower:
                dest = staging_cuda / basename
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member) as src, dest.open("wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                extracted.append(basename)
            elif not license_written and basename.casefold() == "license.txt":
                staging_licenses.mkdir(parents=True, exist_ok=True)
                dest = staging_licenses / f"NVIDIA_{package.key}_{package.version}_LICENSE.txt"
                with zf.open(member) as src, dest.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                license_written = True
    if not extracted:
        raise RuntimeError(f"В {package.filename} не найдены DLL в каталоге bin")
    return sorted(set(extracted), key=str.casefold)


def install_runtime(
    runtime_dir: Path,
    cache_dir: Path,
    missing_dlls: Iterable[str] | None = None,
    progress: ProgressCallback | None = None,
    status: StatusCallback | None = None,
    cancelled: CancelCallback | None = None,
    keep_archives: bool = False,
) -> dict:
    """Download, verify and install the pinned Windows CUDA runtime.

    Files are first extracted into a staging directory. Existing runtime files
    are only replaced after every selected archive passed SHA-256 verification
    and extraction succeeded.
    """
    runtime_dir = Path(runtime_dir)
    cache_dir = Path(cache_dir)
    runtime_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    keys = package_keys_for_missing(missing_dlls or REQUIRED_DLLS)
    selected = [PACKAGES[key] for key in keys]
    total = sum(pkg.size for pkg in selected)
    completed = 0
    archives: dict[str, Path] = {}

    for package in selected:
        archive = cache_dir / package.filename
        valid_cached = archive.exists() and archive.stat().st_size == package.size
        if valid_cached:
            if status:
                status(f"Проверка кэша NVIDIA {package.key}…")
            valid_cached = sha256_file(archive).casefold() == package.sha256.casefold()
        if not valid_cached:
            archive.unlink(missing_ok=True)
            _download_with_resume(package, archive, completed, total, progress, status, cancelled)
        completed += package.size
        if progress:
            progress(completed, total)
        archives[package.key] = archive

    parent = runtime_dir.parent
    staging_root = Path(tempfile.mkdtemp(prefix=".cuda-staging-", dir=str(parent)))
    staging_cuda = staging_root / "cuda"
    staging_licenses = staging_root / "licenses"
    extracted_by_package: dict[str, list[str]] = {}
    try:
        for package in selected:
            extracted_by_package[package.key] = _extract_package(
                package, archives[package.key], staging_cuda, staging_licenses, status, cancelled
            )

        # Validate the complete managed runtime after combining new and existing DLLs.
        available = {p.name.casefold() for p in runtime_dir.glob("*.dll")}
        available.update(p.name.casefold() for p in staging_cuda.glob("*.dll"))
        still_missing = [name for name in REQUIRED_DLLS if name.casefold() not in available]
        if still_missing:
            raise RuntimeError(
                "После распаковки отсутствуют CUDA DLL: " + ", ".join(still_missing)
            )

        runtime_dir.mkdir(parents=True, exist_ok=True)
        for src in staging_cuda.glob("*.dll"):
            os.replace(src, runtime_dir / src.name)

        licenses_dir = parent / "licenses"
        licenses_dir.mkdir(parents=True, exist_ok=True)
        for src in staging_licenses.glob("*"):
            os.replace(src, licenses_dir / src.name)

        manifest = {
            "schema": 1,
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "packages": [
                {
                    "key": pkg.key,
                    "version": pkg.version,
                    "url": pkg.url,
                    "sha256": pkg.sha256,
                    "size": pkg.size,
                    "files": extracted_by_package[pkg.key],
                }
                for pkg in selected
            ],
            "required_dlls": list(REQUIRED_DLLS),
        }
        (runtime_dir / "runtime-manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)
        if not keep_archives:
            for archive in archives.values():
                archive.unlink(missing_ok=True)

    if status:
        status("NVIDIA CUDA runtime установлен")
    return manifest
