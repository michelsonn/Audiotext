from __future__ import annotations

import contextlib
import ctypes
import datetime as dt
import json
import logging
import os
import subprocess
import sys
import threading
import traceback
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings, Qt, QThread, Signal, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QProgressDialog, QPushButton,
    QAbstractSpinBox, QHeaderView, QSpinBox, QSplitter, QStyle, QSystemTrayIcon, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget
)

from . import __version__
from . import engine
from . import nvidia_runtime

APP_NAME = "Audiotext"
ORG_NAME = "Mikhail Zuev"
PRODUCT_DESCRIPTION = "Многопоточный транскрибатор"
SUPPORTED = tuple(sorted(engine.SUPPORTED_AUDIO_EXTENSIONS))

# User-facing names are kept separate from the technical model identifiers.
# Unknown Hugging Face IDs remain supported because the combo boxes are editable.
MODEL_PRESETS = [
    ("Large V3 Turbo — рекомендуется / recommended", "mobiuslabsgmbh/faster-whisper-large-v3-turbo"),
    ("Large V3 — максимальная точность / max accuracy", "Systran/faster-whisper-large-v3"),
    ("Medium — быстрее / faster", "medium"),
    ("Small — очень быстро / fastest", "small"),
    ("Другая модель… / Custom model…", "__custom__"),
]
DEFAULT_MODEL_REF = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"


def populate_model_combo(combo: QComboBox, current_ref: str) -> None:
    """Fill a model selector with friendly labels while preserving custom IDs."""
    combo.clear()
    combo.setEditable(True)
    for label, model_ref in MODEL_PRESETS:
        combo.addItem(label, model_ref)
    index = combo.findData(current_ref)
    if index >= 0:
        combo.setCurrentIndex(index)
    else:
        combo.setCurrentIndex(-1)
        combo.setEditText(current_ref)

    if combo.property("has_custom_handler"):
        return
    combo.setProperty("has_custom_handler", True)

    def handle_preset(index: int) -> None:
        if combo.itemData(index) == "__custom__":
            combo.setCurrentIndex(-1)
            combo.setEditText("")
            combo.setFocus()

    combo.activated.connect(handle_preset)


def selected_model_ref(combo: QComboBox) -> str:
    """Return the technical ID, not the friendly text shown to the user."""
    index = combo.currentIndex()
    if index >= 0:
        data = combo.itemData(index)
        if data and data != "__custom__" and combo.currentText() == combo.itemText(index):
            return str(data)
    return combo.currentText().strip()


def app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def resource_path(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", app_root()))
    candidate = base / "resources" / name
    return candidate if candidate.exists() else app_root() / "resources" / name


def data_root() -> Path:
    """Portable application data stored next to the program/EXE."""
    p = app_root() / "data"
    p.mkdir(parents=True, exist_ok=True)
    return p


def models_root() -> Path:
    """Downloaded models live next to the program/EXE."""
    p = app_root() / "models"
    p.mkdir(parents=True, exist_ok=True)
    return p


CURRENT_LOG_PATH: Path | None = None


def setup_gui_logging() -> Path:
    """Create a persistent GUI log so worker exceptions are never lost."""
    global CURRENT_LOG_PATH
    logs_dir = data_root() / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    CURRENT_LOG_PATH = logs_dir / f"audiotext_{stamp}.log"
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for handler in list(root.handlers):
        root.removeHandler(handler)
        with contextlib.suppress(Exception):
            handler.close()
    handler = logging.FileHandler(CURRENT_LOG_PATH, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(threadName)s | %(message)s"))
    root.addHandler(handler)
    logging.info("Audiotext %s started", __version__)
    logging.info("Executable: %s", sys.executable)
    logging.info("Application root: %s", app_root())
    return CURRENT_LOG_PATH


def latest_log_path() -> Path | None:
    if CURRENT_LOG_PATH and CURRENT_LOG_PATH.exists():
        return CURRENT_LOG_PATH
    logs_dir = data_root() / "logs"
    candidates = sorted(logs_dir.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0] if candidates else None


def legacy_data_root() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / APP_NAME


def portable_settings() -> QSettings:
    ini_path = data_root() / "settings.ini"
    settings = QSettings(str(ini_path), QSettings.IniFormat)
    # One-time migration of the old registry-backed preferences. Large model
    # directories are deliberately not copied automatically.
    if not ini_path.exists() or not settings.allKeys():
        legacy = QSettings(ORG_NAME, APP_NAME)
        for key in legacy.allKeys():
            settings.setValue(key, legacy.value(key))
        settings.sync()
    relocate_settings(settings)
    return settings


def relocate_settings(settings):
    root = app_root()
    old = Path(settings.value("project_root", str(root)))
    if old != root and old.is_absolute() and old != Path(old.anchor):
        for key in ("last_source", "last_output", "model_path"):
            raw = settings.value(key, "")
            if raw and Path(raw).is_relative_to(old):
                relative = Path(raw).relative_to(old)
                if ".." not in relative.parts:
                    settings.setValue(key, str(root / relative))
    settings.setValue("project_root", str(root))
    settings.sync()


def queue_path(path: Path) -> str:
    local = engine.project_relative(path)
    return "@app/" + local if local else str(path)


def queue_base(base: Path) -> str:
    # The stem can be "." or "..", or coincide with an unrelated directory link.
    return queue_path(base.parent).rstrip("/\\") + "/" + base.name


def restore_base(value: str) -> Path:
    if not isinstance(value, str) or not value:
        raise ValueError("Некорректный путь результата")
    parent, name = os.path.split(value)
    if not name or Path(name).anchor:
        raise ValueError("Некорректное имя результата")
    if parent == "@app":
        parent = "@app/"
    return (restore_path(parent or ".") / (name + ".txt")).with_suffix("")


def restore_path(value: str) -> Path:
    if not isinstance(value, str) or not value:
        raise ValueError("Некорректный путь в очереди")
    if value.startswith("@app/"):
        relative = Path(value[5:])
        path = (app_root() / relative).resolve()
        if relative.anchor or ".." in relative.parts or not path.is_relative_to(app_root()):
            raise ValueError("Некорректный локальный путь в очереди")
        return path
    return Path(value).resolve()


def prevent_sleep(enable: bool) -> None:
    if os.name != "nt":
        return
    ES_CONTINUOUS = 0x80000000
    ES_SYSTEM_REQUIRED = 0x00000001
    ES_AWAYMODE_REQUIRED = 0x00000040
    flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED if enable else 0)
    ctypes.windll.kernel32.SetThreadExecutionState(flags)


TEXT = {
    "ru": {
        "files": "Файлы", "folders": "Папки", "settings": "Настройки",
        "add_files": "Добавить файлы", "add_folder": "Добавить папку",
        "remove": "Удалить", "clear_done": "Очистить завершённые", "start": "Запустить",
        "stop": "Остановить после текущих", "status": "Статус", "file": "Файл",
        "output": "Результат", "progress": "Прогресс", "waiting": "Ожидает",
        "running": "Обработка", "done": "Готово", "error": "Ошибка",
        "source_folder": "Исходная папка", "choose": "Выбрать…",
        "output_mode": "Сохранение", "alongside": "Рядом с аудио",
        "mirror": "Зеркальная структура", "output_folder": "Папка результатов",
        "all_audio": "Все аудиофайлы рекурсивно", "model": "Модель",
        "language": "Язык распознавания", "workers": "Одновременно", "vad": "Использовать VAD",
        "txt": "TXT", "srt": "SRT", "json": "Служебный JSON",
        "overwrite": "Перезаписывать выбранные форматы", "ui_language": "Язык интерфейса",
        "model_path": "Локальная модель", "download": "Скачать модель",
        "browse_model": "Указать папку модели", "diagnostics": "Диагностика",
        "export_report": "Экспортировать отчёт", "preview": "Предпросмотр",
        "resume_title": "Незавершённая очередь", "resume_text": "Обнаружены незавершённые задания. Продолжить?",
        "finished": "Обработка завершена", "no_gpu": "NVIDIA GPU/CUDA не обнаружены или недоступны.",
        "advanced": "Расширенные настройки", "open_output": "Открыть папку результата",
        "folder_mode_hint": "Папка сканируется рекурсивно. Существующие корректные результаты пропускаются.",
        "select_output": "Выберите хотя бы один формат результата: TXT, SRT или JSON.",
        "runtime_missing_title": "Не хватает компонентов NVIDIA",
        "runtime_install": "Audiotext не нашёл полный комплект CUDA 12 / cuDNN 9. Скачать официальный NVIDIA runtime автоматически?",
        "runtime_ready": "Компоненты NVIDIA установлены. Запускаю обработку.",
        "vc_missing": "Не найден Microsoft Visual C++ Runtime x64. Открыть официальный установщик Microsoft? После установки снова нажмите «Запустить».",
        "errors_done": "Обработка завершена с ошибками",
    },
    "en": {
        "files": "Files", "folders": "Folders", "settings": "Settings",
        "add_files": "Add files", "add_folder": "Add folder", "remove": "Remove",
        "clear_done": "Clear completed", "start": "Start", "stop": "Stop after current",
        "status": "Status", "file": "File", "output": "Output", "progress": "Progress",
        "waiting": "Waiting", "running": "Processing", "done": "Done", "error": "Error",
        "source_folder": "Source folder", "choose": "Browse…", "output_mode": "Save to",
        "alongside": "Next to audio", "mirror": "Mirrored structure", "output_folder": "Output folder",
        "all_audio": "All audio files recursively", "model": "Model", "language": "Recognition language",
        "workers": "Workers", "vad": "Use VAD", "txt": "TXT", "srt": "SRT",
        "json": "Service JSON", "overwrite": "Overwrite selected formats",
        "ui_language": "Interface language", "model_path": "Local model", "download": "Download model",
        "browse_model": "Select model folder", "diagnostics": "Diagnostics",
        "export_report": "Export report", "preview": "Preview", "resume_title": "Unfinished queue",
        "resume_text": "Unfinished jobs were found. Continue?", "finished": "Processing completed",
        "no_gpu": "NVIDIA GPU/CUDA is unavailable.", "advanced": "Advanced settings",
        "open_output": "Open output folder", "folder_mode_hint": "The folder is scanned recursively. Valid existing outputs are skipped.",
        "select_output": "Select at least one output format: TXT, SRT, or JSON.",
        "runtime_missing_title": "NVIDIA components are missing",
        "runtime_install": "Audiotext could not find a complete CUDA 12 / cuDNN 9 runtime. Download the official NVIDIA runtime automatically?",
        "runtime_ready": "NVIDIA components are installed. Starting processing.",
        "vc_missing": "Microsoft Visual C++ Runtime x64 was not found. Open the official Microsoft installer? After installation, press Start again.",
        "errors_done": "Processing finished with errors",
    }
}


@dataclass
class QueueItem:
    source: Path
    output_base: Path
    status: str = "waiting"
    progress: int = 0
    message: str = ""
    word_times: bool = False
    error_log: str = ""


class DropTable(QTableWidget):
    filesDropped = Signal(list)
    def __init__(self):
        super().__init__(0, 4)
        self.setAcceptDrops(True)
        self.setSelectionBehavior(QTableWidget.SelectRows)
        self.setSelectionMode(QTableWidget.ExtendedSelection)
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.verticalHeader().setVisible(False)
        header = self.horizontalHeader()
        # Каждая секция — действительно интерактивная. Явная настройка по индексам
        # надёжнее общей на некоторых стилях Windows/Qt.
        for section in range(self.columnCount()):
            header.setSectionResizeMode(section, QHeaderView.Interactive)
        header.setSectionsClickable(True)
        header.setSectionsMovable(False)
        header.setCascadingSectionResizes(False)
        header.setMinimumSectionSize(70)
        header.setStretchLastSection(False)
        header.setDefaultAlignment(Qt.AlignCenter)
        self.setColumnWidth(0, 360)
        self.setColumnWidth(1, 140)
        self.setColumnWidth(2, 110)
        self.setColumnWidth(3, 430)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls(): event.acceptProposedAction()
    def dragMoveEvent(self, event): event.acceptProposedAction()
    def dropEvent(self, event):
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        self.filesDropped.emit(paths)
        event.acceptProposedAction()


class ProcessingThread(QThread):
    itemStarted = Signal(int)
    itemFinished = Signal(int, bool, str, str)
    itemProgress = Signal(int, int)
    overall = Signal(int, int)
    fatal = Signal(str)

    runtimeRequired = Signal()

    def __init__(self, items: list[QueueItem], config: dict[str, Any], workers: int, vad: bool,
                 outputs: dict[str, bool], force: bool, check_cuda: bool = False):
        super().__init__()
        self.items = items
        self.config = config
        self.workers = max(1, workers)
        self.vad = vad
        self.outputs = outputs
        self.force = force
        self.stop_requested = threading.Event()

        self.check_cuda = check_cuda
        self.runtime_ready = threading.Event()
        self.runtime_allowed = False

    def allow_runtime(self, allowed: bool):
        self.runtime_allowed = allowed
        self.runtime_ready.set()

    def request_soft_stop(self):
        self.stop_requested.set()
        self.runtime_ready.set()

    def _task(self, q: QueueItem):
        return engine.plan_outputs(q.source, q.output_base, self.outputs, self.force,
                                   self.config.get("transcription", {}).get("word_timestamps", False))

    def run(self):
        try:
            runtime = engine.ModelRuntime(self.config, self.workers, self.vad)
            next_index = completed = 0
            futures = {}
            with ThreadPoolExecutor(max_workers=self.workers) as pool:
                while next_index < len(self.items) or futures:
                    while (next_index < len(self.items) and len(futures) < self.workers
                           and not self.stop_requested.is_set()):
                        index = next_index
                        next_index += 1
                        item = self.items[index]
                        try:
                            task = self._task(item)
                            if self.stop_requested.is_set():
                                break
                            if isinstance(task, engine.TaskResult):
                                self.itemFinished.emit(index, True, task.message, str(item.output_base))
                            else:
                                if task.action == "transcribe" and self.check_cuda:
                                    self.runtimeRequired.emit()
                                    self.runtime_ready.wait()
                                    self.check_cuda = False
                                    if not self.runtime_allowed or self.stop_requested.is_set():
                                        self.stop_requested.set()
                                        break
                                self.itemStarted.emit(index)
                                callback = lambda value, i=index: self.itemProgress.emit(i, value)
                                future = pool.submit(engine.process_task, task, runtime, self.config, callback)
                                futures[future] = index
                                continue
                        except Exception as exc:
                            logging.exception("Ошибка подготовки %s", item.source)
                            self.itemFinished.emit(index, False, str(exc), str(item.output_base))
                        completed += 1
                        self.overall.emit(completed, len(self.items))

                    if not futures:
                        break
                    finished, _ = wait(futures, return_when=FIRST_COMPLETED)
                    for future in finished:
                        index = futures.pop(future)
                        try:
                            result = future.result()
                            ok, message = result.status == "success", result.message
                        except Exception as exc:
                            logging.exception("Ошибка обработки %s", self.items[index].source)
                            ok, message = False, str(exc)
                        self.itemFinished.emit(index, ok, message, str(self.items[index].output_base))
                        completed += 1
                        self.overall.emit(completed, len(self.items))
        except Exception:
            logging.exception("Критическая ошибка ProcessingThread")
            self.fatal.emit(traceback.format_exc())


class RuntimeInstallThread(QThread):
    progressValue = Signal(int)
    progressText = Signal(str)
    completed = Signal(str)
    failed = Signal(str)

    def __init__(self, runtime_dir: Path, cache_dir: Path, missing: list[str]):
        super().__init__()
        self.runtime_dir = runtime_dir
        self.cache_dir = cache_dir
        self.missing = missing
        self._cancel = threading.Event()

    def request_cancel(self):
        self._cancel.set()

    def run(self):
        try:
            def on_progress(done: int, total: int) -> None:
                value = 0 if total <= 0 else max(0, min(100, int(done * 100 / total)))
                self.progressValue.emit(value)

            manifest = nvidia_runtime.install_runtime(
                self.runtime_dir,
                self.cache_dir,
                missing_dlls=self.missing,
                progress=on_progress,
                status=self.progressText.emit,
                cancelled=self._cancel.is_set,
            )
            self.completed.emit(json.dumps(manifest, ensure_ascii=False))
        except nvidia_runtime.RuntimeInstallCancelled:
            self.failed.emit("Установка NVIDIA runtime отменена")
        except Exception:
            logging.exception("Не удалось установить NVIDIA runtime")
            self.failed.emit(traceback.format_exc())


class ModelDownloadThread(QThread):
    progressText = Signal(str)
    completed = Signal(str)
    failed = Signal(str)
    def __init__(self, repo_id: str, target: Path):
        super().__init__(); self.repo_id = repo_id; self.target = target
    def run(self):
        try:
            from huggingface_hub import snapshot_download
            self.progressText.emit(f"Downloading {self.repo_id}…")
            path = snapshot_download(repo_id=self.repo_id, local_dir=str(self.target))
            self.completed.emit(path)
        except Exception as exc:
            logging.exception("Ошибка загрузки модели %s", self.repo_id)
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class PreviewDialog(QDialog):
    def __init__(self, base: Path, parent=None):
        super().__init__(parent); self.setWindowTitle("Audiotext — " + parent.t("preview") if parent else "Audiotext"); self.resize(900, 650)
        tabs = QTabWidget()
        preferred = bool(parent and parent.words.isChecked())
        first = {}
        for words in (False, True):
            suffixes = engine.WORD_SUFFIXES if words else engine.PLAIN_SUFFIXES
            for title, suffix in zip(("TXT", "SRT", "JSON"), suffixes):
                path = engine.output_path(base, suffix)
                if not path.is_file():
                    continue
                edit = QPlainTextEdit()
                edit.setReadOnly(True)
                try:
                    edit.setPlainText(path.read_text(encoding="utf-8-sig"))
                except (OSError, UnicodeError) as exc:
                    edit.setPlainText(str(exc))
                if words:
                    title += parent.tr_ui(" · слова", " · words") if parent else " · words"
                first.setdefault(words, tabs.count())
                tabs.addTab(edit, title)
        if not first:
            tabs.addTab(QLabel(parent.tr_ui("Файл ещё не создан", "File not created") if parent else "—"), "—")
        tabs.setCurrentIndex(first.get(preferred, 0))
        lay = QVBoxLayout(self); lay.addWidget(tabs)


class ErrorDetailsDialog(QDialog):
    def __init__(self, item: QueueItem, parent=None):
        super().__init__(parent)
        tr = parent.tr_ui if parent else lambda ru, en: ru
        self.setWindowTitle("Audiotext — " + tr("Ошибка", "Error"))
        self.resize(820, 430)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        log_path = data_root() / "logs" / item.error_log if item.error_log else None
        text.setPlainText(
            tr("Файл: ", "File: ") + str(item.source) + tr("\n\nОшибка:\n", "\n\nError:\n")
            + (item.message or tr("Подробности не записаны", "No details recorded"))
            + (tr("\n\nЛог:\n", "\n\nLog:\n") + str(log_path) if log_path else "")
        )
        row = QHBoxLayout()
        open_logs = QPushButton(tr("Открыть папку логов", "Open logs folder"))
        open_logs.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(data_root() / "logs"))))
        close = QPushButton(tr("Закрыть", "Close"))
        close.clicked.connect(self.accept)
        row.addWidget(open_logs)
        row.addStretch()
        row.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(text)
        layout.addLayout(row)


class SettingsDialog(QDialog):
    def __init__(self, settings: QSettings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.tr_ui = parent.tr_ui if parent else lambda ru, en: en if settings.value("ui_language") == "en" else ru
        self.setWindowTitle("Audiotext — " + self.tr_ui("Настройки", "Settings"))
        self.resize(650, 460)
        self.active = selected_model_ref(parent.model) if parent else ""
        self.initial_local = bool(self.active and self.active == settings.value("model_path", ""))
        self.initial_preset = (self.active if self.active and not self.initial_local
                               else str(settings.value("model_ref", DEFAULT_MODEL_REF)))
        self.tabs = QTabWidget(); self.general = QWidget(); self.models = QWidget(); self.diag = QWidget()
        self.tabs.addTab(self.general, self.tr_ui("Основные / General", "General")); self.tabs.addTab(self.models, self.tr_ui("Модели / Models", "Models")); self.tabs.addTab(self.diag, self.tr_ui("Диагностика", "Diagnostics"))
        f = QFormLayout(self.general)
        self.ui_lang = QComboBox(); self.ui_lang.addItem("Русский", "ru"); self.ui_lang.addItem("English", "en")
        idx = self.ui_lang.findData(settings.value("ui_language", "ru")); self.ui_lang.setCurrentIndex(max(0, idx)); f.addRow(self.tr_ui("Язык интерфейса", "Interface language"), self.ui_lang)
        self.rec_lang = QComboBox(); self.rec_lang.setEditable(True); self.rec_lang.addItems(["ru", "en", "auto"]); self.rec_lang.setCurrentText(settings.value("recognition_language", "ru")); f.addRow(self.tr_ui("Язык распознавания", "Recognition language"), self.rec_lang)
        mf = QFormLayout(self.models)
        self.model_combo = QComboBox(); populate_model_combo(self.model_combo, self.initial_preset); mf.addRow(self.tr_ui("Модель", "Model"), self.model_combo)
        row = QHBoxLayout(); self.model_path = QLineEdit(settings.value("model_path", "")); b = QPushButton(self.tr_ui("Указать…", "Browse…")); b.clicked.connect(self.browse_model); row.addWidget(self.model_path); row.addWidget(b); mf.addRow(self.tr_ui("Локальная папка", "Local folder"), row)
        self.download_btn = QPushButton(self.tr_ui("Скачать выбранную модель", "Download selected model")); self.download_btn.clicked.connect(self.download_model); self.download_status = QLabel(""); mf.addRow(self.download_btn); mf.addRow(self.download_status)
        df = QVBoxLayout(self.diag); self.diag_text = QPlainTextEdit(); self.diag_text.setReadOnly(True); btn = QPushButton(self.tr_ui("Запустить диагностику", "Run diagnostics")); btn.clicked.connect(self.run_diag); exp = QPushButton(self.tr_ui("Экспортировать отчёт", "Export report")); exp.clicked.connect(self.export_diag); logs = QPushButton(self.tr_ui("Открыть папку логов", "Open logs folder")); logs.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(data_root() / "logs")))); df.addWidget(btn); df.addWidget(self.diag_text); df.addWidget(exp); df.addWidget(logs)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel); buttons.accepted.connect(self.save); buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.Save).setText(self.tr_ui("Сохранить", "Save"))
        buttons.button(QDialogButtonBox.Cancel).setText(self.tr_ui("Отмена", "Cancel"))
        lay = QVBoxLayout(self); lay.addWidget(self.tabs); lay.addWidget(buttons)

    def browse_model(self):
        p = QFileDialog.getExistingDirectory(self, "Model folder", self.model_path.text() or str(models_root()))
        if p: self.model_path.setText(p)
    def download_model(self):
        repo = selected_model_ref(self.model_combo)
        if not repo:
            QMessageBox.warning(self, APP_NAME, self.tr_ui("Укажите Hugging Face ID модели или выберите готовый вариант.", "Enter a Hugging Face model ID or select a preset."))
            return
        repo = {"small": "Systran/faster-whisper-small", "medium": "Systran/faster-whisper-medium"}.get(repo, repo)
        target = models_root() / repo.replace("/", "--")
        self.download_btn.setEnabled(False)
        self.dl = ModelDownloadThread(repo, target)
        self.dl.setParent(self)
        self.dl.progressText.connect(self.download_status.setText)
        self.dl.completed.connect(self.download_complete)
        self.dl.failed.connect(self.download_status.setText)
        self.dl.finished.connect(self.download_finished)
        if self.parent():
            self.dl.finished.connect(self.parent().background_finished)
        self.dl.start()

    def download_complete(self, path):
        self.model_path.setText(path)
        self.download_status.setText(self.tr_ui("Готово", "Ready"))

    def download_finished(self):
        self.download_btn.setEnabled(True)

    def run_diag(self):
        lines = [
            f"Audiotext {__version__}",
            f"Python: {sys.version}",
            f"Executable: {sys.executable}",
            f"Application root: {app_root()}",
            f"Data: {data_root()}",
            f"Models: {models_root()}",
            f"Managed CUDA runtime: {app_root() / 'runtime' / 'cuda'}",
            f"Visual C++ Runtime: {'OK' if nvidia_runtime.visual_cpp_runtime_available() else 'MISSING'}",
        ]
        try:
            r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"], capture_output=True, text=True, timeout=15)
            lines += ["NVIDIA: " + (r.stdout.strip() or r.stderr.strip())]
        except Exception as exc:
            lines += ["NVIDIA: ERROR " + str(exc)]

        report = engine.cuda_runtime_load_report({"runtime": {"cuda_dll_dirs": []}, "cuda": {"extra_dll_dirs": []}})
        lines.append("CUDA runtime: " + ("OK" if report["ok"] else "ERROR"))
        for name in engine.CUDA_REQUIRED_DLLS:
            location = report['found'].get(name, 'MISSING')
            load_error = report.get('load_errors', {}).get(name)
            lines.append(f"  {name}: {location}")
            if load_error:
                lines.append(f"    LOAD ERROR: {load_error}")
        lines.append("CUDA search paths:")
        lines.extend(f"  {path}" for path in report["directories"])

        try:
            engine.configure_cuda_dll_search({"runtime": {"cuda_dll_dirs": []}, "cuda": {"extra_dll_dirs": []}})
            import ctranslate2
            lines += [f"CTranslate2: {ctranslate2.__version__}", f"CUDA devices: {ctranslate2.get_cuda_device_count()}"]
        except Exception as exc:
            lines += ["CTranslate2: ERROR " + str(exc)]
        try:
            import faster_whisper
            lines += [f"faster-whisper: {getattr(faster_whisper, '__version__', 'installed')}"]
        except Exception as exc:
            lines += ["faster-whisper: ERROR " + str(exc)]
        log_path = latest_log_path()
        lines.append(f"Current log: {log_path or 'none'}")
        self.diag_text.setPlainText("\n".join(lines))
    def export_diag(self):
        p, _ = QFileDialog.getSaveFileName(self, "Save report", str(Path.home()/"Audiotext_diagnostics.txt"), "Text (*.txt)")
        if p: Path(p).write_text(self.diag_text.toPlainText(), encoding="utf-8")
    def save(self):
        self.settings.setValue("ui_language", self.ui_lang.currentData()); self.settings.setValue("recognition_language", self.rec_lang.currentText().strip())
        path = self.model_path.text().strip()
        preset = selected_model_ref(self.model_combo)
        if path != self.settings.value("model_path", ""):
            self.settings.setValue("use_local_model", bool(path))
        elif self.active:
            self.settings.setValue("use_local_model", self.initial_local and preset == self.initial_preset)
        self.settings.setValue("model_ref", preset)
        self.settings.setValue("model_path", path)
        self.accept()


def numeric_setting(settings, key, default, minimum, maximum):
    try:
        value = int(settings.value(key, default))
    except (TypeError, ValueError, OverflowError):
        return default
    return value if minimum <= value <= maximum else default


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__(); self.settings = portable_settings(); self.lang = self.settings.value("ui_language", "ru")
        self.items: list[QueueItem] = []; self.worker_thread = None; self.runtime_thread = None; self.runtime_dialog = None; self.setWindowTitle(f"Audiotext {__version__}"); self.resize(1180, 760)
        icon = QIcon(str(resource_path("Audiotext.ico"))); self.setWindowIcon(icon)
        self._rows = {}
        self._run_items = []
        self._active_sources = set()
        self._quit_after_run = False
        self._queue_writable = True
        self._queue_timer = QTimer(self)
        self._queue_timer.setSingleShot(True)
        self._queue_timer.timeout.connect(self.save_queue)
        self._build_ui(); self._build_tray(icon); self._apply_style(); self._restore_table_columns(); self.restore_state(); self.retranslate()

    def t(self, key): return TEXT.get(self.lang, TEXT["ru"]).get(key, key)
    def tr_ui(self, ru, en):
        return en if self.lang == "en" else ru

    def _build_ui(self):
        self.tabs = QTabWidget(); self.setCentralWidget(self.tabs); self.files_tab = QWidget(); self.folder_tab = QWidget(); self.tabs.addTab(self.files_tab, ""); self.tabs.addTab(self.folder_tab, "")
        self.settings_btn = QPushButton(); self.settings_btn.setObjectName("settingsCornerButton")
        self.settings_btn.clicked.connect(self.open_settings)
        self.tabs.setCornerWidget(self.settings_btn, Qt.TopRightCorner)
        self.table = DropTable(); self.table.filesDropped.connect(self.handle_drop); self.table.cellDoubleClicked.connect(self.preview_row)
        self.add_files_btn = QPushButton(); self.add_files_btn.clicked.connect(self.add_files); self.add_folder_files_btn = QPushButton(); self.add_folder_files_btn.clicked.connect(self.add_folder_to_queue)
        self.remove_btn = QPushButton(); self.remove_btn.clicked.connect(self.remove_selected); self.clear_done_btn = QPushButton(); self.clear_done_btn.clicked.connect(self.clear_done)
        self.retry_selected = QPushButton()
        self.retry_selected.clicked.connect(self.start_selected)
        self.retry_errors = QPushButton()
        self.retry_errors.clicked.connect(self.start_errors)
        top = QHBoxLayout(); [top.addWidget(w) for w in (self.add_files_btn, self.add_folder_files_btn, self.remove_btn, self.clear_done_btn, self.retry_selected, self.retry_errors)]; top.addStretch()
        self.quick_box = QGroupBox(); qf = QGridLayout(self.quick_box)
        self.model = QComboBox()
        self.load_main_models()
        self.workers = QSpinBox()
        self.workers.setRange(1, 32)
        self.workers.setSingleStep(1)
        self.workers.setAccelerated(True)
        self.workers.setWrapping(False)
        self.workers.setButtonSymbols(QAbstractSpinBox.UpDownArrows)
        self.workers.setKeyboardTracking(False)
        self.workers.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.workers.setValue(numeric_setting(self.settings, "workers", 2, 1, 32))
        # All processing options start unchecked. The user explicitly chooses
        # what should be produced for the current run.
        self.vad = QCheckBox(); self.vad.setChecked(False)
        self.force = QCheckBox(); self.force.setChecked(False)
        self.txt = QCheckBox("TXT"); self.txt.setChecked(False)
        self.srt = QCheckBox("SRT"); self.srt.setChecked(False)
        self.js = QCheckBox("JSON"); self.js.setChecked(False)
        self.model_label = QLabel()
        self.workers_label = QLabel()
        qf.addWidget(self.model_label,0,0); qf.addWidget(self.model,0,1,1,3); qf.addWidget(self.workers_label,1,0); qf.addWidget(self.workers,1,1); qf.addWidget(self.vad,1,2); qf.addWidget(self.force,1,3); qf.addWidget(self.txt,2,1); qf.addWidget(self.srt,2,2); qf.addWidget(self.js,2,3)
        self.words = QCheckBox()
        self._mode_chosen = False
        self.words.toggled.connect(self._mode_changed)
        qf.addWidget(self.words, 3, 1, 1, 3)
        self.plan_label = QLabel()
        self.plan_label.setWordWrap(True)
        self.plan_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.model.currentTextChanged.connect(self.update_plan)
        self.workers.valueChanged.connect(self.update_plan)
        for option in (self.txt, self.srt, self.js, self.force, self.words):
            option.toggled.connect(self.update_plan)
        self.start_btn = QPushButton(); self.start_btn.clicked.connect(self.start_processing); self.stop_btn = QPushButton(); self.stop_btn.setEnabled(False); self.stop_btn.clicked.connect(self.stop_processing)
        self.overall = QProgressBar(); self.overall.setRange(0,100); self.status_label = QLabel("")
        bottom = QHBoxLayout(); bottom.addWidget(self.start_btn); bottom.addWidget(self.stop_btn); bottom.addWidget(self.overall,1); bottom.addWidget(self.status_label)
        fl = QVBoxLayout(self.files_tab); fl.addLayout(top); fl.addWidget(self.table,1); fl.addWidget(self.quick_box); fl.addWidget(self.plan_label); fl.addLayout(bottom)
        # folder tab
        form = QFormLayout(); self.source_edit = QLineEdit(self.settings.value("last_source", "")); sb = QPushButton(); sb.clicked.connect(self.choose_source); sr = QHBoxLayout(); sr.addWidget(self.source_edit); sr.addWidget(sb); self.source_btn = sb
        self.output_mode = QComboBox(); self.output_mode.addItem("Рядом с аудио", "alongside"); self.output_mode.addItem("Зеркальная структура", "mirror"); self.output_edit = QLineEdit(self.settings.value("last_output", "")); ob = QPushButton(); ob.clicked.connect(self.choose_output); orow = QHBoxLayout(); orow.addWidget(self.output_edit); orow.addWidget(ob); self.output_btn = ob
        self.folder_labels = [QLabel() for _ in range(3)]
        for label, field in zip(self.folder_labels, (sr, self.output_mode, orow)):
            form.addRow(label, field)
        self.output_mode.currentIndexChanged.connect(self.update_output_controls)
        self.update_output_controls()
        self.folder_hint = QLabel(); self.scan_btn = QPushButton("Добавить найденные файлы в очередь"); self.scan_btn.clicked.connect(self.scan_folder)
        fol = QVBoxLayout(self.folder_tab); fol.addLayout(form); fol.addWidget(self.folder_hint); fol.addWidget(self.scan_btn); fol.addStretch()
        # Главное меню намеренно не используется: настройки доступны справа от вкладок.
        self.menuBar().hide()


    def _restore_table_columns(self):
        defaults = [360, 140, 110, 430]
        for index, default in enumerate(defaults):
            width = numeric_setting(self.settings, f"table_column_{index}", default, 70, 32768)
            self.table.setColumnWidth(index, max(70, width))

    def _save_table_columns(self):
        for index in range(self.table.columnCount()):
            self.settings.setValue(f"table_column_{index}", self.table.columnWidth(index))

    def _build_tray(self, icon):
        self.tray = QSystemTrayIcon(icon, self); m = QMenu(self); show = QAction("Audiotext", self); show.triggered.connect(self.showNormal); quit_a = QAction("Exit", self); quit_a.triggered.connect(self.quit_safely); m.addAction(show); m.addAction(quit_a); self.tray.setContextMenu(m); self.tray.activated.connect(lambda r: self.showNormal() if r == QSystemTrayIcon.DoubleClick else None); self.tray.show()
    def quit_safely(self):
        if self.runtime_thread and self.runtime_thread.isRunning():
            self._quit_after_run = True
            self.runtime_thread.request_cancel()
            return
        if self._active_sources:
            self._quit_after_run = True
            self.stop_processing()
            if self.runtime_thread and self.runtime_thread.isRunning():
                self.runtime_thread.request_cancel()
            return
        if any(thread.isRunning() for thread in self.findChildren(ModelDownloadThread)):
            self._quit_after_run = True
            self.tray.showMessage(APP_NAME, self.tr_ui(
                "Программа закроется после загрузки модели.", "Audiotext will quit after the model download."))
            return
        self.save_queue()
        self._save_table_columns()
        QApplication.quit()

    def _apply_style(self):
        up_arrow = resource_path("spin_up.svg").as_posix()
        down_arrow = resource_path("spin_down.svg").as_posix()
        self.setStyleSheet("""
        QWidget { background:#fbfbfc; color:#25262a; font-size:10pt; }
        QMainWindow, QDialog { background:#fbfbfc; }

        QPushButton {
            background:#ffffff;
            border:1px solid #bfc3cb;
            border-radius:7px;
            padding:7px 13px;
        }
        QPushButton:hover { border-color:#ef3b88; background:#fff8fb; }
        QPushButton:pressed { background:#fdeaf2; }
        QPushButton:disabled { color:#9b9ea6; background:#f3f4f6; border-color:#d8dae0; }
        QPushButton:default, QPushButton#primary {
            background:#ef3b88; color:white; border:1px solid #ef3b88; font-weight:600;
        }
        QPushButton#settingsCornerButton {
            background:#ffffff;
            border:1px solid #bfc3cb;
            border-radius:7px;
            padding:6px 14px;
            margin:4px 10px 4px 4px;
        }
        QPushButton#settingsCornerButton:hover { border-color:#ef3b88; background:#fff8fb; color:#d92472; }

        QTabWidget::pane {
            border:1px solid #d7d9df;
            border-radius:5px;
            background:#fbfbfc;
            top:-1px;
        }
        QTabBar { background:transparent; }
        QTabBar::tab {
            background:transparent;
            border:none;
            border-bottom:3px solid transparent;
            margin:0;
            padding:10px 18px;
        }
        QTabBar::tab:hover { color:#d92472; background:#fff8fb; }
        QTabBar::tab:selected {
            color:#d92472;
            border:none;
            border-bottom:3px solid #ef3b88;
            font-weight:500;
        }

        QCheckBox { spacing:7px; background:transparent; }
        QCheckBox::indicator {
            width:17px;
            height:17px;
            border:1px solid #aeb3bd;
            border-radius:4px;
            background:#ffffff;
        }
        QCheckBox::indicator:hover { border-color:#ef3b88; }
        QCheckBox::indicator:checked {
            background:#ef3b88;
            border-color:#ef3b88;
            image:none;
        }
        QCheckBox::indicator:checked:disabled { background:#d9a5bd; border-color:#d9a5bd; }

        QGroupBox {
            border:1px solid #d7d9df;
            border-radius:7px;
            margin-top:12px;
            padding-top:10px;
            background:#ffffff;
        }
        QGroupBox::title {
            subcontrol-origin:margin;
            left:10px;
            padding:0 5px;
            background:#fbfbfc;
        }

        QProgressBar { border:1px solid #bfc3cb; border-radius:6px; text-align:center; background:white; }
        QProgressBar::chunk { background:#ef3b88; border-radius:5px; }
        QLineEdit, QComboBox, QPlainTextEdit, QTableWidget {
            background:white;
            border:1px solid #bfc3cb;
            border-radius:5px;
            padding:4px;
            selection-background-color:#f7bdd6;
            selection-color:#25262a;
        }
        QSpinBox {
            background:white;
            border:1px solid #bfc3cb;
            border-radius:5px;
            padding:4px 28px 4px 7px;
            min-height:24px;
            selection-background-color:#f7bdd6;
            selection-color:#25262a;
        }
        QSpinBox::up-button {
            subcontrol-origin:border;
            subcontrol-position:top right;
            width:24px;
            border-left:1px solid #bfc3cb;
            border-bottom:1px solid #d7d9df;
            border-top-right-radius:5px;
            background:#f7f7f9;
        }
        QSpinBox::down-button {
            subcontrol-origin:border;
            subcontrol-position:bottom right;
            width:24px;
            border-left:1px solid #bfc3cb;
            border-top:0;
            border-bottom-right-radius:5px;
            background:#f7f7f9;
        }
        QSpinBox::up-button:hover, QSpinBox::down-button:hover { background:#fff0f6; }
        QSpinBox::up-button:pressed, QSpinBox::down-button:pressed { background:#f7bdd6; }
        QSpinBox::up-arrow {
            image:url("__SPIN_UP__");
            width:12px;
            height:8px;
        }
        QSpinBox::down-arrow {
            image:url("__SPIN_DOWN__");
            width:12px;
            height:8px;
        }
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus, QTableWidget:focus {
            border:1px solid #ef3b88;
        }
        QHeaderView::section {
            background:#f0f1f4;
            padding:7px;
            border:0;
            border-right:1px solid #c6c9d0;
            border-bottom:1px solid #bfc3cb;
        }
        QHeaderView::section:last { border-right:0; }
        """.replace("__SPIN_UP__", up_arrow).replace("__SPIN_DOWN__", down_arrow)); self.start_btn.setObjectName("primary")

    def retranslate(self):
        self.retry_selected.setText(self.tr_ui("Повторить выбранные", "Retry selected"))
        self.retry_errors.setText(self.tr_ui("Повторить ошибки", "Retry errors"))
        self.words.setText(self.tr_ui("Пословные таймкоды", "Word timestamps"))
        self.words.setToolTip(self.tr_ui(
            "TXT — строка на слово, SRT — субтитр на слово, JSON — массив слов. Файлы сохраняются отдельно с пометкой .words.",
            "TXT — one line per word, SRT — one cue per word, JSON — word arrays. Saved separately as .words files."))
        self.model_label.setText(self.t("model"))
        self.workers_label.setText(self.t("workers"))
        for label, key in zip(self.folder_labels, ("source_folder", "output_mode", "output_folder")):
            label.setText(self.t(key))
        for i, key in enumerate(("alongside", "mirror")):
            self.output_mode.setItemText(i, self.t(key))
        self.scan_btn.setText(self.tr_ui("Добавить найденные файлы в очередь", "Add files to queue"))
        self.refresh_table()
        self.tabs.setTabText(0,self.t("files")); self.tabs.setTabText(1,self.t("folders")); self.table.setHorizontalHeaderLabels([self.t("file"),self.t("status"),self.t("progress"),self.t("output")])
        self.add_files_btn.setText(self.t("add_files")); self.add_folder_files_btn.setText(self.t("add_folder")); self.remove_btn.setText(self.t("remove")); self.clear_done_btn.setText(self.t("clear_done")); self.start_btn.setText(self.t("start")); self.stop_btn.setText(self.t("stop")); self.vad.setText(self.t("vad")); self.force.setText(self.t("overwrite")); self.quick_box.setTitle(self.t("advanced")); self.source_btn.setText(self.t("choose")); self.output_btn.setText(self.t("choose")); self.folder_hint.setText(self.t("folder_mode_hint")); self.settings_btn.setText(self.t("settings"))

    def load_main_models(self):
        local = self.settings.value("model_path", "")
        preset = str(self.settings.value("model_ref", DEFAULT_MODEL_REF))
        populate_model_combo(self.model, preset)
        if local:
            self.model.addItem(f"{self.t('model_path')}: {local}", local)
            if self.settings.value("use_local_model", True, type=bool):
                self.model.setCurrentIndex(self.model.count() - 1)

    def update_output_controls(self):
        mirror = self.output_mode.currentData() == "mirror"
        self.output_edit.setEnabled(mirror)
        self.output_btn.setEnabled(mirror)

    def update_plan(self):
        candidates = self._run_items if self._active_sources else self._default_items()
        formats = [box.text() for box in (self.txt, self.srt, self.js) if box.isChecked()]
        if formats and self.words.isChecked():
            formats = [f".words.{fmt.lower()}" for fmt in formats]
        alongside = all(q.output_base.parent == q.source.parent for q in candidates)
        destination = (self.tr_ui("рядом с аудио", "next to audio") if alongside
                       else self.tr_ui("папки в столбце «Результат»", "folders in the Output column"))
        model = selected_model_ref(self.model)
        self.plan_label.setText(self.tr_ui(
            f"Файлов: {len(candidates)} · {', '.join(formats) or 'выберите формат'} · одновременно: {self.workers.value()} · {destination}\nМодель: {model}",
            f"Files: {len(candidates)} · {', '.join(formats) or 'select a format'} · parallel: {self.workers.value()} · {destination}\nModel: {model}"))
        self.model.setToolTip(model)

    def _mode_changed(self, _checked):
        self._mode_chosen = True

    def _default_items(self):
        return [q for q in self.items if self.force.isChecked() or q.status in ("waiting", "error")
                or (self._mode_chosen and q.status == "done" and q.word_times != self.words.isChecked())]

    def add_files(self):
        filt = "Audio (" + " ".join("*"+e for e in SUPPORTED) + ")"
        files, _ = QFileDialog.getOpenFileNames(self, self.t("add_files"), self.settings.value("last_source", str(Path.home())), filt)
        self.enqueue_paths([Path(x) for x in files])
    def add_folder_to_queue(self):
        p = QFileDialog.getExistingDirectory(self, self.t("add_folder"), self.settings.value("last_source", str(Path.home())))
        if p: self.enqueue_paths([Path(p)])
    def handle_drop(self, paths): self.enqueue_paths(paths)
    def enqueue_paths(self, paths):
        existing = {q.source.resolve() for q in self.items}
        files=[]
        for p in paths:
            if p.is_dir(): files.extend(x for x in p.rglob("*") if x.is_file() and x.suffix.lower() in engine.SUPPORTED_AUDIO_EXTENSIONS)
            elif p.is_file() and p.suffix.lower() in engine.SUPPORTED_AUDIO_EXTENSIONS: files.append(p)
        for p in sorted(files, key=engine.natural_sort_key):
            if p.resolve() in existing: continue
            self.items.append(QueueItem(p, p.with_suffix(""))); existing.add(p.resolve())
        if files: self.settings.setValue("last_source", str(files[0].parent))
        self.refresh_table(); self.save_queue()
    def refresh_table(self):
        self.table.setRowCount(len(self.items))
        self._rows = {q.source: r for r, q in enumerate(self.items)}
        for r, q in enumerate(self.items):
            self.paint_row(r, q)
        self.update_plan()

    def paint_row(self, row, item):
        progress = self.t("error") if item.status == "error" else f"{item.progress}%"
        values = (item.source.name, self.t(item.status), progress, str(item.output_base.parent))
        for column, text in enumerate(values):
            cell = self.table.item(row, column)
            if cell is None:
                cell = QTableWidgetItem()
                self.table.setItem(row, column, cell)
            cell.setText(text)
            cell.setToolTip(item.message if item.status == "error" else str(item.source))

    def remove_selected(self):
        rows=sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            if 0 <= r < len(self.items) and self.items[r].source not in self._active_sources: self.items.pop(r)
        self.refresh_table(); self.save_queue()
    def clear_done(self):
        self.items = [q for q in self.items if q.status != "done" or q.source in self._active_sources]
        self.refresh_table()
        self.save_queue()
    def choose_source(self):
        p=QFileDialog.getExistingDirectory(self,self.t("source_folder"),self.source_edit.text() or str(Path.home()))
        if p: self.source_edit.setText(p); self.settings.setValue("last_source",p)
    def choose_output(self):
        p=QFileDialog.getExistingDirectory(self,self.t("output_folder"),self.output_edit.text() or str(Path.home()))
        if p: self.output_edit.setText(p); self.settings.setValue("last_output",p)
    def scan_folder(self):
        if not self.source_edit.text().strip():
            QMessageBox.warning(self, APP_NAME, self.t("source_folder")); return
        src=Path(self.source_edit.text().strip()).resolve()
        if not src.is_dir(): QMessageBox.warning(self,APP_NAME,self.tr_ui("Исходная папка не найдена", "Source folder not found")); return
        if self.output_mode.currentData() == "mirror" and not self.output_edit.text().strip():
            QMessageBox.warning(self, APP_NAME, self.t("output_folder")); return
        files=[x for x in src.rglob("*") if x.is_file() and x.suffix.lower() in engine.SUPPORTED_AUDIO_EXTENSIONS]
        mode=self.output_mode.currentData(); out=Path(self.output_edit.text().strip()).resolve() if mode=="mirror" else None
        existing={q.source.resolve() for q in self.items}
        for p in sorted(files,key=engine.natural_sort_key):
            if p.resolve() in existing: continue
            base=p.with_suffix("") if mode=="alongside" else out / p.relative_to(src).with_suffix("")
            self.items.append(QueueItem(p,base)); existing.add(p.resolve())
        self.refresh_table(); self.save_queue(); self.tabs.setCurrentIndex(0)
    def build_config(self):
        model_ref = selected_model_ref(self.model)
        model_path = model_ref if model_ref == self.settings.value("model_path", "") or Path(model_ref).is_dir() else ""
        return {
            "model":{"name":model_ref,"device":"cuda","device_index":0,"compute_type":"float16","download_root":str(models_root()),"search_buzz_cache":False,"local_path":model_path or ""},
            "transcription":{"language":self.settings.value("recognition_language","ru"),"task":"transcribe","beam_size":5,"best_of":5,"temperature":[0.0,0.2,0.4,0.6,0.8,1.0],"condition_on_previous_text":True,"hotwords_file":"","word_timestamps":self.words.isChecked(),"vad":{"enabled":self.vad.isChecked(),"parameters":{"threshold":0.5,"min_silence_duration_ms":2000,"speech_pad_ms":400}}},
            "runtime":{"cuda_dll_dirs":[]},"cuda":{"extra_dll_dirs":[]},"output":{"write_txt":self.txt.isChecked(),"write_srt":self.srt.isChecked(),"write_json":self.js.isChecked()}
        }
    def _windows_runtime_ready_or_install(self, config: dict[str, Any]) -> bool:
        if os.name != "nt":
            return True
        if not nvidia_runtime.visual_cpp_runtime_available():
            answer = QMessageBox.question(
                self, APP_NAME, self.t("vc_missing"), QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes
            )
            if answer == QMessageBox.Yes:
                QDesktopServices.openUrl(QUrl(nvidia_runtime.VC_REDIST_URL))
            return False

        report = engine.cuda_runtime_load_report(config)
        if report["ok"]:
            return True
        if self.runtime_thread is not None and self.runtime_thread.isRunning():
            return False

        runtime_problems = list(report["missing"])
        runtime_problems.extend(name + " (не загружается)" for name in report.get("load_errors", {}))
        keys = nvidia_runtime.package_keys_for_missing(runtime_problems)
        total_bytes = sum(nvidia_runtime.PACKAGES[key].size for key in keys)
        total_gib = total_bytes / (1024 ** 3)
        message = self.t("runtime_install") + self.tr_ui(
            f"\n\nЗагрузка: примерно {total_gib:.2f} ГиБ.\n\nПроблема: ",
            f"\n\nDownload: about {total_gib:.2f} GiB.\n\nProblem: ") + ", ".join(runtime_problems)
        answer = QMessageBox.question(
            self, self.t("runtime_missing_title"), message, QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes
        )
        if answer != QMessageBox.Yes:
            return False

        self._start_runtime_install(runtime_problems)
        return False

    def _start_runtime_install(self, missing: list[str]):
        self.start_btn.setEnabled(False)
        dialog = QProgressDialog(self.tr_ui("Подготовка NVIDIA runtime…", "Preparing NVIDIA runtime…"), self.tr_ui("Отмена", "Cancel"), 0, 100, self)
        dialog.setWindowTitle("Audiotext — NVIDIA runtime")
        dialog.setWindowModality(Qt.WindowModal)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        dialog.setMinimumDuration(0)
        dialog.setValue(0)
        self.runtime_dialog = dialog

        self.runtime_thread = RuntimeInstallThread(
            app_root() / "runtime" / "cuda",
            data_root() / "cache" / "nvidia_runtime",
            list(missing),
        )
        self.runtime_thread.progressValue.connect(dialog.setValue)
        self.runtime_thread.progressText.connect(dialog.setLabelText)
        dialog.canceled.connect(self.runtime_thread.request_cancel)
        self.runtime_thread.completed.connect(self._runtime_install_done)
        self.runtime_thread.failed.connect(self._runtime_install_failed)
        self.runtime_thread.finished.connect(self.background_finished)
        self.runtime_thread.start()

    def background_finished(self):
        if self._quit_after_run:
            self.quit_safely()

    def _runtime_install_done(self, _manifest: str):
        if self.runtime_dialog:
            self.runtime_dialog.setValue(100)
            self.runtime_dialog.close()
        try:
            report = engine.cuda_runtime_load_report(self.worker_thread.config)
            if not report["ok"]:
                raise RuntimeError(f"{self.t('runtime_missing_title')}: {report['missing']} {report['load_errors']}")
        except Exception:
            logging.exception("CUDA verification failed")
            self._runtime_install_failed(traceback.format_exc())
            return
        self.worker_thread.allow_runtime(True)
        logging.info("Managed NVIDIA runtime installed and verified")

    def _runtime_install_failed(self, details: str):
        if self.runtime_dialog:
            self.runtime_dialog.close()
        self.worker_thread.allow_runtime(False)
        short = details.strip().splitlines()[-1] if details.strip() else "Неизвестная ошибка"
        QMessageBox.critical(
            self, APP_NAME,
            self.tr_ui("Не удалось установить NVIDIA runtime.\n\n", "NVIDIA runtime installation failed.\n\n") + short +
            self.tr_ui("\n\nПодробности записаны в:\n", "\n\nLog:\n") + str(latest_log_path() or (data_root() / "logs"))
        )

    def start_selected(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        self.launch([self.items[i] for i in rows])

    def start_errors(self):
        self.launch([q for q in self.items if q.status == "error"])

    def start_processing(self):
        self.launch(self._default_items())

    def launch(self, selected):
        if self._active_sources or not selected:
            return
        if not selected_model_ref(self.model):
            QMessageBox.warning(self, APP_NAME, self.tr_ui("Выберите модель", "Select a model"))
            return
        if not (self.txt.isChecked() or self.srt.isChecked() or self.js.isChecked()):
            QMessageBox.warning(self, APP_NAME, self.t("select_output"))
            return
        selected_sources = {q.source for q in selected}
        conflicts = engine.find_collisions(self.items, text_outputs=self.txt.isChecked() or self.srt.isChecked())
        for group in conflicts.values():
            if selected_sources.intersection(q.source for q in group):
                names = "\n".join(str(q.source) for q in group)
                QMessageBox.warning(self, APP_NAME, self.tr_ui(
                    "Совпадают пути результатов. Переименуйте один файл или измените папку вывода:",
                    "Output paths conflict. Rename one input or change its output folder:") + "\n" + names)
                return
        self.settings.setValue("workers", self.workers.value())
        model = selected_model_ref(self.model)
        local = bool(model and model == self.settings.value("model_path", ""))
        self.settings.setValue("use_local_model", local)
        if not local:
            self.settings.setValue("model_ref", model)
        self._run_items = list(selected)
        self._active_sources = selected_sources
        self._completed_in_run = self._progress_sum = 0
        self._fatal = False
        self._run_errors = []
        self.refresh_table()
        self.save_queue()
        prevent_sleep(True)
        for control in (self.start_btn, self.retry_selected, self.retry_errors, self.quick_box, self.settings_btn):
            control.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.worker_thread = ProcessingThread(
            self._run_items, self.build_config(), self.workers.value(), self.vad.isChecked(),
            {"txt": self.txt.isChecked(), "srt": self.srt.isChecked(), "json": self.js.isChecked()},
            self.force.isChecked(), check_cuda=True)
        self.overall.setValue(0)
        self.status_label.setText(f"0/{len(selected)}")
        self.worker_thread.runtimeRequired.connect(self.check_runtime)
        self.worker_thread.itemStarted.connect(self.mark_started)
        self.worker_thread.itemProgress.connect(self.mark_progress)
        self.worker_thread.itemFinished.connect(self.mark_finished)
        self.worker_thread.overall.connect(self.update_overall)
        self.worker_thread.fatal.connect(self.show_fatal)
        self.worker_thread.finished.connect(self.run_finished)
        self.worker_thread.start()

    def check_runtime(self):
        if self.worker_thread.stop_requested.is_set():
            self.worker_thread.allow_runtime(False)
            return
        try:
            if self._windows_runtime_ready_or_install(self.worker_thread.config):
                self.worker_thread.allow_runtime(True)
            elif self.runtime_dialog is None:
                self.worker_thread.allow_runtime(False)
        except Exception:
            self.worker_thread.allow_runtime(False)
            self.show_fatal(traceback.format_exc())

    def stop_processing(self):
        if self.worker_thread:
            self.worker_thread.request_soft_stop()
            self.stop_btn.setEnabled(False)

    def mark_started(self, index):
        item = self._run_items[index]
        item.status, item.progress, item.message = "running", 0, ""
        self.paint_row(self._rows[item.source], item)

    def mark_progress(self, index, progress):
        item = self._run_items[index]
        if item.status != "running" or item.source not in self._rows:
            return
        value = max(item.progress, min(99, int(progress)))
        self._progress_sum += value - item.progress
        item.progress = value
        self.table.item(self._rows[item.source], 2).setText(f"{value}%")
        self.overall.setValue(self._progress_sum // len(self._run_items))

    def mark_finished(self, index, ok, msg, out):
        item = self._run_items[index]
        self._progress_sum += 100 - (item.progress if item.status == "running" else 0)
        item.status, item.progress, item.message = ("done" if ok else "error"), 100, msg
        item.error_log = CURRENT_LOG_PATH.name if not ok and CURRENT_LOG_PATH else ""
        if ok:
            item.word_times = self.words.isChecked()
        else:
            self._run_errors.append(item)
        self.paint_row(self._rows[item.source], item)
        self.overall.setValue(self._progress_sum // len(self._run_items))
        if not self._queue_timer.isActive():
            self._queue_timer.start(500)

    def update_overall(self, done, total):
        self._completed_in_run = done
        self.status_label.setText(f"{done}/{total}")

    def show_fatal(self, text):
        self._fatal = True
        logging.error("Fatal processing error:\n%s", text)
        QMessageBox.critical(self, APP_NAME, text + f"\n\nЛог: {latest_log_path() or ''}")

    def run_finished(self):
        prevent_sleep(False)
        self._active_sources = set()
        self.runtime_dialog = None
        for control in (self.start_btn, self.retry_selected, self.retry_errors, self.quick_box, self.settings_btn):
            control.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.save_queue()
        self.update_plan()
        errors = self._run_errors
        if errors:
            QMessageBox.warning(self, APP_NAME, f"{self.t('errors_done')}: {len(errors)}\n\n{errors[0].message}\n\n{latest_log_path() or ''}")
        if self._fatal or errors:
            message = self.t("errors_done")
        elif self.worker_thread.stop_requested.is_set():
            message = self.tr_ui("Остановлено. Оставшиеся записи сохранены.", "Stopped. Remaining files are queued.")
        else:
            message = self.t("finished")
        self.tray.showMessage(APP_NAME, message, QSystemTrayIcon.Warning if errors or self._fatal else QSystemTrayIcon.Information, 5000)

        if self._quit_after_run:
            self.quit_safely()

    def preview_row(self,row,col):
        if 0 <= row < len(self.items):
            if self.items[row].status == "error":
                ErrorDetailsDialog(self.items[row], self).exec()
            else:
                PreviewDialog(self.items[row].output_base,self).exec()
    def open_settings(self):
        d=SettingsDialog(self.settings,self)
        if d.exec():
            self.lang = self.settings.value("ui_language", "ru")
            self.load_main_models()
            self.retranslate()
    def save_queue(self):
        self._queue_timer.stop()
        if not self._queue_writable:
            return
        payload = [{"source": queue_path(q.source), "output_base": queue_base(q.output_base),
                    "status": q.status if q.status != "running" else "waiting",
                    "progress": q.progress if q.status != "running" else 0,
                    "message": q.message, "word_times": q.word_times, "error_log": q.error_log} for q in self.items]
        try:
            engine.atomic_write_text(data_root() / "queue.json", json.dumps(payload, ensure_ascii=False, indent=2))
        except OSError as exc:
            logging.exception("Ошибка сохранения очереди")
            self.status_label.setText(str(exc))
    def restore_state(self):
        p=data_root()/"queue.json"
        if not p.exists(): return
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                raise ValueError("Некорректная очередь")
            items = []
            seen = set()
            for entry in raw:
                source = restore_path(entry["source"])
                if source in seen:
                    continue
                seen.add(source)
                status = entry.get("status", "waiting")
                if status not in ("done", "error"):
                    status = "waiting"
                base = restore_base(entry["output_base"])
                words = entry.get("word_times") is True
                message = str(entry.get("message") or "")
                log = Path(str(entry.get("error_log") or "")).name if status == "error" else ""
                suffixes = engine.WORD_SUFFIXES if words else engine.PLAIN_SUFFIXES
                try:
                    if not source.is_file():
                        status, log = "error", ""
                        message = self.tr_ui("Исходный файл недоступен: ", "Source file unavailable: ") + str(source)
                    elif status == "done" and not any(engine.output_path(base, ext).is_file() for ext in suffixes):
                        status, message = "waiting", ""
                except OSError as exc:
                    status, message, log = "error", str(exc), ""
                items.append(QueueItem(source, base, status, 0 if status == "waiting" else 100, message, words, log))
            unfinished = any(item.status != "done" for item in items)
            if unfinished and QMessageBox.question(self, self.t("resume_title"), self.t("resume_text"),
                                                    QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
                return
            self.items = items
            self.refresh_table()
        except (OSError, ValueError, TypeError, KeyError) as exc:
            backup = p.with_name(f"queue.recovery-{dt.datetime.now():%Y%m%d-%H%M%S-%f}.json")
            try:
                p.rename(backup)
                details = str(backup)
            except OSError:
                self._queue_writable = False
                details = str(p)
            logging.warning("Ошибка чтения очереди %s: %s", details, exc)
            QMessageBox.warning(self, APP_NAME, self.tr_ui(
                "Не удалось прочитать очередь. Исходный файл сохранён:", "Could not read queue. Original file retained:") + "\n" + details)
    def closeEvent(self,event):
        self.save_queue(); self._save_table_columns()
        if self.settings.value("minimize_to_tray",True,type=bool) and self.tray.isVisible(): self.hide(); event.ignore(); self.tray.showMessage(APP_NAME,self.tr_ui("Audiotext работает в трее", "Audiotext is running in the system tray"),QSystemTrayIcon.Information,2500)
        else:
            event.ignore()
            self.quit_safely()


def main():
    setup_gui_logging()

    def exception_hook(exc_type, exc_value, exc_tb):
        logging.critical("Unhandled GUI exception", exc_info=(exc_type, exc_value, exc_tb))
        try:
            QMessageBox.critical(None, APP_NAME, f"{exc_type.__name__}: {exc_value}\n\nЛог: {latest_log_path() or ''}")
        except Exception:
            pass

    sys.excepthook = exception_hook
    QApplication.setOrganizationName(ORG_NAME); QApplication.setApplicationName(APP_NAME); QApplication.setApplicationVersion(__version__)
    app=QApplication(sys.argv); app.setQuitOnLastWindowClosed(False); icon=QIcon(str(resource_path("Audiotext.ico"))); app.setWindowIcon(icon)
    w=MainWindow(); w.show(); sys.exit(app.exec())

if __name__ == "__main__": main()
