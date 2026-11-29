# aniwatch

A small Windows tray app that tracks the anime you're watching and grabs new episodes as they come out.

![Home: a rotating banner of recent episodes above your list shown as DVD cases](docs/screenshots/home.jpg)

## What's new in 1.2

- **Watched episodes.** Mark an episode watched, every episode up to it, or the whole show. Each show and case shows your progress, the Play button moves on to the next episode you haven't watched, and **Hide watched** takes fully watched shows off the home page.
- **AniList account.** Connect AniList in Settings and your progress syncs both ways. With it connected, **＋ Add anime** also offers **Add from AniList**: your whole AniList list, to add one show at a time or all at once, with downloads on or as list only.
- **Show details, redone.** A tidier header with **Links** and **Watch on** rows and your progress next to Play. The **About** tab has an info panel (format, status, score, air dates, season, studio), the genres, the full synopsis and a **Seasons, movies & ONAs** table linking every part of the same anime. **Tracking** (when downloads are on) holds the torrent settings.
- **Episode list.** Always the next episode first, with its air date and how many are left this season, then newest to oldest.
- **Torrents.** **Available torrents** marks each release Not added, Added or Downloaded, with **＋ Add**, **Go to file**, **Torrent app** and a link to its page on Nyaa. **Search for Torrents** (was Test search) has **＋ Add** on every episode it finds. Episode numbers follow the season, with the release's own number beside them.
- **Recommend Anime** shows 10 per page, and AniList and MyAnimeList buttons carry the sites' icons.
- **Also:** the window opens maximized, clicking the status line runs a check (the Check now button is gone), and pages loaded in the watch window can only use the toolbar's own controls (a security fix).

## Features

- **Track shows** by pasting an AniList or MyAnimeList link. Details, covers and airing dates come from AniList.
- **Auto-download.** It polls nyaa-style RSS feeds for new episodes from your preferred release groups and resolution, then hands the `.torrent` or magnet link to whatever torrent client you choose.
- **Per-show downloads.** When you add a show, you choose whether to download it or just keep it on your list with notifications. You can change this any time.
- **Gallery.** Your list is shown as DVD-style cases in rows by season, under a swipeable banner of recent episodes. Each show has a details view with a full episode list. Episode names and stills are off by default to avoid spoilers.
- **Library folders.** Point it at your download folder and it matches episode files to your shows, marks them **On PC**, and plays them in your normal video player.
- **Watch window.** It opens an episode in a built-in player window with ad and pop-up blocking, real fullscreen, and next/previous episode controls.
- **Official streaming services.** Switch on any of AniList's streaming services (Crunchyroll, Netflix, and so on). Shows get a button for each one that AniList lists them on, and episodes with their own link (mostly Crunchyroll) get it in their play menu. You sign in once in the watch window; the app never sees your password. On Netflix, **Quality** sets your profile's data usage and reloads the episode at the same moment, and shows stream stats.
- **Play menu.** Each episode plays from your PC, from the watch site, or from a streaming service, from one menu.
- **Finding releases.** If your release groups don't put out a show, **Search for Torrents** suggests the groups that do, and season packs.
- **Watched episodes.** Mark episodes watched from their menu, one at a time, up to an episode, or the whole show. Cases show how far you are, and **Hide watched** takes finished shows you've watched all of off the home page.
- **AniList account.** Optionally connect your AniList account: what you watch here updates your AniList progress, episodes you watched elsewhere get marked watched here, and you can add shows from your AniList list.
- **Recommendations.** It shows the top-rated shows by season and genre that you aren't tracking yet.
- **Release numbering.** Some torrents keep counting across seasons (e.g. episode 57 is season 3, episode 9). It works out the offset automatically, and when releases run past the end of a season it moves the show to the next season on AniList.

| Show details | About |
|---|---|
| ![A show's header, progress and episode list, next episode first](docs/screenshots/details.jpg) | ![The About tab: info panel, genres, synopsis and matching](docs/screenshots/about.jpg) |
| **Seasons, movies & ONAs** | **Tracking and torrents** |
| ![Every season, movie and ONA of the same anime, with your progress](docs/screenshots/seasons.jpg) | ![Search for Torrents results and Available torrents](docs/screenshots/torrents.jpg) |
| **Recommendations** | |
| ![Top-rated shows for a season, 10 per page](docs/screenshots/recommend.jpg) | |

## Requirements

- Windows 10 or 11. The app uses Microsoft's WebView2 runtime, which comes with Windows and Edge; if it's missing, [install it from Microsoft](https://developer.microsoft.com/microsoft-edge/webview2/).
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

## Settings

Open **Settings** with the ⚙ button at the top right. Changes take effect when you click **Save**.

![The settings panel](docs/screenshots/settings.jpg)

| Section | What it does | Default |
|---|---|---|
| **Open torrents with** | Which app gets new episodes: the Windows default for `.torrent` files, a specific torrent client (**Browse for an app…**), or **Don't download** to only track, notify and link to watch. You also choose between a **.torrent file** and a **magnet link**. | Windows default, .torrent file |
| **Watch links** | URL templates for the **Watch** buttons, for a single episode and for the whole show. Placeholders: `{title}` `{english}` `{slug}` `{mal_id}` `{anilist_id}` `{episode}`. Leave the episode template empty to hide the Watch buttons. Links open in the app's watch window, which can block ads, pop-ups and redirects, or in your browser. | App window, ad blocking on |
| **AniList account** | **Connect AniList** opens AniList's own sign-in page in a small window; the app never sees your password, and the key AniList gives it is stored encrypted for your Windows user. Once connected: **Sync now**, **Disconnect**, switches for sending your watched episodes to AniList and bringing in progress from AniList, and **Add shows from my AniList list…**. | Not connected; both switches on once connected |
| **Streaming services** | AniList's streaming services, each with a switch: switched-on ones first, then A–Z. **On shows in my list** narrows it to services that cover your shows, with a count for each. Switched-on services appear on show pages and in each episode's play menu. **Sign in** opens the service's own login page in the watch window; once you're signed in, the button changes to **Sign out**, which removes its cookies from the app. Ad blocking is off for these services. | All off |
| **Library folders** | Folders to scan for episodes you've already downloaded. Files named like `[Group] Show - 07 (1080p).mkv`, `Show S01E07.mkv` or `[Group] Show - S02E07v2.mkv` are matched to your shows, by season, including files inside season pack folders. They're rescanned every 5 minutes, or straight away with **Rescan**. | None |
| **Episode names** | An optional [TMDB](https://www.themoviedb.org/settings/api) API key or read access token, used for episode names and stills when AniList has none. See below. | Empty |
| **Torrent sites** | Where to look for releases. **Nyaa-style** works with nyaa.si and its mirrors. **RSS template** takes any RSS URL with `{query}` where the search text goes. Sites can be turned on and off. | nyaa.si, English-translated anime |
| **Release groups** | Your preferred subtitle groups, in priority order. A show set to **Any** group gets each episode from the first group on this list that has released it. | SubsPlease, Erai-raws |
| **Quality** | The resolution to look for, whether to skip batch releases, and words to **prefer** or **avoid** in release names. | 1080p, skip batches, prefer `WEB-DL`, avoid `WEBRip` |
| **Checking** | How often to check for new episodes. A show with no new episode for a number of days counts as **quiet**: it gets an "On break" tag and is checked less often, but is never dropped. | Every 30 min; quiet after 14 days, then checked every 24 h |
| **App** | Start with Windows, start minimized to the tray, keep running in the tray when the window is closed, and notifications for new episodes. | Keep in tray and notifications on |
| **Data** | Import a `config.json` from the older script version, or open the data folder. | |

### Watched episodes and AniList

Click an episode in a show's details: below the play options are **Mark as watched**, **Mark watched up to ep N** and **Mark as unwatched**. Watched episodes get a green tick. Under the show's title you'll see how many you've watched, with **Mark all watched**, and the big Play button moves on to the first episode you haven't watched.

On the home page, each case gets a thin progress bar. A finished show you've watched all of is tagged **Watched**, and a show still airing that you're up to date on is tagged **Caught up**. Tick **Hide watched** in the top bar to take fully watched shows off the page (search still finds them). Shows that are still airing stay, so you don't miss their next episode.

**Connecting AniList** (optional, in Settings):

Click **Connect AniList** in **Settings › AniList account**, sign in to AniList in the window that opens, and approve. The app never sees your password.

AniList keeps one number per show, your progress. The app sends "watched up to episode N" (the last episode with every one before it watched), and marks a show **Completed** once you've watched every episode of a finished show. Every 30 minutes it also checks AniList: if your progress there is ahead (you watched on another device), those episodes are marked watched here. It only adds marks from AniList, never removes them.

Once AniList is connected, **＋ Add anime** becomes a menu: **Add from link** (paste an AniList or MyAnimeList link, as before) or **Add from AniList**, which lists everything on your AniList list, with shows already in the app marked **In your list**. Add shows one at a time with **＋ Add**, or all at once with **Add all**; the app then asks whether to **Download torrents** for new episodes or add them **List only**. Episodes already out are never downloaded, and your AniList progress comes in as watched. (**Add shows from my AniList list…** in Settings opens the same list.)

### Playing an episode

Click an episode in a show's details for its play menu:

- **Play from PC** opens the downloaded file in your normal video player (shown when it's in a library folder)
- **Play from AniStream** (or whichever site your watch links use) opens it in the watch window
- **Play from Crunchyroll**, **Netflix** etc. for each switched-on service that has the show. With one service it goes straight there; with several, **Play from…** lists them. If a service has no link for that episode, its show page opens.
- **Show in folder**

Services that only link the whole show (Netflix, for example) also get a button at the top of the show's page.

### Watching on Netflix

Sign in once from **Settings → Streaming services** or in the watch window. While an episode plays, **Quality** in the toolbar shows your Netflix profile's data usage: **Auto**, **Low**, **Medium** or **High**, the same choices as Netflix's own playback settings. Changing it saves it to your profile and reloads the episode where you were. **Show stream stats** opens Netflix's overlay with the playing resolution and bitrate.

### Per-show options

A show's header has its title and facts, a **Links** row (AniList, MyAnimeList) and a **Watch on** row (your streaming services and your watch link site). On the right are the Play button, your progress and **Mark all watched**. Below it are three tabs, with **Download torrents** (on or off for that show) and **Episode names** next to them:

- **Episodes**: the episode list.
- **About**: an info panel (format, status, score, air dates, season, studio, which links to the studio's AniList page), the genres, the full synopsis and, for shows with more than one season, a **Seasons, movies & ONAs** table: every season AniList links as a prequel or sequel, plus the movies and ONAs linked to them, in release order, with the type, when it aired, its episodes and your progress. Seasons in your list have **Open**; others have **＋ Add** (only episodes still to come are downloaded). On the side, **Matching** holds the AniList or MyAnimeList link and **Episodes before this season** (for releases that keep counting across seasons; set automatically).
- **Tracking** (only while Download torrents is on) changes these for that show only (and on every tab, **Remove show…** in the bottom-right corner asks before removing anything):

- the search title as it appears in release names, with **Search for Torrents** to check it. Each episode it finds has **+ Add** to send it to your torrent app (handy for episodes that are already out) and **Nyaa ↗** to open its page; season packs have **View**. If nothing turns up, **Other groups & season packs…** lists the groups that release the show and any season packs.
- the release group, or **Any**
- the current episode
- **Pause tracking**

Below them, **Available torrents** lists the releases found for the show. Each is marked **Not added** (seen on the torrent site but not sent to your torrent app), **Added** (sent, but not in your library folders yet) or **Downloaded** (the file is on your PC), with **Play** and **Go to file** for downloaded episodes, **+ Add** to send a release that wasn't added (for example one found while the show was list only) to your torrent app, **Torrent app** to bring an added release up in your torrent app again, and **Nyaa ↗** to open the release's page on the torrent site.

## Data

Your list, settings, posters and log are kept in `%APPDATA%\AnimeWatcher`, never in the project folder. Back it up by copying that folder. The log (`anime_watcher.log`) can be opened while the app runs. Streaming sign-ins are kept in the watch window's browser storage in the same folder; **Sign out** in Settings removes them. Watched episodes are saved with each show in `data.json`. The AniList key, if you connect, is in `anilist_token.bin`, encrypted so it only works for your Windows user on this PC; **Disconnect** deletes it.

## Optional: episode names from TMDB

AniList often has no episode titles. To fill them in, get a free API key at
[themoviedb.org](https://www.themoviedb.org/settings/api) and paste it into **Settings → Episode names**.
The key is stored only in your local settings.

This product uses the TMDB API but is not endorsed or certified by TMDB.

## License

Apache-2.0. See [LICENSE](LICENSE).
