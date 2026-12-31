<p align="center">
  <img src="docs/images/banner.svg" width="100%" alt="Kova Image - Open a file. See it immediately. Move on.">
</p>

<h1 align="center">Kova Image</h1>

<p align="center">
  <b>A fast, quiet image, video and audio viewer for Windows.</b><br>
  Native. No accounts, no cloud, no telemetry. Just your files.
</p>

<p align="center">
  <a href="https://github.com/cubiix3/Kova-Image/releases/latest"><img src="https://img.shields.io/github/v/release/cubiix3/Kova-Image?label=download&color=86d5f4&labelColor=101214" alt="Latest release"></a>
  <a href="https://github.com/cubiix3/Kova-Image/actions/workflows/ci.yml"><img src="https://github.com/cubiix3/Kova-Image/actions/workflows/ci.yml/badge.svg" alt="Windows CI"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011%20x64-253e4b?labelColor=101214" alt="Windows 10 and 11, x64">
  <a href="https://blood-lang.org"><img src="https://img.shields.io/badge/written%20in-Blood-86d5f4?labelColor=101214" alt="Written in Blood"></a>
  <a href="#license"><img src="https://img.shields.io/badge/license-MIT%20OR%20Apache--2.0-253e4b?labelColor=101214" alt="MIT OR Apache-2.0"></a>
</p>

<p align="center">
  <img src="docs/ui-validation/final/01-hauptfenster.webp" width="900" alt="Kova Image with a photo, histogram, file and camera details and the filmstrip">
</p>

Kova Image opens a file, shows it and lets you move through its folder with the arrow keys. It is a
viewer, not an editor. It is written in [Blood](https://blood-lang.org) with Direct3D 11, Direct2D
and established codec libraries, and is a sibling of
[Kova Screen](https://github.com/cubiix3/Kova-Screen). The interface is German.

> [!NOTE]
> This page describes version 1.0, a complete rewrite. It is **not released yet**: the latest download is
> still 0.3.0, the old program. To use 1.0 today, [build it](#building).
> The [validation record](docs/VALIDATION.md) says what was tested and what was not.

## What it does

- **Opens nearly everything.** JPEG, PNG, WebP, AVIF, HEIC, JPEG XL, JPEG 2000, TIFF, SVG, camera RAW,
  PSD, XCF, EXR, HDR, DDS, KTX, TGA and many older formats, without any Windows extension. See
  [formats](docs/FORMATS.md).
- **Fast.** The window appears after about 50 ms and the first picture after about 130 ms on the test
  machine. See [performance](docs/PERFORMANCE.md).
- **Large pictures.** Pictures of 500 megapixels and more open, limited by the free memory.
- **Correct colour.** Embedded profiles, EXIF orientation, tone mapping for HDR pictures, optional
  monitor profile.
- **Video, audio and animations** with bundled decoders, frame stepping, speed and loop.
- **Four views.** Standard, extended with details and filmstrip, minimal, and a developer view for
  textures with channels, mip levels, cube faces, normal preview and pixel values.
- **Separate decoder processes.** A broken file can end a decoder, the window stays.
- **Careful with files.** Deleting goes to the recycle bin and can be undone.
- **At home on Windows.** Per-user installer, Open with, Explorer previews, context menu, screen
  reader names, light and dark theme.

| Texture view | Comparison |
| :---: | :---: |
| ![Texture with alpha channel, pixel values and mip levels](docs/ui-validation/final/15-dds-textur.webp) | ![Two photos side by side](docs/ui-validation/final/24-vergleich.webp) |

All screenshots come from the running program with synthetic pictures.

## Download

Until 1.0 is released, the link below leads to version 0.3.0.

1. Download `Kova-Image-<version>-x64-setup.exe` from the
   [latest release](https://github.com/cubiix3/Kova-Image/releases/latest).
2. Run it. It installs for your user and needs no administrator rights. Builds are unsigned, so
   Windows SmartScreen warns on first run.
3. Choose Kova Image as the default program in the Windows settings if you like.

The portable ZIP needs no installation: unpack it and start `kova-image.exe`. Keep the `codecs` folder
beside the program. Settings are stored in `%LOCALAPPDATA%\Kova Image`.

## Keys

| Action | Key |
| --- | --- |
| Open file / folder | `Ctrl+O` / `Ctrl+Shift+O`, or drop it |
| Next / previous / first / last | `→` / `←` / `Home` / `End` |
| Zoom, fit, 100 % | mouse wheel, `+`, `-`, `0`, `1` |
| Fit width / height | `W` / `Shift+W` |
| Rotate, flip | `R`, `Shift+R`, `H`, `V` |
| Full screen | `F11` or double click |
| Details / inspector / filmstrip | `I` / `Shift+I` / `T` |
| Standard / extended / minimal / developer view | `F6` / `F7` / `F8` / `F9` |
| Compare with the next picture | `C` |
| Channel, normal preview | `K`, `N` |
| Page or mip level, cube face | `,` `.`, with `Shift` |
| Develop RAW | `E` |
| Play, seek, step | `Space`, `Ctrl+←/→`, `Alt+←/→` |
| Slideshow | `F5` |
| Copy picture / file / path | `Ctrl+C` / `Ctrl+Alt+C` / `Ctrl+Shift+C` |
| Rename, recycle bin, undo | `F2`, `Del`, `Ctrl+Z` |
| Settings / all keys | `Ctrl+,` / `F1` |

Every key can be changed in the settings.

## Limits

- Photos from real cameras in RAW form were not part of the tests, only generated DNG files.
- No editing, albums, cloud, streaming or PDF, by design.
- PSD, ORA and KRA show the merged picture stored in the file.
- More in [known gaps](docs/FORMATS.md#known-gaps).

## Building

```powershell
./scripts/toolchain.ps1
./scripts/deps.ps1
./scripts/build.ps1
```

[docs/BUILDING.md](docs/BUILDING.md) has the requirements, packages and tests.
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) explains how the parts fit together. Please read
[CONTRIBUTING.md](CONTRIBUTING.md) before a pull request and [SECURITY.md](SECURITY.md) before you
report a vulnerability.

## License

[MIT](LICENSE-MIT) or [Apache-2.0](LICENSE-APACHE), at your option. Bundled libraries keep their own
licences, some of them LGPL; see [third-party notices](THIRD_PARTY_NOTICES.md).
