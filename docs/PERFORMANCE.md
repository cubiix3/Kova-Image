# Performance

Measured on 31 December 2026 with `scripts/bench.py` on one machine: 32 threads, NVIDIA GeForce
RTX 4080 Super, Windows 11, SSD, window 1672 × 941 on a 240 Hz monitor. Each variant ran alone with the
same generated pictures. Times count from the start of the process to the picture on the screen.

- **A** version 0.3.0 (Rust, Slint)
- **B** first Blood version, minimal view
- **C** first Blood version with sidebar, histogram and filmstrip
- **D** version 1.0.0 with sidebar, histogram and filmstrip

| | A | B | C | D |
| --- | ---: | ---: | ---: | ---: |
| Window visible, median / P95, ms | 172 / 178 | 47 / 52 | 51 / 54 | 47 / 59 |
| First picture, median / P95, ms | 263 / 274 | 133 / 138 | 132 / 139 | 126 / 140 |
| Next picture, preloaded, ms | 19.0 / 24.2 | 13.0 / 17.5 | 11.3 / 14.9 | 9.2 / 14.1 |
| Previous picture, cached, ms | 18.5 / 29.3 | 4.9 / 13.4 | 8.0 / 15.1 | 7.1 / 12.8 |
| Idle processor, % of one core | 0.78 | 0.0 | 0.0 | 0.0 |
| Idle graphics, % | 0.0 | 0.0 | 0.0 | 0.0 |
| Graphics memory, dedicated + shared, MB | 85 + 27 | 34 + 10 | 45 + 7 | 45 + 7 |
| Working set after start / after 45 pictures, MB | 127 / 318 | 127 / 310 | 139 / 320 | 138 / 318 |
| Private memory after start / after 45 pictures, MB | 182 / 374 | 161 / 143 | 220 / 203 | 215 / 199 |
| Processes / threads / handles | 1 / 16 / 390 | 5 / 101 / 921 | 5 / 134 / 952 | 5 / 135 / 955 |
| Program file, MB | 23.5 | 2.0 | 2.0 | 2.0 (codecs 37 MB) |

The targets were a warm start below 100 ms, a first picture below 200 ms and cached navigation below
10 ms. The medians meet all three. The P95 of cached navigation is above 10 ms.

**The new version is worse in one respect:** separate decoder processes cost threads and handles.

## Work per frame, version D

| | Median | P95 | P99 |
| --- | ---: | ---: | ---: |
| Zoom | 1.0 ms | 3.1 ms | 4.5 ms |
| Pan | 1.0 ms | 2.8 ms | 4.0 ms |
| Filmstrip | 1.0 ms | 4.2 ms | 5.9 ms |
| Open settings | 1.1 ms | 3.8 ms | 3.8 ms |
| Resize | 2.4 ms | 5.8 ms | 7.0 ms |
| Sidebar slides in | 4.2 ms | 4.2 ms | 4.3 ms |

The sidebar number is the wait for the monitor (4.2 ms at 240 Hz). Version A cannot be measured this way.

## Decoding, 12 megapixels

Median of `scripts/decode_times.py`, including colour conversion and levels.

| | ms | | ms | | ms |
| --- | ---: | --- | ---: | --- | ---: |
| JPEG | 35 | JPEG 2000 | 184 | DDS BC1 | 21 |
| JPEG, progressive | 60 | TIFF, LZW | 45 | DDS BC7 | 45 |
| PNG | 49 | BMP | 13 | PSD | 21 |
| WebP | 92 | TGA, RLE | 18 | HEIC, one picture | 492 |
| AVIF | 44 | GIF | 91 | DNG, default view | 276 |
| JPEG XL | 95 | PFM | 90 | DNG, developed | 1121 |

HEIC files of phones consist of tiles and decode in parallel. The test file is a single HEVC picture,
the slowest form.

## Large pictures

| | Megapixels | First view | 100 % sharp |
| --- | ---: | ---: | ---: |
| JPEG | 100 / 250 / 500 | 245 / 303 / 477 ms | 419 / 923 / 1791 ms |
| PNG | 100 / 250 / 500 | 307 / 505 / 957 ms | 334 / 529 / 981 ms |
| TIFF, uncompressed | 100 | 291 ms | 314 ms |
| TIFF, tiled | 1000 | 1208 ms | 1231 ms |

A folder with 100,000 files shows its first picture after 106 ms and its full count after 289 ms.

## Playback

Deviation of frames from their time: median 0.14 ms, P95 0.35 ms for 1080p60 over 50 s with no dropped
frame; the same for 4K60 HDR10. Sound and picture drift by 0.2 ms in 50 s. Seeking takes 25 ms on
average. 4K60 HDR uses about 480 MB in software and 920 MB with hardware decoding. These numbers were
taken with FFmpeg 9.0.2.

## Not measured

A cold start after a reboot, because the machine was not restarted; other graphics cards; monitors
with 60 Hz; power use.
