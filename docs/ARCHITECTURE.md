# Архитектура Audiotext 1.1.1

- `audiotext/app.py` — GUI, очередь, настройки, прогресс, диагностика, отображение ошибок и запуск runtime-bootstrap.
- `audiotext/engine.py` — движок Faster Whisper: модель, CUDA search path, транскрибация, VAD, атомарная запись TXT/SRT/JSON.
- `audiotext/nvidia_runtime.py` — загрузка, SHA-256-проверка и установка закреплённых официальных NVIDIA cuBLAS/cuDNN redistributables.
- `data/settings.ini` — portable-настройки.
- `data/queue.json` — очередь и последнее сообщение об ошибке.
- `data/logs/*.log` — полные логи GUI и worker traceback.
- `models/` — скачанные модели.
- `runtime/cuda/` — управляемые Audiotext CUDA/cuDNN DLL.
- `runtime/licenses/` — лицензии, извлечённые из NVIDIA runtime archives.

Все portable-каталоги располагаются рядом с `Audiotext.exe`. В установленной версии это `%LOCALAPPDATA%\Programs\Audiotext`.

EXE собирается в режиме `onedir`: Qt, AV, Faster Whisper и CTranslate2 надёжнее распространять как каталог приложения, а не как один самораспаковывающийся файл.

## Поиск CUDA DLL

Приоритет поиска:

1. `runtime\cuda` Audiotext;
2. runtime внутри frozen bundle, если он присутствует;
3. явно заданные каталоги конфигурации;
4. `CUDA_PATH\bin`;
5. совместимые DLL внутри Buzz;
6. системный `PATH`.

Buzz теперь является только возможным источником уже имеющихся DLL и модели, а не обязательной зависимостью.

## Прогресс обработки

`ModelRuntime.transcribe()` получает сегменты Faster Whisper как generator. После каждого сегмента его конечный таймкод сравнивается с длительностью исходного аудио. Так GUI обновляет фактический прогресс по временной шкале, а последние проценты резервируются под формирование и запись выходных файлов.

## Ошибки

Worker исключения пишутся через `logging.exception()` в `data\logs`. Краткое сообщение сохраняется в `queue.json`, показывается в tooltip строки, итоговом окне и отдельном диалоге по двойному клику на строке с ошибкой.
