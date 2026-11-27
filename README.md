# aniwatch

A small Windows tray app that tracks the anime you're watching and grabs new episodes as they come out.

- **Track shows** by pasting an AniList or MyAnimeList link. Details, covers and airing dates come from AniList.
- **Auto-download.** It polls nyaa-style RSS feeds for new episodes from your preferred release groups and resolution, then hands the `.torrent` or magnet link to whatever torrent client you choose.
- **Gallery.** Your list is shown as DVD-style cases, sorted by what's airing next, with a details view and a full episode list. Episode names and stills are off by default to avoid spoilers.
- **Watch window.** It opens an episode in a built-in player window with ad and pop-up blocking, real fullscreen, and next/previous episode controls.
- **Recommendations.** It shows the top-rated shows by season and genre that you aren't tracking yet.
- **Release numbering offsets.** For shows whose torrents keep counting across seasons (e.g. episode 57 = season 3 episode 9), it works out the offset automatically.

## Requirements

- Windows 10 or 11 with the [WebView2 runtime](https://developer.microsoft.com/microsoft-edge/webview2/), which is built into Windows 11
- Python 3.12 or newer, to run from source or build

## Run from source

```powershell
py -3 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python app.py
```

## Build the exe

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

This produces a single self-contained `AnimeWatcher.exe` in the project folder.

## Data

Your list, settings and log are kept in `%APPDATA%\AnimeWatcher`, never in the project folder.

## Optional: episode names from TMDB

AniList often has no episode titles. To fill them in, get a free API key at
[themoviedb.org](https://www.themoviedb.org/settings/api) and paste it into **Settings → Episode names**.
The key is stored only in your local settings.

This product uses the TMDB API but is not endorsed or certified by TMDB.

## License

Apache-2.0. See [LICENSE](LICENSE).
