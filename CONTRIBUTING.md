# Contributing

## Requirements

Windows 10 or 11 x64, PowerShell 7, Git, and Visual Studio 2022 (or its Build Tools) with
**Desktop development with C++** and a Windows SDK. Building the codec libraries also needs CMake,
Ninja and a Rust toolchain; Rust is used for the SVG library resvg only. Python 3 with Pillow and
NumPy runs the corpus and interface tests.

## Build and test

```powershell
./scripts/toolchain.ps1   # Blood 0.0.28 and LLVM 23.1.7 into build/toolchain, checked by SHA-256
./scripts/deps.ps1        # pinned codec libraries into build/deps, once, takes a while
./scripts/test.ps1        # blood check and all unit tests
./scripts/build.ps1       # release build into build/release
python scripts/corpus.py build/corpus
python scripts/check_corpus.py build/corpus
python scripts/ui_test.py
```

[docs/BUILDING.md](docs/BUILDING.md) covers debug builds, packaging and the installer.

Add tests for changes to decoding, navigation, cancellation or limits. Generate fixtures, keep them
small and free to redistribute. Never commit build output, personal images, private paths or
credentials.

## Pull requests

Keep changes focused. Explain the visible behaviour, the risks and what you tested. Discuss new
dependencies and formats first, with licence, memory and failure behaviour. Contributions are
accepted under MIT OR Apache-2.0.

## Security reports

Follow [SECURITY.md](SECURITY.md). Do not attach sensitive samples to a public issue.
