# Interface validation

| Folder | Content |
| --- | --- |
| `reference` | the design this interface follows, 1672 × 941 |
| `iteration-01`, `iteration-02` | difference and overlay images with numbers of the first two rounds |
| `final` | the 30 documented screens of the release EXE |
| `diffs` | the final comparison with the reference |
| `performance` | raw numbers behind [PERFORMANCE.md](../PERFORMANCE.md) |

`python scripts/ui_matrix.py FOLDER OUT` takes the screens again. The photos are synthetic.

| Round | SSIM | Mean difference | Outlines within 1 px | within 2 px |
| --- | ---: | ---: | ---: | ---: |
| 1 | 0.859 | 7.31 | 28 of 49 | 43 of 49 |
| 2 | 0.874 | 6.98 | see `report.json` | |
| final | 0.880 | 6.67 | 35 of 49 | 43 of 49 |

The background colours match exactly in title bar, sidebar, filmstrip and status bar, and differ by one
step in the canvas. What remains is the lettering of the reference, which is a drawn picture: its
letters are uneven and its lines drift by up to 4 px, while DirectWrite sets them evenly.
