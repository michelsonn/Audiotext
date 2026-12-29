# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all, copy_metadata

datas = [('resources/Audiotext.ico', 'resources'), ('resources/spin_*.svg', 'resources')]
datas.append(('resources/licenses/*.txt', 'licenses'))
for distribution in ('PySide6-Essentials', 'shiboken6', 'psutil', 'hf-xet', 'PyYAML',
                     'filelock', 'fsspec', 'httpx', 'httpcore', 'h11', 'anyio', 'idna',
                     'typing-extensions', 'packaging', 'flatbuffers', 'protobuf'):
    datas.extend(copy_metadata(distribution))
binaries=[]; hiddenimports=[]
for package in ('faster_whisper','ctranslate2','av','huggingface_hub','tokenizers','onnxruntime'):
    try:
        d,b,h=collect_all(package); datas+=d; binaries+=b; hiddenimports+=h
    except Exception:
        pass

a=Analysis(['main.pyw'], pathex=[], binaries=binaries, datas=datas, hiddenimports=hiddenimports,
           hookspath=[], hooksconfig={}, runtime_hooks=[], excludes=['tkinter'], noarchive=False)
# Package metadata may include local bytecode with the build machine's paths.
a.datas = [item for item in a.datas if not item[0].lower().endswith(('.pyc', '.pyo'))]
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name='Audiotext',debug=False,bootloader_ignore_signals=False,
        strip=False,upx=True,console=False,disable_windowed_traceback=False,
        icon='resources/Audiotext.ico',version='version_info.txt')
coll=COLLECT(exe,a.binaries,a.datas,strip=False,upx=True,upx_exclude=[],name='Audiotext')
