# Kova Image project instructions

Kova Image is a Windows image viewer with local video and audio playback, written in Blood.
Keep the viewer-only scope. A nested `Kova-Screen/` checkout is an independent project.

## Context and paths

- `README.md`, `CONTRIBUTING.md`: product scope, build and contribution rules.
- `docs/BUILDING.md`: commands and test tools. `docs/VALIDATION.md`: results and untested areas.
- `docs/ARCHITECTURE.md`, `docs/SECURITY_ARCHITECTURE.md`: processes, contracts, limits.
- `docs/FORMATS.md`: verified format and decoder matrix. `docs/DEPENDENCIES.md`: native libraries.
- `src/ui`: window, rendering, settings. `src/worker`, `src/ipc`: decoder processes. `src/codec`: detection and decoders. `src/image`: pixel kernels and colour. `src/media`: video, audio, animations. `src/shell`: Explorer integration. `src/sys`: Win32 and COM bindings.
- `scripts/`: PowerShell 7 build scripts, Python test tools. `packaging/`: installer.
- Blood 0.0.28 is pinned. `blood guide` and `blood map` document the language and its library.

## Architecture and invariants

- The interface process never parses a media file. Codecs run in worker processes at low integrity; the player process is separate.
- Codec DLLs are delay loaded from `codecs/` beside the program. The interface process loads none of them.
- Every decoder follows `src/codec/contract.blood`: it fills a `Picture`, checks sizes before it allocates and reports a `Fault` class.
- Formats are identified by content. The extension only decides between formats without a signature.
- A worker's shared section holds straight sRGB BGRA with halved levels. The interface trusts the section's real size, never the numbers in a message.
- Only the newest request may change the view. Stale workers are asked to stop and restarted after 120 ms.
- Keep the previous picture visible while loading. Copy and delete act on the displayed file only.
- No render loop: the window paints when something changed. Handlers inside the state box queue calls that re-enter Windows as `Outer` work.
- Graphics failures end in WARP rendering, never in an empty window.
- No networking, telemetry, daemon or single-instance protocol. Windows owns the default app choice.

## Verification and delivery

- `scripts/test.ps1` (check and unit tests), then `scripts/build.ps1`, then `scripts/check_corpus.py` and `scripts/ui_test.py` against the release EXE.
- `docs/BUILDING.md` lists all test tools. Windows belong on a monitor that is not the main one; tests never move the real mouse or replace the clipboard unasked.
- After a change of `scripts/deps*`: also `ui_corpus.py`, `media_test.py`, `ui_animation.py` and `thumbnail_test.py`.
- A new format or variant needs detection, a fixture or corpus generator, a reference comparison and an entry in `docs/FORMATS.md`.
- Test runs set their own `LOCALAPPDATA`. Never touch the user's settings or files.
- Do not commit personal images, private paths, credentials, machine state or build output.
- Contributions are MIT OR Apache-2.0.
