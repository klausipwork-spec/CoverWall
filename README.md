# CoverWall

Turns your Windows desktop into an Apple Music player. The cover of the song that's playing sits
in the middle of the main screen as a square, with a frosted blur of its own colours across the
rest of the desktop. The song title, a seek bar and ⏮ ⏯ ⏭ buttons sit right on the desktop, so you
can click them there.

![The main screen: the cover in the middle, the song, seek bar and buttons right on the desktop](docs/screenshot-main.jpg)

With more than one screen, the cover stays on the main screen and its colours carry on across the others:

![Three screens: a portrait screen either side of the main one, all in the cover's colours](docs/screenshot-screens.jpg)

## Download

Get **CoverWall-…-win64.zip** from the [latest release](https://github.com/klausipwork-spec/CoverWall/releases/latest),
unzip it anywhere and run `CoverWall.exe` (no Python needed). Windows may warn that the app isn't
signed: click **More info → Run anyway**.

## Build from source / install

```powershell
.\build.ps1     # builds dist\CoverWall\CoverWall.exe
.\install.ps1   # copies it to %LOCALAPPDATA%\Programs\CoverWall, starts it at sign-in, launches it
```

The app runs from the C: drive copy, so it still starts at sign-in even if this external drive is
slow or unplugged. `install.ps1` also adds a Start menu entry and points the `CoverWall` shortcut
in this folder at the installed copy. Run both scripts again after changing the code.

To stop it starting at sign-in, untick **Start with Windows** in the tray menu.

From source without building: double-click `Run CoverWall.cmd` (uses `.venv`).

## On the desktop

* The controls stay behind your app windows, like part of the wallpaper. Click the desktop or
  press **Win+D** and they come forward. Click an app and they go back behind it.
* Only the text, the bar and the buttons take clicks. Clicks anywhere else go to the desktop and
  its icons as usual.
* Click or drag the bar to seek. If nothing is playing, ▶ opens Apple Music.
  (Apple Music ignores seeks sent through Windows' media controls, so for Apple Music CoverWall
  moves the progress bar in Apple Music's own window instead, through UI Automation, the same way
  the shuffle button works.)
* Right-click the song title (or the tray icon) for all settings.

## Tray icon (blue-purple note)

**Left-click** hides or shows the controls, **middle-click** plays or pauses, and **right-click**
opens the menu.

| Menu | Choices |
|---|---|
| Controls | **On the desktop** (default), Mini player card, Hidden; **Hide when the music stops** (on by default: 5 s after a pause/stop or closing Apple Music the controls disappear, and they come back as soon as music plays; left-click the tray icon to bring them back meanwhile; the delay is `controls_hide_delay` in `%APPDATA%\CoverWall\config.json`) |
| Desktop controls position | Bottom left / **centre** / right of the main screen |
| Wallpaper style | **Square cover on frosted blur** (default), Square cover on its own colour, Cover fills the screen |
| Multiple screens | **Cover on the main screen, blur across the rest** (default), Cover on every screen, One cover stretched across all screens |
| High-resolution artwork | Downloads the cover at up to 3000×3000 (see below) |
| When the music app is closed | Keep the last cover, or put my wallpaper back |
| Use cover as wallpaper | Main switch. Turning it off puts your own wallpaper back. |
| Stop Wallpaper Engine while music plays | On by default (shown only if Wallpaper Engine is installed). See below. |
| Follow | Apple Music / iTunes only, or any media player |
| Start with Windows | Starts CoverWall when you sign in |

## How it works

* The song, the cover and the buttons come from Windows' own media controls (the same ones the
  volume flyout uses). No Apple account access is needed.
* The wallpaper is a single image for the whole desktop, set with Windows' "Span" mode, and each
  monitor's part is drawn to fit that monitor exactly, so the blur runs on continuously from screen
  to screen. The cover is placed above the desktop controls, and the bottom of the main screen is
  darkened a little so the controls stay readable on light covers.
* **High-resolution artwork:** the cover Windows provides is small, so CoverWall sends the artist
  and album name to Apple's public iTunes Search API and downloads the same cover in full size. A
  result is only used if it looks like the cover Apple Music shows. Covers are cached in
  `%LOCALAPPDATA%\CoverWall\art` (newest 300 kept).
* Before replacing your wallpaper for the first time, CoverWall saves it and puts it back later.
* **Wallpaper Engine** draws over the Windows wallpaper, so it would hide the cover. When a song
  starts, CoverWall waits until that song's cover is the wallpaper and then stops Wallpaper Engine
  (`wallpaper64.exe -control stop`). It isn't paused, because a paused wallpaper still covers the
  screen. Stopping also frees its GPU memory. About 5 seconds after the music stops or Apple Music
  closes, CoverWall sends `-control play` and your Wallpaper Engine wallpaper comes back. It also
  comes back when CoverWall exits. If Wallpaper Engine starts again by itself while music is
  playing, for example after the screen wakes from sleep, CoverWall stops it again. CoverWall never
  starts Wallpaper Engine if it isn't running. To change the 5 seconds, edit
  `wallpaper_engine_resume_delay` in `config.json`.

## Files

* Installed app: `%LOCALAPPDATA%\Programs\CoverWall`
* Settings: `%APPDATA%\CoverWall\config.json`
* Generated wallpapers, cover cache, log: `%LOCALAPPDATA%\CoverWall\`

## Making a release

```powershell
.\build.ps1
.\.venv\Scripts\python.exe tools\make_release.py   # dist\CoverWall-<version>-win64.zip, licenses included
```

## License

CoverWall is under the [MIT License](LICENSE). The downloadable app bundles Qt for Python (PySide6,
LGPL v3), Pillow, comtypes, uiautomation, PyWinRT and Python under their own licenses: see
[THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt) and the [licenses](licenses) folder.
