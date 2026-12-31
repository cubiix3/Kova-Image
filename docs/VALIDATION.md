# Validation of version 1.0.0

All numbers come from the release EXE on Windows 11 on 31 December 2026, with the library versions in
[DEPENDENCIES.md](DEPENDENCIES.md). The commands are in [BUILDING.md](BUILDING.md#test-tools).

| Check | Result |
| --- | --- |
| Unit tests | 27 of 27 |
| Corpus, every pixel against an independent reference | 7063 of 7063 cases, 6643 files, no fallback used |
| Corpus in the real window | 6461 of 6461 pictures |
| Animations in the window, frame by frame | 58 of 58 |
| Video and audio in the window, video with and without hardware | 47 of 47 |
| Explorer preview DLL | 1494 of 1494, 300 more calls without growth |
| Interface: menus, buttons, dialogs, keyboard, drop, renderer change, stress | 201 of 201 |
| Layouts, 800 × 600 to 3840 × 2160 at 100 to 200 % | 45 of 45 |
| Pictures from 18 to 1000 megapixels | 10 of 10 |
| Portable ZIP in another folder without developer tools | corpus and interface checks passed |
| Installer: install, previews through the shell, uninstall | passed, no registry difference afterwards |

The corpus consists of generated files. 100 % there means that the declared variants decode correctly. It
is no promise for every file in the world.

During development about 50,000 mutated and truncated files went through the decoders. Crashes in Kova's own code were
fixed. Two files crash libktx; that ends a decoder process and shows an error.

## Why version 0.3.0 rejected valid files

| Cause | Now |
| --- | --- |
| At most 32 megapixels, JPEG 64, sides up to 32,768 | half of the free memory, up to 8 GB |
| At most 128 MB per file, RAW 1 GB | 4 GB for pictures, no limit for video |
| 256 MB decode budget; float pictures counted canvas and result | one budget for the result |
| Unsupported formats above a limit were reported as too large | content decides first |
| TGA with a short extension area or unknown alpha type refused | extension data is optional |
| DDS only BC1 to BC5 unsigned, BC7 and few packed formats, first picture only, short row pitch refused | all DXGI formats of the corpus, mips, cubes, arrays, volumes, row pitch computed |
| Own HEIC decoder for intra pictures only | libheif with libde265 |
| AVIF stopped working until restart after one decoder failure | a failed process is replaced |
| TIFF first page only, no CUR, DIB, ICNS | supported |
| RAW only the embedded JPEG | also development |
| No PSD, JPEG 2000, JPEG XR, PCX, FITS, XBM, XPM, KTX, PVR, XCF, ORA, KRA | supported |
| HDR in AVIF and HEIC shown as stored | tone mapped |

## Not tested

- RAW files of camera makers, and photos taken with real phones.
- Copying to the clipboard: `ui_test.py --only clipboard` exists but did not run, because it would have
  replaced the clipboard of the test machine. Setting the wallpaper, "Open with" and "Show in Explorer"
  were not triggered either.
- Several graphics cards, a real driver reset, monitors with HDR, Windows 10, a clean machine, screen
  readers by listening.
- The CI workflow has not run since the rewrite.

## Known issues

- About two handles of ended driver threads stay per change between graphics card and software in the
  settings. Kova releases every device completely; memory does not grow.
- After uninstalling, preview DLLs can stay until the Explorer host that uses them ends.
- High contrast themes are not followed. Version 0.3.0 did that.
- Gaps by format are listed in [FORMATS.md](FORMATS.md#known-gaps).
