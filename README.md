# Audiotext

**Audiotext** — бесплатный многопоточный транскрибатор аудио для Windows на базе Faster Whisper.

Он рассчитан на локальную обработку больших наборов файлов с NVIDIA GPU: файлы не отправляются в облако, а результаты сохраняются в TXT, SRT и JSON.

> Текущий статус: ранняя публичная версия. Программа уже используется автором в реальной пакетной обработке, но перед массовым распространением желательно дополнительное тестирование на разных компьютерах.

## Возможности

- локальная транскрибация через Faster Whisper и CTranslate2;
- Windows + NVIDIA CUDA;
- обработка отдельных файлов и целых папок;
- drag-and-drop;
- очередь заданий;
- от 1 до 32 параллельных воркеров;
- VAD для пропуска тишины (включается пользователем);
- экспорт TXT, SRT и JSON — нужные форматы выбираются перед запуском;
- сохранение структуры исходных папок;
- пропуск уже готовых результатов;
- остановка после текущих заданий;
- восстановление незавершённой очереди;
- реальный прогресс по каждому файлу на основе обработанной временной шкалы аудио;
- русский и английский интерфейс;
- portable-хранение моделей и настроек рядом с программой;
- загрузка рекомендованных моделей из интерфейса.

## Рекомендуемая модель

По умолчанию рекомендуется:

```text
mobiuslabsgmbh/faster-whisper-large-v3-turbo
```

При первом использовании модель загружается автоматически. Она не входит в репозиторий и не должна добавляться в Git.

## Системные требования

- Windows 10/11 x64;
- современный Python 3 для запуска исходников;
- NVIDIA GPU с совместимыми CUDA-драйверами;
- достаточно свободного места для моделей и результатов;
- интернет при первой загрузке выбранной модели.

Audiotext в текущем виде не ориентирован на CPU-only, AMD GPU или macOS/Linux.

## Быстрый запуск из исходников

1. Установите Python и актуальный драйвер NVIDIA.
2. Клонируйте или скачайте репозиторий.
3. Запустите:

```bat
RUN_DEV.bat
```

Скрипт создаст локальное окружение `.venv`, установит зависимости и запустит приложение.

## Сборка portable-версии

Запустите:

```bat
BUILD_EXE.bat
```

Готовая сборка появится в:

```text
dist\Audiotext\
```

Распространять нужно **всю папку `dist\Audiotext`**, а не один файл `Audiotext.exe`.

## Сборка установщика

Для установщика используется Inno Setup 6. После установки Inno Setup запустите:

```bat
BUILD_RELEASE.bat
```

Скрипт сначала соберёт приложение, затем создаст:

```text
release\Audiotext_Setup_1.1.0.exe
```

Установщик ставит Audiotext в пользовательскую папку `%LOCALAPPDATA%\Programs\Audiotext`, поэтому приложение может сохранять модели и настройки без прав администратора.

## Portable-структура

После запуска рядом с программой создаются:

```text
Audiotext\
  Audiotext.exe
  models\
  data\
    settings.ini
    queue.json
```

Эти каталоги исключены из Git через `.gitignore`.

## Публикация релиза

1. Соберите приложение через `BUILD_EXE.bat`.
2. Проверьте запуск на чистой Windows-системе или отдельной учётной записи.
3. Упакуйте целиком `dist\Audiotext` в файл вида:

```text
Audiotext-1.1.0-windows-x64.zip
```

4. Создайте GitHub Release с тегом `v1.1.0` и приложите ZIP и `Audiotext_Setup_1.1.0.exe`.
5. Не добавляйте модели, `.venv`, `.buildenv`, `build`, `dist` и пользовательские настройки в сам репозиторий.

Подробная последовательность: [`docs/GITHUB_PUBLISHING.md`](docs/GITHUB_PUBLISHING.md).

## Документация

- [`docs/SPECIFICATION.md`](docs/SPECIFICATION.md) — спецификация;
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — архитектура;
- [`docs/DEVELOPMENT_HISTORY.md`](docs/DEVELOPMENT_HISTORY.md) — история разработки;
- [`docs/CONTINUATION_GUIDE.md`](docs/CONTINUATION_GUIDE.md) — продолжение проекта;
- [`docs/INSTALLER.md`](docs/INSTALLER.md) — сборка и устройство установщика;
- [`CHANGELOG.md`](CHANGELOG.md) — изменения по версиям;
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — участие в разработке;
- [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) — сторонние компоненты.

## Конфиденциальность

Распознавание выполняется локально. Однако при загрузке модели приложение обращается к хранилищу модели в интернете. Пользователь самостоятельно отвечает за законность обработки аудиозаписей и соблюдение требований к персональным данным.

## Лицензия

Исходный код Audiotext распространяется по лицензии MIT. Сторонние библиотеки и модели имеют собственные лицензии; перед распространением бинарной сборки необходимо сохранить их уведомления и выполнить условия соответствующих лицензий.

Copyright © 2026 Mikhail Zuev

---

## English

Audiotext is a free, open-source, multi-worker Windows audio transcription application powered by Faster Whisper and designed for local NVIDIA CUDA processing.

Main features include file/folder queues, drag-and-drop, 1–32 workers, VAD, TXT/SRT/JSON export, mirrored output folders, resumable queues, bilingual UI, portable settings, and in-app model download.

Run from source with `RUN_DEV.bat`; build the portable application with `BUILD_EXE.bat`, or build the Windows installer with `BUILD_RELEASE.bat`. The complete output folder under `dist\Audiotext` must be distributed, not the executable alone.

Audiotext source code is licensed under MIT. Third-party libraries and models remain under their respective licenses.
