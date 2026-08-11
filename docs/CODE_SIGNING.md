# Подпись Windows-релизов и SmartScreen

Audiotext может собираться без сертификата, но такой EXE/установщик остаётся неподписанным и Windows Defender SmartScreen может показывать предупреждение.

`BUILD_RELEASE.bat` теперь умеет использовать Authenticode-подпись, если у разработчика уже есть доверенный code-signing сертификат в хранилище Windows.

Укажите SHA-1 thumbprint сертификата:

```bat
set AUDIOTEXT_SIGN_CERT_SHA1=ВАШ_THUMBPRINT
BUILD_RELEASE.bat
```

При необходимости можно изменить timestamp server:

```bat
set AUDIOTEXT_TIMESTAMP_URL=https://ваш-timestamp-server
```

Скрипт `SIGN_FILE.bat` ищет `signtool.exe`, подписывает сначала `Audiotext.exe`, затем готовый установщик, и проверяет Authenticode-подпись.

Если `AUDIOTEXT_SIGN_CERT_SHA1` не задан, сборка не прерывается: файлы создаются неподписанными и выводится явное предупреждение.

Для публичного open-source проекта можно рассмотреть SignPath Foundation; другой вариант — коммерческий OV-сертификат или Microsoft Artifact Signing. Самоподписанный сертификат предназначен для разработки и не решает проблему доверия на чужих ПК.
