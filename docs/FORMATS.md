# Formats

Content decides about the format. The extension only decides for formats without a signature, such
as TGA. Every case below was decoded by the release EXE and compared pixel by pixel with a reference
that does not come from Kova's decoders (the generator's own pixels, Pillow, or FFmpeg).
`scripts/corpus.py` writes the files, `scripts/check_corpus.py` compares them.

A case is a file or a request within a file, such as a mip level, a page or an animation frame.

| Family | Cases right | Main decoder | Fallback | Covered variants |
| --- | ---: | --- | --- | --- |
| JPEG | 223 / 223 | libjpeg-turbo | FFmpeg, WIC | baseline, progressive, arithmetic, restart markers, 4:4:4 to 4:1:1, 4:4:0, 4:4:1, grey, RGB, CMYK, YCCK, 12 bit, lossless 8 and 16 bit, all orientations, ICC including Adobe RGB, missing end marker, stray bytes |
| PNG, APNG | 755 / 755 | own, libspng | FFmpeg, WIC | every colour type and depth, Adam7, all filters, colour key, gAMA, ICC, cICP with PQ, HLG and BT.2020 |
| GIF | 57 / 57 | own | FFmpeg, WIC | 2 to 256 colours, interlace, transparency, disposal, missing trailer |
| BMP, DIB | 129 / 129 | own | FFmpeg, WIC | 1 to 32 bit, RLE4, RLE8, bit fields, every header from OS/2 to V5, top-down, embedded PNG and JPEG, truncated |
| ICO, CUR, ANI | 46 / 46 | own | WIC | masks, PNG entries, best size |
| ICNS | 34 / 34 | own | | PNG, JPEG 2000, ARGB, RLE and 1 bit entries, missing masks |
| WebP | 53 / 53 | libwebp | FFmpeg, WIC | lossy, lossless, alpha, ICC, EXIF |
| TIFF | 320 / 320 | libtiff | FFmpeg, WIC | strips, tiles, LZW, ZIP, PackBits, LZMA, JPEG, CCITT G3 and G4, 1 to 32 bit, float, signed, CMYK, Lab, palettes, planar, pages, BigTIFF, both byte orders |
| JPEG 2000 | 119 / 119 | OpenJPEG | FFmpeg | JP2 and J2K, reversible and irreversible, tiles, progression orders, grey to RGBA, 16 bit, subsampling |
| JPEG XR | 96 / 96 | WIC | | 8 bit to float, lossless and lossy |
| JPEG XL | 118 / 118 | libjxl | WIC | lossless and lossy, 8 and 16 bit, float, alpha, PQ, HLG |
| AVIF | 49 / 49 | libavif with dav1d | libheif, WIC | 8 to 12 bit, 4:0:0 to 4:4:4, RGB, alpha, orientation, ICC, Display P3, PQ, HLG |
| HEIC, HEIF | 65 / 65 | libheif with libde265 | libavif, WIC | 8 and 10 bit, 4:0:0 to 4:4:4, grids, crops, alpha, turned and mirrored, several pictures, ICC, PQ, HLG |
| SVG, SVGZ | 62 / 62 | resvg | | shapes, paths, gradients, masks, clips, CSS, UTF-8, UTF-16 and Latin-1, embedded images; external files and addresses stay blocked |
| OpenRaster, Krita | 17 / 17 | own | | merged picture |
| PSD, PSB | 648 / 648 | own | | bitmap, grey, indexed, duotone, RGB, CMYK, Lab, alpha, 1 to 32 bit; the merged picture, or the thumbnail when there is none |
| XCF | 1108 / 1108 | own | | 8 bit to 32 bit float, linear and perceptual, groups, masks, offsets, layer modes |
| OpenEXR | 204 / 204 | OpenEXRCore | | none, RLE, ZIP, PIZ, PXR24, B44, DWA and HTJ2K compression, half and float, tiles, layers, luminance/chroma |
| Radiance HDR | 83 / 83 | own | | RGBE, XYZE, flat, old and new RLE, all orientations |
| PFM, PHM | 33 / 33 | own | | both byte orders |
| PNM, PAM | 332 / 332 | own | | P1 to P7, 1 to 16 bit |
| FITS | 78 / 78 | own | | all BITPIX, scaling, cubes, extensions |
| DDS | 346 / 346 | own, bcdec | WIC | BC1 to BC7 with signed and float forms, legacy and DX10 headers, packed and float formats, mips, cubes, arrays, volumes |
| KTX, KTX2, PVR | 611 / 611 | own, libktx | | BCn, ETC, EAC, ASTC, PVRTC, Basis, Zstandard, mips, cubes, arrays |
| TGA | 392 / 392 | own | FFmpeg | all types, origins and depths, RLE, extension area, wrong alpha declarations |
| Camera RAW | 47 / 47 | LibRaw | WIC | preview and development, **generated DNG only** |
| IFF ILBM | 196 / 196 | own | | planar, HAM, EHB, PBM, ACBM |
| PCX, XPM, SGI, Sun, XWD | 70, 56, 64, 85, 60, all right | own, FFmpeg | FFmpeg | |
| QOI, JPEG-LS, DPX, Cineon, XBM, WBMP, PGX, Farbfeld | 155 / 155 | own, FFmpeg | FFmpeg | |
| Photo CD | 4 / 4 | FFmpeg | | base sizes, synthetic |
| Animations | 348 / 348 | libwebp, libjxl, libavif, own | | single frames of GIF, APNG, WebP, AVIF and JPEG XL with their times |
| **Total** | **7063 / 7063** | | **none needed** | 6643 files |

`python scripts/check_corpus.py build/corpus` writes `build/corpus/results.csv` with format, variant,
size, decoder, fallback, time, pixel memory, display and error of every case.

The corpus consists of generated, mostly small pictures. It proves that the declared variants decode
correctly. It does not prove the same for every file that other programs write.

## Video and audio

FFmpeg without network code. `scripts/media_test.py` plays each of these in the window, video with
and without hardware decoding, and checks colours, order and length: 47 of 47 right.

| Container | Video | Audio |
| --- | --- | --- |
| MP4, M4V, MOV | H.264 with 8 bit and 4:4:4, HEVC, AV1 10 bit, ProRes, rotation | AAC, ALAC, AC-3, PCM, none |
| MKV | H.264 High 10, HEVC Main 10, VP9 10 bit | FLAC, E-AC-3, Opus |
| WebM | VP8, VP9, AV1 | Vorbis, Opus |
| AVI, MPG, MPEG, WMV | H.264, MPEG-4, MPEG-1, MPEG-2, WMV 8 | MP3, MP2, WMA |
| MP3, M4A, M4B, AAC, WAV, FLAC, WMA, OGG, OPUS | | with title and artist |

HDR10 and HLG are tone mapped.

## Known gaps

- **Camera RAW from real cameras is untested.** LibRaw supports the usual models, but no manufacturer
  files with a free licence were part of the tests.
- IFF DEEP, RGB8 and RGBN, XWD in XYPixmap form, tile compressed FITS, MNG and JNG are not supported.
- XCF modes Dissolve, LCH and Colour erase appear as Normal, with a note.
- PSD, ORA and KRA show the merged picture that the program stored. Layers are not composed.
- PNG `cHRM` without a profile is ignored.
- A truncated small JPEG XL file cannot be shown partly, because it is a single data group.
- Animation frames of 10 ms or less last 100 ms, as in browsers.
- Playback speed changes the pitch, output is stereo, interlaced video is not deinterlaced.
