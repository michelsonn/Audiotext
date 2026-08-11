# NVIDIA runtime в Audiotext 1.1.1

Faster Whisper на GPU требует CUDA 12 cuBLAS и cuDNN 9. Audiotext 1.1.1 больше не зависит от того, установлены ли эти DLL вместе с Buzz или CUDA Toolkit.

## Обычный пользователь

При первом запуске транскрибации Audiotext проверяет наличие:

- `cublas64_12.dll`;
- `cublasLt64_12.dll`;
- `cudnn64_9.dll`.

Если полного совместимого набора нет, программа предлагает автоматически скачать официальный NVIDIA runtime. Загружаются закреплённые версии:

- cuBLAS `12.8.4.1`;
- cuDNN `9.10.2.21` для CUDA 12.

Архивы скачиваются только с `developer.download.nvidia.com`, проверяются по SHA-256 из официальных NVIDIA redistrib manifest и распаковываются в:

```text
Audiotext\runtime\cuda\
```

После успешной установки скачанные ZIP удаляются. В `runtime\cuda\runtime-manifest.json` сохраняются версии, URL и контрольные суммы.

## Microsoft Visual C++ Runtime

На Windows также требуется Microsoft Visual C++ Runtime x64. Audiotext проверяет наличие основных runtime DLL. Если они отсутствуют, программа предлагает открыть официальный установщик Microsoft. Установка системного компонента не выполняется скрыто.

## Для разработчика / offline build

Чтобы заранее положить NVIDIA runtime в portable-сборку:

```bat
tools\FETCH_NVIDIA_RUNTIME.bat
BUILD_EXE.bat
```

`BUILD_EXE.bat` копирует подготовленный `runtime\cuda` в `dist\Audiotext\runtime\cuda`. DLL намеренно исключены из Git.

## Почему версии закреплены

Runtime не обновляется автоматически до «самого нового». Версии фиксируются на уровне релиза Audiotext, чтобы новая публикация сторонней библиотеки не меняла рабочее окружение уже проверенной версии программы.
