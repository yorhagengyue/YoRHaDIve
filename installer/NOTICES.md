# spacedive for Windows • Third-party software

This independent desktop assistant uses OpenAI Codex. It is distributed by the [spacedive project](https://github.com/yorhagengyue/spacedive). Third-party components retain their own licenses and copyrights. Paths below are relative to the installation directory. The exact sources and file digests for downloaded assets are in `licenses/assets.json`. Python wheels and hashes are listed in `licenses/windows-x64.lock`.

## Codex and the runtime

- [OpenAI Codex 0.179.0](https://github.com/openai/codex/tree/rust-v0.179.0), Copyright 2025 OpenAI. The official Windows x64 executable is redistributed unmodified under Apache-2.0. See `licenses/Codex-LICENSE.txt`, `licenses/Codex-NOTICE.txt` and `licenses/Ratatui.txt`.
- [CPython 3.13.17](https://www.python.org/downloads/release/python-31317/), Python Software Foundation. The isolated import path in `runtime/python313._pth` is configured for this distribution. See `runtime/LICENSE.txt`.
- The Windows installer uses [NSIS 3.11](https://nsis.sourceforge.io/License). Windows Media Foundation is provided by Windows. The installer includes no FFmpeg executable.

## Qt and Qt for Python

spacedive dynamically links to unmodified [Qt](https://www.qt.io/) 6.12.1 (Core, Gui, Network, Widgets and associated Qt Base plugins), PySide6 Essentials 6.12.1 and Shiboken6 6.12.1 under the GNU Lesser General Public License version 3. The full GNU GPL v3 and LGPL v3 texts are in `licenses/GPL-3.0.txt` and `licenses/LGPL-3.0.txt`.

You may replace the libraries under `lib/PySide6` and `lib/shiboken6` with compatible modified versions. You may modify the application for your own use and reverse engineer it for debugging such modifications. Rebuilding the application is not required to replace those shared libraries. Copyright belongs to The Qt Company Ltd. and other contributors as specified in the corresponding source files.

Matching source archives are available from the [spacedive release](https://github.com/yorhagengyue/spacedive/releases) and upstream [Qt Base 6.12.1](https://download.qt.io/archive/qt/6.12/6.12.1/submodules/qtbase-everywhere-src-6.12.1.tar.xz) and [PySide6 and Shiboken6 6.12.1](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/pyside-setup-everywhere-src-6.12.1.tar.xz).

## Local speech and inference

- [X-ASR zh-en](https://github.com/Gilgamesh-J/X-ASR), the X-ASR authors, Apache-2.0. The bundled INT8 ONNX model and tokens are the unmodified files of the [sherpa-onnx release](https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models) `sherpa-onnx-x-asr-zipformer-transducer-zh-en-punct-int8-2026-06-03`. `spacedive/x_asr.vocab` is the word list of its `bpe.model`, written out as text. See `licenses/X-ASR.txt`.
- [Silero VAD](https://github.com/snakers4/silero-vad), Silero Team, supplied via [faster-whisper v1.2.1](https://github.com/SYSTRAN/faster-whisper/tree/v1.2.1), MIT. See `licenses/Silero-VAD.txt` and `licenses/faster-whisper.txt`.
- [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx), Apache-2.0. [ONNX Runtime](https://github.com/microsoft/onnxruntime), Microsoft, MIT. See `lib/onnxruntime/LICENSE` and `lib/onnxruntime/ThirdPartyNotices.txt`.
- [PortAudio](https://www.portaudio.com/), distributed by python-sounddevice, see `licenses/PortAudio.txt`. The ASIO variant is excluded.

See the individual `lib/*.dist-info` directories for additional package metadata, license texts and notices, including NumPy, Pillow, comtypes, pywinrt, sounddevice, mss, cffi and their dependencies.
