# Audiotext

**Audiotext** — бесплатный многопоточный транскрибатор аудио для Windows на базе Faster Whisper.

Он рассчитан на локальную обработку больших наборов файлов с NVIDIA GPU: файлы не отправляются в облако, а результаты сохраняются в TXT, SRT и JSON.

## Скачать Audiotext 1.3.1 для Windows x64

- [Установщик EXE](https://github.com/michelsonn/Audiotext/releases/download/v1.3.1/Audiotext_Setup_1.3.1.exe)
- [Переносимая версия ZIP](https://github.com/michelsonn/Audiotext/releases/download/v1.3.1/Audiotext-1.3.1-windows-x64.zip) — распакуйте всю папку и запустите Audiotext.exe.
- [Описание версии и контрольные суммы SHA-256](https://github.com/michelsonn/Audiotext/releases/tag/v1.3.1)

Требуется видеокарта NVIDIA. При первом запуске распознавания понадобится интернет для загрузки модели и недостающих библиотек. Сборка без цифровой подписи, поэтому Windows может показать предупреждение.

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
- загрузка рекомендованных моделей из интерфейса;
- автоматическая проверка CUDA 12 / cuDNN 9 и загрузка закреплённого официального NVIDIA runtime при необходимости;
- постоянные логи ошибок в `data\logs`;
- подробная диагностика CUDA DLL и двойной клик по ошибочной строке для просмотра причины.

## Обновление с предыдущей версии

Дождитесь окончания обработки и полностью закройте Audiotext через значок в области уведомлений. Запустите установщик под той же учётной записью Windows и выберите прежнюю папку. Предварительное удаление не требуется. Установщик не заменяет папки `data` и `models`. Для переносимой версии распакуйте ZIP в отдельную папку.

## Работа с очередью в 1.3.1

Если диск с записью временно недоступен, задание останется в очереди. Подключите диск и нажмите «Повторить ошибки». Если Audiotext обнаружит изменения файлов во время обработки или не сможет проверить непустой TXT или SRT, проверьте содержимое файлов перед повтором. Сохраните нужные копии перед включением перезаписи.

«Запустить» обрабатывает ожидающие файлы и ошибки. «Повторить выбранные» ограничивает запуск выделенными строками. Готовые выбранные форматы сохраняются, пока выключена перезапись. Для нового распознавания с заменой результата включите «Перезаписывать выбранные форматы». При обычном запуске с перезаписью в план включаются и завершённые записи.

Файл `call.manager.wav` даёт `call.manager.txt`. Если пути результата совпадут у двух источников, программа покажет их до обработки. В режиме зеркального вывода укажите обе папки. Для восстановления недостающего TXT/SRT Audiotext может использовать собственный JSON с совпадающими путём, размером и временем изменения источника.

Отметьте нужные форматы и включите **«Пословные таймкоды»**. Вы можете выбрать любой один формат или несколько. Для `call.wav` появятся только отмеченные файлы.

- `call.words.txt` — по строке на слово, например `[00:00:01.240 --> 00:00:01.620] Привет!`.
- `call.words.srt` — по одному субтитру на слово.
- `call.words.json` — схема 2 с массивом `words` в каждом сегменте, началом и концом слова в секундах и оценкой вероятности.

Границы слов оценивает Faster Whisper, они могут отличаться от произнесённых. Такой режим может работать дольше. Обычные TXT, SRT и `.segments.json` сохраняются отдельно. Переключение режима позволяет запустить уже готовые строки ещё раз. Для добавления формата в том же режиме нажмите «Повторить выбранные». Проверенный JSON с пословными метками из версии 1.2.0 подходит для восстановления без повторного распознавания.

В режиме языка `auto` результат определения записывается в `transcription.detected_language`. Слова привязаны ко времени внутри одной записи. Объединение каналов выполняется отдельно.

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
- интернет при первой загрузке выбранной модели;
- при отсутствии локальных CUDA/cuDNN DLL — интернет для однократной загрузки NVIDIA runtime (около 1.16 ГиБ).

Audiotext в текущем виде не ориентирован на CPU-only, AMD GPU или macOS/Linux.

## Быстрый запуск из исходников

1. Установите Python и актуальный драйвер NVIDIA.
2. Клонируйте или скачайте репозиторий.
3. Запустите:

```bat
RUN_DEV.bat
```

Скрипт создаст локальное окружение `.venv`, установит зависимости и запустит приложение.

## Перенос папки

Закройте программу и консоли, перенесите папку целиком, включая скрытые окружения, `data` и `models`. Обычные команды запуска и сборки вызывают `PREPARE_PROJECT.bat` сами. Перед прямым запуском Python или работой из IDE вызовите его один раз из нового каталога. Локальный Python и уже установленные зависимости сохраняются. На другом компьютере системный Python, драйвер и Inno Setup могут потребовать установки.

У готовой portable-версии достаточно перенести весь каталог с EXE. Запустите новую версию до первого переноса, чтобы она сохранила расположение папки. Внешние записи и модели сохраняют абсолютные пути. Старые результаты без сведений о переносе могут потребовать проверки вручную.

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
release\Audiotext_Setup_1.3.1.exe
```

Установщик ставит Audiotext в пользовательскую папку `%LOCALAPPDATA%\Programs\Audiotext`, поэтому приложение может сохранять модели и настройки без прав администратора.

## NVIDIA CUDA/cuDNN без зависимости от Buzz

Перед GPU-транскрибацией Audiotext проверяет наличие совместимых библиотек CUDA 12 / cuDNN 9. Если полного набора нет, программа предлагает скачать закреплённые официальные NVIDIA redistributables, проверяет их SHA-256 и устанавливает в `runtime\cuda` рядом с приложением. Полный CUDA Toolkit для этого не нужен.

Для offline-сборки разработчик может заранее выполнить:

```bat
tools\FETCH_NVIDIA_RUNTIME.bat
```

После этого `BUILD_EXE.bat` включит подготовленный runtime в portable-папку.

## Логи и диагностика

Audiotext создаёт лог каждого запуска в `data\logs`. При ошибке краткая причина сохраняется в очереди и показывается в интерфейсе; двойной клик по строке с ошибкой открывает подробности и путь к логу. В разделе «Настройки → Диагностика» отображаются найденные CUDA DLL и их фактические пути.

## SmartScreen и подпись

Сборка поддерживает Authenticode через `SIGN_FILE.bat`. Если переменная `AUDIOTEXT_SIGN_CERT_SHA1` не задана, релиз будет создан неподписанным; такой установщик может вызывать предупреждение Windows SmartScreen. Подробности: [`docs/CODE_SIGNING.md`](docs/CODE_SIGNING.md).

## Portable-структура

После запуска рядом с программой создаются:

```text
Audiotext\
  Audiotext.exe
  models\
  data\
    settings.ini
    queue.json
    logs\
  runtime\
    cuda\
```

Эти каталоги исключены из Git через `.gitignore`.

## Публикация релиза

1. Соберите приложение через `BUILD_EXE.bat`.
2. Проверьте запуск на чистой Windows-системе или отдельной учётной записи.
3. Упакуйте целиком `dist\Audiotext` в файл вида:

```text
Audiotext-1.3.1-windows-x64.zip
```

4. Создайте GitHub Release с тегом `v1.3.1` и приложите ZIP и `Audiotext_Setup_1.3.1.exe`.
5. Не добавляйте модели, `.venv`, `.buildenv`, `build`, `dist` и пользовательские настройки в сам репозиторий.

Подробная последовательность: [`docs/GITHUB_PUBLISHING.md`](docs/GITHUB_PUBLISHING.md).

## Документация

- [`docs/SPECIFICATION.md`](docs/SPECIFICATION.md) — спецификация;
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — архитектура;
- [`docs/DEVELOPMENT_HISTORY.md`](docs/DEVELOPMENT_HISTORY.md) — история разработки;
- [`docs/CONTINUATION_GUIDE.md`](docs/CONTINUATION_GUIDE.md) — продолжение проекта;
- [`docs/INSTALLER.md`](docs/INSTALLER.md) — сборка и устройство установщика;
- [`docs/NVIDIA_RUNTIME.md`](docs/NVIDIA_RUNTIME.md) — автоматический CUDA/cuDNN runtime;
- [`docs/CODE_SIGNING.md`](docs/CODE_SIGNING.md) — Authenticode и SmartScreen;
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

Version 1.3.1 improves file protection, queue recovery and model selection. Version 1.3.0 introduced word-level timestamps independently for TXT, SRT and JSON, plus relocation support for project-local paths. Version 1.1.1 introduced a self-managed pinned NVIDIA CUDA/cuDNN runtime bootstrap, persistent logs, loadability diagnostics, and optional Authenticode signing support for Windows releases. An unsigned build may still trigger Windows SmartScreen.

Audiotext is a free, open-source, multi-worker Windows audio transcription application powered by Faster Whisper and designed for local NVIDIA CUDA processing.

Main features include file/folder queues, drag-and-drop, 1–32 workers, VAD, TXT/SRT/JSON export, mirrored output folders, resumable queues, bilingual UI, portable settings, and in-app model download.

Run from source with `RUN_DEV.bat`; build the portable application with `BUILD_EXE.bat`, or build the Windows installer with `BUILD_RELEASE.bat`. The complete output folder under `dist\Audiotext` must be distributed, not the executable alone.

Audiotext source code is licensed under MIT. Third-party libraries and models remain under their respective licenses.
