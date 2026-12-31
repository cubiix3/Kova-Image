# Interface design

The picture is the main surface. Everything else is dark, flat and quiet, and can be hidden.

The [reference](ui-validation/reference/reference.webp) fixes the look at 1672 × 941 with an interface
size of 125 %. All measures below are logical pixels at 100 %, colours belong to the dark theme.

| Area | Colour |
| --- | --- |
| Title bar, toolbar, status bar | `#191b1f` |
| Sidebar | `#1a1c20` |
| Canvas | `#111215` |
| Filmstrip | `#131417` |
| Accent | `#28a9f5`, for the active view, selection and progress |

- The light theme mirrors lightness and keeps hue, so there is one palette. The
  high contrast themes of Windows are not followed.
- Type is Segoe UI Variable or Segoe UI, icons are drawn paths with one stroke width.
- The title bar holds the menus and moves the window. Double click maximises, the snap layouts of
  Windows 11 work on the maximise button.
- Narrow windows drop labels first, then rarely used buttons, then outer folders in the status bar.
- In full screen the controls hide after two seconds without movement.
- Transitions last at most 200 ms and stay off when Windows has animations turned off.
- Every control has a name, role, state and value for screen readers, and works with the keyboard.

| View | Shows |
| --- | --- |
| Standard, `F6` | toolbar and status bar |
| Extended, `F7` | also details and filmstrip |
| Minimal, `F8` | title bar and picture |
| Developer, `F9` | inspector with pixel, channels, texture data and decoder |
