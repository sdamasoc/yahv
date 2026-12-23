<p align="center"><img src="assets/icon.png" width="128" alt="YAHV icon"></p>

<h1 align="center">YAHV</h1>

<p align="center"><b>Yet Another HEIC Viewer: a free, portable HEIC viewer for Windows.</b><br>
Open iPhone photos, see their thumbnails in Explorer, crop them and convert them to JPEG or PNG.<br>
One <code>.exe</code>, nothing to install, no codec to buy.</p>

<p align="center">
<a href="https://github.com/sdamasoc/yahv/releases/latest"><img src="https://img.shields.io/github/v/release/sdamasoc/yahv" alt="Latest version"></a>
<a href="https://github.com/sdamasoc/yahv/actions/workflows/build.yml"><img src="https://github.com/sdamasoc/yahv/actions/workflows/build.yml/badge.svg?branch=main" alt="Build status"></a>
<a href="LICENSE"><img src="https://img.shields.io/github/license/sdamasoc/yahv" alt="License"></a>
</p>

<h3 align="center"><a href="https://github.com/sdamasoc/yahv/releases/latest/download/YAHV.exe">Download YAHV.exe</a></h3>

<p align="center">64-bit Windows 10 or later</p>

![YAHV browsing, zooming, rotating and cropping photos](docs/demo.gif)

## Features

- **Opens HEIC, HEIF and HIF photos** without any codec from the Microsoft Store.
- **Opens the other common formats** too: JPEG, PNG, GIF, BMP, TIFF, WebP and AVIF.
- **Browse a whole folder** with the arrow keys, whatever the format of each picture, in the same
  order as Windows Explorer sorts names. The next and
  previous photos are loaded ahead of time.
- **Zoom** with the mouse wheel around the cursor, fit to the window or view the actual size.
- **Rotate** left or right.
- **Crop** with handles, rule-of-thirds guides and the size in pixels.
- **Undo** each edit, or reset them all. Your original files are never modified.
- **Export** to JPEG or PNG at full resolution.
- **Accurate colors**: the wide-gamut colors of iPhone photos are converted for display and kept in
  exported files.
- **"Open with" menu**: optional integration with Windows Explorer.
- **HEIC thumbnails in Explorer**: optional, whatever program opens your HEIC files.
- **Portable**: a single `YAHV.exe`, nothing to install.
- **Updates itself**, with your consent, when a new version is published.
- **Private**: works offline and never sends your photos or any personal data.

| View | Crop | Rotate |
| --- | --- | --- |
| ![YAHV showing a photo](docs/main.png) | ![Cropping a photo](docs/crop.png) | ![A rotated photo](docs/rotate.png) |

## Install

YAHV needs 64-bit Windows 10 or later.

1. Download [`YAHV.exe`](https://github.com/sdamasoc/yahv/releases/latest/download/YAHV.exe), or pick
   a version on the [Releases](https://github.com/sdamasoc/yahv/releases) page.
2. Put it wherever you like, for example `C:\Tools`, and run it. It takes about two seconds to start.

### "Windows protected your PC"

YAHV is not signed with a paid certificate, so Windows SmartScreen may show this warning the first
time. To run it anyway, choose **More info > Run anyway**.

You do not have to take the file on trust: GitHub builds it in public from the
[source code](https://github.com/sdamasoc/yahv/actions), and the release page shows its SHA-256. This
command must give the same value:

```powershell
Get-FileHash YAHV.exe
```

The release page also offers the MD5, in `YAHV.exe.md5`. Add `-Algorithm MD5` to the command to compare
it. Prefer the SHA-256 when you can: MD5 finds a damaged download, but is too weak to prove that nobody
tampered with a file.

### Add it to the "Open with" menu

Choose **Tools > Add to Windows "Open with" menu**. You can then right-click a picture in any supported format and pick
**Open with > YAHV**. To make it the default, pick *Choose another app* and tick *Always use this app*.

### Show thumbnails in Explorer

Choose **Tools > Show HEIC thumbnails in Explorer**. Folders you already visited may keep their old
icons: press `F5`, sign in again, or clear *Thumbnails* in Windows *Disk Cleanup*.

Explorer needs a permanent copy of the thumbnail component, so YAHV places it in
`%LOCALAPPDATA%\YAHV`.

### Updates

Once a day, YAHV asks GitHub whether a new version exists. If so, it offers to install it: you can
accept, wait, or skip that version. YAHV checks that the download is intact, replaces its own file and
restarts on the same photo. The options you chose in the **Tools** menu are updated too.

- **Help > Check for updates...** looks for a new version right away.
- **Help > Check for updates automatically** turns the daily check off. YAHV then never connects to
  the Internet by itself.

The check only sends an ordinary web request to GitHub, which sees your IP address like any website.
Version 1.1.0 and earlier do not have this feature: replace `YAHV.exe` by hand once.

### Move or uninstall

Both options are off until you choose them, only affect the current Windows user and need no
administrator rights.

- **Move**: if you use the "Open with" menu, choose its entry again from the new location.
- **Uninstall**: turn both options off in the **Tools** menu, then delete `YAHV.exe`. Explorer may
  still be using one small file in `%LOCALAPPDATA%\YAHV`: you can delete that folder after you sign
  in again. Window preferences are kept in the registry, under `HKEY_CURRENT_USER\Software\YAHV`.

Scripts can use these switches: `--register`, `--unregister`, `--register-thumbnails` and
`--unregister-thumbnails`.

## Shortcuts

| Action | Shortcut |
| --- | --- |
| Open a photo (or drop a file or folder on the window) | `Ctrl+O` |
| Previous / next photo | `Left` / `Right`, `Page Up` / `Page Down` |
| Zoom in / out | `+` / `-`, mouse wheel |
| Fit to window / actual size | `0` / `1`, double-click |
| Move around a zoomed photo | Drag with the mouse |
| Rotate left / right | `L` / `R` |
| Crop (`Enter` applies, `Esc` cancels) | `C` |
| Undo / reset all edits | `Ctrl+Z` / `Ctrl+R` |
| Export as JPEG or PNG | `Ctrl+S` |
| Full screen | `F11` |

## Good to know

- Edits are kept in memory until you close the program. Export the photo to keep them.
- Exported files keep the photo details, **including the GPS location**. Think about it before you
  share them. JPEG quality is 95.
- An export never replaces the original file: choose another name for a JPEG or PNG photo.
- Only the first picture of an animation (GIF, WebP) or of a multi-page TIFF is shown, and only the
  still image of an iPhone Live Photo.
- 16-bit images are displayed and exported with 8 bits per color.

## Build from source

You need Windows, Python 3.12 and the Visual Studio Build Tools with the *Desktop development with
C++* workload (for the thumbnail DLL).

```powershell
.\build.ps1   # Creates dist\YAHV.exe
```

The first build creates the `.venv` environment. You can then run the program from source, and the
tests:

```powershell
.venv\Scripts\python main.py photo.heic
.venv\Scripts\python -m unittest discover tests
```

| File | Role |
| --- | --- |
| `yahv/window.py` | Main window, navigation, dialogs |
| `yahv/view.py` | Image display, zoom, crop selection |
| `yahv/edits.py` | Rotation and crop calculations |
| `yahv/formats.py` | Supported file types |
| `yahv/imaging.py` | Image decoding, JPEG and PNG export |
| `yahv/updates.py` | Update check, download and installation |
| `yahv/shell.py` | "Open with" and thumbnail registration |
| `native/thumbnails.cpp` | Explorer thumbnail DLL |
| `tools/make_icon.py` | Draws the application icon |
| `tools/make_media.py` | Records the demo and draws the image for shared links |

GitHub Actions tests and builds every change. To publish a release, update the version in
`yahv/__init__.py`, then push a tag such as `v1.2.0`.

## Feedback

Found a bug or missing something? [Open an issue](https://github.com/sdamasoc/yahv/issues). If YAHV is
useful to you, a star helps other people find it.

## License

[GPL-3.0](LICENSE). YAHV is built with [Qt for Python](https://doc.qt.io/qtforpython-6/) (LGPL),
[Pillow](https://python-pillow.org) and [pillow-heif](https://github.com/bigcat88/pillow_heif), whose
Windows packages include libheif, libde265 (LGPL) and x265 (GPL). The photos in the screenshots are
computer-generated.
