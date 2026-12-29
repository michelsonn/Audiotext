"""Refresh Windows venv launchers after moving a project. No downloads or global settings."""
from __future__ import annotations

import base64
import csv
import hashlib
import os
from pathlib import Path
import re
import sys
import tempfile
import zipfile
from importlib.metadata import distributions

ROOT = Path(__file__).resolve().parents[1]
PYTHON_DIR = Path("data/asr-probe-work/python")


def rebased(path: Path, old: Path, new: Path) -> Path:
    if path.is_relative_to(old):
        relative = path.relative_to(old)
        if ".." not in relative.parts:
            return new / relative
    return path


def digest(data):
    value = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=")
    return "sha256=" + value.decode("ascii")


def launcher_changes(env, old_env):
    """Rebuild installed pip entry points with pip's own launcher generator."""
    site = env / "Lib/site-packages"
    if not (site / "pip").is_dir():
        return {}
    sys.path.insert(0, str(site))
    try:
        from pip._vendor.distlib.scripts import ScriptMaker, enquote_executable
    finally:
        sys.path.pop(0)
    changes = {}
    with tempfile.TemporaryDirectory() as tmp:
        maker = ScriptMaker(None, tmp)
        maker.variants = {""}
        maker.executable = enquote_executable(str(env / "Scripts/python.exe"))
        for dist in distributions(path=[str(site)]):
            entries = {ep.name.lower(): ep for ep in dist.entry_points
                       if ep.group in ("console_scripts", "gui_scripts")}
            if not entries:
                continue
            for entry in dist.files or ():
                if not str(entry).startswith("../../Scripts/") or entry.suffix != ".exe":
                    continue
                path = env / "Scripts" / entry.name
                if not path.is_file():
                    continue
                original = path.read_bytes()
                if str(old_env).casefold().encode() not in original.lower() and str(old_env).encode() not in original:
                    continue
                ep = entries.get(entry.stem.lower())
                if not ep and re.fullmatch(r"pip3\.\d+", entry.stem):
                    ep = entries.get("pip")
                if not ep:
                    continue
                generated, = maker.make(f"{entry.stem} = {ep.value}", {"gui": ep.group == "gui_scripts"})
                with zipfile.ZipFile(path) as before, zipfile.ZipFile(generated) as after:
                    if before.read("__main__.py") != after.read("__main__.py"):
                        raise ValueError(f"Custom launcher, refusing to replace {path}")
                changes[path] = Path(generated).read_bytes()

    for record in site.glob("*.dist-info/RECORD"):
        data = record.read_bytes()
        for row in csv.reader(data.decode().splitlines()):
            if not row[0].startswith("../../Scripts/"):
                continue
            path = env / "Scripts" / Path(row[0]).name
            if path in changes:
                if row[1] != digest(path.read_bytes()):
                    raise ValueError(f"Modified launcher: {path}")
                content = changes[path]
                data = data.replace(",".join(row).encode(),
                                    f"{row[0]},{digest(content)},{len(content)}".encode())
        if data != record.read_bytes():
            changes[record] = data
    return changes


def environment_changes(env):
    config = env / "pyvenv.cfg"
    activation = env / "Scripts/activate.bat"
    if not config.is_file() or not activation.is_file():
        return {}
    match = re.search(r'(?im)^set "VIRTUAL_ENV=(.+?)"', activation.read_text(encoding="utf-8"))
    if not match:
        return {}
    previous = Path(match[1])
    if previous == env:
        return {}
    if not previous.is_absolute() or previous.name != env.name or previous.parent == Path(previous.anchor):
        raise ValueError(f"Expected a moved project environment: {env}")
    old, new = previous.parent, env.parent
    cfg = config.read_bytes()
    home = Path(next(s.split(" = ", 1)[1] for s in cfg.decode().splitlines() if s.startswith("home = ")))
    target = rebased(home, old, new)
    if not (target / "python.exe").is_file():
        raise FileNotFoundError(f"Missing base Python for {env.name}: {target}")
    changes = launcher_changes(env, previous)
    changes[config] = re.sub(re.escape(str(old) + "\\"), lambda _: str(new) + "\\",
                             cfg.decode(), flags=re.IGNORECASE).encode()
    for path in (env / "Scripts/activate", activation):
        if path.is_file():
            changes[path] = path.read_bytes().replace(str(previous).encode(), str(env).encode())
    return changes


def write_atomic(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(content)
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def prepare(root=ROOT):
    root = root.resolve()
    changes = {}
    for name in (".venv", ".buildenv", ".venv-faster-whisper-probe", ".venv-gigaam-probe", ".venv-qwen-probe"):
        env = root / name
        if env.is_dir() and env.resolve() == env:
            changes.update(environment_changes(env))

    # These optional experiment pointers are local to this project only.
    workspace = (root / PYTHON_DIR).parent
    pointer = workspace / "python-executable.txt"
    junction = None
    if pointer.is_file():
        python = Path(pointer.read_text(encoding="utf-8-sig").strip())
        if len(python.parents) >= 5 and python.parent.parent.parts[-3:] == PYTHON_DIR.parts:
            old = python.parents[4]
            current = rebased(python, old, root)
            if current != python and current.is_file():
                changes[pointer] = (str(current) + "\n").encode()
                model = workspace / "whisper-model-path.txt"
                if model.is_file():
                    source = Path(model.read_text(encoding="utf-8-sig").strip())
                    local = rebased(source, old, root)
                    if local != source and (local / "model.bin").is_file():
                        changes[model] = (str(local) + "\n").encode()
                alias = current.parent.with_name("cpython-3.12-windows-x86_64-none")
                if (getattr(alias, "is_junction", lambda: False)()
                        and Path(os.readlink(alias).removeprefix("\\\\?\\")) == python.parent):
                    junction = alias, current.parent

    originals = {}
    for path in changes:
        if path.resolve() != path or not path.is_relative_to(root):
            raise ValueError(f"Refusing to edit linked file {path}")
        originals[path] = path.read_bytes()
    try:
        for path, data in changes.items():
            write_atomic(path, data)
        if junction:
            import _winapi
            alias, target = junction
            # Only remove the verified directory link, never its contents.
            alias.rmdir()
            try:
                _winapi.CreateJunction(str(target), str(alias))
            except OSError:
                _winapi.CreateJunction(str(python.parent), str(alias))
                raise
    except BaseException:
        for path, original in originals.items():
            if path.read_bytes() != original:
                write_atomic(path, original)
        raise
    if changes:
        print(f"Updated {len(changes)} local files for {root}")


if __name__ == "__main__":
    prepare()
