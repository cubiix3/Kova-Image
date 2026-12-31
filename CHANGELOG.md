# Changelog

## 1.0.0

Complete rewrite in Blood. The Rust and Slint program is gone.

### Added

- Formats: PSD, PSB, XCF, OpenRaster, Krita, JPEG 2000, JPEG XR, JPEG-LS, PCX, XPM, XBM, XWD, SGI,
  Sun Raster, FITS, PFM, DPX, Cineon, IFF, Photo CD, WBMP, PGX, CUR, ANI, ICNS, bare DIB, KTX, KTX2, PVR.
- DDS with BC6H, signed and float formats, mip levels, cube maps, arrays and volumes.
- RAW development next to the embedded preview. TIFF and icon pages. AVIF sequences.
- Tone mapping for HDR AVIF, HEIC, JPEG XL, PNG and video.
- Histogram, details, inspector with pixel values, channels and normal preview, filmstrip, comparison
  view, favourites, four views, light theme, editable keys.
- Videos in AVI, MPEG and WMV. Audio in Ogg and Opus without Windows extensions.
- Decoders in separate processes with low integrity.

### Changed

- The fixed limits of 32 and 64 megapixels and 128 MB per file are gone. The free memory decides.
- The interface is German and follows a new design.
- The window appears after about 50 ms instead of 172 ms, the first picture after about 130 ms instead
  of 263 ms on the test machine.
- The program uses more processes, threads and handles than before.

### Fixed

- TGA files with a short or damaged extension area, DDS files with a wrong row pitch and many valid variants
  open now. Details in
  [docs/VALIDATION.md](docs/VALIDATION.md).
