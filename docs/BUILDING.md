# Building

Windows 10 or 11 x64, PowerShell 7, Git, Visual Studio 2022 or its Build Tools with **Desktop
development with C++** and a Windows SDK. The codec step also needs CMake, Ninja and a Rust
toolchain; Rust compiles the SVG library resvg and nothing else. Tests need Python 3.12 or newer
with the packages in `scripts/corpus-requirements.txt` and the full build of FFmpeg 9.1 in the path.

| Step | Command | Result |
| --- | --- | --- |
| Compiler | `./scripts/toolchain.ps1` | Blood 0.0.28 and LLVM 23.1.7 in `build/toolchain`, checked by SHA-256. Per-user installs work too. Older Windows versions also need `zstd` in the path. |
| Codecs | `./scripts/deps.ps1` | DLLs, import libraries, licences and LGPL sources in `build/deps`. Run once per change of `scripts/deps`. |
| Program | `./scripts/build.ps1` | `build/release/kova-image.exe`, `kova_thumbnails.dll` and `codecs/` |
| Debug | `./scripts/build.ps1 -Configuration Debug` | the same in `build/debug` |
| Unit tests | `./scripts/test.ps1` | `blood check` and all tests |
| Portable | `./scripts/package.ps1` | folder and ZIP in `dist`, with checksums and the LGPL source archive |
| Installer | `./scripts/installer.ps1` | `dist/Kova-Image-<version>-x64-setup.exe`, builds the portable package first; needs Inno Setup 6 |

If `deps.ps1` fails with path lengths, give it a short folder: `./scripts/deps.ps1 -Work C:/kv`.

The version lives in `package.blood`; update `assets/app.manifest` with it. The default processor
level is x86-64-v2. The codecs choose AVX2 at run time, and AVX2 for the program itself made no
measurable difference.

## Command line

```text
kova-image.exe [options] [--] [file or folder]
  --software                           draw with the processor (WARP)
  --dpi=N                              pretend this display resolution, for tests
  --measure=DIR                        write the time of every frame to DIR/frames.tsv
  --probe LIST OUT [DUMPDIR]           decode the files named in LIST without a window, one JSON line each
  --register-file-associations         Open with, for this user       (--unregister-…)
  --register-thumbnails                Explorer previews              (--unregister-…)
  --register-menu                      Explorer context menu          (--unregister-…)
```

## Test tools

All tools start their windows on a monitor that is not the main one, use a settings folder of their
own and never move the real mouse.

| Script | Purpose |
| --- | --- |
| `corpus.py OUT` | writes the image corpus with reference pixels |
| `check_corpus.py CORPUS` | decodes it with the release EXE and compares every pixel; writes `results.csv` |
| `ui_corpus.py CORPUS` | pages through it in the real window and compares the screen |
| `ui_animation.py CORPUS` | steps through animations in the window, frame by frame |
| `thumbnail_test.py CORPUS` | asks the preview DLL for every format |
| `media_test.py WORKDIR` | plays every tested container and codec in the window |
| `ui_test.py` | menus, buttons, dialogs, keyboard, renderer change, drag and drop, stress |
| `ui_test.py --only clipboard` | the copy commands; replaces the clipboard, so it never runs by itself |
| `ui_sizes.py IMAGE OUT` | 45 combinations of window size and scale |
| `ui_matrix.py FOLDER OUT` | the 30 documented screens |
| `ui_compare.py REFERENCE SHOT OUT` | SSIM, colour and outline deviation, difference image |
| `large_images.py WORKDIR` | pictures from 100 to 2,700 megapixels |
| `decode_times.py WORKDIR` | decode time per format at 12 megapixels |
| `bench.py EXE WORKDIR` | start, image change, frame times, memory. Run it alone. |
