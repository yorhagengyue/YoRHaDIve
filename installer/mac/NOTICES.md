# spacedive for Mac • Third-party software

This independent desktop assistant uses OpenAI Codex. It is distributed by the [spacedive project](https://github.com/yorhagengyue/spacedive). Third-party components retain their own licenses and copyrights. Paths below are relative to `spacedive.app/Contents/Resources`. The exact sources and file digests for downloaded assets are in `licenses/assets-mac.json` and `licenses/assets.json`. Python wheels and hashes are listed in `licenses/macos-arm64.lock`. Where a library came for two kinds of processor, only the part for Apple silicon is included.

## Codex and the runtime

- [OpenAI Codex 0.179.0](https://github.com/openai/codex/tree/rust-v0.179.0), Copyright 2025 OpenAI. The official macOS arm64 executable is redistributed unmodified, with the signature of its maker, under Apache-2.0. See `licenses/Codex-LICENSE.txt`, `licenses/Codex-NOTICE.txt` and `licenses/Ratatui.txt`.
- [CPython 3.12.16](https://www.python.org/downloads/release/python-31216/), Python Software Foundation, as built by [python-build-standalone](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215). See `python/lib/python3.12/LICENSE.txt`. Parts that are not used (Tk, IDLE, pip, the tests) are left out. The libraries built into it (OpenSSL, libffi, SQLite, bzip2, XZ, mpdecimal, Expat, libedit and others) are in `licenses/Python-libraries.rst`.
- No FFmpeg is included.

## Qt and Qt for Python

spacedive dynamically links to [Qt](https://www.qt.io/) 6.12.1 (Core, Gui, Network, Widgets and associated Qt Base plugins), PySide6 Essentials 6.12.1 and Shiboken6 6.12.1 under the GNU Lesser General Public License version 3. The full GNU GPL v3 and LGPL v3 texts are in `licenses/GPL-3.0.txt` and `licenses/LGPL-3.0.txt`.

They are the libraries of the official wheels, reduced to the part for Apple silicon and signed again; nothing else was changed in them.

You may replace the libraries under `python/lib/python3.12/site-packages/PySide6` and `.../shiboken6` with compatible modified versions, and then sign the program again for yourself: `codesign --force --deep --sign - spacedive.app`. You may modify the application for your own use and reverse engineer it for debugging such modifications. Rebuilding the application is not required to replace those shared libraries. Copyright belongs to The Qt Company Ltd. and other contributors as specified in the corresponding source files.

Matching source archives are available from the [spacedive release](https://github.com/yorhagengyue/spacedive/releases) and upstream [Qt Base 6.12.1](https://download.qt.io/archive/qt/6.12/6.12.1/submodules/qtbase-everywhere-src-6.12.1.tar.xz) and [PySide6 and Shiboken6 6.12.1](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/pyside-setup-everywhere-src-6.12.1.tar.xz).

## Local speech and inference

- [X-ASR zh-en](https://github.com/Gilgamesh-J/X-ASR), the X-ASR authors, Apache-2.0. The bundled INT8 ONNX model and tokens are the unmodified files of the [sherpa-onnx release](https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models) `sherpa-onnx-x-asr-zipformer-transducer-zh-en-punct-int8-2026-06-03`. `app/spacedive/x_asr.vocab` is the word list of its `bpe.model`, written out as text. See `licenses/X-ASR.txt`.
- [Silero VAD](https://github.com/snakers4/silero-vad), Silero Team, supplied via [faster-whisper v1.2.1](https://github.com/SYSTRAN/faster-whisper/tree/v1.2.1), MIT. See `licenses/Silero-VAD.txt` and `licenses/faster-whisper.txt`.
- [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx), Apache-2.0, see `sherpa_onnx-2.0.4.dist-info/licenses/LICENSE`, which is also that of sherpa-onnx-core. From version 2.0 it contains no espeak-ng. [ONNX Runtime](https://github.com/microsoft/onnxruntime), Microsoft, MIT. See `LICENSE` and `ThirdPartyNotices.txt` in `python/lib/python3.12/site-packages/onnxruntime`.
- [PortAudio](https://www.portaudio.com/), distributed by python-sounddevice, see `licenses/PortAudio.txt`.
- [PyObjC 13.1](https://github.com/ronaldoussoren/pyobjc), Copyright 2002, 2003 Bill Bumgarner, Ronald Oussoren, Steve Majewski, Lele Gaifax, et al., Copyright 2003-2025 Ronald Oussoren, MIT. One text for all of its packages: `pyobjc_framework_cocoa-13.1.dist-info/licenses/LICENSE.txt`.

See the individual `*.dist-info` directories in `python/lib/python3.12/site-packages` for additional package metadata, license texts and notices, including NumPy, Pillow, PyObjC, sounddevice, mss, cffi and their dependencies.
