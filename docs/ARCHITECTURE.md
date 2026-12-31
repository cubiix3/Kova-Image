# Architecture

One Blood package builds one program and one DLL. The same EXE runs as interface, decoder worker or
player, depending on its first argument.

```mermaid
flowchart LR
    Input[Keyboard, mouse, command line, drop] --> UI[Interface process]
    UI -- request --> W1[Decoder workers, low integrity]
    UI -- request --> P[Player process]
    W1 -- shared section, BGRA with halved levels --> UI
    P -- ring of frames --> UI
    P --> Audio[WASAPI]
    UI --> GPU[Direct3D 11, Direct2D]
    Explorer[Explorer preview host] --> DLL[kova_thumbnails.dll]
```

| Folder | Content |
| --- | --- |
| `src/app` | entry, command line, `--probe` |
| `src/ui` | window, painting, menus, settings, accessibility, all state of the interface |
| `src/ipc` | mailbox between interface and workers, start and supervision of processes |
| `src/worker` | requests, folder scan, thumbnails |
| `src/codec` | detection by content, one file per decoder family, fallback order, animations |
| `src/image` | colour, scaling and level kernels |
| `src/media` | FFmpeg demuxing and decoding, clock, audio, animation playback |
| `src/shell` | registration, file operations, preview provider |
| `src/sys` | Win32 and COM bindings |

## From file to screen

1. The interface writes a request into the mailbox of a free worker. Only the newest request may
   change the view. A worker with an outdated request is asked to stop and restarted after 120 ms.
2. The worker maps the file, detects the format from the first 64 KB and runs the decoders of
   `select.blood` in order. A fallback leaves a note that the inspector shows.
3. `kova.image.finish` applies orientation, the embedded profile, tone mapping for values above white,
   and builds halved levels. The result is straight sRGB BGRA in a shared section.
4. The interface checks the real size of the section, uploads the level that fits the zoom and paints.
   The previous picture stays until then.

Neighbours in both directions are decoded ahead. The cache counts bytes and drops the least recently used.

JPEGs beyond the memory budget are decoded at a reduced size with a note. Other formats beyond it
give an error that names the size.

## Drawing

Direct2D on a Direct3D 11 device with a DXGI flip swap chain, text through DirectWrite. The window
starts on WARP, which is ready about 150 ms earlier than a graphics driver. The hardware device is
created on a helper thread and swapped in. A lost device falls back to WARP. There is no render loop:
a frame is drawn when something changed, so an idle window uses no processor or graphics time.

## Playback

The player process demuxes and decodes through FFmpeg, in hardware (D3D11VA) or software, tone maps
HDR10 and HLG and hands frames over in a small ring. The audio clock leads; without sound the system
clock does. Animations use the same path with the image decoders.

## Explorer previews

`kova_thumbnails.dll` is an `IInitializeWithStream` provider and decodes in the isolated host process
of the Explorer. PNG, JPEG, GIF, BMP, TIFF and ICO go on to the provider of Windows, so they look as before.
