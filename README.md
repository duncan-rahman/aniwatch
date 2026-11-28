# aniwatch

A small Windows tray app that tracks the anime you're watching and grabs new episodes as they come out.

![Home: a rotating banner of recent episodes above your list shown as DVD cases](docs/screenshots/home.jpg)

## Features

- **Track shows** by pasting an AniList or MyAnimeList link. Details, covers and airing dates come from AniList.
- **Auto-download.** It polls nyaa-style RSS feeds for new episodes from your preferred release groups and resolution, then hands the `.torrent` or magnet link to whatever torrent client you choose.
- **Per-show downloads.** When you add a show, you choose whether to download it or just keep it on your list with notifications. You can change this any time.
- **Gallery.** Your list is shown as DVD-style cases in rows by season, under a swipeable banner of recent episodes. Each show has a details view with a full episode list. Episode names and stills are off by default to avoid spoilers.
- **Library folders.** Point it at your download folder and it matches episode files to your shows, marks them **On PC**, and plays them in your normal video player.
- **Watch window.** It opens an episode in a built-in player window with ad and pop-up blocking, real fullscreen, and next/previous episode controls.
- **Official streaming services.** Switch on any of AniList's streaming services (Crunchyroll, Netflix, and so on). Shows get a button for each one that AniList lists them on, and episodes with their own link (mostly Crunchyroll) get it in their play menu. You sign in once in the watch window; the app never sees your password. On Netflix, a **Quality** button shows stream stats and opens your profile's playback settings.
- **Recommendations.** It shows the top-rated shows by season and genre that you aren't tracking yet.
- **Release numbering.** Some torrents keep counting across seasons (e.g. episode 57 is season 3, episode 9). It works out the offset automatically, and when releases run past the end of a season it moves the show to the next season on AniList.

| Show details | Recommendations |
|---|---|
| ![Details view with the episode grid](docs/screenshots/details.jpg) | ![Top-rated shows for a season](docs/screenshots/recommend.jpg) |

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

Pushing a tag like `v1.2` builds the exe on GitHub Actions and attaches it to a release.

## Settings

Open **Settings** with the ⚙ button at the top right. Changes take effect when you click **Save**.

![The settings panel](docs/screenshots/settings.jpg)

| Section | What it does | Default |
|---|---|---|
| **Open torrents with** | Which app gets new episodes: the Windows default for `.torrent` files, a specific torrent client (**Browse for an app…**), or **Don't download** to only track, notify and link to watch. You also choose between a **.torrent file** and a **magnet link**. | Windows default, .torrent file |
| **Watch links** | URL templates for the **Watch** buttons, for a single episode and for the whole show. Placeholders: `{title}` `{english}` `{slug}` `{mal_id}` `{anilist_id}` `{episode}`. Leave the episode template empty to hide the Watch buttons. Links open in the app's watch window, which can block ads, pop-ups and redirects, or in your browser. | App window, ad blocking on |
| **Streaming services** | AniList's streaming services, each with a switch, sorted by how many of your shows they cover. Switched-on services appear on show pages. **Sign in** opens the service's own login page in the watch window, and **Sign out** removes its cookies from the app. Ad blocking is off for these services. | All off |
| **Library folders** | Folders to scan for episodes you've already downloaded. Files named like `[Group] Show - 07 (1080p).mkv` or `Show S01E07.mkv` are matched to your shows. They're rescanned every 5 minutes, or straight away with **Rescan**. | None |
| **Episode names** | An optional [TMDB](https://www.themoviedb.org/settings/api) API key or read access token, used for episode names and stills when AniList has none. See below. | Empty |
| **Torrent sites** | Where to look for releases. **Nyaa-style** works with nyaa.si and its mirrors. **RSS template** takes any RSS URL with `{query}` where the search text goes. Sites can be turned on and off. | nyaa.si, English-translated anime |
| **Release groups** | Your preferred subtitle groups, in priority order. A show set to **Any** group gets each episode from the first group on this list that has released it. | Empty |
| **Quality** | The resolution to look for, whether to skip batch releases, and words to **prefer** or **avoid** in release names. | 1080p, skip batches, prefer `WEB-DL`, avoid `WEBRip` |
| **Checking** | How often to check for new episodes. A show with no new episode for a number of days counts as **quiet**: it gets an "On break" tag and is checked less often, but is never dropped. | Every 30 min; quiet after 14 days, then checked every 24 h |
| **App** | Start with Windows, start minimized to the tray, keep running in the tray when the window is closed, and notifications for new episodes. | Keep in tray and notifications on |
| **Data** | Import a `config.json` from the older script version, or open the data folder. | |

### Per-show options

Click a show and open **About & tracking** to change these for that show only:

- the search title as it appears in release names, with **Test search** to check it
- the release group, or **Any**
- the current episode and the AniList or MyAnimeList link
- the watch episode offset for releases that count across seasons
- **Download torrents for this show** (on/off)
- **Pause tracking**

## Data

Your list, settings, posters and log are kept in `%APPDATA%\AnimeWatcher`, never in the project folder. Back it up by copying that folder.

## Optional: episode names from TMDB

AniList often has no episode titles. To fill them in, get a free API key at
[themoviedb.org](https://www.themoviedb.org/settings/api) and paste it into **Settings → Episode names**.
The key is stored only in your local settings.

This product uses the TMDB API but is not endorsed or certified by TMDB.

## Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).
Team roles and the privacy policy are in [CODE_SIGNING_POLICY.md](CODE_SIGNING_POLICY.md).

## License

Apache-2.0. See [LICENSE](LICENSE).
