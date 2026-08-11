from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audiotext import nvidia_runtime


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare the pinned Audiotext NVIDIA Windows runtime")
    parser.add_argument("--keep-archives", action="store_true", help="Keep downloaded NVIDIA ZIP archives in data/cache")
    args = parser.parse_args()

    runtime_dir = ROOT / "runtime" / "cuda"
    cache_dir = ROOT / "data" / "cache" / "nvidia_runtime"

    def status(text: str) -> None:
        print(text, flush=True)

    last_percent = -1

    def progress(done: int, total: int) -> None:
        nonlocal last_percent
        percent = int(done * 100 / total) if total else 0
        if percent != last_percent:
            print(f"\rDownload: {percent:3d}%", end="", flush=True)
            last_percent = percent

    manifest = nvidia_runtime.install_runtime(
        runtime_dir,
        cache_dir,
        missing_dlls=nvidia_runtime.REQUIRED_DLLS,
        progress=progress,
        status=status,
        keep_archives=args.keep_archives,
    )
    print("\nREADY:", runtime_dir)
    print("Packages:", ", ".join(f"{p['key']} {p['version']}" for p in manifest["packages"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
