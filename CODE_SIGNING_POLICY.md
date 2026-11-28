# Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

Releases of `AnimeWatcher.exe` are built from this repository's source by the
[Build & release](.github/workflows/release.yml) GitHub Actions workflow, on GitHub-hosted runners,
when a version tag (such as `v1.1`) is pushed. Only that build output is signed. Every signing request
is approved by hand.

## Team roles

- Committers and reviewers: [duncan-rahman](https://github.com/duncan-rahman)
- Approvers: [duncan-rahman](https://github.com/duncan-rahman)

## Privacy policy

This program will not transfer any information to other networked systems unless specifically
requested by the user or the person installing or operating it.

It has no telemetry, analytics, accounts or update checks of its own. Your list, settings and log
stay on your PC in `%APPDATA%\AnimeWatcher`. The network requests it makes are all part of features
you use or configure:

| Service | When | What is sent |
|---|---|---|
| [AniList](https://anilist.co) (`graphql.anilist.co`) | Adding and refreshing shows, recommendations, streaming links | Show IDs and search terms. No account or sign-in. [AniList privacy policy](https://anilist.co/terms) |
| [MyAnimeList](https://myanimelist.net) | Only when you paste a MyAnimeList link, to find the show on AniList | The show ID from your link |
| Torrent RSS sites you configure (default [nyaa.si](https://nyaa.si)) | Checking for new episodes of shows you set to download | Search terms for those shows |
| Your torrent app | A new episode is found | The `.torrent` file or magnet link, handed to the app Windows has registered for it, on your PC |
| [TMDB](https://www.themoviedb.org) | Only if you add your own TMDB API key, for episode names | Show names and your key. [TMDB privacy policy](https://www.themoviedb.org/privacy-policy) |
| [pgl.yoyo.org](https://pgl.yoyo.org/adservers/) | Refreshing the watch window's ad-blocking list | A plain download request |
| Streaming sites you open (the stream site in Settings, or Crunchyroll, Netflix, etc. if you switch them on) | Only when you open them in the watch window | Whatever those sites collect, under their own privacy policies. Your sign-ins stay in the app's browser storage on your PC; the app never reads or sends your passwords or cookies. |

The watch window uses Microsoft Edge WebView2, which is covered by the
[Microsoft Privacy Statement](https://privacy.microsoft.com/privacystatement).
