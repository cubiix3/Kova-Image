# Third-party notices

The code of Kova Image is MIT OR Apache-2.0. The logo and the icon belong to the project, copyright
2026 Kova Contributors, under the same licences.

Binary packages contain the libraries below as DLLs in `codecs`. Their full licence texts are in the
`licenses` folder of the package.

| Library | Licence |
| --- | --- |
| FFmpeg | LGPL-2.1-or-later |
| libheif, libde265 | LGPL-3.0-or-later |
| LibRaw | LGPL-2.1 (or CDDL-1.0) |
| libjpeg-turbo | IJG and BSD-3-Clause. This software is based in part on the work of the Independent JPEG Group. |
| libwebp, libyuv, libjxl, OpenEXR, Imath, Zstandard | BSD-3-Clause |
| libavif, dav1d, OpenJPEG, OpenJPH, libspng | BSD-2-Clause |
| libdeflate, Little CMS, Brotli, bcdec | MIT |
| highway, KTX-Software, resvg | Apache-2.0 (resvg also MIT; its crates are listed in `licenses/resvg.txt`) |
| zlib-ng, zlib | Zlib |
| libtiff | libtiff licence |
| bzip2 | bzip2 licence |
| liblzma | 0BSD |

FFmpeg, libheif, libde265 and LibRaw are linked dynamically and can be replaced with your own builds of
the same version. Their sources and build recipes come with each release as
`Kova-Image-<version>-x64-lgpl-sources.zip`.

HEVC is covered by patents; see [dependencies](docs/DEPENDENCIES.md#hevc-and-patents).

The program is compiled with Blood and LLVM.
