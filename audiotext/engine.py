from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import ctypes
import datetime as dt
import hashlib
import json
import logging
import math
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional, Sequence

APP_NAME = "Audiotext"
APP_VERSION = "1.3.1"
PACKAGE_DIR = Path(__file__).resolve().parent


def application_root() -> Path:
    """Return the directory users perceive as the Audiotext application root."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return PACKAGE_DIR.parent


APP_DIR = application_root()
DEFAULT_CONFIG_PATH = PACKAGE_DIR / "config.json"
USER_CONFIG_PATH = PACKAGE_DIR / "config.user.json"

CUDA_REQUIRED_DLLS = (
    "cublas64_12.dll",
    "cublasLt64_12.dll",
    "cudnn64_9.dll",
)


SUPPORTED_AUDIO_EXTENSIONS = {
    ".wav",
    ".wave",
    ".mp3",
    ".flac",
    ".m4a",
    ".mp4",
    ".mkv",
    ".webm",
    ".ogg",
    ".opus",
    ".aac",
    ".wma",
    ".avi",
    ".mov",
    ".m4v",
}

BATCH_RE = re.compile(r"^batch[_ -]?(\d+)$", re.IGNORECASE)
SRT_BLOCK_RE = re.compile(
    r"(?ms)^\s*(\d+)\s*\r?\n"
    r"(\d{2,}:\d{2}:\d{2},\d{3})\s*-->\s*(\d{2,}:\d{2}:\d{2},\d{3})\s*\r?\n"
    r"(.*?)(?=\r?\n\s*\r?\n|\Z)"
)

_DLL_DIRS: dict[Path, Any] = {}
_DLL_LIBRARIES: dict[Path, Any] = {}
_PRINT_LOCK = threading.Lock()


@dataclass(frozen=True)
class SegmentData:
    index: int
    start: float
    end: float
    text: str
    avg_logprob: Optional[float] = None
    no_speech_prob: Optional[float] = None
    compression_ratio: Optional[float] = None
    temperature: Optional[float] = None
    words: Optional[list[dict[str, Any]]] = None


@dataclass
class RunOptions:
    source_root: Path
    output_mode: str
    output_root: Optional[Path]
    workers: int
    channel: str
    run_mode: str
    next_n: Optional[int] = None
    batch_start: Optional[int] = None
    batch_end: Optional[int] = None
    time_limit_minutes: Optional[int] = None
    folder_count: Optional[int] = None
    vad_enabled: bool = True
    force_reprocess: bool = False

    @property
    def project_key(self) -> str:
        payload = "|".join(
            [
                str(self.source_root.resolve()).casefold(),
                self.output_mode,
                str(self.output_root.resolve()).casefold() if self.output_root else "",
            ]
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


@dataclass
class Task:
    source: Path
    output_base: Path
    txt_path: Path
    srt_path: Path
    json_path: Path
    needs_txt: bool
    needs_srt: bool
    needs_json: bool
    action: str
    relative_path: str
    batch_number: Optional[int]
    channel: Optional[str]
    verified_json: Optional[tuple[list[SegmentData], dict[str, Any]]] = None
    word_times: bool = False
    expected_files: dict[Path, tuple[int, int, int] | None] = field(default_factory=dict)


@dataclass
class TaskResult:
    source: Path
    output_base: Path
    status: str
    action: str
    elapsed_seconds: float
    message: str = ""
    segments_count: int = 0
    audio_duration: Optional[float] = None
    duration_after_vad: Optional[float] = None


@dataclass
class RunStats:
    total_selected: int = 0
    completed: int = 0
    failed: int = 0
    skipped: int = 0
    regenerated: int = 0
    started_at: float = field(default_factory=time.monotonic)

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started_at


class StateDB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                project_key TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                options_json TEXT NOT NULL,
                status TEXT NOT NULL,
                total_selected INTEGER DEFAULT 0,
                completed INTEGER DEFAULT 0,
                failed INTEGER DEFAULT 0,
                skipped INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS files (
                project_key TEXT NOT NULL,
                source_path TEXT NOT NULL,
                source_size INTEGER,
                source_mtime_ns INTEGER,
                output_base TEXT,
                status TEXT NOT NULL,
                action TEXT,
                attempts INTEGER DEFAULT 0,
                last_error TEXT,
                last_run_id TEXT,
                elapsed_seconds REAL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (project_key, source_path)
            );

            CREATE INDEX IF NOT EXISTS idx_files_project_status
            ON files(project_key, status);
            """
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def start_run(self, run_id: str, options: RunOptions) -> None:
        payload = asdict(options)
        payload["source_root"] = str(options.source_root)
        payload["output_root"] = str(options.output_root) if options.output_root else None
        self.conn.execute(
            """
            INSERT INTO runs(run_id, project_key, started_at, options_json, status)
            VALUES(?, ?, ?, ?, 'running')
            """,
            (
                run_id,
                options.project_key,
                utc_now(),
                json.dumps(payload, ensure_ascii=False),
            ),
        )
        self.conn.commit()

    def finish_run(self, run_id: str, stats: RunStats, status: str) -> None:
        self.conn.execute(
            """
            UPDATE runs
            SET finished_at=?, status=?, total_selected=?, completed=?, failed=?, skipped=?
            WHERE run_id=?
            """,
            (
                utc_now(),
                status,
                stats.total_selected,
                stats.completed,
                stats.failed,
                stats.skipped,
                run_id,
            ),
        )
        self.conn.commit()

    def mark_started(self, run_id: str, options: RunOptions, task: Task) -> None:
        st = task.source.stat()
        self.conn.execute(
            """
            INSERT INTO files(
                project_key, source_path, source_size, source_mtime_ns,
                output_base, status, action, attempts, last_error,
                last_run_id, elapsed_seconds, updated_at
            ) VALUES(?, ?, ?, ?, ?, 'running', ?, 1, NULL, ?, NULL, ?)
            ON CONFLICT(project_key, source_path) DO UPDATE SET
                source_size=excluded.source_size,
                source_mtime_ns=excluded.source_mtime_ns,
                output_base=excluded.output_base,
                status='running',
                action=excluded.action,
                attempts=files.attempts + 1,
                last_error=NULL,
                last_run_id=excluded.last_run_id,
                elapsed_seconds=NULL,
                updated_at=excluded.updated_at
            """,
            (
                options.project_key,
                str(task.source.resolve()),
                st.st_size,
                st.st_mtime_ns,
                str(task.output_base.resolve()),
                task.action,
                run_id,
                utc_now(),
            ),
        )
        self.conn.commit()

    def mark_result(
        self,
        run_id: str,
        options: RunOptions,
        result: TaskResult,
    ) -> None:
        error = result.message if result.status == "error" else None
        self.conn.execute(
            """
            UPDATE files
            SET status=?, action=?, last_error=?, last_run_id=?, elapsed_seconds=?, updated_at=?
            WHERE project_key=? AND source_path=?
            """,
            (
                result.status,
                result.action,
                error,
                run_id,
                result.elapsed_seconds,
                utc_now(),
                options.project_key,
                str(result.source.resolve()),
            ),
        )
        self.conn.commit()

    def error_paths(self, project_key: str) -> set[str]:
        rows = self.conn.execute(
            "SELECT source_path FROM files WHERE project_key=? AND status='error'",
            (project_key,),
        ).fetchall()
        return {row[0] for row in rows}


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def load_config() -> dict[str, Any]:
    if not DEFAULT_CONFIG_PATH.exists():
        raise FileNotFoundError(f"Не найден файл конфигурации: {DEFAULT_CONFIG_PATH}")
    config = load_json(DEFAULT_CONFIG_PATH)
    if USER_CONFIG_PATH.exists():
        config = deep_merge(config, load_json(USER_CONFIG_PATH))
    return config


def setup_logging(state_dir: Path, run_id: str, verbose: bool = False) -> Path:
    logs_dir = state_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / f"run_{run_id}.log"
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)s | %(threadName)s | %(message)s",
        handlers=[
            logging.FileHandler(log_path, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
        force=True,
    )
    return log_path


def safe_print(message: str = "") -> None:
    with _PRINT_LOCK:
        print(message, flush=True)


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def format_srt_timestamp(seconds: float) -> str:
    milliseconds = max(0, int(round(seconds * 1000)))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def parse_srt_timestamp(value: str) -> float:
    hh, mm, tail = value.split(":")
    ss, ms = tail.split(",")
    return int(hh) * 3600 + int(mm) * 60 + int(ss) + int(ms) / 1000.0


def segments_to_txt(segments: Sequence[SegmentData]) -> str:
    paragraphs = [normalize_text(segment.text) for segment in segments if normalize_text(segment.text)]
    return "\r\n\r\n".join(paragraphs)


def segments_to_srt(segments: Sequence[SegmentData]) -> str:
    blocks: list[str] = []
    counter = 1
    for segment in segments:
        text = normalize_text(segment.text)
        if not text:
            continue
        blocks.append(
            "\r\n".join(
                [
                    str(counter),
                    f"{format_srt_timestamp(segment.start)} --> {format_srt_timestamp(segment.end)}",
                    text,
                ]
            )
        )
        counter += 1
    return "\r\n\r\n".join(blocks) + ("\r\n" if blocks else "")


def parse_srt(path: Path) -> list[SegmentData]:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    segments: list[SegmentData] = []
    for match in SRT_BLOCK_RE.finditer(text):
        body = normalize_text(match.group(4))
        if not body:
            continue
        segments.append(
            SegmentData(
                index=len(segments) + 1,
                start=parse_srt_timestamp(match.group(2)),
                end=parse_srt_timestamp(match.group(3)),
                text=body,
            )
        )
    return segments


def valid_interval(start: Any, end: Any) -> bool:
    return all(type(v) in (int, float) and math.isfinite(v) for v in (start, end)) and 0 <= start <= end


def validate_words(words: Any) -> None:
    if not isinstance(words, list) or not words:
        raise ValueError("Нет пословных таймкодов для распознанного сегмента")
    for word in words:
        if (not isinstance(word, dict) or not isinstance(word.get("word"), str)
                or not word["word"].strip() or not valid_interval(word.get("start"), word.get("end"))):
            raise ValueError("Некорректные пословные таймкоды")


def segments_from_json(path: Path) -> tuple[list[SegmentData], dict[str, Any]]:
    payload = load_json(path)
    if not isinstance(payload, dict) or not isinstance(payload.get("segments"), list):
        raise ValueError("Ожидался объект JSON с массивом segments")
    version = payload.get("schema_version", 1)
    if type(version) is not int or version not in (1, 2):
        raise ValueError(f"Неизвестная версия JSON: {version}")
    segments = []
    for index, item in enumerate(payload["segments"], 1):
        if (not isinstance(item, dict) or not valid_interval(item.get("start"), item.get("end"))
                or not isinstance(item.get("text"), str)):
            raise ValueError(f"Некорректный сегмент {index}")
        if version == 2:
            validate_words(item.get("words"))
        segments.append(SegmentData(
            index=int(item.get("index", index)), start=item["start"], end=item["end"],
            text=item["text"], avg_logprob=item.get("avg_logprob"),
            no_speech_prob=item.get("no_speech_prob"), compression_ratio=item.get("compression_ratio"),
            temperature=item.get("temperature"), words=item.get("words") if version == 2 else None,
        ))
    return segments, payload


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".tmp-{uuid.uuid4().hex}")
    try:
        with temp_path.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp_path, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            temp_path.unlink()


def atomic_write_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def write_json(path: Path, payload: dict[str, Any]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(path, text)


def is_valid_json(path: Path) -> bool:
    if not path.exists() or not path.is_file():
        return False
    try:
        segments_from_json(path)
        return True
    except (OSError, ValueError, TypeError, OverflowError):
        return False


def is_valid_txt(path: Path, allow_empty: bool = False) -> bool:
    if not path.exists() or not path.is_file():
        return False
    if path.stat().st_size == 0:
        return allow_empty
    try:
        return bool(path.read_text(encoding="utf-8-sig", errors="strict").strip())
    except (OSError, UnicodeError):
        return False


_STAMP = r"\d{2,}:[0-5]\d:[0-5]\d"
_WORD_LINE = re.compile(rf"\[({_STAMP}\.\d{{3}}) --> ({_STAMP}\.\d{{3}})\]\s+\S.*")
_SRT_BLOCK = re.compile(rf"\d+\s*\n({_STAMP},\d{{3}})\s*-->\s*({_STAMP},\d{{3}})\s*\n(.+)", re.S)


def is_valid_word_txt(path: Path, allow_empty: bool = False) -> bool:
    try:
        with path.open(encoding="utf-8-sig") as stream:
            count = 0
            for line in stream:
                match = _WORD_LINE.fullmatch(line.rstrip())
                if not match or parse_srt_timestamp(match[1].replace(".", ",")) > parse_srt_timestamp(match[2].replace(".", ",")):
                    return False
                count += 1
            return bool(count) or allow_empty
    except (OSError, ValueError):
        return False


def is_valid_srt(path: Path, allow_empty: bool = False) -> bool:
    if not path.exists() or not path.is_file():
        return False
    if path.stat().st_size == 0:
        return allow_empty
    try:
        text = path.read_text(encoding="utf-8-sig").strip()
        for block in re.split(r"\n[ \t]*\n+", text):
            match = _SRT_BLOCK.fullmatch(block)
            if not match or not match[3].strip() or parse_srt_timestamp(match[1]) > parse_srt_timestamp(match[2]):
                return False
        return True
    except (OSError, ValueError):
        return False


def batch_and_channel(relative_path: Path) -> tuple[Optional[int], Optional[str]]:
    batch_number: Optional[int] = None
    channel: Optional[str] = None
    for part in relative_path.parts[:-1]:
        match = BATCH_RE.match(part)
        if match:
            batch_number = int(match.group(1))
        folded = part.casefold()
        if folded in {"client", "manager"}:
            channel = folded
    return batch_number, channel


def detect_named_audio_folders(
    source_root: Path, config: dict[str, Any]
) -> set[str]:
    """Return case-folded folder names that actually contain supported audio files."""
    extensions = {
        str(ext).casefold() if str(ext).startswith(".") else f".{str(ext).casefold()}"
        for ext in config.get("processing", {}).get(
            "audio_extensions", sorted(SUPPORTED_AUDIO_EXTENSIONS)
        )
    }
    names: set[str] = set()
    for path in source_root.rglob("*"):
        if not path.is_file() or path.suffix.casefold() not in extensions:
            continue
        for parent in path.relative_to(source_root).parents:
            if parent == Path("."):
                continue
            names.add(parent.name.casefold())
    return names




def detect_top_level_audio_groups(
    source_root: Path, config: dict[str, Any]
) -> list[Path]:
    """Return immediate child folders that contain supported audio recursively."""
    extensions = {
        str(ext).casefold() if str(ext).startswith(".") else f".{str(ext).casefold()}"
        for ext in config.get("processing", {}).get(
            "audio_extensions", sorted(SUPPORTED_AUDIO_EXTENSIONS)
        )
    }
    groups: list[Path] = []
    try:
        children = [path for path in source_root.iterdir() if path.is_dir()]
    except OSError:
        return groups
    for child in children:
        contains_audio = any(
            path.is_file() and path.suffix.casefold() in extensions
            for path in child.rglob("*")
        )
        if contains_audio:
            groups.append(child)
    return sorted(groups, key=natural_sort_key)

def natural_sort_key(path: Path) -> list[Any]:
    parts = re.split(r"(\d+)", str(path).casefold())
    return [int(part) if part.isdigit() else part for part in parts]


def make_output_base(source: Path, options: RunOptions) -> Path:
    if options.output_mode == "same":
        return source.with_suffix("")
    if not options.output_root:
        raise ValueError("Для зеркального режима не указана выходная папка")
    relative = source.relative_to(options.source_root)
    return (options.output_root / relative).with_suffix("")


def output_path(base: Path, suffix: str) -> Path:
    return base.with_name(base.name + suffix)


PLAIN_SUFFIXES = (".txt", ".srt", ".segments.json")
WORD_SUFFIXES = (".words.txt", ".words.srt", ".words.json")


def project_relative(path: Path) -> Optional[str]:
    try:
        return path.resolve().relative_to(APP_DIR).as_posix()
    except ValueError:
        return None


def verified_export(path: Path, source: Path, stat: os.stat_result, force: bool):
    """Only use data known to belong to this recording, including after a folder move."""
    try:
        segments, payload = segments_from_json(path)
    except (ValueError, TypeError, OverflowError, UnicodeError) as exc:
        if force:
            return None
        raise ValueError(f"Некорректный {path.name}. Для замены включите перезапись: {exc}") from exc
    original = payload.get("source")
    if isinstance(original, dict) and isinstance(original.get("path"), str) and original["path"]:
        same_file = Path(original["path"]).resolve() == source.resolve()
        fresh = (original.get("size_bytes") == stat.st_size
                 and original.get("mtime_ns") == stat.st_mtime_ns)
        if not same_file:
            local = project_relative(source)
            if not (local and original.get("project_relative") == local and fresh
                    and project_relative(path) and not project_relative(Path(original["path"]))):
                raise ValueError(f"{path.name} принадлежит другому исходному файлу: {original['path']}")
        if fresh and not force:
            return segments, payload
    if not force:
        raise ValueError(f"Исходник изменился или происхождение {path.name} не подтверждено. Проверьте файл и включите перезапись.")
    return None


def file_state(path: Path) -> tuple[int, int, int] | None:
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return st.st_ino, st.st_size, st.st_mtime_ns


def plan_outputs(source: Path, base: Path, outputs: dict[str, bool], force: bool,
                 word_times: bool = False) -> Task | TaskResult:
    stat = source.stat()
    suffixes = WORD_SUFFIXES if word_times else PLAIN_SUFFIXES
    txt, srt, js = (output_path(base, ext) for ext in suffixes)
    expected = {source: (stat.st_ino, stat.st_size, stat.st_mtime_ns)}
    for key, path in (("txt", txt), ("srt", srt), ("json", js)):
        if outputs[key]:
            expected[path] = file_state(path)
    cached = verified_export(js, source, stat, force) if js.exists() else None
    if cached and word_times and cached[1].get("schema_version") != 2:
        raise ValueError(f"В {js.name} нет пословных меток. Включите перезапись для обновления JSON.")
    needs_json = outputs["json"] and not cached
    # Audiotext 1.2 stored optional word alignments in the regular JSON.
    # A segment-only export must never be used to invent word timings.
    if not force and not cached and (word_times or not needs_json):
        alternate = output_path(base, (PLAIN_SUFFIXES if word_times else WORD_SUFFIXES)[2])
        if alternate.is_file():
            try:
                candidate = verified_export(alternate, source, stat, False)
            except (OSError, ValueError, TypeError):
                candidate = None
            if candidate and candidate[1].get("schema_version") == 2:
                cached = candidate
    silence = bool(cached and not cached[0])

    def needs_output(path, validator):
        if force or not path.exists():
            return True
        if validator(path, silence):
            return False
        if not path.is_file() or path.stat().st_size:
            raise ValueError(f"Не удалось проверить {path.name}. Для замены включите перезапись.")
        return True

    task = Task(source, base, txt, srt, js,
                outputs["txt"] and needs_output(txt, is_valid_word_txt if word_times else is_valid_txt),
                outputs["srt"] and needs_output(srt, is_valid_srt),
                needs_json, "regenerate_from_json" if cached else "transcribe",
                source.name, None, None, cached, word_times)
    if not (task.needs_txt or task.needs_srt or task.needs_json):
        return TaskResult(source, base, "success", "skip", 0.0, "Already complete")
    task.expected_files = expected
    return task


def build_task(source: Path, options: RunOptions, force: bool = False) -> Optional[Task]:
    output_base = make_output_base(source, options)
    txt_path = output_path(output_base, ".txt")
    srt_path = output_path(output_base, ".srt")
    json_path = output_path(output_base, ".segments.json")

    json_ok = is_valid_json(json_path)
    allow_empty = False
    if json_ok:
        try:
            segments, _ = segments_from_json(json_path)
            allow_empty = len(segments) == 0
        except Exception:
            json_ok = False

    txt_ok = is_valid_txt(txt_path, allow_empty=allow_empty)
    srt_ok = is_valid_srt(srt_path, allow_empty=allow_empty)

    if force:
        txt_ok = srt_ok = json_ok = False

    if txt_ok and srt_ok and json_ok:
        return None

    if json_ok:
        action = "regenerate_from_json"
    elif srt_ok:
        action = "regenerate_from_srt"
    else:
        action = "transcribe"

    relative = source.relative_to(options.source_root)
    batch_number, channel = batch_and_channel(relative)
    return Task(
        source=source,
        output_base=output_base,
        txt_path=txt_path,
        srt_path=srt_path,
        json_path=json_path,
        needs_txt=not txt_ok,
        needs_srt=not srt_ok,
        needs_json=not json_ok,
        action=action,
        relative_path=str(relative),
        batch_number=batch_number,
        channel=channel,
    )


def scan_sources(options: RunOptions, config: dict[str, Any]) -> list[Path]:
    extensions = {
        str(ext).casefold() if str(ext).startswith(".") else f".{str(ext).casefold()}"
        for ext in config.get("processing", {}).get(
            "audio_extensions", sorted(SUPPORTED_AUDIO_EXTENSIONS)
        )
    }
    output_root_resolved = options.output_root.resolve() if options.output_root else None
    sources: list[Path] = []
    for path in options.source_root.rglob("*"):
        if not path.is_file() or path.suffix.casefold() not in extensions:
            continue
        if output_root_resolved:
            with contextlib.suppress(ValueError):
                path.resolve().relative_to(output_root_resolved)
                continue
        relative = path.relative_to(options.source_root)
        batch_number, channel = batch_and_channel(relative)
        if options.channel == "both":
            if channel not in {"client", "manager"}:
                continue
        elif options.channel != "all":
            if options.channel.startswith("folder:"):
                wanted = options.channel.split(":", 1)[1].casefold()
                parent_names = {part.casefold() for part in relative.parts[:-1]}
                if wanted not in parent_names:
                    continue
            elif channel != options.channel:
                continue
        if options.run_mode == "batch_range":
            if batch_number is None:
                continue
            if options.batch_start is not None and batch_number < options.batch_start:
                continue
            if options.batch_end is not None and batch_number > options.batch_end:
                continue
        sources.append(path)
    return sorted(sources, key=natural_sort_key)


def find_collisions(tasks: Sequence[Task], *, text_outputs: bool = True) -> dict[str, list[Task]]:
    by_base: dict[str, list[Task]] = {}
    for task in tasks:
        key = str(task.output_base.parent.resolve() / (task.output_base.name + ".txt")).casefold()[:-4]
        by_base.setdefault(key, []).append(task)
    # call.words.wav in normal mode and call.wav in word mode share TXT/SRT paths.
    conflicts = {key: group for key, group in by_base.items() if len(group) > 1}
    for key, group in by_base.items():
        if text_outputs and key + ".words" in by_base:
            conflicts[key] = group + by_base[key + ".words"]
    return conflicts


def determine_state_dir(options: RunOptions) -> Path:
    root = options.output_root if options.output_mode == "mirror" else options.source_root
    assert root is not None
    return root / "__transcriber_state__"


def build_json_payload(
    task: Task,
    segments: Sequence[SegmentData],
    config: dict[str, Any],
    source_kind: str,
    audio_duration: Optional[float] = None,
    duration_after_vad: Optional[float] = None,
    model_path: Optional[str] = None,
    detected_language: Optional[str] = None,
) -> dict[str, Any]:
    st = task.source.stat()
    transcription_cfg = config.get("transcription", {})
    word_times = bool(transcription_cfg.get("word_timestamps")) and source_kind == "transcription"
    records = [asdict(segment) for segment in segments]
    for record in records:
        if word_times:
            validate_words(record["words"])
        else:
            record.pop("words")
    return {
        "schema_version": 2 if word_times else 1,
        "created_at": utc_now(),
        "generator": {"name": APP_NAME, "version": APP_VERSION},
        "source_kind": source_kind,
        "source": {
            "path": str(task.source.resolve()),
            "relative_path": task.relative_path,
            "project_relative": project_relative(task.source),
            "size_bytes": st.st_size,
            "mtime_ns": st.st_mtime_ns,
        },
        "model": {
            "name": config.get("model", {}).get("name", "large-v3-turbo"),
            "resolved_path": model_path,
            "device": config.get("model", {}).get("device", "cuda"),
            "compute_type": config.get("model", {}).get("compute_type", "float16"),
        },
        "transcription": {
            "detected_language": detected_language,
            "language": transcription_cfg.get("language", "ru"),
            "task": transcription_cfg.get("task", "transcribe"),
            "beam_size": transcription_cfg.get("beam_size", 5),
            "condition_on_previous_text": transcription_cfg.get(
                "condition_on_previous_text", True
            ),
            "vad_enabled": transcription_cfg.get("vad", {}).get("enabled", True),
            "vad_parameters": transcription_cfg.get("vad", {}).get("parameters", {}),
        },
        "audio": {
            "duration_seconds": audio_duration,
            "duration_after_vad_seconds": duration_after_vad,
        },
        "segments": records,
    }


def write_requested_outputs(
    task: Task,
    segments: Sequence[SegmentData],
    payload: dict[str, Any],
) -> None:
    for path, expected in task.expected_files.items():
        if file_state(path) != expected:
            raise ValueError(f"Файл изменился во время обработки: {path}. Проверьте его и повторите задание.")
    cues = segments
    if task.word_times and (task.needs_txt or task.needs_srt):
        cues = []
        for segment in segments:
            validate_words(segment.words)
            for word in segment.words:
                cues.append(SegmentData(len(cues) + 1, word["start"], word["end"], normalize_text(word["word"])))
    if task.needs_txt:
        if task.word_times:
            def stamp(t):
                return format_srt_timestamp(t).replace(",", ".")
            text = "\r\n".join(f"[{stamp(c.start)} --> {stamp(c.end)}] {c.text}" for c in cues)
        else:
            text = segments_to_txt(cues)
        atomic_write_text(task.txt_path, text)
    if task.needs_srt:
        atomic_write_text(task.srt_path, segments_to_srt(cues))
    if task.needs_json:
        write_json(task.json_path, payload)


def common_buzz_model_roots() -> list[Path]:
    roots: list[Path] = []
    local = os.environ.get("LOCALAPPDATA")
    appdata = os.environ.get("APPDATA")
    if local:
        roots.extend(
            [
                Path(local) / "Buzz" / "Buzz" / "Cache" / "models",
                Path(local) / "Buzz" / "Cache" / "models",
                Path(local) / "Programs" / "Buzz",
            ]
        )
    if appdata:
        roots.append(Path(appdata) / "Buzz")
    return roots


def is_model_directory(path: Path) -> bool:
    return (
        path.is_dir()
        and (path / "model.bin").is_file()
        and (path / "config.json").is_file()
    )


def scan_for_model(root: Path, model_hint: str) -> list[Path]:
    if not root.exists():
        return []
    candidates: list[Path] = []
    hint = model_hint.casefold()
    repo = hint if "/" in hint else f"systran/faster-whisper-{hint}"
    folder = repo.replace("/", "--")
    names = {folder, "models--" + folder}
    if "/" not in hint:
        names.update((hint, "faster-whisper-" + hint))
    try:
        for model_file in root.rglob("model.bin"):
            parent = model_file.parent
            # Hub caches store the model under <repo>/snapshots/<revision>.
            model_dir = parent.parent.parent if parent.parent.name == "snapshots" else parent
            identifier = (model_dir.parent.name + "/" + model_dir.name).casefold()
            if (model_dir.name.casefold() in names or identifier == repo) and is_model_directory(parent):
                candidates.append(parent)
    except (OSError, PermissionError):
        pass
    return candidates


def resolve_model(config: dict[str, Any]) -> tuple[str, str]:
    model_cfg = config.get("model", {})
    name = str(model_cfg.get("name", "large-v3-turbo"))
    # GUI historically wrote local_path while the engine expected custom_path.
    # Accept both keys for backward compatibility.
    custom_path = str(model_cfg.get("local_path") or model_cfg.get("custom_path") or "").strip()
    source = str(model_cfg.get("source", "auto")).casefold()

    if custom_path:
        path = Path(os.path.expandvars(os.path.expanduser(custom_path))).resolve()
        if not is_model_directory(path):
            raise FileNotFoundError(
                f"Локальная папка не похожа на модель CTranslate2: {path}"
            )
        return str(path), "custom"

    candidates: list[Path] = []
    if source == "buzz" or (source == "auto" and model_cfg.get("search_buzz_cache", True)):
        for root in common_buzz_model_roots():
            candidates.extend(scan_for_model(root, name))

    if source in {"auto", "local"}:
        raw_root = Path(os.path.expandvars(os.path.expanduser(str(model_cfg.get("download_root", "models")))))
        local_root = raw_root if raw_root.is_absolute() else APP_DIR / raw_root
        candidates.extend(scan_for_model(local_root, name))

    if candidates:
        candidates = sorted(
            {candidate.resolve() for candidate in candidates},
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        return str(candidates[0]), "local-cache"

    if source == "buzz":
        raise FileNotFoundError(
            "В кэше Buzz не найдена совместимая модель large-v3-turbo. "
            "Поменяйте model.source на auto/download или задайте custom_path."
        )

    return name, "download"


def candidate_cuda_dirs(config: dict[str, Any]) -> list[Path]:
    """Return CUDA DLL search directories in deterministic priority order."""
    dirs: list[Path] = []

    # 1) Audiotext-managed runtime. This is the reliable path for the installer
    # and portable release and must win over unrelated system installations.
    dirs.append(APP_DIR / "runtime" / "cuda")
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(Path(meipass) / "runtime" / "cuda")

    # 2) Explicit configuration. Accept both the new and legacy layouts.
    configured = list(config.get("runtime", {}).get("cuda_dll_dirs", []) or [])
    configured.extend(config.get("cuda", {}).get("extra_dll_dirs", []) or [])
    for raw in configured:
        expanded = os.path.expandvars(os.path.expanduser(str(raw)))
        if expanded:
            dirs.append(Path(expanded))

    # 3) Standard CUDA Toolkit installation.
    cuda_path = os.environ.get("CUDA_PATH")
    if cuda_path:
        dirs.append(Path(cuda_path) / "bin")

    # 4) Buzz can provide a compatible runtime on machines where it is present,
    # but Audiotext no longer depends on Buzz.
    local = os.environ.get("LOCALAPPDATA")
    program_files = os.environ.get("PROGRAMFILES")
    program_files_x86 = os.environ.get("PROGRAMFILES(X86)")
    roots: list[Path] = []
    if local:
        roots.extend([Path(local) / "Programs" / "Buzz", Path(local) / "Buzz"])
    if program_files:
        roots.append(Path(program_files) / "Buzz")
    if program_files_x86:
        roots.append(Path(program_files_x86) / "Buzz")

    for root in roots:
        if not root.exists():
            continue
        found_dirs: set[Path] = set()
        for pattern in ("cublas64_12.dll", "cudnn64_9.dll", "cublasLt64_12.dll"):
            try:
                for dll in root.rglob(pattern):
                    found_dirs.add(dll.parent)
            except (OSError, PermissionError):
                continue
        dirs.extend(sorted(found_dirs))

    # 5) Existing PATH is last, so a managed pinned runtime is preferred.
    dirs.extend(Path(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p)

    unique: list[Path] = []
    seen: set[str] = set()
    for directory in dirs:
        try:
            resolved = directory.resolve()
        except OSError:
            resolved = directory
        key = str(resolved).casefold()
        if key not in seen and directory.exists() and directory.is_dir():
            seen.add(key)
            unique.append(directory)
    return unique


def cuda_runtime_report(config: dict[str, Any]) -> dict[str, Any]:
    """Describe the CUDA/cuDNN DLLs visible to Audiotext without loading them."""
    dirs = candidate_cuda_dirs(config)
    found: dict[str, str] = {}
    for dll_name in CUDA_REQUIRED_DLLS:
        for directory in dirs:
            candidate = directory / dll_name
            if candidate.is_file():
                found[dll_name] = str(candidate)
                break
    missing = [name for name in CUDA_REQUIRED_DLLS if name not in found]
    return {
        "ok": not missing,
        "directories": [str(p) for p in dirs],
        "found": found,
        "missing": missing,
        "managed_runtime": str(APP_DIR / "runtime" / "cuda"),
    }


def configure_cuda_dll_search(config: dict[str, Any]) -> list[Path]:
    if os.name != "nt":
        return []
    configured: list[Path] = []
    for directory in candidate_cuda_dirs(config):
        try:
            directory = directory.resolve()
            if directory not in _DLL_DIRS:
                _DLL_DIRS[directory] = os.add_dll_directory(str(directory))
            configured.append(directory)
        except (OSError, AttributeError):
            continue
    if configured:
        current = os.environ.get("PATH", "")
        remaining = [entry for entry in current.split(os.pathsep) if entry and Path(entry) not in configured]
        os.environ["PATH"] = os.pathsep.join([str(p) for p in configured] + remaining)
    return configured


def cuda_runtime_load_report(config: dict[str, Any]) -> dict[str, Any]:
    """Check that required CUDA DLLs are not only present but loadable.

    CTranslate2 reports both a missing DLL and a DLL whose dependencies cannot be
    loaded with the same kind of runtime error.  Presence-only checks therefore
    are not sufficient on Windows.
    """
    report = cuda_runtime_report(config)
    report["load_errors"] = {}
    if os.name != "nt":
        return report
    if report["missing"]:
        report["ok"] = False
        return report

    configure_cuda_dll_search(config)
    load_errors: dict[str, str] = {}
    for dll_name in CUDA_REQUIRED_DLLS:
        try:
            path = Path(report["found"][dll_name]).resolve()
            if path not in _DLL_LIBRARIES:
                _DLL_LIBRARIES[path] = ctypes.WinDLL(str(path))
        except OSError as exc:
            load_errors[dll_name] = str(exc)
    report["load_errors"] = load_errors
    report["ok"] = not report["missing"] and not load_errors
    return report


class ModelRuntime:
    def __init__(self, config: dict[str, Any], workers: int, vad_enabled: bool):
        self.config = config
        self.workers = workers
        self.vad_enabled = vad_enabled
        self.model: Any = None
        self.model_reference: Optional[str] = None
        self.model_origin: Optional[str] = None
        self.load_lock = threading.Lock()

    def load(self) -> None:
        if self.model is not None:
            return
        with self.load_lock:
            if self.model is not None:
                return
            configured_dirs = configure_cuda_dll_search(self.config)
            logging.info("CUDA DLL search paths added: %d", len(configured_dirs))
            model_cfg = self.config.get("model", {})
            if os.name == "nt" and str(model_cfg.get("device", "cuda")).casefold() == "cuda":
                report = cuda_runtime_load_report(self.config)
                if not report["ok"]:
                    details: list[str] = []
                    if report["missing"]:
                        details.append("не найдены: " + ", ".join(report["missing"]))
                    if report.get("load_errors"):
                        details.append(
                            "не загружаются: "
                            + "; ".join(f"{name}: {error}" for name, error in report["load_errors"].items())
                        )
                    raise RuntimeError(
                        "Проблема с NVIDIA CUDA/cuDNN (" + "; ".join(details) + "). "
                        "Audiotext может скачать совместимый runtime автоматически."
                    )
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise RuntimeError(
                    "Не установлен faster-whisper. Сначала запустите INSTALL.bat."
                ) from exc

            model_ref, origin = resolve_model(self.config)
            self.model_reference = model_ref
            self.model_origin = origin
            raw_download_root = Path(os.path.expandvars(os.path.expanduser(str(model_cfg.get("download_root", "models")))))
            download_root = raw_download_root if raw_download_root.is_absolute() else APP_DIR / raw_download_root
            download_root.mkdir(parents=True, exist_ok=True)
            safe_print(f"\nЗагрузка модели: {model_ref}")
            safe_print(f"Источник модели: {origin}")
            if origin == "download":
                safe_print(
                    "Модель не найдена локально. При первом запуске она будет скачана "
                    "в папку models."
                )
            self.model = WhisperModel(
                model_ref,
                device=str(model_cfg.get("device", "cuda")),
                device_index=int(model_cfg.get("device_index", 0)),
                compute_type=str(model_cfg.get("compute_type", "float16")),
                num_workers=self.workers,
                download_root=str(download_root),
                local_files_only=False,
            )
            safe_print("Модель загружена.\n")

    def transcribe(
        self,
        task: Task,
        progress_callback: Optional[Callable[[int], None]] = None,
    ) -> TaskResult:
        started = time.monotonic()
        try:
            self.load()
            transcription_cfg = self.config.get("transcription", {})
            vad_cfg = transcription_cfg.get("vad", {})
            hotwords = load_hotwords(self.config)
            language = (transcription_cfg.get("language", "ru") or "auto").strip().lower()
            word_times = bool(transcription_cfg.get("word_timestamps", False))
            segments_gen, info = self.model.transcribe(
                str(task.source),
                language=None if language == "auto" else language,
                task=str(transcription_cfg.get("task", "transcribe")),
                beam_size=int(transcription_cfg.get("beam_size", 5)),
                best_of=int(transcription_cfg.get("best_of", 5)),
                temperature=transcription_cfg.get(
                    "temperature", [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]
                ),
                condition_on_previous_text=bool(
                    transcription_cfg.get("condition_on_previous_text", True)
                ),
                word_timestamps=word_times,
                vad_filter=self.vad_enabled,
                vad_parameters=(
                    dict(vad_cfg.get("parameters", {}))
                    if self.vad_enabled
                    else None
                ),
                hotwords=hotwords or None,
                log_progress=False,
            )
            audio_duration = float(getattr(info, "duration", 0.0) or 0.0)
            segments: list[SegmentData] = []
            last_progress = -1
            for item in segments_gen:
                if progress_callback is not None and audio_duration > 0:
                    # Segment end timestamps use the original audio timeline.
                    # Reserve the final 5% for output generation and disk writes.
                    progress = max(1, min(95, int(float(item.end) / audio_duration * 95)))
                    if progress > last_progress:
                        progress_callback(progress)
                        last_progress = progress
                text = normalize_text(item.text)
                if not text:
                    continue
                words = None
                if word_times:
                    words = [{"word": w.word, "start": float(w.start), "end": float(w.end),
                              "probability": float(w.probability)} for w in (item.words or [])]
                    validate_words(words)
                segments.append(
                    SegmentData(
                        words=words,
                        index=len(segments) + 1,
                        start=float(item.start),
                        end=float(item.end),
                        text=text,
                        avg_logprob=getattr(item, "avg_logprob", None),
                        no_speech_prob=getattr(item, "no_speech_prob", None),
                        compression_ratio=getattr(item, "compression_ratio", None),
                        temperature=getattr(item, "temperature", None),
                    )
                )
            if progress_callback is not None and last_progress < 95:
                progress_callback(95)
            duration_after_vad = getattr(info, "duration_after_vad", None)
            if progress_callback is not None:
                progress_callback(97)
            payload = build_json_payload(
                task,
                segments,
                self.config,
                source_kind="transcription",
                audio_duration=audio_duration,
                duration_after_vad=duration_after_vad,
                model_path=self.model_reference,
                detected_language=getattr(info, "language", None),
            )
            write_requested_outputs(task, segments, payload)
            if progress_callback is not None:
                progress_callback(100)
            return TaskResult(
                source=task.source,
                output_base=task.output_base,
                status="success",
                action="transcribe",
                elapsed_seconds=time.monotonic() - started,
                message="",
                segments_count=len(segments),
                audio_duration=audio_duration,
                duration_after_vad=duration_after_vad,
            )
        except Exception as exc:
            logging.exception("Ошибка транскрибации %s", task.source)
            return TaskResult(
                source=task.source,
                output_base=task.output_base,
                status="error",
                action="transcribe",
                elapsed_seconds=time.monotonic() - started,
                message=f"{type(exc).__name__}: {exc}",
            )


def load_hotwords(config: dict[str, Any]) -> str:
    raw = str(config.get("transcription", {}).get("hotwords_file", "")).strip()
    if not raw:
        return ""
    path = Path(os.path.expandvars(os.path.expanduser(raw)))
    if not path.is_absolute():
        path = APP_DIR / path
    if not path.exists():
        logging.warning("Файл hotwords не найден: %s", path)
        return ""
    words = [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines()]
    return ", ".join(word for word in words if word and not word.startswith("#"))


def process_task(
    task: Task,
    runtime: ModelRuntime,
    config: dict[str, Any],
    progress_callback: Optional[Callable[[int], None]] = None,
) -> TaskResult:
    started = time.monotonic()
    try:
        if task.action == "regenerate_from_json":
            if progress_callback is not None:
                progress_callback(50)
            segments, payload = task.verified_json or segments_from_json(task.json_path)
            write_requested_outputs(task, segments, payload)
            if progress_callback is not None:
                progress_callback(100)
            return TaskResult(
                source=task.source,
                output_base=task.output_base,
                status="success",
                action="regenerate_from_json",
                elapsed_seconds=time.monotonic() - started,
                segments_count=len(segments),
                message="Недостающие файлы восстановлены из JSON",
            )
        if task.action == "regenerate_from_srt":
            if progress_callback is not None:
                progress_callback(40)
            segments = parse_srt(task.srt_path)
            if not segments and task.srt_path.stat().st_size > 0:
                raise ValueError("Не удалось разобрать существующий SRT")
            payload = build_json_payload(
                task,
                segments,
                config,
                source_kind="reconstructed_from_srt",
            )
            write_requested_outputs(task, segments, payload)
            if progress_callback is not None:
                progress_callback(100)
            return TaskResult(
                source=task.source,
                output_base=task.output_base,
                status="success",
                action="regenerate_from_srt",
                elapsed_seconds=time.monotonic() - started,
                segments_count=len(segments),
                message="TXT/JSON восстановлены из существующего SRT",
            )
        return runtime.transcribe(task, progress_callback)
    except Exception as exc:
        logging.exception("Ошибка обработки %s", task.source)
        return TaskResult(
            source=task.source,
            output_base=task.output_base,
            status="error",
            action=task.action,
            elapsed_seconds=time.monotonic() - started,
            message=f"{type(exc).__name__}: {exc}",
        )


def choose_directory(title: str, initial: Optional[Path] = None) -> Optional[Path]:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        selected = filedialog.askdirectory(
            title=title,
            initialdir=str(initial) if initial and initial.exists() else None,
            mustexist=True,
        )
        root.destroy()
        return Path(selected) if selected else None
    except Exception:
        return None


def prompt_path(label: str, must_exist: bool = True, initial: Optional[Path] = None) -> Path:
    while True:
        safe_print(f"\n{label}")
        safe_print("Нажмите Enter, чтобы выбрать папку в окне, или вставьте путь вручную.")
        raw = input("> ").strip().strip('"')
        if raw:
            path = Path(os.path.expandvars(os.path.expanduser(raw)))
        else:
            selected = choose_directory(label, initial)
            if not selected:
                safe_print("Папка не выбрана.")
                continue
            path = selected
        if must_exist and not path.exists():
            safe_print(f"Папка не существует: {path}")
            continue
        if not must_exist:
            path.mkdir(parents=True, exist_ok=True)
        return path.resolve()


def prompt_choice(label: str, choices: Sequence[tuple[str, str]], default: str) -> str:
    safe_print(f"\n{label}")
    for key, description in choices:
        marker = " [по умолчанию]" if key == default else ""
        safe_print(f"  {key} — {description}{marker}")
    valid = {key for key, _ in choices}
    while True:
        raw = input("> ").strip() or default
        if raw in valid:
            return raw
        safe_print("Введите один из предложенных вариантов.")


def prompt_int(
    label: str,
    default: int,
    minimum: int = 1,
    maximum: Optional[int] = None,
) -> int:
    while True:
        raw = input(f"{label} [{default}]: ").strip()
        if not raw:
            return default
        try:
            value = int(raw)
            if value < minimum or (maximum is not None and value > maximum):
                raise ValueError
            return value
        except ValueError:
            suffix = f"–{maximum}" if maximum is not None else " и больше"
            safe_print(f"Введите целое число {minimum}{suffix}.")


def interactive_wizard(config: dict[str, Any]) -> RunOptions:
    safe_print("=" * 72)
    safe_print(f"{APP_NAME} v{APP_VERSION}")
    safe_print("=" * 72)
    safe_print(
        "Программа рекурсивно найдёт аудиофайлы, создаст TXT, SRT и служебный "
        "JSON с сегментами."
    )

    source_root = prompt_path("Выберите корневую папку с аудиофайлами")
    output_choice = prompt_choice(
        "Куда сохранять результаты?",
        [("1", "рядом с аудиофайлами"), ("2", "в зеркальную структуру")],
        "2",
    )
    output_mode = "same" if output_choice == "1" else "mirror"
    output_root: Optional[Path] = None
    if output_mode == "mirror":
        output_root = prompt_path(
            "Выберите или создайте корневую папку для транскрипций",
            must_exist=False,
            initial=source_root.parent,
        )
        if output_root == source_root:
            raise ValueError("Исходная и выходная папки не должны совпадать в зеркальном режиме")

    detected_folders = detect_named_audio_folders(source_root, config)
    has_client = "client" in detected_folders
    has_manager = "manager" in detected_folders

    if has_client or has_manager:
        choices: list[tuple[str, str]] = [("1", "все аудиофайлы независимо от структуры папок")]
        mapping: dict[str, str] = {"1": "all"}
        next_key = 2
        if has_client and has_manager:
            choices.append((str(next_key), "client и manager"))
            mapping[str(next_key)] = "both"
            next_key += 1
        if has_client:
            choices.append((str(next_key), "только client"))
            mapping[str(next_key)] = "client"
            next_key += 1
        if has_manager:
            choices.append((str(next_key), "только manager"))
            mapping[str(next_key)] = "manager"
            next_key += 1
        choices.append((str(next_key), "указать другое имя папки вручную"))
        custom_key = str(next_key)

        channel_choice = prompt_choice("Что обрабатывать?", choices, "1")
        if channel_choice == custom_key:
            while True:
                custom_folder = input("Имя папки для фильтрации: ").strip()
                if custom_folder:
                    channel = f"folder:{custom_folder}"
                    break
                safe_print("Имя папки не должно быть пустым.")
        else:
            channel = mapping[channel_choice]
    else:
        safe_print(
            "Папки client/manager не найдены. Будут обработаны все аудиофайлы "
            "во всех вложенных папках."
        )
        channel = "all"

    top_level_groups = detect_top_level_audio_groups(source_root, config)
    batch_groups = [group for group in top_level_groups if BATCH_RE.match(group.name)]

    run_choices: list[tuple[str, str]] = [
        ("1", "обработать всё оставшееся"),
        ("2", "обработать следующие N файлов"),
    ]
    run_mapping: dict[str, str] = {"1": "all", "2": "next_n"}
    next_key = 3
    if batch_groups:
        run_choices.append((str(next_key), "обработать диапазон batch_XXX"))
        run_mapping[str(next_key)] = "batch_range"
        next_key += 1
    elif len(top_level_groups) >= 2:
        run_choices.append((str(next_key), "обработать следующие N папок"))
        run_mapping[str(next_key)] = "folder_next_n"
        next_key += 1
    run_choices.append((str(next_key), "повторить только прошлые ошибки"))
    run_mapping[str(next_key)] = "retry_errors"
    next_key += 1
    run_choices.append((str(next_key), "работать заданное время и корректно остановиться"))
    run_mapping[str(next_key)] = "time_limit"

    run_choice = prompt_choice("Режим работы", run_choices, "1")
    run_mode = run_mapping[run_choice]

    next_n = None
    batch_start = None
    batch_end = None
    time_limit_minutes = None
    folder_count = None
    if run_mode == "next_n":
        next_n = prompt_int("Сколько файлов обработать", 100, 1)
    elif run_mode == "batch_range":
        # Подсказки берутся из реально найденных папок batch_XXX, а не из
        # ранее введённого значения. Это не меняет фильтрацию — только
        # корректно показывает минимальный и максимальный доступные номера.
        batch_numbers = []
        for group in batch_groups:
            match = BATCH_RE.match(group.name)
            if match:
                batch_numbers.append(int(match.group(1)))
        default_batch_start = min(batch_numbers) if batch_numbers else 1
        default_batch_end = max(batch_numbers) if batch_numbers else default_batch_start
        batch_start = prompt_int(
            "Начальный номер batch", default_batch_start, 0, default_batch_end
        )
        batch_end = prompt_int(
            "Конечный номер batch", default_batch_end, batch_start, default_batch_end
        )
    elif run_mode == "folder_next_n":
        folder_count = prompt_int(
            "Сколько следующих папок обработать",
            min(10, len(top_level_groups)),
            1,
            len(top_level_groups),
        )
    elif run_mode == "time_limit":
        time_limit_minutes = prompt_int("Сколько минут работать", 120, 1)

    default_workers = int(config.get("processing", {}).get("default_workers", 2))
    workers = prompt_int("Количество параллельных воркеров", default_workers, 1, 8)

    default_vad = bool(config.get("transcription", {}).get("vad", {}).get("enabled", True))
    vad_choice = prompt_choice(
        "Использовать VAD (удаление длинной тишины)?",
        [("1", "да"), ("2", "нет")],
        "1" if default_vad else "2",
    )
    vad_enabled = vad_choice == "1"

    force_choice = prompt_choice(
        "Перезаписывать уже готовые TXT/SRT?",
        [("1", "нет, продолжить с недостающих"), ("2", "да, обработать заново")],
        "1",
    )

    return RunOptions(
        source_root=source_root,
        output_mode=output_mode,
        output_root=output_root,
        workers=workers,
        channel=channel,
        run_mode=run_mode,
        next_n=next_n,
        batch_start=batch_start,
        batch_end=batch_end,
        time_limit_minutes=time_limit_minutes,
        folder_count=folder_count,
        vad_enabled=vad_enabled,
        force_reprocess=force_choice == "2",
    )


def should_stop_from_keyboard() -> bool:
    if os.name != "nt":
        return False
    try:
        import msvcrt

        if msvcrt.kbhit():
            char = msvcrt.getwch().casefold()
            return char in {"s", "ы", "q", "й"}
    except Exception:
        return False
    return False


def print_plan(options: RunOptions, tasks: Sequence[Task], model_preview: tuple[str, str]) -> None:
    safe_print("\nПлан запуска")
    safe_print("-" * 72)
    safe_print(f"Источник:      {options.source_root}")
    if options.output_mode == "same":
        safe_print("Результаты:    рядом с аудио")
    else:
        safe_print(f"Результаты:    {options.output_root} (зеркальная структура)")
    safe_print(f"Канал:         {options.channel}")
    safe_print(f"Режим:         {options.run_mode}")
    safe_print(f"Воркеры:       {options.workers}")
    safe_print(f"VAD:           {'включён' if options.vad_enabled else 'выключен'}")
    safe_print(f"Модель:        {model_preview[0]} ({model_preview[1]})")
    safe_print(f"Файлов:        {len(tasks)}")
    safe_print("-" * 72)


def format_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}ч {minutes:02d}м {secs:02d}с"
    return f"{minutes}м {secs:02d}с"


def print_progress(stats: RunStats, result: TaskResult) -> None:
    done = stats.completed + stats.failed
    rate = done / stats.elapsed if stats.elapsed > 0 else 0
    remaining = max(0, stats.total_selected - done)
    eta = remaining / rate if rate > 0 else 0
    marker = "OK" if result.status == "success" else "ОШИБКА"
    safe_print(
        f"[{done}/{stats.total_selected}] {marker} | "
        f"{result.source.name} | {result.elapsed_seconds:.1f}с | "
        f"ETA {format_duration(eta)}"
    )
    if result.message:
        safe_print(f"    {result.message}")


def prepare_tasks(
    options: RunOptions,
    config: dict[str, Any],
    db: StateDB,
) -> tuple[list[Task], int]:
    sources = scan_sources(options, config)
    error_paths = db.error_paths(options.project_key) if options.run_mode == "retry_errors" else None
    tasks: list[Task] = []
    skipped = 0
    for source in sources:
        if error_paths is not None and str(source.resolve()) not in error_paths:
            continue
        task = build_task(source, options, force=options.force_reprocess)
        if task is None:
            skipped += 1
            continue
        tasks.append(task)

    collisions = find_collisions(tasks)
    if collisions:
        collision_sources = {task.source for group in collisions.values() for task in group}
        for group in collisions.values():
            safe_print("\nКОЛЛИЗИЯ ИМЁН ВЫХОДНЫХ ФАЙЛОВ:")
            for task in group:
                safe_print(f"  {task.source}")
            safe_print(f"  -> общий выход: {group[0].output_base}")
        tasks = [task for task in tasks if task.source not in collision_sources]
        safe_print(
            f"\nПропущено файлов с конфликтующими именами: {len(collision_sources)}"
        )

    if options.run_mode == "next_n" and options.next_n is not None:
        tasks = tasks[: options.next_n]
    elif options.run_mode == "folder_next_n" and options.folder_count is not None:
        selected_groups: list[str] = []
        for task in tasks:
            relative = Path(task.relative_path)
            if len(relative.parts) < 2:
                continue
            group_name = relative.parts[0]
            if group_name not in selected_groups:
                selected_groups.append(group_name)
            if len(selected_groups) >= options.folder_count:
                break
        selected = set(selected_groups)
        tasks = [
            task
            for task in tasks
            if len(Path(task.relative_path).parts) >= 2
            and Path(task.relative_path).parts[0] in selected
        ]

    return tasks, skipped


def run_transcription(options: RunOptions, config: dict[str, Any], verbose: bool = False) -> int:
    state_dir = determine_state_dir(options)
    state_dir.mkdir(parents=True, exist_ok=True)
    run_id = dt.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    log_path = setup_logging(state_dir, run_id, verbose=verbose)
    db = StateDB(state_dir / "state.sqlite3")
    stats = RunStats()
    status = "completed"
    try:
        db.start_run(run_id, options)
        tasks, already_complete = prepare_tasks(options, config, db)
        stats.skipped = already_complete
        stats.total_selected = len(tasks)
        try:
            model_preview = resolve_model(config)
        except Exception as exc:
            model_preview = (f"ошибка определения: {exc}", "unknown")
        print_plan(options, tasks, model_preview)
        if already_complete:
            safe_print(f"Уже готовы и пропущены: {already_complete}")
        if not tasks:
            safe_print("\nНет файлов для обработки.")
            db.finish_run(run_id, stats, "completed")
            return 0

        confirm = prompt_choice(
            "Запустить обработку?",
            [("1", "запустить"), ("2", "отмена")],
            "1",
        )
        if confirm != "1":
            db.finish_run(run_id, stats, "cancelled")
            return 0

        runtime = ModelRuntime(config, options.workers, options.vad_enabled)
        deadline = (
            time.monotonic() + options.time_limit_minutes * 60
            if options.time_limit_minutes
            else None
        )
        stop_requested = False
        soft_stop_event = threading.Event()
        interrupt_count = 0
        previous_sigint = signal.getsignal(signal.SIGINT)

        def handle_sigint(signum: int, frame: Any) -> None:
            nonlocal interrupt_count
            interrupt_count += 1
            if interrupt_count == 1:
                soft_stop_event.set()
                safe_print(
                    "\nЗапрошена мягкая остановка Ctrl+C. "
                    "Повторный Ctrl+C завершит программу немедленно."
                )
                return
            signal.signal(signal.SIGINT, previous_sigint)
            raise KeyboardInterrupt

        signal.signal(signal.SIGINT, handle_sigint)
        task_iter = iter(tasks)
        pending: dict[concurrent.futures.Future[TaskResult], Task] = {}

        safe_print("\nВо время работы нажмите S, чтобы остановиться после текущих файлов.")
        safe_print("Ctrl+C делает то же самое; повторный Ctrl+C аварийно завершает программу.\n")

        try:
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=options.workers,
                thread_name_prefix="worker",
            ) as executor:
                while len(pending) < options.workers:
                    try:
                        task = next(task_iter)
                    except StopIteration:
                        break
                    db.mark_started(run_id, options, task)
                    pending[executor.submit(process_task, task, runtime, config)] = task

                while pending:
                    if not stop_requested and should_stop_from_keyboard():
                        soft_stop_event.set()
                    if not stop_requested and soft_stop_event.is_set():
                        stop_requested = True
                        status = "stopped"
                        safe_print(
                            "\nЗапрошена мягкая остановка. Новые файлы не запускаются."
                        )
                    if not stop_requested and deadline and time.monotonic() >= deadline:
                        stop_requested = True
                        status = "time_limit"
                        safe_print(
                            "\nДостигнут лимит времени. Завершаются текущие файлы."
                        )

                    done, _ = concurrent.futures.wait(
                        pending,
                        timeout=0.25,
                        return_when=concurrent.futures.FIRST_COMPLETED,
                    )
                    for future in done:
                        task = pending.pop(future)
                        try:
                            result = future.result()
                        except Exception as exc:
                            result = TaskResult(
                                source=task.source,
                                output_base=task.output_base,
                                status="error",
                                action=task.action,
                                elapsed_seconds=0,
                                message=f"Необработанное исключение: {exc}",
                            )
                            logging.error(
                                "Future failure: %s\n%s", exc, traceback.format_exc()
                            )
                        db.mark_result(run_id, options, result)
                        if result.status == "success":
                            stats.completed += 1
                            if result.action.startswith("regenerate"):
                                stats.regenerated += 1
                        else:
                            stats.failed += 1
                        print_progress(stats, result)

                    while not stop_requested and len(pending) < options.workers:
                        try:
                            task = next(task_iter)
                        except StopIteration:
                            break
                        db.mark_started(run_id, options, task)
                        pending[executor.submit(process_task, task, runtime, config)] = task
        finally:
            signal.signal(signal.SIGINT, previous_sigint)

        if stop_requested:
            unstarted = stats.total_selected - stats.completed - stats.failed
            if unstarted > 0:
                safe_print(f"Не запущено файлов: {unstarted}. Они будут подхвачены в следующий раз.")
        safe_print("\nИтог")
        safe_print("-" * 72)
        safe_print(f"Успешно:             {stats.completed}")
        safe_print(f"Из них восстановлено:{stats.regenerated}")
        safe_print(f"Ошибки:              {stats.failed}")
        safe_print(f"Ранее готово:        {stats.skipped}")
        safe_print(f"Время:               {format_duration(stats.elapsed)}")
        safe_print(f"Журнал:              {log_path}")
        safe_print(f"Состояние:           {state_dir / 'state.sqlite3'}")
        safe_print("-" * 72)
        db.finish_run(run_id, stats, status)
        return 1 if stats.failed else 0
    except KeyboardInterrupt:
        status = "interrupted"
        safe_print("\nПолучено прерывание. Текущие операции могут завершиться некорректно.")
        db.finish_run(run_id, stats, status)
        return 130
    except Exception:
        logging.exception("Критическая ошибка")
        safe_print("\nКритическая ошибка. Подробности записаны в журнал.")
        db.finish_run(run_id, stats, "fatal_error")
        return 2
    finally:
        db.close()


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--verbose", action="store_true", help="подробный журнал")
    parser.add_argument("--version", action="version", version=APP_VERSION)
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    try:
        config = load_config()
        options = interactive_wizard(config)
        return run_transcription(options, config, verbose=args.verbose)
    except KeyboardInterrupt:
        safe_print("\nОтменено пользователем.")
        return 130
    except Exception as exc:
        safe_print(f"\nОшибка: {type(exc).__name__}: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
