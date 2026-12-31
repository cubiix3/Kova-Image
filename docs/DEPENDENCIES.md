# Dependencies

`scripts/deps.ps1` builds every library from pinned sources: a fixed vcpkg commit, and fixed commits of
resvg, zlib-ng and bcdec. All are DLLs in `codecs/` that only decoder processes and the preview
provider load, on first use.

| Library | Version | Licence | Use, and why this one |
| --- | --- | --- | --- |
| libjpeg-turbo | 3.2.2 | IJG, BSD-3 | JPEG. Fastest, decodes at reduced size, 12 bit and lossless |
| libspng, libdeflate | 0.7.4, 1.27 | BSD-2, MIT | unusual PNG files; decompression for Kova's own PNG path |
| zlib-ng | 2.3.3 | Zlib | replaces zlib for all libraries here |
| libwebp | 1.6.0 | BSD-3 | WebP, the reference implementation |
| libavif, dav1d | 1.4.2, 1.6.0 | BSD-2 | AVIF, AV1 |
| libyuv | 1989 | BSD-3 | colour conversion in libavif |
| libheif, libde265 | 1.23.7, 1.1.3 | LGPL-3.0 | HEIC and other HEIF files |
| libjxl, highway | 0.13.0, 1.4.0 | BSD-3, Apache-2.0 or BSD-3 | JPEG XL, the reference implementation |
| LibRaw | 0.22.3 | LGPL-2.1 or CDDL-1.0 | camera RAW, widest camera list |
| OpenJPEG | 2.5.4 | BSD-2 | JPEG 2000 |
| OpenEXRCore, OpenJPH | 3.5.5, 0.32.0 | BSD-3, BSD-2 | OpenEXR |
| libtiff | 4.7.2 | libtiff | TIFF |
| Little CMS | 2.19.1 | MIT | colour profiles |
| KTX-Software | 4.4.2 | Apache-2.0 | Basis, ASTC and ETC textures |
| bcdec | 80859ed | MIT or Unlicense | BC1 to BC7 |
| resvg | 0.51.0 | Apache-2.0 or MIT | SVG without scripts and external files |
| FFmpeg | 9.1 | LGPL-2.1+ | video, audio, rare picture formats. Built without network, protocols, encoders, muxers, filters and devices |
| Brotli, bzip2, liblzma, Zstandard | 1.2.1, 1.0.8, 5.8.5, 1.6.0 | MIT, bzip2, 0BSD, BSD-3 | compression inside the formats above |

The program itself needs Blood 0.0.28 and LLVM 23.1.7 to build. It has no Rust, web or .NET parts.
Rust compiles resvg.

## LGPL

FFmpeg, libheif, libde265 and LibRaw are used under the LGPL as separate, replaceable DLLs.
`scripts/package.ps1` writes `Kova-Image-<version>-x64-lgpl-sources.zip` with their exact sources and
build recipes. **Publish it next to every binary release.**

## HEVC and patents

HEVC is covered by patent pools. The licence of a decoder does not include a patent licence. Whoever
distributes Kova Image commercially should check this for their own case.

## Advisories

Checked on 31 December 2026 against the release notes of the projects and CVE listings.

- The first build used libheif 1.23.5, LibRaw 0.22.2 and FFmpeg 9.0.2. Version 1.23.7 of libheif fixes
  14 issues rated high, so everything moved to the versions above before the release.
- CVE listings name issues in LibRaw up to 0.22.3 (for example CVE-2026-150694 in the CR3 decoder and
  CVE-2026-150718) with a fix in 0.22.4, which was **not published** on that day. LibRaw runs in the
  low integrity worker, and in the preview host. Update as soon as 0.22.4 exists.
- LibRaw is the reason to look first; then FFmpeg, libheif and OpenEXR.

To update, change the vcpkg commit in `scripts/deps.ps1`, run it, then the whole test list in
[BUILDING.md](BUILDING.md#test-tools). Ports rename features and files between commits; the script stops
when the restrictions of FFmpeg, the HEVC decoder or the zlib DLL would get lost.

## Adding a library

State licence, version, size, what it allocates before it checks sizes, and how it fails. Prefer a
decoder that already is in the list.
