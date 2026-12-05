"""
Anime Watcher — a small Windows desktop app that tracks anime (details from AniList),
polls torrent sites (nyaa-style RSS) for new episodes from your preferred
release groups, and hands new torrents to whatever app Windows has registered
for .torrent files / magnet links.

Run from source:   python app.py [--minimized]
Build single exe:  powershell -File build.ps1
"""

from __future__ import annotations

import ctypes
import difflib
import email.utils
import json
import logging
import os
import queue
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.etree import ElementTree as ET

APP_NAME = "AnimeWatcher"
APP_TITLE = "Anime Watcher"
APP_VERSION = "1.2.0"  # build.ps1 stamps this into the exe; release tags must match (v1.2 or v1.2.0)
FROZEN = getattr(sys, "frozen", False)
RES_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
EXE_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("APPDATA") or Path.home()) / APP_NAME
DATA_PATH = DATA_DIR / "data.json"
LOG_PATH = DATA_DIR / "anime_watcher.log"
TORRENT_DIR = DATA_DIR / "torrents"
POSTER_DIR = DATA_DIR / "posters"
INSTANCE_PATH = DATA_DIR / "instance.json"

DATA_DIR.mkdir(parents=True, exist_ok=True)
TORRENT_DIR.mkdir(parents=True, exist_ok=True)
POSTER_DIR.mkdir(parents=True, exist_ok=True)

USER_AGENT = "anime-watcher/2.0"
DRY_RUN = "--dry-run" in sys.argv  # find releases but never open them (testing)

# --- Logging -----------------------------------------------------------------

log = logging.getLogger("anime_watcher")
log.setLevel(logging.INFO)


class AppendFileHandler(logging.Handler):
    """Opens the log, appends one line and closes it again for every record, rotating at max_bytes.
    A long-lived handle (RotatingFileHandler) stopped writing in the windowed exe and never recovered;
    this way a failed write affects only that line. Volume is tiny, so the reopen costs nothing."""

    def __init__(self, path: Path, max_bytes: int = 1_000_000, backups: int = 3):
        super().__init__()
        self.path, self.max_bytes, self.backups = Path(path), max_bytes, backups

    def _rotate(self) -> None:
        # move the live file aside first: if something has it open (e.g. an editor) that fails and
        # nothing else is touched, so backups are never lost; we just keep appending and retry later
        tmp = self.path.with_name(self.path.name + ".rotating")
        os.replace(self.path, tmp)
        for i in range(self.backups - 1, 0, -1):
            src, dst = self.path.with_name(f"{self.path.name}.{i}"), self.path.with_name(f"{self.path.name}.{i + 1}")
            if src.exists():
                os.replace(src, dst)
        os.replace(tmp, self.path.with_name(f"{self.path.name}.1"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record) + "\n"
            try:
                if self.path.stat().st_size + len(line) > self.max_bytes:
                    self._rotate()
            except OSError:
                pass  # no file yet, or another process has it open: just append
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception as e:
            # windowed exe: there is no stderr, so a failing log would be invisible. Remember why and say so
            # once in the in-app Activity feed (which doesn't depend on the file).
            first = LOG_STATE["error"] is None
            LOG_STATE["error"] = f"{type(e).__name__}: {e}"
            LOG_STATE["failures"] += 1
            if first:
                try:
                    _activity_add(f"Couldn't write the log file ({LOG_STATE['error']})", "warn", None)
                except Exception:
                    pass
        else:
            LOG_STATE["writes"] += 1


LOG_STATE = {"error": None, "failures": 0, "writes": 0}
_fh = AppendFileHandler(LOG_PATH)
_fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
log.addHandler(_fh)
if sys.stdout is not None:
    log.addHandler(logging.StreamHandler(sys.stdout))

ACTIVITY: deque = deque(maxlen=300)
_activity_seq = 0
_activity_lock = threading.Lock()


def activity(msg: str, level: str = "info", show_id: str | None = None) -> None:
    """Log to file and to the in-app activity feed."""
    getattr(log, "error" if level == "error" else "warning" if level == "warn" else "info")(msg)
    _activity_add(msg, level, show_id)


def _activity_add(msg: str, level: str, show_id: str | None) -> None:
    global _activity_seq
    with _activity_lock:
        _activity_seq += 1
        ACTIVITY.append({"seq": _activity_seq, "at": time.time(), "level": level, "msg": msg, "show_id": show_id})


# --- Data store ---------------------------------------------------------------

DEFAULT_SETTINGS = {
    "resolution": "1080p",
    "skip_batches": True,
    "prefer_tokens": ["WEB-DL"],
    "avoid_tokens": ["WEBRip"],
    "interval_minutes": 30,
    "download_method": "torrent",  # "torrent" (.torrent file), "magnet", or "none" (track only)
    "open_with": "",  # "" = Windows default app; otherwise full path to a torrent client .exe
    "start_with_windows": False,
    "start_minimized": False,
    "close_to_tray": True,
    "notifications": True,
    "dormant_days": 14,        # no new episode for this long -> "quiet" (break or finished)
    "quiet_check_hours": 24,   # quiet shows are still checked this often
    # Watch links. Placeholders: {title} {english} {slug} {mal_id} {anilist_id} {episode}
    "watch_episode_template": "https://anistream.one/watch/{slug}-{anilist_id}-episode-{episode}",
    "watch_show_template": "https://anistream.one/anime/{slug}-{anilist_id}",
    "watch_open_in": "app",    # "app" (watch window) or "browser"
    "adblock": True,           # block ads / pop-ups / off-site redirects in the watch window
    "show_episode_names": False,  # episode names & stills in the episode list (may spoil)
    "tmdb_api_key": "",        # optional, the user's own TMDB key: episode names when AniList has none
    "library_dirs": [],        # folders scanned for downloaded episode files (play them from the app)
    "streaming_services": [],  # AniList streaming services (by site name) whose buttons show on shows
    "anilist_client_id": "",   # AniList API client for "Connect AniList" (empty = the one built into the app)
    "anilist_push": True,      # send watched progress to the connected AniList account
    "anilist_pull": True,      # bring in progress from AniList (episodes watched elsewhere)
}


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def default_sites() -> list[dict]:
    return [{"id": _new_id(), "name": "Nyaa", "type": "nyaa", "url": "https://nyaa.si",
             "category": "1_2", "filter": "0", "enabled": True}]


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.RLock()
        self.first_run = not path.exists()
        if self.first_run:
            self.data = {"version": 1, "settings": dict(DEFAULT_SETTINGS), "sites": default_sites(),
                         "groups": ["SubsPlease", "Erai-raws"], "shows": []}
        else:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        # forward-compat defaults
        for k, v in DEFAULT_SETTINGS.items():
            self.data["settings"].setdefault(k, v)
        self.data.setdefault("sites", default_sites())
        self.data.setdefault("groups", [])
        self.data.setdefault("shows", [])
        self.save()

    def save(self) -> None:
        with self.lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)

    @property
    def settings(self) -> dict:
        return self.data["settings"]

    def shows(self) -> list[dict]:
        return self.data["shows"]

    def get_show(self, sid: str) -> dict | None:
        return next((s for s in self.data["shows"] if s["id"] == sid), None)


STORE: Store  # set in main()


# --- HTTP helpers --------------------------------------------------------------

def http_get(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# --- Show details: AniList (MyAnimeList links are accepted and converted) -------

MAL_ID_RE = re.compile(r"myanimelist\.net/anime/(\d+)", re.I)


def mal_id_from(text: str) -> int | None:
    text = (text or "").strip()
    m = MAL_ID_RE.search(text)
    if m:
        return int(m.group(1))
    if text.isdigit():
        return int(text)
    return None


def _season_from_month(month: int | None) -> str | None:
    if not month:
        return None
    return ("winter", "spring", "summer", "fall")[(month - 1) // 3]


def _iso_ts(s: str | None) -> float | None:
    if not s:
        return None
    try:
        from datetime import datetime
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


ANILIST_ID_RE = re.compile(r"anilist\.co/anime/(\d+)", re.I)


def mal_meta(mal_id: int) -> dict:
    """Show details for a MyAnimeList id (looked up on AniList)."""
    meta = anilist_meta(mal_id=mal_id)
    if not meta:
        raise ApiError(f"AniList has no entry for MyAnimeList id {mal_id}")
    return meta


def meta_from_link(text: str) -> dict:
    """Accept an AniList or MyAnimeList anime link (or a bare MAL id)."""
    text = (text or "").strip()
    m = ANILIST_ID_RE.search(text)
    if m:
        meta = anilist_meta(anilist_id=int(m.group(1)))
        if not meta:
            raise ApiError("AniList has no anime with that id")
        return meta
    mid = mal_id_from(text)
    if mid:
        return mal_meta(mid)
    raise ApiError("That doesn't look like an AniList or MyAnimeList anime link")


_SEASON_PATTERNS = [
    (re.compile(r"\b(\d+)(?:st|nd|rd|th) season\b"), r"season \1"),
    (re.compile(r"\bseason (\d+)\b"), r"season \1"),
    (re.compile(r"\bs(\d+)\b"), r"season \1"),
    (re.compile(r"\bii\b"), "season 2"),
    (re.compile(r"\biii\b"), "season 3"),
]


def _title_key(t: str) -> str:
    t = t.lower()
    for pat, rep in _SEASON_PATTERNS:
        t = pat.sub(rep, t)
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


# --- AniList metadata ---------------------------------------------------------

ANILIST_MEDIA = ("id idMal title{romaji english} synonyms coverImage{extraLarge large} bannerImage "
                 "averageScore season seasonYear episodes status description genres format "
                 "studios(isMain:true){nodes{name siteUrl}} startDate{year month day} endDate{year month day} "
                 "nextAiringEpisode{episode airingAt}")
_AL_STATUS = {"FINISHED": "Finished Airing", "RELEASING": "Currently Airing", "HIATUS": "Currently Airing",
              "NOT_YET_RELEASED": "Not yet aired", "CANCELLED": "Finished Airing"}
_al_lock = threading.Lock()
_al_last = 0.0


def anilist_query(query: str, variables: dict) -> dict:
    global _al_last
    for attempt in range(3):
        with _al_lock:
            wait = 0.8 - (time.time() - _al_last)  # AniList allows ~90 requests/minute
            if wait > 0:
                time.sleep(wait)
            _al_last = time.time()
        body = json.dumps({"query": query, "variables": variables}).encode()
        req = urllib.request.Request("https://graphql.anilist.co", data=body, headers={
            "User-Agent": USER_AGENT, "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read()).get("data") or {}
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {}
            if e.code == 429 and attempt < 2:
                time.sleep(int(e.headers.get("Retry-After") or 30))
                continue
            raise
    return {}


def _strip_html(t: str) -> str:
    import html as _html
    t = re.sub(r"<br\s*/?>", "\n", t or "", flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    return re.sub(r"\n{3,}", "\n\n", _html.unescape(t)).strip()


def _anilist_to_meta(m: dict) -> dict:
    t = m.get("title") or {}
    romaji, english = t.get("romaji") or "", t.get("english") or ""
    alt = []
    for x in [romaji, english] + (m.get("synonyms") or []):
        if x and x not in alt:
            alt.append(x)
    end = m.get("endDate") or {}
    aired_to = None
    if end.get("year") and end.get("month"):
        aired_to = time.mktime((end["year"], end["month"], end.get("day") or 1, 12, 0, 0, 0, 0, -1))
    start = m.get("startDate") or {}
    aired_from = None
    if start.get("year") and start.get("month"):
        aired_from = time.mktime((start["year"], start["month"], start.get("day") or 1, 12, 0, 0, 0, 0, -1))
    nxt = m.get("nextAiringEpisode") or {}
    idmal = m.get("idMal")
    meta = {
        "mal_id": idmal, "mal_url": f"https://myanimelist.net/anime/{idmal}" if idmal else "",
        "title": romaji or english, "title_english": english, "alt_titles": alt,
        "image": (m.get("coverImage") or {}).get("extraLarge") or (m.get("coverImage") or {}).get("large"),
        "score": round(m["averageScore"] / 10, 2) if m.get("averageScore") else None, "score_source": "AniList",
        "season": (m.get("season") or "").lower() or _season_from_month(start.get("month")),
        "year": m.get("seasonYear") or start.get("year"),
        "total_episodes": m.get("episodes"), "status": _AL_STATUS.get(m.get("status") or "", ""),
        "aired_to": aired_to, "synopsis": _strip_html(m.get("description") or ""),
        "genres": m.get("genres") or [], "studios": [n["name"] for n in ((m.get("studios") or {}).get("nodes") or [])],
        # for the About tab: TV / Movie / OVA…, first air date, and each studio's AniList page
        "format": m.get("format") or "", "aired_from": aired_from,
        "studio_links": [{"name": n["name"], "url": n.get("siteUrl") or ""}
                         for n in ((m.get("studios") or {}).get("nodes") or [])
                         if re.match(r"https://anilist\.co/studio/", n.get("siteUrl") or "")],
        "anilist_id": m["id"], "banner_url": m.get("bannerImage"),
        "next_airing_ep": nxt.get("episode"), "next_airing_at": nxt.get("airingAt"),
        "anilist_checked_at": time.time(), "meta_updated_at": time.time(),
    }
    return meta


def anilist_meta(*, mal_id: int | None = None, anilist_id: int | None = None) -> dict | None:
    if mal_id:
        q, v = "query($m:Int){Media(idMal:$m,type:ANIME){" + ANILIST_MEDIA + "}}", {"m": int(mal_id)}
    else:
        q, v = "query($i:Int){Media(id:$i,type:ANIME){" + ANILIST_MEDIA + "}}", {"i": int(anilist_id)}
    m = anilist_query(q, v).get("Media")
    return _anilist_to_meta(m) if m else None


def _fuzzy_key(key: str) -> str:
    """Ignore romanization noise: spaces ("Ao Ashi"/"Aoashi") and doubled letters ("Nijuu"/"Nijuss")."""
    return re.sub(r"(.)\1+", r"\1", key.replace(" ", ""))


def _season_num(key: str) -> int | None:
    m = re.search(r"\bseason (\d+)\b", key)
    return int(m.group(1)) if m else None


def _search_variants(title: str) -> list[str]:
    """AniList's search chokes on release-style suffixes ("S4", "Act II S2"), so try a few forms."""
    base = re.sub(r"\(\d{4}\)", "", title).strip()
    out = [base]
    m = re.search(r"\s+(?:S|Season\s*)(\d+)$", base, re.I)
    if m:
        stem, n = base[:m.start()].strip(), int(m.group(1))
        suffix = {2: "2nd", 3: "3rd"}.get(n, f"{n}th")
        out += [f"{stem} {suffix} Season", f"{stem} Season {n}", stem]
        sw = stem.split()
        if 2 <= len(sw) <= 3:  # "Ao Ashi" is "Aoashi" on AniList
            out += [f"{''.join(sw)} {suffix} Season", "".join(sw)]
    else:
        sw = base.split()
        if 2 <= len(sw) <= 3:
            out.append("".join(sw))
    for sep in (":", " - "):  # subtitle alone, e.g. "Eureka Evrika"
        if sep in base:
            sub = base.split(sep, 1)[1].strip()
            if len(sub.split()) >= 2:
                out.append(sub)
    words = re.sub(r"[:\-–,.!?]", " ", base).split()
    if len(words) > 3:
        out.append(" ".join(words[:3]))
    seen, uniq = set(), []
    for v in out:
        if v and v.lower() not in seen:
            seen.add(v.lower())
            uniq.append(v)
    return uniq


def anilist_search_best(title: str) -> tuple[dict | None, float]:
    res, ids = [], set()
    for q in _search_variants(title):
        page = (anilist_query("query($s:String){Page(perPage:10){media(search:$s,type:ANIME){" + ANILIST_MEDIA + "}}}",
                              {"s": q}).get("Page") or {}).get("media") or []
        for c in page:
            if c["id"] not in ids:
                ids.add(c["id"])
                res.append(c)
        if res and q == title.strip():
            # good enough if the plain title already gives a near-exact hit
            t = res[0].get("title") or {}
            if any(n and _title_key(n) == _title_key(title) for n in [t.get("romaji"), t.get("english")]):
                break
    want = _title_key(title)
    want_season = _season_num(want)
    scored = []
    for i, c in enumerate(res):
        t = c.get("title") or {}
        full = [n for n in [t.get("romaji"), t.get("english")] + (c.get("synonyms") or []) if n]
        # also compare the main title without its subtitle ("Mushoku Tensei III: Isekai Ittara Honki Dasu"),
        # slightly discounted so an exact full title beats e.g. "One Piece: <film name>"
        names = [(n, 0.0) for n in full] + [(n.split(sep, 1)[0].strip(), 0.05)
                                            for n in full for sep in (":", " - ") if sep in n]
        r = 0.0
        for n, discount in names:
            k = _title_key(n)
            score = max(difflib.SequenceMatcher(None, want, k).ratio(),
                        difflib.SequenceMatcher(None, _fuzzy_key(want), _fuzzy_key(k)).ratio()) - discount
            have = _season_num(k)
            # "Season 4" vs "Season 2" differ by one character but are different shows
            if want_season and have and want_season != have:
                score -= 0.35
            elif want_season and want_season > 1 and not have:
                score -= 0.2
            elif not want_season and have and have > 1:
                score -= 0.1
            r = max(r, score)
        r -= i * 0.002
        if c.get("status") == "NOT_YET_RELEASED":
            r -= 0.08  # releases exist, so the show has aired
        elif c.get("status") == "RELEASING":
            r += 0.02
        scored.append((r, c))
    scored.sort(key=lambda x: -x[0])
    if not scored:
        return None, 0.0
    best_score, best = scored[0]
    if len(scored) > 1 and best_score - scored[1][0] < 0.03:
        best_score = min(best_score, 0.85)  # ambiguous (e.g. "Part 1" vs "Part 2") -> mark for review
    return _anilist_to_meta(best), best_score


def match_title(title: str) -> tuple[dict | None, float]:
    """Match a free-text title (from the old config) to an AniList entry."""
    return anilist_search_best(title)


# --- Torrent site search -------------------------------------------------------

NYAA_TRACKERS = (
    "http://nyaa.tracker.wf:7777/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://tracker.torrent.eu.org:451/announce",
)


def build_magnet(info_hash: str, name: str) -> str:
    params = [("xt", f"urn:btih:{info_hash}"), ("dn", name)] + [("tr", t) for t in NYAA_TRACKERS]
    return "magnet:?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


def parse_rss(xml_bytes: bytes, site_name: str) -> list[dict]:
    root = ET.fromstring(xml_bytes)
    items = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        info_hash, magnet, torrent_url, extra = "", "", "", {}
        enc = item.find("enclosure")
        if enc is not None and enc.get("url"):
            torrent_url = enc.get("url")
        for child in item:
            local = child.tag.split("}", 1)[-1]
            txt = (child.text or "").strip()
            if local == "infoHash" and txt:
                info_hash = txt
            elif local == "size" and txt:
                extra["size"] = txt
            elif local == "seeders" and txt.isdigit():
                extra["seeders"] = int(txt)
            elif txt.startswith("magnet:"):
                magnet = txt
        if link.startswith("magnet:"):
            magnet = magnet or link
        elif not torrent_url and link:
            torrent_url = link
        if not magnet and info_hash:
            magnet = build_magnet(info_hash, title)
        page_link = link if enc is not None and enc.get("url") else ""  # <link> is the page when there's an enclosure
        for cand in ((item.findtext("guid") or "").strip(), (item.findtext("comments") or "").strip(), page_link):
            if re.match(r"https?://", cand, re.I) and cand != torrent_url and not cand.lower().endswith(".torrent"):
                extra["page"] = cand
                break
        if title and (magnet or torrent_url):
            published = None
            try:
                published = email.utils.parsedate_to_datetime(item.findtext("pubDate") or "").timestamp()
            except (TypeError, ValueError):
                pass
            items.append({"title": title, "torrent_url": torrent_url, "magnet": magnet,
                          "info_hash": info_hash, "site": site_name, "published": published, **extra})
    return items


def search_site(site: dict, query: str) -> list[dict]:
    base = site["url"].strip()
    if site.get("type", "nyaa") == "nyaa":
        params = {"page": "rss", "q": query, "c": site.get("category") or "0_0", "f": site.get("filter") or "0"}
        url = f"{base.rstrip('/')}/?{urllib.parse.urlencode(params)}"
    else:  # generic RSS URL template
        url = base.replace("{query}", urllib.parse.quote_plus(query))
    return parse_rss(http_get(url), site.get("name") or base)


# Release title: "[Group] Show Name - 08v2 (1080p) [HASH].mkv" / "[Group] Show - 12 END [1080p ...]"
RELEASE_RE = re.compile(
    r"^\s*\[([^\]]+)\]\s*(.+?)\s+-\s+(\d{1,4}(?:\.\d+)?)(?:v\d+)?(?:\s*(?:END|FINAL|Final|End))?\s*(?:[\(\[]|\.\w{2,4}$|$)"
)


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def parse_release(title: str) -> tuple[str, str, float] | None:
    m = RELEASE_RE.match(title)
    if not m:
        return None
    try:
        return m.group(1), m.group(2), float(m.group(3))
    except ValueError:
        return None


_ROMAN = {"ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6}
_SEASON_TAIL_RES = [
    re.compile(r"[\s:,-]+(?:season|s)\s*(\d{1,2})\s*$", re.I),            # "Show Season 2", "Show S2"
    re.compile(r"[\s:,-]+(\d{1,2})(?:st|nd|rd|th)\s+season\s*$", re.I),   # "Show 2nd Season"
    re.compile(r"\s+(\d{1,2})\s*$"),                                        # "Show 2"
    re.compile(r"\s+(ii|iii|iv|v|vi)\s*$", re.I),                          # "Show II"
]


def split_season(name: str) -> tuple[str, int | None]:
    """'Cyberpunk: Edgerunners 2' -> ('cyberpunkedgerunners', 2); no season marker -> (norm(name), None)."""
    name = (name or "").strip()
    for rx in _SEASON_TAIL_RES:
        m = rx.search(name)
        if m and m.start() > 0:
            if re.search(r"(?:\bno\.?|#|\bpart|\bvol\.?)\s*$", name[:m.start()], re.I):
                continue  # "Kaiju No. 8", "Part 2" are part of the name, not a season
            g = m.group(1).lower()
            return norm(name[:m.start()]), _ROMAN.get(g) or int(g)
    return norm(name), None


# "[Group] Show Name S01E07 [1080p]" / "[Group] Show - S02E03 (WEB 1080p)"
SXE_RELEASE_RE = re.compile(r"^\s*\[([^\]]+)\]\s*(.+?)[\s._-]+S(\d{1,2})E(\d{1,4})(?:v\d+)?\b", re.I)


def parse_release_sxe(title: str) -> tuple[str, str, int, float] | None:
    """(group, name, season, episode) for SxxEyy-style releases. Episode numbers are per season."""
    m = SXE_RELEASE_RE.match(title)
    if not m or "batch" in title.lower():
        return None
    return m.group(1), m.group(2).strip(" -"), int(m.group(3)), float(m.group(4))


def show_name_season(show: dict) -> tuple[set[str], int]:
    """Normalised base names (season suffix removed) a show may be released under, and its season (1 if none)."""
    bases, season = set(), None
    for t in [show.get("search_title"), show.get("title"), show.get("title_english"), *(show.get("alt_titles") or [])]:
        if not t:
            continue
        b, se = split_season(t)
        if b:
            bases.add(b)
        if season is None and se:
            season = se
    return bases, season or 1


# what follows the show name in a release title: " - 07", " S01E07", " (Season 2)", " [1080p]", ...
_NAME_END_RE = re.compile(r"\s+-\s+(?=S\d|\d|Season|\()|[\s._-]+S\d{1,2}(?:E\d+)?\b|\s+Season\s+\d|\s*[\(\[]|\s+\d{3,4}p\b|\s+-\s*$", re.I)
_SEASON_IN_RE = re.compile(r"\bS(\d{1,2})(?:E\d+)?\b|\bSeason\s+(\d{1,2})\b|\b(\d{1,2})(?:st|nd|rd|th)\s+Season\b", re.I)
_RANGE_RE = re.compile(r"(?<![\dx])\d{1,3}\s*[-~]\s*\d{1,3}(?![\dp])")
SUGGEST_CACHE: dict[str, dict] = {}


def classify_release(title: str) -> dict | None:
    """Loose reading of any release title: group, base name, season, and episode or pack."""
    m = re.match(r"^\s*\[([^\]]+)\]\s*(.*)$", title)
    group, rest = (m.group(1).strip(), m.group(2)) if m else ("", title.strip())
    parsed = parse_release(title)
    if parsed:  # "[Group] Name - 07"
        base, se = split_season(parsed[1])
        return {"group": parsed[0], "base": base, "season": se or 1, "ep": parsed[2], "pack": False}
    cut = _NAME_END_RE.search(rest)
    name, tail = (rest[:cut.start()], rest[cut.start():]) if cut else (rest, "")
    base, se = split_season(name)
    if not base:
        return None
    sm = _SEASON_IN_RE.search(tail)
    if sm:
        se = int(next(g for g in sm.groups() if g))
    em = re.search(r"\bS\d{1,2}E(\d{1,4})\b", tail, re.I) or re.match(r"\s+-\s+(\d{1,4})(?:v\d)?\b", tail)
    tl = title.lower()
    pack = "batch" in tl or "complete" in tl or bool(_RANGE_RE.search(tail)) or (em is None and sm is not None)
    if not pack and em is None:
        return None  # can't tell what it is
    return {"group": group, "base": base, "season": se or 1,
            "ep": None if pack else float(em.group(1)), "pack": pack}


def suggest_releases(titles: list[str]) -> dict:
    """Which groups release this show (and any season packs), ignoring the group list. Used when a
    search with your groups finds nothing."""
    st = STORE.settings
    res = (st.get("resolution") or "").lower()
    bases, season = show_name_season({"search_title": titles[0] if titles else "", "alt_titles": titles[1:]})
    queries = []
    for t in titles[:4]:
        b = re.sub(r"[^\w\s]+", " ", t)
        b_no_season = re.sub(r"\s+(?:season\s+\d+|\d{1,2}(?:st|nd|rd|th)\s+season|\d{1,2}|ii|iii|iv)\s*$", "", b, flags=re.I)
        for q in (b_no_season, b):
            q = " ".join(q.split())
            if q and q.lower() not in [x.lower() for x in queries]:
                queries.append(q)
    items, errors, seen = [], [], set()
    for site in [x for x in STORE.data["sites"] if x.get("enabled", True)]:
        for q in queries[:3]:
            try:
                for it in search_site(site, q):
                    k = it.get("info_hash") or it["title"]
                    if k not in seen:
                        seen.add(k)
                        items.append(it)
            except Exception as e:
                errors.append(f"{site.get('name')}: {e}")
    in_list = {g.lower() for g in STORE.data["groups"]}
    groups: dict[str, dict] = {}
    packs, other_seasons = [], set()
    for it in items:
        c = classify_release(it["title"])
        if not c or c["base"] not in bases:
            continue
        if c["season"] != season:
            other_seasons.add(c["season"])
            continue
        res_ok = not res or res in it["title"].lower()
        if c["pack"]:
            key = secrets.token_urlsafe(8)
            rm = _RANGE_RE.search(it["title"])
            rng = [int(x) for x in re.findall(r"\d+", rm.group(0))][:2] if rm else None
            SUGGEST_CACHE[key] = {**it, "_season": c["season"], "_range": rng}
            packs.append({"key": key, "group": c["group"], "title": it["title"], "size": it.get("size", ""),
                          "site": it.get("site"), "page": bool(it.get("page")),
                          "seeders": it.get("seeders"), "published": it.get("published"), "res_ok": res_ok})
            continue
        # single episodes: only groups the downloader can actually follow
        if not c["group"] or not (parse_release(it["title"]) or parse_release_sxe(it["title"])) or not res_ok:
            continue
        g = groups.setdefault(c["group"].lower(), {"group": c["group"], "eps": set(), "latest": 0,
                                                   "in_list": c["group"].lower() in in_list, "sample": it["title"]})
        p_ = parse_release(it["title"]) or parse_release_sxe(it["title"])
        g.setdefault("search_as", p_[1])  # the name exactly as this group writes it, for the search title
        g["eps"].add(c["ep"])
        if (it.get("published") or 0) > g["latest"]:
            g["latest"], g["sample"] = it.get("published") or 0, it["title"]
    while len(SUGGEST_CACHE) > 300:
        SUGGEST_CACHE.pop(next(iter(SUGGEST_CACHE)))
    out_groups = sorted(({"group": g["group"], "in_list": g["in_list"], "count": len(g["eps"]),
                          "first": fmt_ep(min(g["eps"])), "last": fmt_ep(max(g["eps"])),
                          "latest": g["latest"] or None, "sample": g["sample"], "search_as": g["search_as"]}
                         for g in groups.values()),
                        key=lambda g: (-g["count"], -(g["latest"] or 0)))
    packs.sort(key=lambda x: (not x["res_ok"], -(x["seeders"] or 0)))
    return {"groups": out_groups[:8], "packs": packs[:8], "season": season,
            "other_seasons": sorted(other_seasons), "queries": queries[:3], "errors": errors}


def token_score(title: str, prefer: list[str], avoid: list[str]) -> int:
    t = title.lower()
    return sum(1 for p in prefer if p and p.lower() in t) - sum(1 for a in avoid if a and a.lower() in t)


def find_releases(show: dict, *, min_episode: float | None = None,
                  latest: dict | None = None) -> tuple[list[tuple[float, dict]], list[str]]:
    """Search all enabled sites; return ([(ep, item)] best-per-episode sorted, errors).
    If `latest` is given, it is filled with the newest matching release seen
    ({"ep", "published"}), whether or not it was already downloaded."""
    st = STORE.settings
    res = st.get("resolution") or ""
    groups = [g for g in STORE.data["groups"] if g.strip()]
    group_rank = {g.lower(): i for i, g in enumerate(groups)}
    want_group = (show.get("group") or "").strip()
    search_title = show.get("search_title") or show.get("title") or ""
    want_name = norm(search_title)
    # SxxEyy releases: the season comes from the show's titles ("… 2", "2nd Season"), the name from any of them
    want_bases, want_season = show_name_season(show)
    last = float(show.get("last_episode") or 0) if min_episode is None else min_episode

    if want_group:
        queries = [f"[{want_group}] {search_title} {res}".strip()]
    else:
        queries = [f"{search_title} {res}".strip()]

    items, errors = [], []
    sites = [s for s in STORE.data["sites"] if s.get("enabled", True)]
    for site in sites:
        for q in queries:
            try:
                items.extend(search_site(site, q))
            except Exception as e:
                errors.append(f"{site.get('name')}: {e}")

    best: dict[float, tuple[tuple, dict]] = {}
    for it in items:
        t = it["title"]
        tl = t.lower()
        if res and res.lower() not in tl:
            continue
        if st.get("skip_batches", True) and "batch" in tl:
            continue
        parsed = parse_release(t)
        if parsed:
            grp, name, ep = parsed
            if norm(name) != want_name:
                continue
        else:
            sxe = parse_release_sxe(t)
            if not sxe:
                continue
            grp, name, se, ep = sxe
            b, name_se = split_season(name)
            if b not in want_bases or se != want_season or (name_se and name_se != se):
                continue
        if want_group:
            if grp.lower() != want_group.lower():
                continue
            rank = 0
        else:
            if groups and grp.lower() not in group_rank:
                continue
            rank = group_rank.get(grp.lower(), 999)
        if latest is not None and it.get("published") and (
                ep > latest.get("ep", -1) or (ep == latest.get("ep") and it["published"] < latest["published"])):
            latest.update(ep=ep, published=it["published"])  # earliest upload of the newest episode
        if ep <= last:
            continue
        key = (rank, -token_score(t, st.get("prefer_tokens", []), st.get("avoid_tokens", [])))
        if ep not in best or key < best[ep][0]:
            best[ep] = (key, it)
    return sorted(((ep, it) for ep, (_, it) in best.items()), key=lambda x: x[0]), errors


# --- Hand-off to the default torrent app ---------------------------------------

def _safe_filename(s: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", s)[:150].strip(" .") or "download"


def _open_target(target: str) -> None:
    """Open a .torrent path or magnet URI with the chosen app (or the Windows default)."""
    app = (STORE.settings.get("open_with") or "").strip()
    if app:
        if not Path(app).is_file():
            raise RuntimeError(f"chosen torrent app not found: {app}")
        import subprocess
        subprocess.Popen([app, target], close_fds=True,
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    else:
        os.startfile(target)


def _download_torrent_file(item: dict) -> str:
    data = http_get(item["torrent_url"], timeout=60)
    if not data.startswith(b"d"):
        raise RuntimeError("downloaded file is not a valid .torrent")
    path = TORRENT_DIR / (_safe_filename(item["title"]) + ".torrent")
    path.write_bytes(data)
    return str(path)


def wants_download(show: dict) -> bool:
    """Torrents are sent for this show (global download method on, and the show's own toggle)."""
    return STORE.settings.get("download_method", "torrent") != "none" and show.get("download", True) is not False


def hand_off(item: dict, show: dict | None = None) -> str:
    """Send a release to the torrent app. Returns a short description."""
    if show is not None and not wants_download(show):
        return "tracked"
    if DRY_RUN:
        return "dry run — not opened"
    method = STORE.settings.get("download_method", "torrent")
    if method == "none":
        return "tracked"
    if method == "torrent" and item.get("torrent_url"):
        _open_target(_download_torrent_file(item))
        return ".torrent"
    if item.get("magnet"):
        _open_target(item["magnet"])
        return "magnet"
    if item.get("torrent_url"):  # magnet preferred but the site didn't provide one
        _open_target(_download_torrent_file(item))
        return ".torrent"
    raise RuntimeError("release has neither a magnet link nor a .torrent URL")


def history_entry(ep, item: dict, **extra) -> dict:
    """A release as kept in a show's history: links too, so it can be added, re-opened or viewed later."""
    return {"ep": ep, "title": item["title"], "site": item.get("site"), "at": time.time(),
            "magnet": item.get("magnet") or "", "torrent_url": item.get("torrent_url") or "",
            "page": item.get("page") or "", **extra}


def release_links(h: dict) -> dict:
    """Magnet / .torrent link / page for a history entry, looked up again on its site if it predates kept links."""
    item = {"title": h["title"], "site": h.get("site"),
            "magnet": h.get("magnet") if re.match(r"magnet:", h.get("magnet") or "") else "",
            "torrent_url": h.get("torrent_url") if re.match(r"https?://", h.get("torrent_url") or "", re.I) else "",
            "page": h.get("page") if re.match(r"https?://", h.get("page") or "", re.I) else ""}
    if item["magnet"] or item["torrent_url"]:
        return item
    for site in [x for x in STORE.data["sites"] if x.get("enabled", True)]:
        if h.get("site") and site.get("name") != h["site"]:
            continue
        try:
            hit = next((x for x in search_site(site, h["title"]) if x["title"] == h["title"]), None)
        except Exception as e:
            log.warning(f"Looking up {h['title']}: {e}")
            hit = None
        if hit:
            with STORE.lock:  # keep them for next time
                for k in ("magnet", "torrent_url", "page"):
                    if hit.get(k):
                        h[k] = hit[k]
            return hit
    raise ApiError(f"Couldn't find this release on {h.get('site') or 'the torrent sites'} any more")


def release_search_url(title: str, site_name: str | None) -> str:
    """The torrent site's search for this exact release name (for entries without a saved page)."""
    sites = [x for x in STORE.data["sites"] if x.get("enabled", True)]
    site = next((x for x in sites if x.get("name") == site_name), None) or (sites[0] if sites else None)
    if not site:
        raise ApiError("No torrent sites are set up")
    base = site["url"].strip()
    if site.get("type", "nyaa") == "nyaa":
        q = urllib.parse.urlencode({"q": title, "c": site.get("category") or "0_0", "f": "0"})
        return f"{base.rstrip('/')}/?{q}"
    raise ApiError(f"{site.get('name') or 'This site'} has no page to open for a release")


def reopen_in_client(h: dict) -> str:
    """Open a release that was already sent in the torrent app again: the app comes up on it (and says it's
    already in its list). Uses the saved .torrent file if it's still there."""
    path = TORRENT_DIR / (_safe_filename(h["title"]) + ".torrent")
    if DRY_RUN:
        return "dry run — not opened"
    if path.is_file():
        _open_target(str(path))
        return ".torrent"
    item = release_links(h)
    if item.get("magnet") and (STORE.settings.get("download_method") == "magnet" or not item.get("torrent_url")):
        _open_target(item["magnet"])
        return "magnet"
    _open_target(_download_torrent_file(item))
    return ".torrent"


KNOWN_CLIENTS = {  # name -> relative paths under Program Files / LocalAppData\Programs
    "qBittorrent": [r"qBittorrent\qbittorrent.exe"],
    "Transmission": [r"Transmission\transmission-qt.exe"],
    "Deluge": [r"Deluge\deluge.exe"],
    "Tixati": [r"tixati\tixati.exe", r"Tixati\tixati.exe"],
    "BiglyBT": [r"BiglyBT\BiglyBT.exe"],
    "Stremio": [r"Stremio\stremio-shell-ng.exe", r"LNV\Stremio-4\stremio.exe"],
    "PikPak": [r"PikPak\PikPak.exe"],
}


_apps_cache: dict = {"at": 0.0, "val": []}


def detect_torrent_apps() -> list[dict]:
    """Cached wrapper — the UI polls state every few seconds."""
    if time.time() - _apps_cache["at"] > 60:
        _apps_cache["val"], _apps_cache["at"] = _detect_torrent_apps(), time.time()
    return _apps_cache["val"]


def _detect_torrent_apps() -> list[dict]:
    """Installed apps that can open torrents: registry handlers + well-known install paths."""
    found: dict[str, dict] = {}

    def add(name: str, path: str):
        p = Path(path)
        if p.is_file() and str(p).lower() not in found:
            found[str(p).lower()] = {"name": name, "path": str(p)}

    for kind in ("torrent", "magnet"):
        p = handler_path(kind)
        if p:
            add(Path(p).stem, p)
    roots = [os.environ.get(v) for v in ("ProgramFiles", "ProgramFiles(x86)")]
    roots.append(str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs"))
    roots.append(os.environ.get("APPDATA"))
    for name, rels in KNOWN_CLIENTS.items():
        for root in filter(None, roots):
            for rel in rels:
                add(name, str(Path(root) / rel))
    # nicer names for registry-detected entries
    for v in found.values():
        for name, rels in KNOWN_CLIENTS.items():
            if any(v["path"].lower().endswith(r.split("\\")[-1].lower()) for r in rels):
                v["name"] = name
    custom = (STORE.settings.get("open_with") or "").strip()
    if custom:
        add(Path(custom).stem, custom)
    return sorted(found.values(), key=lambda a: a["name"].lower())


# --- Watcher -----------------------------------------------------------------

def fmt_ep(ep: float) -> int | float:
    return int(ep) if float(ep).is_integer() else ep


def is_dormant(show: dict) -> bool:
    """'Quiet' show: no new episode for `dormant_days` (finished, or on a mid-season
    break). Quiet shows are never dropped — they're just checked less often."""
    days = STORE.settings.get("dormant_days", 14) or 0
    if days <= 0:
        return False
    recent = max(show.get("last_download_at") or 0, show.get("added_at") or 0)
    return time.time() - recent > days * 86400


# --- MAL cache -----------------------------------------------------------------
# Titles, synopsis, genres etc. live in data.json; posters are saved to POSTER_DIR
# once. Only fields that can change (score, status, episode count) need refreshing,
# so airing shows are refreshed daily and finished ones monthly.

POSTER_NAME_RE = re.compile(r"[0-9a-f]{12}(?:-banner)?\.(?:jpg|webp|png)")


def meta_due(show: dict) -> bool:
    if not show.get("mal_id") and not show.get("anilist_id"):
        return False
    days = 30 if show.get("status") == "Finished Airing" else 1
    return time.time() - (show.get("meta_updated_at") or 0) > days * 86400


def apply_meta(show: dict, meta: dict) -> None:
    with STORE.lock:
        show.update(meta)
        STORE.save()
    ensure_poster(show)
    ensure_banner(show)


def _cache_image(show: dict, url_key: str, file_key: str, src_key: str, suffix: str = "") -> None:
    """Download an image once; re-download only if its source URL changes."""
    url = show.get(url_key)
    if not url:
        return
    name = show.get(file_key)
    if name and show.get(src_key) == url and (POSTER_DIR / name).exists():
        return
    ext = Path(urllib.parse.urlparse(url).path).suffix.lower().lstrip(".")
    ext = ext if ext in ("jpg", "webp", "png") else "jpg"
    try:
        data = http_get(url, timeout=30)
        new_name = f"{show['id']}{suffix}.{ext}"
        (POSTER_DIR / new_name).write_bytes(data)
        if name and name != new_name:
            (POSTER_DIR / name).unlink(missing_ok=True)
        with STORE.lock:
            show[file_key], show[src_key] = new_name, url
            STORE.save()
    except Exception as e:
        log.warning(f"Image download failed for {show.get('title')}: {e}")


def ensure_poster(show: dict) -> None:
    _cache_image(show, "image", "poster_file", "poster_src")


def ensure_banner(show: dict) -> None:
    _cache_image(show, "banner_url", "banner_file", "banner_src", "-banner")


def ensure_anilist(show: dict, force: bool = False) -> None:
    """Keep AniList id, banner and next-episode date fresh (daily at most unless forced)."""
    if not (show.get("anilist_id") or show.get("mal_id")):
        return
    # (shows saved before format / studio links were kept get them on the next run, not a day later)
    if not force and "format" in show and time.time() - (show.get("anilist_checked_at") or 0) < 86400:
        ensure_banner(show)
        return
    try:
        meta = (anilist_meta(anilist_id=show["anilist_id"]) if show.get("anilist_id")
                else anilist_meta(mal_id=show["mal_id"]))
    except Exception as e:
        log.warning(f"AniList lookup failed for {show.get('title')}: {e}")
        return
    with STORE.lock:
        show["anilist_checked_at"] = time.time()
        if meta:
            for k in ("anilist_id", "banner_url", "next_airing_ep", "next_airing_at", "score", "status",
                      "format", "aired_from", "aired_to", "studio_links", "genres", "studios"):
                show[k] = meta.get(k)
            if not show.get("mal_id") and meta.get("mal_id"):
                show["mal_id"], show["mal_url"] = meta["mal_id"], meta["mal_url"]
        STORE.save()
    ensure_banner(show)


# --- Watch links -------------------------------------------------------------------

def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-") or "anime"


def watch_episode_number(show: dict, ep):
    """Release numbering -> site numbering (e.g. SubsPlease ep 57 = season 3 ep 9)."""
    n = float(ep) - float(show.get("watch_offset") or 0)
    return fmt_ep(max(n, 1))


def fill_watch_template(tpl: str, show: dict, ep=None) -> str:
    vals = {
        "title": urllib.parse.quote(show.get("title") or ""),
        "english": urllib.parse.quote(show.get("title_english") or show.get("title") or ""),
        "slug": slugify(show.get("title_english") or show.get("title")),
        "mal_id": show.get("mal_id") or "",
        "anilist_id": show.get("anilist_id") or "",
        "episode": watch_episode_number(show, ep) if ep is not None else "",
    }
    for k, v in vals.items():
        if "{" + k + "}" in tpl and v in ("", None):
            raise ValueError(f"this show has no {k} yet")
        tpl = tpl.replace("{" + k + "}", str(v))
    if not re.match(r"https?://", tpl):
        raise ValueError("watch link template must start with http:// or https://")
    return tpl


def watch_url(show: dict, ep=None) -> str:
    st = STORE.settings
    tpl = (st.get("watch_episode_template") if ep is not None else st.get("watch_show_template")) or ""
    if not tpl.strip():
        raise ValueError("no watch link template set (Settings › Watch links)")
    return fill_watch_template(tpl.strip(), show, ep)


def can_watch(show: dict) -> bool:
    try:
        watch_url(show, show.get("last_episode") or 1)
        return True
    except ValueError:
        return False


# --- Official streaming services (AniList's "where to watch" links) ------------------

STREAM_SOURCES: dict = {"at": 0, "list": []}
_stream_lock = threading.Lock()
# login page, the address its cookies belong to, and a cookie that only exists while signed in (None: no reliable
# one; Netflix sets its cookies before sign-in finishes, and its session must never be used outside the browser, so
# instead the watch window reports what Netflix's own page says about the account - see WatchApi.report_account).
SERVICE_AUTH = {
    "Netflix": ("https://www.netflix.com/login", ["https://www.netflix.com", "https://netflix.com"], None),
    "Crunchyroll": ("https://www.crunchyroll.com/login", ["https://www.crunchyroll.com", "https://sso.crunchyroll.com"], "etp_rt"),
    "YouTube": ("https://accounts.google.com/ServiceLogin?continue=https%3A%2F%2Fwww.youtube.com%2F",
                ["https://www.youtube.com", "https://accounts.google.com"], "LOGIN_INFO"),
}
STREAM_LINKS_MAX_AGE = 3 * 86400


def stream_sources(force: bool = False) -> list:
    """AniList's list of streaming services (name, icon, brand colour). Cached for a week, kept for offline."""
    with _stream_lock:
        if STREAM_SOURCES["list"] and not force and time.time() - STREAM_SOURCES["at"] < 7 * 86400:
            return STREAM_SOURCES["list"]
        saved = STORE.data.get("stream_sources") or {}
        if saved.get("list") and not force and time.time() - saved.get("at", 0) < 7 * 86400:
            STREAM_SOURCES.update(saved)
            return saved["list"]
    try:
        d = anilist_query("query{ExternalLinkSourceCollection(type:STREAMING,mediaType:ANIME){site icon color isDisabled}}", {})
        lst = sorted(({"site": x["site"], "icon": x.get("icon") or "", "color": x.get("color") or "#6f6458"}
                      for x in d.get("ExternalLinkSourceCollection") or [] if x.get("site") and not x.get("isDisabled")),
                     key=lambda x: x["site"].lower())
        if lst:
            with _stream_lock:
                STREAM_SOURCES.update(at=time.time(), list=lst)
            with STORE.lock:
                STORE.data["stream_sources"] = {"at": time.time(), "list": lst}
                STORE.save()
            return lst
    except (urllib.error.URLError, OSError, ValueError) as e:
        log.warning("AniList streaming services: %s", e)
    return STREAM_SOURCES["list"] or (STORE.data.get("stream_sources") or {}).get("list") or []


def stream_links(show: dict, force: bool = False) -> dict:
    """A show's official streaming links: series pages by service, and episode pages (season numbering)."""
    cur = show.get("stream_links") or {}
    al = show.get("anilist_id")
    if not al or (cur and not force and time.time() - cur.get("at", 0) < STREAM_LINKS_MAX_AGE):
        return cur
    d = anilist_query("query($id:Int){Media(id:$id){externalLinks{site url type} streamingEpisodes{title url site}}}",
                      {"id": int(al)})
    m = d.get("Media") or {}
    series: dict[str, str] = {}
    for link in m.get("externalLinks") or []:
        u = link.get("url") or ""
        if link.get("type") == "STREAMING" and link.get("site") and re.match(r"https?://", u):
            series.setdefault(link["site"], u)
    eps: dict[str, dict] = {}
    for se in m.get("streamingEpisodes") or []:
        mm = re.match(r"\s*Episode\s+(\d+(?:\.\d+)?)\b", se.get("title") or "", re.I)
        u = se.get("url") or ""
        if mm and se.get("site") and re.match(r"https?://", u):
            eps.setdefault(se["site"], {})[str(fmt_ep(float(mm.group(1))))] = re.sub(r"^http://", "https://", u)
    res = {"at": time.time(), "series": series, "episodes": eps}
    with STORE.lock:
        show["stream_links"] = res
        STORE.save()
    return res


def stream_links_loop() -> None:
    """Fill in streaming links for every show in the background (a few seconds per show, AniList rate limit)."""
    time.sleep(20)
    while True:
        for sh in list(STORE.shows()):
            try:
                stream_links(sh)
            except Exception as e:
                log.debug("streaming links for %s: %s", sh.get("title"), e)
        time.sleep(6 * 3600)


def anilist_backfill() -> None:
    """Shows saved before the About tab's details (format, air dates, studio pages) were kept get them shortly
    after start, paused shows included, rather than whenever the next check reaches them."""
    time.sleep(8)
    for sh in list(STORE.shows()):
        if "format" not in sh:
            try:
                ensure_anilist(sh)
            except Exception as e:
                log.debug("AniList details for %s: %s", sh.get("title"), e)


def service_home(site: str) -> str:
    if site in SERVICE_AUTH:
        return SERVICE_AUTH[site][0]
    for sh in STORE.shows():
        u = ((sh.get("stream_links") or {}).get("series") or {}).get(site)
        if u:
            pu = urllib.parse.urlparse(u)
            return f"{pu.scheme}://{pu.hostname}/"
    raise ValueError(f"no address known for {site} yet")


def service_cookie_urls(site: str) -> list[str]:
    if site in SERVICE_AUTH:
        return SERVICE_AUTH[site][1]
    return [service_home(site).rstrip("/")]


# --- Episode list (details view) -----------------------------------------------
# Air dates come from AniList's airing schedule; names/stills from its streamingEpisodes.
# Cached on disk: past air dates never change, so each range is fetched once.

EP_RANGE = 100
_ep_cache: dict | None = None
_ep_lock = threading.Lock()


def _ep_cache_load() -> dict:
    global _ep_cache
    if _ep_cache is None:
        try:
            _ep_cache = json.loads((DATA_DIR / "episodes_cache.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _ep_cache = {}
    return _ep_cache


def _ep_cache_save():
    try:
        tmp = DATA_DIR / "episodes_cache.json.tmp"
        tmp.write_text(json.dumps(_ep_cache), encoding="utf-8")
        os.replace(tmp, DATA_DIR / "episodes_cache.json")
    except OSError as e:
        log.warning("Couldn't save episode cache: %s", e)


_EP_NAME_RE = re.compile(r"^\s*Episode\s+(\d+)\s*(?:[-–:]\s*(.*))?$", re.I)


def _fetch_episode_range(aid: int, lo: int, hi: int, with_names: bool) -> tuple[dict, dict | None]:
    dates: dict[str, int] = {}
    names = None
    q = ("query($id:Int,$p:Int,$a:Int,$b:Int){Page(page:$p,perPage:50){pageInfo{hasNextPage} "
         "airingSchedules(mediaId:$id,episode_greater:$a,episode_lesser:$b,sort:EPISODE){episode airingAt}}"
         + ("Media(id:$id){streamingEpisodes{title thumbnail}}" if with_names else "") + "}")
    for page in range(1, 4):
        d = anilist_query(q, {"id": aid, "p": page, "a": lo - 1, "b": hi + 1})
        pg = d.get("Page") or {}
        for a in pg.get("airingSchedules") or []:
            dates[str(a["episode"])] = a["airingAt"]
        if with_names and names is None:
            names = {}
            for se in ((d.get("Media") or {}).get("streamingEpisodes") or []):
                m = _EP_NAME_RE.match(se.get("title") or "")
                if m:
                    names[m.group(1)] = [(m.group(2) or "").strip(), se.get("thumbnail") or ""]
            q = q.replace("Media(id:$id){streamingEpisodes{title thumbnail}}", "")
        if not (pg.get("pageInfo") or {}).get("hasNextPage"):
            break
    return dates, names


# --- TMDB (optional, user's own key) ----------------------------------------------
# AniList only has episode names for shows Crunchyroll fed it (mostly older ones). TMDB has
# names and stills for nearly everything, but needs a personal API key — never ship one.

TMDB_IMG = "https://image.tmdb.org/t/p/w300"


def tmdb_key() -> str:
    return (STORE.settings.get("tmdb_api_key") or "").strip()


def tmdb_get(path: str, params: dict | None = None, key: str | None = None) -> dict:
    key = (key if key is not None else tmdb_key()).strip()
    if not key:
        raise ValueError("no TMDB key set")
    params = dict(params or {})
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if key.startswith("eyJ"):  # v4 "API read access token"
        headers["Authorization"] = "Bearer " + key
    else:                      # v3 "API key"
        params["api_key"] = key
    url = "https://api.themoviedb.org/3" + path + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as r:
        return json.loads(r.read())


def _tmdb_queries(show: dict) -> list[str]:
    out = []
    for name in [show.get("title_english"), show.get("title")] + (show.get("alt_titles") or []):
        if not name:
            continue
        for q in (name, re.sub(r"(?i)\s*(\b(season|part|cour)\s*\d+|\b\d+(st|nd|rd|th)\s+season|\b(ii|iii|iv|v)\b|[:\-–].*)$", "", name).strip()):
            if q and q.lower() not in (x.lower() for x in out):
                out.append(q)
    return out[:6]


def _jst_day(ts: float) -> int:
    return int((ts + 9 * 3600) // 86400)


def _day_of(date_str: str) -> int | None:
    try:
        import calendar
        return int(calendar.timegm(time.strptime(date_str, "%Y-%m-%d")) // 86400)
    except (TypeError, ValueError):
        return None


def _tmdb_clean(e: dict) -> list | None:
    name = (e.get("name") or "").strip()
    if re.fullmatch(r"(?i)(episode|ep\.?)\s*\d+", name):
        name = ""  # placeholder titles
    thumb = TMDB_IMG + e["still_path"] if e.get("still_path") else ""
    return [name, thumb] if (name or thumb) else None


class _TmdbSeries:
    """One TMDB series, with episodes addressable by absolute number (season 1 ep 1 = 1)."""

    def __init__(self, tv_id: int):
        self.id = tv_id
        info = tmdb_get(f"/tv/{tv_id}")
        self.seasons = sorted((x for x in (info.get("seasons") or []) if x.get("season_number")),
                              key=lambda x: x["season_number"])
        self.start, n = {}, 0
        for se in self.seasons:
            self.start[se["season_number"]] = n + 1
            n += se.get("episode_count") or 0
        self.total = n
        self._eps: dict[int, list] = {}

    def season_eps(self, sn: int) -> list:
        if sn not in self._eps:
            self._eps[sn] = tmdb_get(f"/tv/{self.id}/season/{sn}").get("episodes") or []
        return self._eps[sn]

    def episode(self, absolute: int) -> dict | None:
        for se in reversed(self.seasons):
            st = self.start[se["season_number"]]
            if absolute >= st:
                i = absolute - st
                eps = self.season_eps(se["season_number"])
                return eps[i] if i < len(eps) else None
        return None

    def absolute_on_day(self, day: int) -> int | None:
        """Absolute number of the episode that aired on (about) this day."""
        # seasons that had started by then (TMDB sometimes leaves a season's date empty)
        started = [x for x in self.seasons if (_day_of(x.get("air_date")) or -1) <= day + 2]
        best, best_d = None, 3
        for se in started[-3:]:  # the season it aired in, plus the ones before (merged cours)
            for i, e in enumerate(self.season_eps(se["season_number"])):
                d = abs((_day_of(e.get("air_date")) or -10 ** 9) - day)
                if d < best_d:
                    best, best_d = self.start[se["season_number"]] + i, d
        return best


def tmdb_link(show: dict, dates: dict, count: int) -> dict | None:
    """Find the TMDB series for this AniList entry and how its numbering lines up:
    TMDB absolute episode = AniList episode + delta. Matched by air date (checked on two
    episodes, so a different show that aired the same day doesn't fool it); without dates
    it's only accepted when the episode counts agree (long single-entry shows)."""
    known = sorted((int(k), v) for k, v in dates.items() if v and int(k) <= count and v < time.time() + 86400)
    names = {_title_key(n) for n in [show.get("title"), show.get("title_english")] + (show.get("alt_titles") or []) if n}
    cands, seen = [], set()
    for q in _tmdb_queries(show):
        for r in tmdb_get("/search/tv", {"query": q}).get("results") or []:
            if 16 in (r.get("genre_ids") or []) and r["id"] not in seen:
                seen.add(r["id"])
                exact = _title_key(r.get("name") or "") in names or _title_key(r.get("original_name") or "") in names
                cands.append((0 if exact else 1, len(cands), r))
        if len(cands) >= 6:
            break
    for _, _, tv in sorted(cands)[:4]:
        ser = _TmdbSeries(tv["id"])
        if known:
            a_ep, a_ts = known[-1]
            absn = ser.absolute_on_day(_jst_day(a_ts))
            if not absn:
                continue
            delta = absn - a_ep
            # confirm with an earlier episode
            other = [k for k in known if k[0] <= a_ep - 3] or known[:-1]
            if other:
                b_ep, b_ts = other[-1]
                e = ser.episode(b_ep + delta)
                if not e or abs((_day_of(e.get("air_date")) or -10 ** 9) - _jst_day(b_ts)) > 2:
                    continue
            log.info("TMDB match for %s: %s (tv %s), AniList ep %s = TMDB #%s",
                     show.get("title"), tv.get("name"), tv["id"], a_ep, absn)
            return {"tv": tv["id"], "delta": delta}
        if ser.total and abs(ser.total - count) <= max(3, count * 0.05):
            return {"tv": tv["id"], "delta": 0}
    return None


def tmdb_range_names(link: dict, lo: int, hi: int) -> dict:
    ser = _TmdbSeries(link["tv"])
    out = {}
    for n in range(lo, hi + 1):
        e = ser.episode(n + link["delta"])
        v = _tmdb_clean(e) if e else None
        if v:
            out[str(n)] = v
    return out


def _anilist_names_for(c: dict, count: int) -> dict:
    n = c.get("names") or {}
    if n:
        # streaming sites sometimes number a later season continuously (eps 25–48 for a
        # 24-episode entry); shift a block that exactly fills this entry back to 1..count
        nums = sorted(int(k) for k in n)
        if nums[0] > 1 and nums[-1] - nums[0] + 1 == count:
            n = {str(int(k) - nums[0] + 1): v for k, v in n.items()}
    return n


def aired_count(show: dict) -> int:
    """Episodes out so far, in the season's own numbering (what the episode list and AniList count)."""
    off = float(show.get("watch_offset") or 0)
    nxt, nxt_at = show.get("next_airing_ep"), show.get("next_airing_at")
    upcoming = bool(nxt and nxt_at and nxt_at > time.time())
    aired = max(int(float(show.get("last_episode") or 0) - off), int(float(show.get("last_aired_ep") or 0) - off), 0)
    if nxt:
        aired = max(aired, nxt - 1 if upcoming else nxt)
    total = show.get("total_episodes")
    if show.get("status") == "Finished Airing" and total:
        aired = total
    elif total:
        aired = min(aired, total)  # release numbering past the end = offset not set yet
    return aired


def episode_list(show: dict, lo: int | None = None, names: bool = False) -> dict:
    nxt, nxt_at = show.get("next_airing_ep"), show.get("next_airing_at")
    upcoming = bool(nxt and nxt_at and nxt_at > time.time())
    off = float(show.get("watch_offset") or 0)
    aired, total = aired_count(show), show.get("total_episodes")
    count = max(total or 0, aired + (1 if upcoming else 0), aired)
    if lo is None:  # default: the range holding the latest episode
        lo = ((max(aired, 1) - 1) // EP_RANGE) * EP_RANGE + 1 if count > EP_RANGE else 1
    lo = max(1, int(lo))
    hi = min(count, lo + EP_RANGE - 1) if count > EP_RANGE else count

    dates, ep_names, names_src = {}, {}, ""
    aid = show.get("anilist_id")
    if aid and hi >= lo:
        key = str(aid)
        with _ep_lock:
            c = _ep_cache_load().setdefault(key, {"dates": {}, "ranges": {}, "names": {}, "names_at": 0})
            rkey = f"{lo}-{hi}"
            fetched = c["ranges"].get(rkey, 0)
            # ranges that are fully in the past never change; others refresh every 12h
            stale = not fetched or (hi > aired - 1 and time.time() - fetched > 12 * 3600)
            want_names = names and time.time() - c.get("names_at", 0) > 86400
            changed = False
            if stale or want_names:
                try:
                    d, n = _fetch_episode_range(int(aid), lo, hi, want_names)
                    c["dates"].update(d)
                    c["ranges"][rkey] = time.time()
                    if n is not None:
                        c["names"], c["names_at"] = n, time.time()
                    changed = True
                except (urllib.error.URLError, OSError, ValueError) as e:
                    log.warning("Episode list for %s: %s", show.get("title"), e)
            dates = c["dates"]
            if names:
                al = {k: v for k, v in _anilist_names_for(c, count).items() if lo <= int(k) <= hi}
                ep_names, names_src = al, "AniList"
                # AniList only has names for some (mostly older) shows: fill this range from TMDB
                aired_here = max(0, min(hi, aired) - lo + 1)
                if tmdb_key() and len(al) < aired_here * 0.5:
                    tc = c.setdefault("tmdb", {"link": None, "link_at": 0, "ranges": {}})
                    try:
                        if tc.get("link_key") != tmdb_key()[-6:] or (not tc["link"] and time.time() - tc["link_at"] > 86400):
                            tc["link"], tc["link_at"], tc["ranges"] = tmdb_link(show, dates, count), time.time(), {}
                            tc["link_key"] = tmdb_key()[-6:]
                            changed = True
                        if tc["link"]:
                            r = tc["ranges"].get(rkey)
                            # names for new episodes show up on TMDB a few days after airing
                            if not r or (hi >= aired and time.time() - r["at"] > 86400):
                                r = tc["ranges"][rkey] = {"at": time.time(), "names": tmdb_range_names(tc["link"], lo, hi)}
                                changed = True
                            if len(r["names"]) > len(al):
                                ep_names, names_src = {**r["names"], **al}, "TMDB"
                    except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
                        log.warning("TMDB episode names for %s: %s", show.get("title"), e)
            if changed:
                _ep_cache_save()

    got = set()
    for h in show.get("history") or []:
        if h.get("tracked"):
            continue
        if h.get("pack"):
            if h.get("last"):
                got.update(range(int(h.get("first") or 1), int(h["last"]) + 1))
            continue
        try:
            got.add(int(round(float(h.get("ep")) - off)))
        except (TypeError, ValueError):
            pass
    local = set()
    for k in (LIBRARY["by_show"].get(show["id"]) or {}):
        try:
            local.add(int(round(float(k) - off)))
        except ValueError:
            pass
    eps = []
    for n in range(lo, hi + 1):
        nm = ep_names.get(str(n)) or ["", ""]
        eps.append({"n": n, "at": dates.get(str(n)), "aired": n <= aired or n in local,
                    "downloaded": n in got or n in local, "local": n in local,
                    "name": nm[0], "thumb": nm[1]})
    return {"count": count, "aired": aired, "total": total or None, "lo": lo, "hi": hi, "range": EP_RANGE, "offset": off,
            "next_ep": nxt if upcoming else None, "next_at": nxt_at if upcoming else None,
            "has_names": bool(ep_names), "names_source": names_src if ep_names else "",
            "tmdb_key": bool(tmdb_key()), "eps": eps}


# --- Recommendations --------------------------------------------------------------

_rec_cache: dict = {}
REC_FORMATS = ["TV", "TV_SHORT", "ONA"]


def prequel_episodes(anilist_id: int) -> int | None:
    """Episodes in all earlier seasons (following AniList PREQUEL links). None if unknown."""
    q = ("query($i:Int){Media(id:$i){format relations{edges{relationType "
         "node{id format episodes type}}}}}")
    total, cur, fmt, seen = 0, int(anilist_id), None, set()
    for _ in range(12):
        m = anilist_query(q, {"i": cur}).get("Media") or {}
        fmt = fmt or m.get("format")
        ok_formats = {"TV", "TV_SHORT"} | ({"ONA"} if fmt == "ONA" else set())
        pre = [e["node"] for e in ((m.get("relations") or {}).get("edges") or [])
               if e.get("relationType") == "PREQUEL" and (e.get("node") or {}).get("type") == "ANIME"
               and e["node"].get("format") in ok_formats and e["node"]["id"] not in seen]
        if not pre:
            return total
        node = pre[0]
        if not node.get("episodes"):
            return None
        total += node["episodes"]
        seen.add(node["id"])
        cur = node["id"]
    return total


SEASON_NODE = "id type format episodes status season seasonYear startDate{year month} title{romaji english}"


def anilist_seasons(anilist_id: int) -> list:
    """Every part of the same anime, in release order: the seasons (AniList PREQUEL links back from this entry,
    SEQUEL links forward), plus every movie and ONA linked to any of them (side stories included). OVAs,
    specials and music videos are left out."""
    q = "query($i:Int){Media(id:$i){" + SEASON_NODE + " relations{edges{relationType node{" + SEASON_NODE + "}}}}}"
    first = anilist_query(q, {"i": int(anilist_id)}).get("Media") or {}
    if not first:
        return []
    chain_ok = {"TV", "TV_SHORT", "ONA", "MOVIE"}
    rank = {"TV": 0, "TV_SHORT": 1, "ONA": 2, "MOVIE": 3}  # with several prequels, follow the TV one
    seen, extras = {first["id"]}, {}
    edges = lambda m: [e for e in ((m.get("relations") or {}).get("edges") or [])
                       if (e.get("node") or {}).get("type") == "ANIME"]

    base = norm((first.get("title") or {}).get("romaji") or "")[:8]

    def side(m: dict) -> None:  # movies / ONAs (and loosely linked parts) hanging off a season, not followed further
        for e in edges(m):
            n, rel = e["node"], e.get("relationType")
            if n["id"] in seen or n.get("format") not in ("MOVIE", "ONA", "TV", "TV_SHORT"):
                continue
            # "OTHER" is AniList's catch-all (Cyberpunk: Edgerunners 2 is linked to Edgerunners that way, but so
            # are crossovers): only when the title starts the same
            same = base and norm((n.get("title") or {}).get("romaji") or "").startswith(base)
            if (n.get("format") in ("MOVIE", "ONA") and rel in ("SIDE_STORY", "SPIN_OFF", "PREQUEL", "SEQUEL",
                                                                 "ALTERNATIVE", "SUMMARY")) or (rel == "OTHER" and same):
                extras.setdefault(n["id"], n)

    def walk(media: dict, rel: str) -> list:
        out, m = [], media
        for _ in range(20):
            nxt = sorted((e["node"] for e in edges(m) if e.get("relationType") == rel
                          and e["node"].get("format") in chain_ok and e["node"]["id"] not in seen),
                         key=lambda n: rank.get(n.get("format"), 9))
            if not nxt:
                break
            node = nxt[0]
            seen.add(node["id"])
            out.append(node)
            m = anilist_query(q, {"i": node["id"]}).get("Media") or {}
            side(m)
        return out

    side(first)
    chain = list(reversed(walk(first, "PREQUEL"))) + [first] + walk(first, "SEQUEL")
    for n in chain:
        extras.pop(n["id"], None)
    keep = lambda n: {"id": n["id"], "title": (n.get("title") or {}).get("romaji") or "",
                      "english": (n.get("title") or {}).get("english") or "", "format": n.get("format") or "",
                      "episodes": n.get("episodes"), "status": _AL_STATUS.get(n.get("status") or "", ""),
                      "season": (n.get("season") or "").lower(),
                      "year": n.get("seasonYear") or (n.get("startDate") or {}).get("year"),
                      "month": (n.get("startDate") or {}).get("month")}
    # release order; the season chain keeps its own order for anything without a date
    items = [(i, keep(n)) for i, n in enumerate(chain)] + [(len(chain) + i, keep(n)) for i, n in enumerate(extras.values())]
    items.sort(key=lambda t: ((t[1]["year"] or 9999), (t[1]["month"] or 13), t[0]))
    return [x for _, x in items]


def show_seasons(show: dict, force: bool = False) -> list:
    """The show's seasons, movies and ONAs (cached with the show: a week, or a day while it's still airing)."""
    c = show.get("seasons_cache") or {}
    if c.get("v") != 3:  # cached before movies / ONAs were included
        c = {}
    age = time.time() - (c.get("at") or 0)
    fresh = age < (86400 if show.get("status") != "Finished Airing" else 7 * 86400)
    if c.get("list") is not None and fresh and not force:
        return c["list"]
    if not show.get("anilist_id"):
        return []
    lst = anilist_seasons(int(show["anilist_id"]))
    with STORE.lock:
        show["seasons_cache"] = {"at": time.time(), "list": lst, "v": 3}
        STORE.save()
    return lst


def later_season_in_list(show: dict) -> bool:
    """True when a later season / sequel of this show is also in the list, so releases numbered past this
    season's episodes belong to that show, not this one."""
    al = int(show.get("anilist_id") or 0)
    if not al:
        return False
    try:
        lst = show_seasons(show)
    except Exception as e:
        log.debug("Seasons lookup for %s: %s", show.get("title"), e)
        return False
    ids = [int(n["id"]) for n in lst if n.get("format") in ("TV", "TV_SHORT", "ONA")]
    later = set(ids[ids.index(al) + 1:]) if al in ids else set()
    return any(int(s.get("anilist_id") or 0) in later for s in STORE.shows() if s is not show)


def keeps_its_season(show: dict) -> bool:
    """Shows that stay on their own season instead of following release numbering into the sequel: list-only
    shows (you added that season on purpose) and shows whose sequel is in the list too."""
    return show.get("download", True) is False or later_season_in_list(show)


def past_season(show: dict, ep) -> bool:
    """A release number past the end of this finished season (e.g. SubsPlease's MASHLE 13 = season 2 ep 1)."""
    total = int(show.get("total_episodes") or 0)
    return bool(total) and show.get("status") == "Finished Airing" and \
        float(ep) - float(show.get("watch_offset") or 0) > total


def follow_sequel(show: dict) -> bool:
    """The other direction: the show is linked to a part that has finished, but releases
    kept counting into the next part (Ace of Diamond act II S2: 13 eps, release ep 20 =
    Part 2 ep 7). Move the link forward along AniList SEQUEL entries and raise the offset.
    Not for shows that keep their own season (list-only, or the sequel is in the list too):
    those are put back to their last episode instead."""
    total = int(show.get("total_episodes") or 0)
    off = float(show.get("watch_offset") or 0)
    last = float(show.get("last_episode") or 0)
    if not show.get("anilist_id") or not total or last - off <= total:
        return False
    if show.get("status") == "Finished Airing" and keeps_its_season(show):
        with STORE.lock:
            show["last_episode"] = fmt_ep(off + total)
            if float(show.get("last_aired_ep") or 0) > off + total:
                show["last_aired_ep"] = fmt_ep(off + total)
            STORE.save()
        log.info("%s: kept on its own season (episodes past %s are the sequel's)", show.get("title"), total)
        return False
    if time.time() - (show.get("sequel_checked_at") or 0) < 6 * 3600:
        return False
    with STORE.lock:
        show["sequel_checked_at"] = time.time()
        STORE.save()
    q = ("query($i:Int){Media(id:$i){format episodes relations{edges{relationType "
         "node{id format episodes type}}}}}")
    cur, eps, skipped, fmt, seen = int(show["anilist_id"]), total, 0, None, {int(show["anilist_id"])}
    try:
        for _ in range(6):
            m = anilist_query(q, {"i": cur}).get("Media") or {}
            fmt = fmt or m.get("format")
            ok_formats = {"TV", "TV_SHORT"} | ({"ONA"} if fmt == "ONA" else set())
            nxt = [e["node"] for e in ((m.get("relations") or {}).get("edges") or [])
                   if e.get("relationType") == "SEQUEL" and (e.get("node") or {}).get("type") == "ANIME"
                   and e["node"].get("format") in ok_formats and e["node"]["id"] not in seen]
            if not nxt:
                break
            skipped += eps
            cur, eps = nxt[0]["id"], nxt[0].get("episodes")
            seen.add(cur)
            if not eps or last - off - skipped <= eps:
                break
        if not skipped:
            return False
        meta = anilist_meta(anilist_id=cur)
    except Exception as e:
        log.warning("Sequel lookup for %s: %s", show.get("title"), e)
        return False
    if not meta:
        return False
    old = show.get("title_english") or show.get("title")
    with STORE.lock:
        show.update(meta)
        show["watch_offset"] = fmt_ep(off + skipped)
        STORE.save()
    activity(f"{old}: episode {fmt_ep(last)} is past its {total} episodes — moved to "
             f"{show.get('title')} (release numbering continues, offset {fmt_ep(off + skipped)})",
             show_id=show.get("id"))
    threading.Thread(target=lambda: (ensure_poster(show), ensure_banner(show)), daemon=True).start()
    return True


def auto_watch_offset(show: dict) -> float | None:
    """Release groups like SubsPlease often number a show continuously across seasons
    (Apothecary Diaries ep 57 = season 3 ep 9). If what you've downloaded is past the
    earlier seasons' episodes, set the watch offset so links and the episode list line up."""
    if follow_sequel(show):
        return None
    if float(show.get("watch_offset") or 0) or not show.get("anilist_id"):
        return None
    try:
        before = prequel_episodes(show["anilist_id"])
    except (urllib.error.URLError, OSError, ValueError) as e:
        log.warning("Prequel lookup for %s: %s", show.get("title"), e)
        return None
    last = float(show.get("last_episode") or 0)
    if before and last > before:
        with STORE.lock:
            show["watch_offset"] = fmt_ep(before)
            STORE.save()
        activity(f"{show.get('title')}: release numbering continues from earlier seasons — "
                 f"set watch offset to {fmt_ep(before)}", show_id=show.get("id"))
        return before
    return None


def _franchise_stems(names) -> set[str]:
    """'Kusuriya no Hitorigoto 3rd Season' and 'Kusuriya no Hitorigoto' share the stem
    'kusuriya no hitorigoto' — used to hide other seasons of shows you already track."""
    out = set()
    for n in names:
        if not n:
            continue
        for part in {n, re.split(r"[:：]| - ", n)[0]}:
            k = re.sub(r"\b(season|part|cour) \d+\b", " ", _title_key(part))
            k = re.sub(r"\s+", " ", k).strip()
            if len(k) >= 6:
                out.add(k)
    return out


REC_MAX = 150  # how far down the ranking the pages go


def recommendations(seasons: list, genres: list[str], page: int = 1, per_page: int = 10) -> dict:
    """One page of the highest-rated shows you aren't tracking (ranked over every picked season)."""
    limit = REC_MAX
    tracked_al = {s.get("anilist_id") for s in STORE.shows() if s.get("anilist_id")}
    tracked_mal = {s.get("mal_id") for s in STORE.shows() if s.get("mal_id")}
    tracked_stems: dict[str, str] = {}  # stem -> "Season 1" style label of what you track
    for s in STORE.shows():
        names = [s.get("title"), s.get("title_english"), s.get("search_title")] + (s.get("alt_titles") or [])
        nums = [_season_num(_title_key(n)) for n in names if n]
        num = next((x for x in nums if x), None)
        if num is None and not any(re.search(r"(?i)season|\bpart\b|\bcour\b|\b(ii|iii|iv)\b|\d+(st|nd|rd|th)", n or "") for n in names):
            num = 1
        label = f"Season {num}" if num else (s.get("title_english") or s.get("title") or "")
        for k in _franchise_stems(names):
            tracked_stems.setdefault(k, label)
    genres = [g for g in genres if isinstance(g, str) and g.strip()][:10]
    q = ("query($s:MediaSeason,$y:Int,$g:[String],$f:[MediaFormat],$p:Int){Page(page:$p,perPage:50){"
         "pageInfo{hasNextPage} media(type:ANIME,season:$s,seasonYear:$y,genre_in:$g,format_in:$f,isAdult:false,"
         "sort:[SCORE_DESC,POPULARITY_DESC]){id idMal title{romaji english} coverImage{large} averageScore "
         "season seasonYear episodes format genres status}}}")
    found = {}
    for se in seasons[:12]:
        season, year = str(se.get("season") or "").upper(), int(se.get("year") or 0)
        if season not in ("WINTER", "SPRING", "SUMMER", "FALL") or not 1940 < year < 2100:
            continue
        ck = (season, year, tuple(sorted(genres)))
        hit = _rec_cache.get(ck)
        if hit and time.time() - hit[0] < 1800:
            media = hit[1]
        else:
            media = []
            for al_page in range(1, 4):  # (not "page": that's the page of results being asked for)
                d = (anilist_query(q, {"s": season, "y": year, "g": genres or None, "f": REC_FORMATS, "p": al_page})
                     .get("Page") or {})
                media += d.get("media") or []
                # genre_in is "any of" — keep only shows with all picked genres
                ok = [m for m in media if all(g in (m.get("genres") or []) for g in genres)]
                if len(ok) >= limit + len(tracked_al) or not (d.get("pageInfo") or {}).get("hasNextPage"):
                    break
            _rec_cache[ck] = (time.time(), media)
        for m in media:
            if not all(g in (m.get("genres") or []) for g in genres):
                continue
            if m["id"] in tracked_al or (m.get("idMal") and m["idMal"] in tracked_mal):
                continue
            t = m.get("title") or {}
            hit = _franchise_stems([t.get("romaji"), t.get("english")]) & tracked_stems.keys()
            m["_in_list"] = tracked_stems[sorted(hit)[0]] if hit else ""  # another season you track
            found[m["id"]] = m
    ranked = sorted(found.values(), key=lambda m: -(m.get("averageScore") or 0))[:limit]
    per_page = max(1, min(int(per_page or 10), 50))
    pages = max(1, -(-len(ranked) // per_page))
    page = max(1, min(int(page or 1), pages))
    out = []
    for m in ranked[(page - 1) * per_page: page * per_page]:
        t = m.get("title") or {}
        out.append({
            "anilist_id": m["id"], "mal_id": m.get("idMal"),
            "title": t.get("english") or t.get("romaji"), "romaji": t.get("romaji") or "",
            "cover": (m.get("coverImage") or {}).get("large"),
            "score": round(m["averageScore"] / 10, 2) if m.get("averageScore") else None,
            "season": (m.get("season") or "").lower(), "year": m.get("seasonYear"),
            "episodes": m.get("episodes"), "format": m.get("format"), "genres": m.get("genres") or [],
            "status": _AL_STATUS.get(m.get("status") or "", ""),
            "in_list": m.get("_in_list") or "",
        })
    return {"items": out, "page": page, "pages": pages, "total": len(ranked), "per_page": per_page}


def due_for_check(show: dict) -> bool:
    if not is_dormant(show):
        return True
    hours = STORE.settings.get("quiet_check_hours", 24) or 24
    return time.time() - (show.get("last_checked_at") or 0) >= hours * 3600 - 60


class Watcher(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="watcher")
        self.q: queue.Queue = queue.Queue()
        self.state = "idle"
        self.current = None
        self.last_run = None
        self.next_run = time.time() + 5
        self.notifier = None  # callable(title, msg)

    def request(self, what: str = "all") -> None:
        self.q.put(what)

    def run(self):
        while True:
            timeout = max(0.5, self.next_run - time.time())
            try:
                what = self.q.get(timeout=timeout)
            except queue.Empty:
                what = "all"
            try:
                if what == "all":
                    self.cycle()
                elif what.startswith("meta:"):
                    self.refresh_meta(what[5:])
                else:
                    show = STORE.get_show(what)
                    if show:
                        self.state = "checking"
                        self.check_show(show, forced=True)
            except Exception as e:
                activity(f"Watcher error: {e}", "error")
            finally:
                self.state, self.current = "idle", None
            if what == "all":
                self.last_run = time.time()
                self.next_run = self.last_run + max(5, STORE.settings.get("interval_minutes", 30)) * 60

    def refresh_meta(self, sid: str) -> None:
        show = STORE.get_show(sid)
        if not show or not (show.get("mal_id") or show.get("anilist_id")):
            return
        try:
            meta = (anilist_meta(anilist_id=show["anilist_id"]) if show.get("anilist_id")
                    else anilist_meta(mal_id=show["mal_id"]))
            if meta:
                apply_meta(show, meta)
        except Exception as e:
            log.warning(f"AniList refresh failed for {show.get('title')}: {e}")

    def cycle(self) -> None:
        self.state = "checking"
        shows = [s for s in STORE.shows() if not s.get("paused")]
        active = [s for s in shows if due_for_check(s)]
        activity(f"Checking {len(active)} show(s) for new episodes"
                 + (f" ({len(shows) - len(active)} quiet show(s) wait for their daily check)" if len(shows) > len(active) else ""))
        added = 0
        for show in active:
            # MAL data is cached; refresh only what can change (daily if airing, monthly if finished)
            if meta_due(show):
                self.refresh_meta(show["id"])
            elif (not show.get("mal_id") and not show.get("anilist_id") and show.get("needs_review")
                  and time.time() - (show.get("match_attempted_at") or 0) > 6 * 3600):
                _match_imported([show["id"]])  # imported show whose MAL match failed earlier
            ensure_poster(show)
            ensure_anilist(show)
            added += self.check_show(show)
            time.sleep(1)
        for show in shows:  # no network unless an episode is past the linked part's total
            follow_sequel(show)
        activity(f"Check complete — {added} new episode(s)" if added else "Check complete — nothing new")

    def check_show(self, show: dict, forced: bool = False) -> int:
        name = show.get("title") or show.get("search_title")
        self.current = name
        if forced:
            ensure_poster(show)  # newly added / relinked shows
            ensure_anilist(show)
        newest: dict = {}
        found, errors = find_releases(show, latest=newest)
        show["last_checked_at"] = time.time()
        if newest and not (past_season(show, newest["ep"]) and keeps_its_season(show)):
            show["last_aired_at"], show["last_aired_ep"] = newest["published"], fmt_ep(newest["ep"])
        if errors and not found:
            show["last_error"] = "; ".join(errors)
            activity(f"{name}: search failed — {show['last_error']}", "error", show["id"])
            STORE.save()
            return 0
        show["last_error"] = None
        if not found:
            if forced:
                activity(f"{name}: no new episodes after ep {fmt_ep(show.get('last_episode') or 0)}", show_id=show["id"])
            STORE.save()
            return 0
        if any(past_season(show, ep) for ep, _ in found) and keeps_its_season(show):
            found = [(ep, item) for ep, item in found if not past_season(show, ep)]  # the sequel's episodes
        added = 0
        for ep, item in found:
            try:
                how = hand_off(item, show)
            except Exception as e:
                activity(f"{name} ep {fmt_ep(ep)}: hand-off failed — {e}", "error", show["id"])
                break  # don't skip ahead past a failed episode
            added += 1
            with STORE.lock:
                show["last_episode"] = fmt_ep(max(ep, float(show.get("last_episode") or 0)))
                if how != "tracked":
                    show["last_download_at"] = time.time()
                show.setdefault("history", []).insert(0, history_entry(
                    fmt_ep(ep), item, **({"tracked": True} if how == "tracked" else {})))
                del show["history"][50:]
                STORE.save()
            epl = fmt_ep(ep) if not float(show.get("watch_offset") or 0) else \
                f"{watch_episode_number(show, ep)} (#{fmt_ep(ep)})"
            if how == "tracked":
                why = "downloads are off for this show" if show.get("download", True) is False else "track-only mode"
                activity(f"{name}: ep {epl} is out (not downloaded — {why})", show_id=show["id"])
            else:
                activity(f"{name}: ep {epl} sent to torrent app ({how})", show_id=show["id"])
            if self.notifier and STORE.settings.get("notifications", True):
                try:
                    self.notifier(APP_TITLE, f"{name} — episode {epl}"
                                  + (" is out · open Anime Watcher to watch" if how == "tracked" else ""))
                except Exception:
                    pass
            time.sleep(1.5)
        STORE.save()
        return added


WATCHER: Watcher


# --- Show management -----------------------------------------------------------

def new_show(meta: dict | None, *, search_title: str, group: str, last_episode: float, title: str = "",
             download: bool = True) -> dict:
    show = {
        "id": _new_id(), "mal_id": None, "mal_url": "", "title": title or search_title, "title_english": "",
        "alt_titles": [], "image": None, "score": None, "season": None, "year": None,
        "total_episodes": None, "status": "", "synopsis": "", "genres": [], "studios": [],
        "meta_updated_at": 0, "search_title": search_title, "group": group,
        "last_episode": fmt_ep(float(last_episode or 0)), "paused": False, "needs_review": False,
        "download": bool(download),
        "added_at": time.time(), "last_download_at": None, "last_checked_at": None, "last_error": None,
        "history": [],
    }
    if meta:
        show.update(meta)
    return show


def import_legacy_config(path: Path) -> int:
    """Import the old anime_watcher.py config.json (watchlist + preferences)."""
    cfg = json.loads(path.read_text(encoding="utf-8"))
    prefs = cfg.get("preferences") or {}
    with STORE.lock:
        st = STORE.settings
        for k in ("resolution", "skip_batches", "prefer_tokens", "avoid_tokens"):
            if k in prefs:
                st[k] = prefs[k]
        nyaa = cfg.get("nyaa") or {}
        if nyaa.get("base_url"):
            for s in STORE.data["sites"]:
                if s.get("type") == "nyaa" and norm(s["url"]) == norm(nyaa["base_url"]):
                    s["category"] = nyaa.get("category", s.get("category"))
                    s["filter"] = nyaa.get("filter", s.get("filter"))
        existing = {(norm(s["search_title"]), (s.get("group") or "").lower()) for s in STORE.shows()}
        new = []
        for w in cfg.get("watchlist") or []:
            key = (norm(w.get("title", "")), (w.get("release_group") or "").lower())
            if not w.get("title") or key in existing:
                continue
            existing.add(key)
            grp = w.get("release_group") or ""
            if grp and grp not in STORE.data["groups"]:
                STORE.data["groups"].append(grp)
            show = new_show(None, search_title=w["title"], group=grp, last_episode=w.get("last_episode") or 0)
            show["needs_review"] = True
            show["imported"] = True  # came from the old config, not "recently added" by hand
            STORE.shows().append(show)
            new.append(show)
        STORE.save()
    activity(f"Imported {len(new)} show(s) from {path.name}; matching them on AniList in the background")
    threading.Thread(target=_match_imported, args=([s["id"] for s in new],), daemon=True).start()
    return len(new)


def _match_imported(ids: list[str]) -> None:
    for sid in ids:
        show = STORE.get_show(sid)
        if not show:
            continue
        show["match_attempted_at"] = time.time()
        try:
            meta, conf = match_title(show["search_title"])
            if meta and conf < 0.5:
                log.info(f"No confident AniList match for {show['search_title']} (best {conf:.2f}) — left unmatched")
                meta = None
            if meta:
                with STORE.lock:
                    show.update(meta)
                    show["needs_review"] = conf < 0.9
                    STORE.save()
                auto_watch_offset(show)
                ensure_poster(show)
                ensure_banner(show)
        except Exception as e:
            log.warning(f"MAL match failed for {show['search_title']}: {e}")
    if len(ids) > 1:
        activity("Finished matching imported shows on AniList — check any marked 'verify'")


# --- Windows integration -------------------------------------------------------

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def launch_command(minimized: bool = True) -> str:
    if FROZEN:
        cmd = f'"{sys.executable}"'
    else:
        pyw = Path(sys.executable).with_name("pythonw.exe")
        cmd = f'"{pyw if pyw.exists() else sys.executable}" "{Path(__file__).resolve()}"'
    return cmd + (" --minimized" if minimized else "")


def set_autostart(enabled: bool) -> None:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, launch_command(True))
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass


def _cmd_exe(cmd: str) -> str:
    cmd = os.path.expandvars(cmd.strip())
    return cmd.split('"')[1] if cmd.startswith('"') else cmd.split(" ")[0]


def handler_path(kind: str) -> str:
    """Executable Windows uses by default for .torrent files / magnet links."""
    import winreg
    try:
        if kind == "magnet":
            for root, path in ((winreg.HKEY_CURRENT_USER, r"Software\Classes\magnet\shell\open\command"),
                               (winreg.HKEY_CLASSES_ROOT, r"magnet\shell\open\command")):
                try:
                    with winreg.OpenKey(root, path) as k:
                        return _cmd_exe(winreg.QueryValueEx(k, "")[0])
                except OSError:
                    continue
        else:
            progid = None
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                    r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.torrent\UserChoice") as k:
                    progid = winreg.QueryValueEx(k, "ProgId")[0]
            except OSError:
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, ".torrent") as k:
                    progid = winreg.QueryValueEx(k, "")[0]
            if progid:
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid + r"\shell\open\command") as k:
                    return _cmd_exe(winreg.QueryValueEx(k, "")[0])
    except OSError:
        pass
    return ""


def handler_for(kind: str) -> str:
    p = handler_path(kind)
    return Path(p).stem if p else ""


# --- Local library: episode files already on this PC ---------------------------------

VIDEO_EXTS = {".mkv", ".mp4", ".avi", ".m4v", ".webm", ".mov", ".ts", ".wmv"}
PARTIAL_EXTS = {".!qb", ".part", ".crdownload", ".!ut", ".bc!", ".tmp"}
LIB_MAX_FILES = 60000
# "[Group] Title - 07 (1080p) [hash].mkv" or "Title - 07v2 [1080p].mkv"
FILE_RE = re.compile(r"^\s*(?:\[([^\]]+)\]\s*)?(.+?)\s+-\s+(\d{1,4}(?:\.\d+)?)(?:v\d+)?\b")
# "Title S02E07 ..." / "Title.S02E07.1080p..."  (season numbering, not release numbering)
# also "[Group] Title - S01E01v2 [BD 1080p].mkv" (group tag, " - ", version suffix)
SXE_RE = re.compile(r"^\s*(?:\[[^\]]+\]\s*)?(.+?)[\s._-]+S(\d{1,2})E(\d{1,4})(?:v\d+)?(?![a-z0-9])", re.I)
# a bare episode number in a file inside a folder named after the show
LOOSE_EP_RE = re.compile(r"(?:\b(?:E|EP|Episode)\s*\.?\s*|\s-\s|^)(\d{1,4})(?:v\d+)?\b", re.I)

LIBRARY: dict = {"by_show": {}, "files": 0, "matched": 0, "scanned_at": 0, "scanning": False,
                 "unmatched": [], "errors": []}
_lib_lock = threading.Lock()


def _show_name_keys(show: dict) -> set[str]:
    names = [show.get("search_title"), show.get("title"), show.get("title_english")] + list(show.get("alt_titles") or [])
    return {norm(n) for n in names if n and len(norm(n)) >= 3}


def _iter_videos(root: Path):
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith((".", "$")) and d.lower() not in ("system volume information", "windows", "program files", "program files (x86)", "appdata")]
        for fn in filenames:
            ext = os.path.splitext(fn)[1].lower()
            if ext in VIDEO_EXTS:
                yield Path(dirpath) / fn
                count += 1
                if count >= LIB_MAX_FILES:
                    return


def scan_library() -> dict:
    """Walk the library folders and map files to (show, release episode)."""
    dirs = [d for d in (STORE.settings.get("library_dirs") or []) if d]
    if not _lib_lock.acquire(blocking=False):
        return LIBRARY
    try:
        LIBRARY["scanning"] = True
        shows = STORE.shows()
        keys = [(sh, _show_name_keys(sh)) for sh in shows]
        by_key: dict[str, list] = {}
        for sh, ks in keys:
            for k in ks:
                by_key.setdefault(k, []).append(sh)
        # (base name without season suffix, season) -> show: tells "Edgerunners S01E03" from "S02E03"
        by_season: dict[tuple[str, int], dict] = {}
        for sh in shows:
            bases, se = show_name_season(sh)
            for b in bases:
                by_season.setdefault((b, se), sh)

        def season_show(name: str, season: int | None):
            b, se_in_name = split_season(name)
            return by_season.get((b, season or se_in_name or 1))

        found: dict[str, dict] = {}
        files = matched = 0
        unmatched, errors = [], []

        def put(sh, rel_ep, path):
            d = found.setdefault(sh["id"], {})
            k = str(fmt_ep(rel_ep))
            # keep the newest copy if there are several (v2 releases, re-downloads)
            try:
                if k not in d or path.stat().st_mtime > Path(d[k]).stat().st_mtime:
                    d[k] = str(path)
            except OSError:
                d[k] = str(path)

        for root in dirs:
            rp = Path(root)
            if not rp.is_dir():
                errors.append(f"Folder not found: {root}")
                continue
            for f in _iter_videos(rp):
                files += 1
                stem = f.stem
                hit = None
                m = FILE_RE.match(stem)
                if m:
                    cands = by_key.get(norm(m.group(2))) or []
                    if cands:
                        hit = (cands[0], float(m.group(3)), False)
                if not hit:
                    m = SXE_RE.match(stem)
                    if m:
                        name = m.group(1).replace(".", " ").strip(" -")
                        sh = season_show(name, int(m.group(2)))
                        cands = [sh] if sh else by_key.get(norm(name)) or []
                        if cands:
                            hit = (cands[0], float(m.group(3)), True)
                if not hit:
                    # loose: a folder (or its parent) named after the show, a number in the file name
                    for parent in (f.parent, f.parent.parent):
                        pm = FILE_RE.match(parent.name)
                        pname = pm.group(2) if pm else re.sub(r"[\[\(].*?[\]\)]", "", parent.name)
                        cands = by_key.get(norm(pname)) or []
                        if not cands:
                            # "[Group] Show S01 v2 [BD 1080p]" pack folders
                            pname = re.sub(r"\s+v\d+\s*$", "", pname.strip(), flags=re.I)
                            sh = season_show(pname, None)
                            cands = [sh] if sh else []
                        if cands:
                            em = LOOSE_EP_RE.search(stem)
                            if em:
                                hit = (cands[0], float(em.group(1)), False)
                            break
                if not hit:
                    if len(unmatched) < 30:
                        unmatched.append(f.name)
                    continue
                sh, ep, season_numbered = hit
                rel = ep + float(sh.get("watch_offset") or 0) if season_numbered else ep
                put(sh, rel, f)
                matched += 1
        LIBRARY.update(by_show=found, files=files, matched=matched, scanned_at=time.time(),
                       unmatched=unmatched, errors=errors)
        if dirs:
            log.info("Library scan: %d video files, %d matched to %d shows", files, matched, len(found))
    except Exception as e:
        log.warning("Library scan failed: %s", e)
        LIBRARY["errors"] = [str(e)]
    finally:
        LIBRARY["scanning"] = False
        _lib_lock.release()
    return LIBRARY


def library_loop() -> None:
    while True:
        if STORE.settings.get("library_dirs"):
            scan_library()
        time.sleep(300)


def local_file(show: dict, rel_ep) -> str | None:
    try:
        k = str(fmt_ep(float(rel_ep)))
    except (TypeError, ValueError):
        return None
    p = (LIBRARY["by_show"].get(show["id"]) or {}).get(k)
    return p if p and os.path.isfile(p) else None


def library_status() -> dict:
    return {k: LIBRARY[k] for k in ("files", "matched", "scanned_at", "scanning", "unmatched", "errors")} | {
        "shows": len(LIBRARY["by_show"])}


# --- Local web server (UI + JSON API) -----------------------------------------

TOKEN = secrets.token_urlsafe(24)
UI_HOOKS: dict = {}  # filled by the GUI: show_window, pick_file


# --- Watched episodes and the AniList account ------------------------------------------
# Watched marks live on each show as "watched": [episode numbers], in the season's own numbering
# (the episode list's numbers, which are also AniList's). AniList keeps one number per show, your
# progress, so the app sends "watched up to N" (the last episode with every one before it watched),
# and Completed once every episode of a finished show is watched.

ANILIST_CLIENT_ID = "58453"  # the app's own AniList API client (public id, not a secret; anilist.co/settings/developer)
ANILIST_PIN_URL = "https://anilist.co/api/v2/oauth/pin"  # the redirect URL registered for that client
ANILIST_TOKEN_PATH = DATA_DIR / "anilist_token.bin"  # encrypted with Windows DPAPI (this user only)


def watched_set(show: dict) -> set:
    return {int(x) for x in show.get("watched") or [] if float(x).is_integer()}


def watched_upto(show: dict) -> int:
    w, n = watched_set(show), 0
    while n + 1 in w:
        n += 1
    return n


def watch_summary(show: dict) -> dict:
    w, aired, total = watched_set(show), aired_count(show), show.get("total_episodes") or 0
    upto = watched_upto(show)
    finished = show.get("status") == "Finished Airing"
    fully = bool(finished and aired and upto >= aired)
    caught = bool(not fully and aired and upto >= aired)
    return {"aired": aired, "total": total, "count": len([n for n in w if n <= max(aired, total)]),
            "upto": upto, "fully": fully, "caught": caught}


def set_watched(show: dict, eps, on: bool, sync: bool = True) -> int:
    """Mark episodes watched (on) or unwatched. Returns how many changed."""
    with STORE.lock:
        w = watched_set(show)
        before = len(w)
        w = (w | set(eps)) if on else (w - set(eps))
        show["watched"] = sorted(w)
        changed = abs(len(w) - before)
        if changed:
            STORE.save()
    if changed and sync:
        anilist_queue_push(show["id"])
    return changed


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    """Encrypt / decrypt with the Windows user's own key (CryptProtectData), so the AniList key in the data
    folder is useless if copied to another PC or user."""
    buf = ctypes.create_string_buffer(data, len(data))
    src, out = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _Blob()
    crypt = ctypes.windll.crypt32
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out)):  # 0x1 = no UI
        raise OSError("Windows couldn't " + ("protect" if protect else "read") + " the AniList key")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


_al_token = {"v": None, "loaded": False}
AL_STATE = {"connecting": False, "message": "", "sync_at": None, "sync_text": "", "error": ""}
_al_push: set = set()
_al_wake = threading.Event()


def anilist_token() -> str | None:
    if not _al_token["loaded"]:
        _al_token["loaded"] = True
        try:
            _al_token["v"] = _dpapi(ANILIST_TOKEN_PATH.read_bytes(), False).decode() or None
        except FileNotFoundError:
            pass
        except OSError as e:
            log.warning(f"AniList key unreadable: {e}")
    return _al_token["v"]


def anilist_save_token(tok: str | None) -> None:
    _al_token.update(v=tok, loaded=True)
    if tok:
        ANILIST_TOKEN_PATH.write_bytes(_dpapi(tok.encode(), True))
    else:
        ANILIST_TOKEN_PATH.unlink(missing_ok=True)


def anilist_client_id() -> str:
    return str(STORE.settings.get("anilist_client_id") or ANILIST_CLIENT_ID or "").strip()


class AniListAuthError(Exception):
    pass


def anilist_disconnect(why: str = "") -> None:
    anilist_save_token(None)
    with STORE.lock:
        STORE.data["anilist_user"] = None
        STORE.save()
    AL_STATE.update(sync_at=None, sync_text="", error=why)
    if why:
        activity(f"AniList: {why}", "warn")


def anilist_user_query(query: str, variables: dict | None = None) -> dict:
    """An AniList request made as the connected user."""
    global _al_last
    tok = anilist_token()
    if not tok:
        raise AniListAuthError("AniList isn't connected")
    for attempt in range(3):
        with _al_lock:
            wait = 0.8 - (time.time() - _al_last)
            if wait > 0:
                time.sleep(wait)
            _al_last = time.time()
        req = urllib.request.Request("https://graphql.anilist.co", data=json.dumps(
            {"query": query, "variables": variables or {}}).encode(), headers={
            "User-Agent": USER_AGENT, "Content-Type": "application/json", "Accept": "application/json",
            "Authorization": "Bearer " + tok})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                js = json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                body = json.loads(e.read() or b"{}")
            except ValueError:
                body = {}
            msg = "; ".join(x.get("message", "") for x in body.get("errors") or []) or f"HTTP {e.code}"
            if e.code == 401 or "invalid token" in msg.lower() or "unauthorized" in msg.lower():
                anilist_disconnect("the AniList sign-in has expired or was revoked. Connect again in Settings.")
                raise AniListAuthError("AniList sign-in expired")
            if e.code == 429 and attempt < 2:
                time.sleep(int(e.headers.get("Retry-After") or 30))
                continue
            raise ValueError(f"AniList: {msg}")
        if js.get("errors"):
            raise ValueError("AniList: " + "; ".join(x.get("message", "") for x in js["errors"]))
        return js.get("data") or {}
    raise ValueError("AniList is busy; try again in a minute")


def anilist_connected() -> bool:
    return bool(anilist_token() and STORE.data.get("anilist_user"))


def anilist_finish_connect(tok: str) -> dict:
    anilist_save_token(tok)
    try:
        v = anilist_user_query("query{Viewer{id name avatar{medium} siteUrl}}").get("Viewer") or {}
    except Exception:
        anilist_save_token(None)
        raise
    user = {"id": v.get("id"), "name": v.get("name"), "avatar": (v.get("avatar") or {}).get("medium"),
            "url": v.get("siteUrl")}
    with STORE.lock:
        STORE.data["anilist_user"] = user
        STORE.save()
    activity(f"Connected AniList account {user['name']}")
    return user


def anilist_push_show(show: dict) -> bool:
    """Send one show's progress (and Completed) to AniList."""
    if not show.get("anilist_id"):
        return False
    sm = watch_summary(show)
    p = sm["upto"]
    on_list = bool(show.get("al_progress") or show.get("al_status"))
    status = "COMPLETED" if sm["fully"] else "CURRENT" if p > 0 else "PLANNING" if on_list else None
    if status is None:
        return False  # nothing watched here and not on your AniList list: leave AniList alone
    if p == show.get("al_progress") and status == show.get("al_status"):
        return False
    q = ("mutation($m:Int,$p:Int" + (",$s:MediaListStatus" if status else "") + "){SaveMediaListEntry(mediaId:$m,progress:$p"
         + (",status:$s" if status else "") + "){progress status}}")
    v = {"m": int(show["anilist_id"]), "p": p}
    if status:
        v["s"] = status
    r = anilist_user_query(q, v).get("SaveMediaListEntry") or {}
    with STORE.lock:
        show["al_progress"], show["al_status"] = r.get("progress", p), r.get("status", status)
        STORE.save()
    log.info(f"AniList: {show.get('title')} progress {p}" + (f", {status}" if status else ""))
    return True


def anilist_pull() -> dict:
    """Bring AniList progress into the app (only ever adds watched marks) and send up anything that's ahead here."""
    user = STORE.data.get("anilist_user") or {}
    data = anilist_user_query("query($u:Int){MediaListCollection(userId:$u,type:ANIME){lists{entries{mediaId progress status}}}}",
                              {"u": user.get("id")})
    remote = {}
    for lst in (data.get("MediaListCollection") or {}).get("lists") or []:
        for e in lst.get("entries") or []:
            remote[e["mediaId"]] = (int(e.get("progress") or 0), e.get("status"))
    matched = updated = pushed = 0
    pull, push = STORE.settings.get("anilist_pull", True), STORE.settings.get("anilist_push", True)
    for show in list(STORE.shows()):
        aid = show.get("anilist_id")
        if not aid:
            continue
        p, st = remote.get(int(aid), (0, None))
        if int(aid) in remote:
            matched += 1
        with STORE.lock:
            show["al_progress"], show["al_status"] = (p, st) if int(aid) in remote else (0, None)
        target = p
        if st == "COMPLETED":
            target = max(p, show.get("total_episodes") or 0, aired_count(show))
        if pull and target > watched_upto(show):
            if set_watched(show, range(1, target + 1), True, sync=False):
                updated += 1
        if push and watched_upto(show) > p:
            try:
                pushed += anilist_push_show(show)
            except ValueError as e:
                log.warning(f"AniList push for {show.get('title')}: {e}")
    with STORE.lock:
        STORE.save()
    return {"matched": matched, "updated": updated, "pushed": pushed}


def anilist_sync(manual: bool = False) -> None:
    if not anilist_connected():
        return
    try:
        r = anilist_pull()
        bits = [f"{r['matched']} shows matched"]
        if r["updated"]:
            bits.append(f"{r['updated']} updated from AniList")
        if r["pushed"]:
            bits.append(f"{r['pushed']} sent to AniList")
        AL_STATE.update(sync_at=time.time(), sync_text=" · ".join(bits), error="")
        if manual or r["updated"] or r["pushed"]:
            activity("AniList sync: " + ", ".join(bits))
    except AniListAuthError:
        pass
    except (urllib.error.URLError, OSError, ValueError) as e:
        AL_STATE["error"] = str(e)
        log.warning(f"AniList sync: {e}")


def anilist_queue_push(show_id: str) -> None:
    if anilist_connected() and STORE.settings.get("anilist_push", True):
        _al_push.add(show_id)
        _al_wake.set()


def anilist_loop() -> None:
    """Pushes watched changes as they happen (a couple of seconds after the last click) and syncs every 30 min."""
    time.sleep(15)
    next_sync = 0.0
    while True:
        if time.time() >= next_sync:
            anilist_sync()
            next_sync = time.time() + 30 * 60
        _al_wake.wait(timeout=60)
        if _al_wake.is_set():
            time.sleep(2)  # let a run of clicks settle
            _al_wake.clear()
        while _al_push:
            show = STORE.get_show(_al_push.pop())
            if show and anilist_connected():
                try:
                    anilist_push_show(show)
                    AL_STATE.update(sync_at=time.time(), error="")
                except AniListAuthError:
                    _al_push.clear()
                except (urllib.error.URLError, OSError, ValueError) as e:
                    AL_STATE["error"] = str(e)
                    activity(f"Couldn't update {show.get('title')} on AniList: {e}", "warn", show_id=show["id"])


def anilist_status() -> dict:
    return {"client_id": bool(anilist_client_id()), "built_in": bool(ANILIST_CLIENT_ID),
            "connected": anilist_connected(), "user": STORE.data.get("anilist_user") if anilist_connected() else None,
            **AL_STATE}


def anilist_import_candidates() -> list:
    user = STORE.data.get("anilist_user") or {}
    data = anilist_user_query("""query($u:Int){MediaListCollection(userId:$u,type:ANIME){
        lists{entries{progress status media{id title{romaji english} coverImage{medium} episodes status format season seasonYear}}}}}""",
                              {"u": user.get("id")})
    have = {int(s["anilist_id"]) for s in STORE.shows() if s.get("anilist_id")}
    out = []
    for lst in (data.get("MediaListCollection") or {}).get("lists") or []:
        for e in lst.get("entries") or []:
            m = e.get("media") or {}
            if not m.get("id"):
                continue
            t = m.get("title") or {}
            out.append({"id": m["id"], "have": m["id"] in have, "title": t.get("english") or t.get("romaji") or "?", "romaji": t.get("romaji"),
                        "cover": (m.get("coverImage") or {}).get("medium"), "episodes": m.get("episodes"),
                        "media_status": m.get("status"), "format": m.get("format"),
                        "season": " ".join(str(x).title() for x in (m.get("season"), m.get("seasonYear")) if x),
                        "status": e.get("status"), "progress": e.get("progress") or 0})
    order = {"CURRENT": 0, "REPEATING": 1, "PAUSED": 2, "PLANNING": 3, "COMPLETED": 4, "DROPPED": 5}
    out.sort(key=lambda x: (order.get(x["status"], 9), x["title"].lower()))
    return out


def anilist_import(ids: list, download: bool = False) -> list:
    """Add shows from the AniList list, list only or with torrent downloads on. Episodes already out are counted
    as had either way, so only new episodes are ever downloaded."""
    entries = {e["id"]: e for e in anilist_import_candidates() if not e["have"]}
    added = []
    for i in ids:
        e = entries.get(int(i))
        if not e:
            continue
        meta = anilist_meta(anilist_id=int(i))
        if not meta:
            continue
        show = new_show(meta, search_title=meta.get("title", ""), group="", last_episode=0, download=bool(download))
        show["last_episode"] = fmt_ep(aired_count(show))
        show["watched"] = list(range(1, int(e["progress"]) + 1))
        show["al_progress"], show["al_status"] = int(e["progress"]), e["status"]
        with STORE.lock:
            STORE.shows().append(show)
            STORE.save()
        added.append(show["title"])
        threading.Thread(target=lambda sh=show: (ensure_poster(sh), ensure_banner(sh)), daemon=True).start()
    if added:
        activity(f"Added {len(added)} show{'' if len(added) == 1 else 's'} from your AniList list"
                 f" ({'downloading new episodes' if download else 'list only'}): " + ", ".join(added))
    return added


def public_state() -> dict:
    with STORE.lock:
        shows = [{k: v for k, v in s.items()} for s in STORE.shows()]
    for s in shows:
        s["dormant"] = is_dormant(s)
        pf = s.get("poster_file")
        # cached copy if we have it (works offline), else MAL's CDN
        s["poster"] = f"/poster/{pf}" if pf and s.get("poster_src") == s.get("image") else s.get("image")
        bf = s.get("banner_file")
        s["banner"] = f"/poster/{bf}" if bf and s.get("banner_src") == s.get("banner_url") else s.get("banner_url")
        s["can_watch"] = can_watch(s)
        loc = LIBRARY["by_show"].get(s["id"]) or {}
        s["local_eps"] = sorted(float(k) for k in loc)
        lf = {}
        for k, fp in loc.items():
            try:
                lf[k] = {"name": os.path.basename(fp), "at": os.path.getmtime(fp)}
            except OSError:
                pass
        s["local_files"] = lf
        s["w"] = watch_summary(s)
        for k in ("al_progress", "al_status", "seasons_cache"):  # (seasons come from /seasons when a show is opened)
            s.pop(k, None)
    w = WATCHER
    with _activity_lock:
        act = list(ACTIVITY)[-80:]
    return {
        "shows": shows, "settings": STORE.settings, "sites": STORE.data["sites"], "groups": STORE.data["groups"],
        "status": {"state": w.state, "current": w.current, "last_run": w.last_run, "next_run": w.next_run},
        "activity": act,
        "handlers": {"torrent": handler_for("torrent"), "magnet": handler_for("magnet")},
        "apps": detect_torrent_apps(),
        "library": library_status(),
        "anilist": {"connected": anilist_connected(), "push": STORE.settings.get("anilist_push", True)},
    }


class Api(BaseHTTPRequestHandler):
    server_version = "AnimeWatcher"

    def log_message(self, *a):  # silence default stderr logging
        pass

    # security: only our own page (token) and only via localhost host header
    def _authorized(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return False
        return secrets.compare_digest(self.headers.get("X-Token") or "", TOKEN)

    def _send(self, code: int, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", "/index.html"):
            host = (self.headers.get("Host") or "").split(":")[0]
            if host not in ("127.0.0.1", "localhost"):
                return self._send(403, {"error": "forbidden"})
            html = (RES_DIR / "ui.html").read_text(encoding="utf-8").replace("__TOKEN__", TOKEN)
            return self._send(200, html.encode(), "text/html; charset=utf-8")
        if path.startswith("/poster/"):  # <img> can't send the token header; images only
            host = (self.headers.get("Host") or "").split(":")[0]
            name = path[len("/poster/"):]
            f = POSTER_DIR / name
            if host not in ("127.0.0.1", "localhost") or not POSTER_NAME_RE.fullmatch(name) or not f.is_file():
                return self._send(404, {"error": "not found"})
            data = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", {"jpg": "image/jpeg", "webp": "image/webp", "png": "image/png"}[f.suffix[1:]])
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(data)
            return
        if not self._authorized():
            return self._send(403, {"error": "forbidden"})
        if path == "/api/state":
            return self._send(200, public_state())
        if path == "/api/focus":
            if "show_window" in UI_HOOKS:
                UI_HOOKS["show_window"]()
            return self._send(200, {"ok": True})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._authorized():
            return self._send(403, {"error": "forbidden"})
        path = urllib.parse.urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        try:
            return self._send(200, self.route(path, body))
        except ApiError as e:
            return self._send(400, {"error": str(e)})
        except Exception as e:
            log.exception("API error")
            return self._send(500, {"error": str(e)})

    def route(self, path: str, b: dict):
        m = re.fullmatch(r"/api/shows/([0-9a-f]+)/(\w+)", path)
        if m:
            show = STORE.get_show(m.group(1))
            if not show:
                raise ApiError("show not found")
            return self.show_action(show, m.group(2), b)

        if path == "/api/mal_lookup":
            try:
                return meta_from_link(b.get("mal_url", ""))
            except urllib.error.URLError as e:
                raise ApiError(f"AniList lookup failed: {e}")

        if path == "/api/preview":
            titles = [t for t in (b.get("titles") or []) if isinstance(t, str)]
            tmp = {"search_title": b.get("search_title", ""), "group": b.get("group", ""), "last_episode": 0,
                   "alt_titles": titles}
            found, errors = find_releases(tmp, min_episode=-1)
            out = []
            for ep, it in found[-30:]:
                key = secrets.token_urlsafe(8)  # so a result can be sent with /api/grab_ep
                SUGGEST_CACHE[key] = {**it, "_ep": ep}
                out.append({"ep": fmt_ep(ep), "title": it["title"], "site": it["site"], "key": key,
                            "page": bool(it.get("page"))})
            while len(SUGGEST_CACHE) > 600:
                SUGGEST_CACHE.pop(next(iter(SUGGEST_CACHE)))
            return {"releases": out, "errors": errors}

        if path == "/api/release_page":  # a torrent search result / season pack on the torrent site
            item = SUGGEST_CACHE.get(b.get("key") or "")
            if not item:
                raise ApiError("That search result has expired. Search for torrents again.")
            page = item.get("page") if re.match(r"https?://", item.get("page") or "", re.I) else ""
            os.startfile(page or release_search_url(item["title"], item.get("site")))
            return {"ok": True}

        if path == "/api/grab_ep":  # send one episode from torrent search results to the torrent app
            item = SUGGEST_CACHE.get(b.get("key") or "")
            if not item or "_ep" not in item:
                raise ApiError("That search result has expired. Search for torrents again.")
            show = STORE.get_show(str(b.get("show_id") or ""))
            if not show:
                raise ApiError("show not found")
            if not wants_download(show):
                raise ApiError("Turn on Download torrents for this show first")
            try:
                how = hand_off(item, show)
            except Exception as e:
                raise ApiError(f"Couldn't open the torrent: {e}")
            with STORE.lock:
                hist = show.setdefault("history", [])
                h = next((x for x in hist if x.get("title") == item["title"]), None)
                if h:  # was only found before (list only): now added
                    h.pop("tracked", None)
                    h.update({k: item.get(k) or h.get(k) or "" for k in ("magnet", "torrent_url", "page")})
                    h["added_at"] = time.time()
                else:
                    hist.insert(0, history_entry(fmt_ep(item["_ep"]), item))
                    del hist[50:]
                show["last_download_at"] = time.time()
                STORE.save()
            activity(f"{show.get('title')}: sent {item['title']} to torrent app ({how})", show_id=show["id"])
            return {"ok": True, "how": how, "history": show.get("history") or []}

        if path == "/api/suggest_groups":
            titles = [t.strip() for t in (b.get("titles") or []) if isinstance(t, str) and t.strip()]
            if not titles:
                raise ApiError("A search title is required")
            return suggest_releases(titles)

        if path == "/api/grab_pack":
            item = SUGGEST_CACHE.get(b.get("key") or "")
            if not item:
                raise ApiError("That search result has expired. Search for torrents again.")
            if STORE.settings.get("download_method", "torrent") == "none":
                raise ApiError("Downloads are turned off in Settings › Open torrents with")
            show = next((x for x in STORE.shows() if x["id"] == b.get("show_id")), None)
            try:
                how = hand_off(item)
            except Exception as e:
                raise ApiError(f"Couldn't open the torrent: {e}")
            if show:
                lo, hi = item.get("_range") or (1, show.get("total_episodes"))
                with STORE.lock:
                    show["last_download_at"] = time.time()
                    show.setdefault("history", []).insert(0, history_entry(
                        None, item, pack=True, season=item.get("_season") or 1, first=lo, last=hi))
                    del show["history"][50:]
                    # don't fetch those episodes again one by one
                    if hi:
                        off = float(show.get("watch_offset") or 0)
                        show["last_episode"] = fmt_ep(max(float(show.get("last_episode") or 0), hi + off))
                    STORE.save()
            activity(f"{show['title'] if show else 'Pack'}: sent {item['title']} to torrent app ({how})",
                     show_id=show["id"] if show else None)
            return {"ok": True, "how": how}

        if path == "/api/log_status":
            return {"path": str(LOG_PATH), **LOG_STATE, "disabled": log.disabled,
                    "handlers": [type(h).__name__ for h in log.handlers],
                    "manager_disable": logging.root.manager.disable, "level": log.level}

        if path == "/api/shows":
            meta = meta_from_link(b["mal_url"]) if (b.get("mal_url") or "").strip() else None
            if not meta and not b.get("search_title"):
                raise ApiError("An AniList / MyAnimeList link or a search title is required")
            if meta and any(s.get("anilist_id") == meta["anilist_id"] for s in STORE.shows()):
                raise ApiError("That anime is already in your list")
            show = new_show(meta, search_title=(b.get("search_title") or (meta or {}).get("title", "")).strip(),
                            group=(b.get("group") or "").strip(), last_episode=float(b.get("last_episode") or 0),
                            download=b.get("download", True) is not False)
            with STORE.lock:
                STORE.shows().append(show)
                STORE.save()
            activity(f"Added {show['title']}" + ("" if show["download"] else " (list only — no torrent downloads)"),
                     show_id=show["id"])
            if b.get("skip_aired"):
                with STORE.lock:
                    show["last_episode"] = fmt_ep(aired_count(show))
                    STORE.save()
            if show["last_episode"]:
                auto_watch_offset(show)
            WATCHER.request(show["id"])
            return show

        if path == "/api/recommend":
            try:
                return recommendations(b.get("seasons") or [], b.get("genres") or [], page=b.get("page") or 1)
            except urllib.error.URLError as e:
                raise ApiError(f"AniList lookup failed: {e}")

        if path == "/api/tmdb_test":
            key = str(b.get("key") or "").strip()
            if not key:
                raise ApiError("Paste a TMDB key first")
            try:
                tmdb_get("/configuration", key=key)
            except urllib.error.HTTPError as e:
                raise ApiError("TMDB rejected that key" if e.code in (401, 403) else f"TMDB error {e.code}")
            except urllib.error.URLError as e:
                raise ApiError(f"Couldn't reach TMDB: {e.reason}")
            return {"ok": True}

        if path == "/api/check_all":
            WATCHER.request("all")
            return {"ok": True}

        if path == "/api/watch":
            show = STORE.get_show(str(b.get("show_id") or ""))
            if not show:
                raise ApiError("show not found")
            ep = b.get("episode")
            try:
                url = watch_url(show, ep if ep not in (None, "") else None)
            except ValueError as e:
                raise ApiError(str(e))
            if STORE.settings.get("watch_open_in") == "browser" or "open_watch" not in UI_HOOKS:
                os.startfile(url)
            else:
                UI_HOOKS["open_watch"](show["id"], ep if ep not in (None, "") else None)
            return {"url": url}

        if path == "/api/stream_services":
            srcs = stream_sources()
            counts, eps = {}, set()
            for sh in STORE.shows():
                sl = sh.get("stream_links") or {}
                for site in set(sl.get("series") or {}) | set(sl.get("episodes") or {}):
                    counts[site] = counts.get(site, 0) + 1
                eps.update(k for k, v in (sl.get("episodes") or {}).items() if v)
            known = {x["site"] for x in srcs}
            extra = [{"site": k, "icon": "", "color": "#6f6458"} for k in counts if k not in known]
            return {"services": [{**x, "count": counts.get(x["site"], 0), "episodes": x["site"] in eps,
                                  "status": x["site"] in SERVICE_AUTH} for x in srcs + extra],
                    "pending": sum(1 for sh in STORE.shows() if sh.get("anilist_id") and not sh.get("stream_links"))}

        if path == "/api/stream_links":
            show = STORE.get_show(str(b.get("id") or ""))
            if not show:
                raise ApiError("show not found")
            try:
                return stream_links(show, force=bool(b.get("force")))
            except (urllib.error.URLError, OSError, ValueError) as e:
                raise ApiError(f"Couldn't reach AniList: {e}")

        if path == "/api/stream_open":
            show = STORE.get_show(str(b.get("id") or ""))
            site = str(b.get("site") or "")
            if not show or not site:
                raise ApiError("show not found")
            sl = show.get("stream_links") or {}
            ep = b.get("ep")
            url = None
            if ep is not None:
                url = ((sl.get("episodes") or {}).get(site) or {}).get(str(fmt_ep(float(ep))))
            url = url or (sl.get("series") or {}).get(site)
            if not url:
                raise ApiError(f"No {site} link for this show")
            if STORE.settings.get("watch_open_in") == "browser" or "open_watch" not in UI_HOOKS:
                os.startfile(url)
            else:
                # links use season numbering; the watch window counts like release names (offset added)
                rel = float(ep) + float(show.get("watch_offset") or 0) if ep is not None else None
                UI_HOOKS["open_watch"](show["id"], rel, direct=url, service=site)
            return {"url": url}

        if path in ("/api/stream_signin", "/api/stream_signout", "/api/stream_status"):
            site = str(b.get("site") or "")
            if "cookies" not in UI_HOOKS:
                raise ApiError("only available in the app window")
            if path == "/api/stream_status":
                seen = STORE.data.get("stream_signed") or {}
                return {k: (seen.get(k, False) if SERVICE_AUTH[k][2] is None else UI_HOOKS["cookies"]("status", k))
                        for k in (b.get("sites") or []) if k in SERVICE_AUTH}
            try:
                home = service_home(site)
            except ValueError as e:
                raise ApiError(str(e))
            if path == "/api/stream_signin":
                UI_HOOKS["open_watch"](None, None, direct=home, service=site)
                return {"ok": True}
            n = UI_HOOKS["cookies"]("signout", site)
            with STORE.lock:
                STORE.data.setdefault("stream_signed", {})[site] = False
                STORE.save()
            activity(f"Signed out of {site} in the watch window ({n} cookies removed)")
            return {"ok": True, "removed": n}

        if path.startswith("/api/anilist/"):
            op = path.rsplit("/", 1)[1]
            if op == "status":
                return anilist_status()
            if op == "connect":
                if "anilist_login" not in UI_HOOKS:
                    raise ApiError("Connecting AniList needs the app window")
                if b.get("client_id"):
                    with STORE.lock:
                        STORE.settings["anilist_client_id"] = str(b["client_id"]).strip()
                        STORE.save()
                cid = anilist_client_id()
                if not re.fullmatch(r"\d+", cid):
                    raise ApiError("Enter your AniList API client ID first (a number)")
                if AL_STATE["connecting"]:
                    return anilist_status()

                def go():
                    AL_STATE.update(connecting=True, error="", message="Waiting for AniList…")
                    try:
                        tok = UI_HOOKS["anilist_login"](cid)
                        if tok:
                            anilist_finish_connect(tok)
                            AL_STATE["message"] = ""
                            anilist_sync(manual=True)
                        else:
                            AL_STATE["message"] = "Connecting was cancelled"
                    except Exception as e:
                        AL_STATE.update(error=f"Couldn't connect: {e}", message="")
                        log.warning(f"AniList connect: {e}")
                    finally:
                        AL_STATE["connecting"] = False
                threading.Thread(target=go, daemon=True).start()
                return anilist_status()
            if op == "disconnect":
                anilist_disconnect()
                activity("Disconnected AniList. Watched marks stay on this PC.")
                return anilist_status()
            if op == "sync":
                anilist_sync(manual=True)
                return anilist_status()
            if op == "list":
                try:
                    return {"entries": anilist_import_candidates()}
                except AniListAuthError as e:
                    raise ApiError(str(e))
            if op == "import":
                added = anilist_import(b.get("ids") or [], download=b.get("download") is True)
                return {"added": added}
            raise ApiError("unknown AniList action")

        if path == "/api/settings":
            with STORE.lock:
                if "settings" in b:
                    st = STORE.settings
                    for k, v in b["settings"].items():
                        if k in DEFAULT_SETTINGS:
                            if k == "library_dirs" and v != st.get(k):
                                threading.Thread(target=scan_library, daemon=True).start()
                            st[k] = v
                    try:
                        set_autostart(bool(st.get("start_with_windows")))
                    except OSError as e:
                        activity(f"Couldn't update start-with-Windows: {e}", "warn")
                if "sites" in b:
                    sites = []
                    for s in b["sites"]:
                        if not (s.get("url") or "").strip():
                            continue
                        sites.append({"id": s.get("id") or _new_id(), "name": s.get("name") or s["url"],
                                      "type": s.get("type") if s.get("type") in ("nyaa", "rss") else "nyaa",
                                      "url": s["url"].strip(), "category": s.get("category", "1_2"),
                                      "filter": s.get("filter", "0"), "enabled": bool(s.get("enabled", True))})
                    STORE.data["sites"] = sites
                if "groups" in b:
                    STORE.data["groups"] = [g.strip() for g in b["groups"] if g and g.strip()]
                STORE.save()
            WATCHER.next_run = min(WATCHER.next_run,
                                   (WATCHER.last_run or time.time()) + STORE.settings["interval_minutes"] * 60)
            return {"ok": True}

        if path == "/api/import":
            p = b.get("path")
            if not p and "pick_file" in UI_HOOKS:
                p = UI_HOOKS["pick_file"]()
            if not p:
                return {"imported": 0}
            return {"imported": import_legacy_config(Path(p))}

        if path == "/api/pick_folder":
            p = UI_HOOKS["pick_folder"]() if "pick_folder" in UI_HOOKS else None
            if p:
                with STORE.lock:
                    dirs = list(STORE.settings.get("library_dirs") or [])
                    if p not in dirs:
                        dirs.append(p)
                    STORE.settings["library_dirs"] = dirs
                    STORE.save()
                threading.Thread(target=scan_library, daemon=True).start()
            return {"path": p or None, "library_dirs": STORE.settings.get("library_dirs") or []}

        if path == "/api/library/rescan":
            scan_library()
            return library_status()

        if path in ("/api/play", "/api/reveal"):
            show = STORE.get_show(b.get("id") or "")
            f = local_file(show, b.get("ep")) if show else None
            if not f:
                raise ApiError("That episode isn't in your library folders (moved or deleted?)")
            if path == "/api/play":
                os.startfile(f)
                activity(f"Playing {Path(f).name}", show_id=show["id"])
            else:
                import subprocess
                subprocess.Popen(["explorer", "/select,", f])
            return {"ok": True}

        if path == "/api/pick_app":
            p = UI_HOOKS["pick_exe"]() if "pick_exe" in UI_HOOKS else None
            if p:
                with STORE.lock:
                    STORE.settings["open_with"] = p
                    STORE.save()
                _apps_cache["at"] = 0
            return {"path": p or None}

        if path == "/api/open":
            target = b.get("target")
            if target == "torrents":
                os.startfile(str(TORRENT_DIR))
            elif target == "log":
                os.startfile(str(LOG_PATH))
            elif target == "data":
                os.startfile(str(DATA_DIR))
            elif target == "tmdb_api":
                os.startfile("https://www.themoviedb.org/settings/api")
            elif isinstance(target, str) and re.fullmatch(
                    r"https://(?:(?:myanimelist\.net|anilist\.co)/anime|anilist\.co/studio)/\d+[^\s\"']*", target):
                os.startfile(target)
            else:
                raise ApiError("not allowed")
            return {"ok": True}

        raise ApiError("unknown endpoint")

    def show_action(self, show: dict, action: str, b: dict):
        if action == "update":
            with STORE.lock:
                if "download" in b:
                    show["download"] = bool(b["download"])
                for k in ("search_title", "group", "paused"):
                    if k in b:
                        show[k] = b[k].strip() if isinstance(b[k], str) else b[k]
                if "last_episode" in b:
                    show["last_episode"] = fmt_ep(float(b["last_episode"] or 0))
                if "watch_offset" in b:
                    show["watch_offset"] = fmt_ep(float(b["watch_offset"] or 0))
                if "needs_review" in b:
                    show["needs_review"] = bool(b["needs_review"])
                STORE.save()
            return show
        if action == "relink":
            meta = meta_from_link(b.get("mal_url", ""))
            with STORE.lock:
                show.update(meta)
                show["needs_review"] = False
                if b.get("reset_offset"):
                    show["watch_offset"] = 0
                STORE.save()
            auto_watch_offset(show)
            threading.Thread(target=lambda: (ensure_poster(show), ensure_banner(show)), daemon=True).start()
            return show
        if action in ("open_torrent", "release_page"):
            title = str(b.get("title") or "")
            h = next((x for x in show.get("history") or [] if x.get("title") == title), None)
            if not h:
                raise ApiError("That release isn't in this show's list any more")
            if action == "release_page":  # the release on the torrent site, in the browser
                page = h.get("page") if re.match(r"https?://", h.get("page") or "", re.I) else ""
                os.startfile(page or release_search_url(title, h.get("site")))
                return {"ok": True}
            if h.get("tracked"):
                raise ApiError("This release hasn't been added to your torrent app")
            try:
                how = reopen_in_client(h)
            except ApiError:
                raise
            except Exception as e:
                raise ApiError(f"Couldn't open the torrent: {e}")
            with STORE.lock:
                STORE.save()
            return {"ok": True, "how": how}
        if action == "seasons":
            try:
                lst = show_seasons(show)
            except (urllib.error.URLError, OSError, ValueError) as e:
                raise ApiError(f"Couldn't load the seasons from AniList: {e}")
            by_al = {int(s["anilist_id"]): s for s in STORE.shows() if s.get("anilist_id")}
            out = []
            for n in lst:
                mine = by_al.get(int(n["id"]))
                out.append({**n, "current": int(n["id"]) == int(show.get("anilist_id") or 0),
                            "show_id": mine["id"] if mine else None, "w": watch_summary(mine) if mine else None})
            return {"seasons": out if len(out) > 1 else []}
        if action == "add_torrent":  # send a release that was only found (list only at the time) to the torrent app
            if not wants_download(show):
                raise ApiError("Turn on Download torrents for this show first")
            title = str(b.get("title") or "")
            h = next((x for x in show.get("history") or [] if x.get("tracked") and x.get("title") == title), None)
            if not h:
                raise ApiError("That release isn't in this show's list any more")
            item = release_links(h)
            try:
                how = hand_off(item, show)
            except Exception as e:
                raise ApiError(f"Couldn't open the torrent: {e}")
            with STORE.lock:
                h.pop("tracked", None)
                h["added_at"] = time.time()
                show["last_download_at"] = time.time()
                STORE.save()
            activity(f"{show.get('title')}: sent {title} to torrent app ({how})", show_id=show["id"])
            return {"ok": True, "how": how, "history": show.get("history") or []}
        if action == "watched":
            on = b.get("on", True) is not False
            if b.get("all"):
                sm = watch_summary(show)
                eps = range(1, max(sm["aired"], 1) + 1) if on else watched_set(show)
            elif b.get("upto"):
                eps = range(1, int(b["upto"]) + 1)
            else:
                eps = [int(x) for x in b.get("eps") or []]
            n = set_watched(show, eps, on)
            return {"changed": n, "watched": show.get("watched", []), "w": watch_summary(show)}
        if action == "episodes":
            lo = b.get("lo")
            return episode_list(show, int(lo) if lo not in (None, "") else None, bool(b.get("names")))
        if action == "refresh":
            WATCHER.request("meta:" + show["id"])
            return {"ok": True}
        if action == "check":
            WATCHER.request(show["id"])
            return {"ok": True}
        if action == "delete":
            with STORE.lock:
                STORE.data["shows"] = [s for s in STORE.shows() if s["id"] != show["id"]]
                STORE.save()
            if show.get("poster_file"):
                (POSTER_DIR / show["poster_file"]).unlink(missing_ok=True)
            activity(f"Removed {show.get('title')}")
            return {"ok": True}
        raise ApiError("unknown action")


class ApiError(Exception):
    pass


# --- App window + tray --------------------------------------------------------

# --- Watch window: player toolbar, shortcuts, ad blocking --------------------------

# Well-known ad / pop-under / tracker networks. Extended at runtime by a public
# ad-server list (refreshed weekly into DATA_DIR/adblock_hosts.txt).
BUILTIN_AD_HOSTS = {
    "doubleclick.net", "googlesyndication.com", "googleadservices.com", "google-analytics.com",
    "googletagmanager.com", "googletagservices.com", "adservice.google.com", "adnxs.com",
    "adsrvr.org", "amazon-adsystem.com", "criteo.com", "criteo.net", "taboola.com", "outbrain.com",
    "mgid.com", "revcontent.com", "propellerads.com", "propellerclick.com", "popads.net", "popcash.net",
    "adsterra.com", "adsterratools.com", "exoclick.com", "exosrv.com", "juicyads.com", "trafficjunky.net",
    "hilltopads.net", "hilltopads.com", "onclickads.net", "onclicka.com", "clickadu.com", "monetag.com",
    "adcash.com", "galaksion.com", "richpush.co", "pushground.com", "a-ads.com", "adskeeper.co.uk",
    "adskeeper.com", "admaven.com", "ad-maven.com", "bidgear.com", "yllix.com", "popmyads.com",
    "clickaine.com", "dolohen.com", "acint.net", "pubmatic.com", "rubiconproject.com", "openx.net",
    "casalemedia.com", "smartadserver.com", "zedo.com", "adform.net", "media.net", "yieldmo.com",
    "scorecardresearch.com", "quantserve.com", "hotjar.com", "mixpanel.com", "clarity.ms",
}
AD_HOSTS: set = set(BUILTIN_AD_HOSTS)
ADLIST_PATH = DATA_DIR / "adblock_hosts.txt"
ADLIST_URL = ("https://pgl.yoyo.org/adservers/serverlist.php"
              "?hostformat=nohtml&showintro=0&mimetype=plaintext")


def _parse_hosts(text: str) -> set:
    out = set()
    for line in text.splitlines():
        line = line.strip().lower()
        if line and not line.startswith("#") and "." in line and " " not in line:
            out.add(line)
    return out


def load_blocklist() -> None:
    try:
        if ADLIST_PATH.exists():
            AD_HOSTS.update(_parse_hosts(ADLIST_PATH.read_text(encoding="utf-8", errors="ignore")))
    except OSError:
        pass
    fresh = ADLIST_PATH.exists() and time.time() - ADLIST_PATH.stat().st_mtime < 7 * 86400

    def refresh():
        try:
            hosts = _parse_hosts(http_get(ADLIST_URL, timeout=30).decode("utf-8", "ignore"))
            if len(hosts) > 500:  # sanity check before trusting it
                ADLIST_PATH.write_text("\n".join(sorted(hosts)), encoding="utf-8")
                AD_HOSTS.update(hosts)
                log.info(f"Ad-block list updated ({len(hosts)} hosts)")
        except Exception as e:
            log.warning(f"Ad-block list update failed: {e}")

    if not fresh:
        threading.Thread(target=refresh, daemon=True).start()


def is_ad_host(host: str) -> bool:
    parts = (host or "").lower().rstrip(".").split(".")
    return any(".".join(parts[i:]) in AD_HOSTS for i in range(len(parts) - 1))


def base_domain(host: str) -> str:
    parts = (host or "").lower().split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def same_site(host: str, allowed: str) -> bool:
    host = (host or "").lower()
    return not allowed or host == allowed or host.endswith("." + allowed)


class WatchSession:
    def __init__(self, show_id: str | None, ep, direct: str | None = None, service: str | None = None):
        self.show_id, self.ep = show_id, ep
        self.direct, self.service = direct, service  # an official service's page instead of the watch link
        self.window = None
        self.allowed = ""
        self.fullscreen = False
        self.fs_lock = threading.RLock()
        self.on_top = False
        self.reset()

    def reset(self):
        self.blocked = {"requests": 0, "popups": 0, "redirects": 0}
        self.foreign = None  # name of an anime not in the list that the site's own links moved to

    def show(self) -> dict:
        return (STORE.get_show(self.show_id) if self.show_id else None) or {}

    def blocking(self) -> bool:
        """Ad blocking applies to watch links only: official services need their own scripts and sign-in pages."""
        return bool(STORE.settings.get("adblock", True)) and not self.direct

    def url(self) -> str:
        if self.direct:
            self.allowed = ""
            return self.direct
        u = watch_url(self.show(), self.ep)
        self.allowed = base_domain(urllib.parse.urlparse(u).hostname or "")
        return u

    def title(self) -> str:
        if self.direct and not self.show_id:
            return f"{self.service} — sign in"
        if self.foreign is not None:
            return f"{self.foreign} (not in your list)"
        name = self.show().get("title_english") or self.show().get("title") or "Anime"
        if self.service:
            name = f"{name} on {self.service}"
        return f"{name} — Episode {watch_episode_number(self.show(), self.ep)}" if self.ep is not None else name

    def episode_from_url(self, u: str):
        """The site's own links change the URL; read the show and episode back out of it.

        Returns None for pages that aren't an episode page, else (show_id, ep) for a show in the list (ep in
        release numbering), or ("", name) for an anime that isn't in the list. The show is matched on the
        template's {anilist_id} / {mal_id}, or its {slug} when it has neither, so moving to another season or
        another anime on the site doesn't get counted as an episode of the show the window was opened for."""
        tpl = (STORE.settings.get("watch_episode_template") or "").strip()
        if self.direct or "{episode}" not in tpl:
            return None
        strip = lambda x: re.sub(r"^https?://(www\.)?", "", x, flags=re.I)
        tpl, u = strip(tpl), strip(u or "")
        pat, named = "", set()
        for part in re.split(r"(\{\w+\})", tpl):
            key = part[1:-1] if re.fullmatch(r"\{\w+\}", part) else None
            if key is None:
                pat += re.escape(part)
            elif key in named:  # same placeholder twice: only the first one is captured
                pat += r"[^?#]*?"
            elif key == "episode":
                pat += r"(?P<episode>\d+(?:\.\d+)?)"
            elif key in ("anilist_id", "mal_id"):
                pat += rf"(?P<{key}>\d+)"
            elif key == "slug":
                pat += r"(?P<slug>[^?#/]*?)"
            else:
                pat += r"[^?#]*?"
            if key:
                named.add(key)
        m = re.match(pat + r"(?:[/?#].*)?$", u, re.I)
        if not m:
            return None
        got = m.groupdict()
        cur = self.show()

        def same(sh: dict) -> bool:
            for key in ("anilist_id", "mal_id"):
                if got.get(key):
                    return str(sh.get(key) or "") == got[key]
            if got.get("slug"):
                return slugify(sh.get("title_english") or sh.get("title")) == got["slug"].lower()
            return sh is cur  # nothing in the link names the show: assume it's the same one
        owner = cur if cur and same(cur) else next((sh for sh in STORE.shows() if same(sh)), None)
        if owner is None:
            name = (got.get("slug") or "").replace("-", " ").strip().title() or "Another anime"
            return "", name
        return owner["id"], fmt_ep(float(got["episode"]) + float(owner.get("watch_offset") or 0))

    def latest(self) -> float:
        s = self.show()
        return max(float(s.get("last_episode") or 0), float(s.get("last_aired_ep") or 0))


WATCH_SESSIONS: dict = {}  # id(window) -> WatchSession

# Runs as every page in the watch window starts. When the toolbar restarts a Netflix episode (after a quality
# change) it leaves a note in sessionStorage; this covers Netflix's logo and blank screen with a quiet black panel
# until the video is playing again at the right spot, then fades out.
RESTART_COVER_JS = r"""(() => { try {
  const r = JSON.parse(sessionStorage.getItem('aw_restart') || 'null');
  if (!r || Date.now() - r.at > 30000) return;
  sessionStorage.removeItem('aw_restart');
  const c = document.createElement('div');
  c.style.cssText = 'position:fixed;inset:0;z-index:2147483647;background:#000;color:#cfc8bf;display:flex;align-items:center;'
    + 'justify-content:center;font:15px "Segoe UI",system-ui,sans-serif;letter-spacing:.01em;transition:opacity .45s ease';
  c.setAttribute('role', 'status'); c.textContent = r.msg || 'Restarting…';
  const put = () => { if (!c.isConnected) (document.documentElement || document.body).appendChild(c); };
  if (document.documentElement) put(); else document.addEventListener('readystatechange', put, { once: true });
  const t0 = Date.now();
  const iv = setInterval(() => {
    put();  // the site may rebuild the page while it starts
    const v = document.querySelector('video');
    if ((v && !v.paused && v.currentTime > (r.t || 0) + 0.5) || Date.now() - t0 > 25000) {
      clearInterval(iv); c.style.opacity = '0'; setTimeout(() => c.remove(), 500);
    }
  }, 150);
} catch (e) {} })();"""


class WatchApi:
    """Exposed to the watch page as window.pywebview.api — only fixed, harmless actions.

    The page is a third-party site, and pywebview's bridge would otherwise resolve any dotted name against this
    object (e.g. "_s.__dict__" or "step.__func__.__globals__"), so install_watch_hooks only lets through calls
    whose name is exactly one of EXPOSED."""

    EXPOSED = frozenset({"state", "step", "toggle_fullscreen", "set_fullscreen", "toggle_pin", "open_in_browser",
                         "gallery", "player_keys", "report_account", "netflix_data_usage", "go", "set_adblock"})

    def __init__(self, sess: WatchSession):
        self._s = sess

    def state(self):
        s, sh = self._s, self._s.show()
        if not getattr(s, "toolbar_seen", False):
            s.toolbar_seen = True
            log.info("Watch window toolbar connected")
        nxt = sh.get("next_airing_at")
        return {
            "title": (f"{s.foreign} · not in your list" if s.foreign is not None
                      else sh.get("title_english") or sh.get("title") or ""),
            # shown as this season's number (release ep 57 with offset 48 -> 9)
            "ep": watch_episode_number(sh, s.ep) if s.ep is not None else None,
            "latest": s.latest(), "blocked": s.blocked,
            "adblock": bool(STORE.settings.get("adblock", True)),
            "pinned": s.on_top, "fullscreen": s.fullscreen,
            "next_ep": sh.get("next_airing_ep"), "next_at": nxt,
            "service": s.service or "",
        }

    def step(self, delta):
        s = self._s
        if s.direct:
            return {"ok": False, "msg": f"Use {s.service}'s own next / previous buttons"}
        if s.foreign is not None:
            return {"ok": False, "msg": "This anime isn't in your list — use the site's own episode buttons"}
        if s.ep is None:
            return {"ok": False, "msg": "Pick an episode first"}
        new = float(s.ep) + int(delta)
        if new <= float(s.show().get("watch_offset") or 0) or new < 1:
            return {"ok": False, "msg": "This is the first episode" + (" of this season" if s.show().get("watch_offset") else "")}
        if new > s.latest():
            sh = s.show()
            msg = f"Episode {watch_episode_number(sh, new)} isn't out yet"
            if sh.get("next_airing_ep") and sh.get("next_airing_at"):
                when = time.strftime("%a %b %d", time.localtime(sh["next_airing_at"]))
                msg += f" — episode {sh['next_airing_ep']} airs {when}"
            return {"ok": False, "msg": msg}
        s.ep = fmt_ep(new)
        s.window.set_title(s.title())
        s.window.load_url(s.url())
        return {"ok": True}

    def toggle_fullscreen(self):
        with self._s.fs_lock:
            self._s.fullscreen = not self._s.fullscreen
            self._s.window.toggle_fullscreen()
            return self._s.fullscreen

    def set_fullscreen(self, on):
        with self._s.fs_lock:
            if bool(on) != self._s.fullscreen:
                self._s.fullscreen = bool(on)
                self._s.window.toggle_fullscreen()
            return self._s.fullscreen

    def toggle_pin(self):
        self._s.on_top = not self._s.on_top
        self._s.window.on_top = self._s.on_top
        return self._s.on_top

    def open_in_browser(self):
        u = self._s.url()
        if not re.match(r"https?://", u, re.I):  # only ever a web page, never a local file or other protocol
            return False
        os.startfile(u)
        return True

    def gallery(self):
        if "show_window" in UI_HOOKS:
            UI_HOOKS["show_window"]()
        return True

    def player_keys(self, letter):
        """Press Ctrl+Alt+Shift+D for Netflix's stream stats. Page scripts can't fake it (Netflix ignores made-up
        key events), so it's sent through WebView2's DevTools input, which reaches this window only. (The old
        Ctrl+Alt+Shift+S bitrate menu no longer does anything as of Nov 2026.)"""
        letter = str(letter or "").upper()
        if letter != "D" or self._s.service != "Netflix" or "devtools" not in UI_HOOKS:
            return False
        win, dev = self._s.window, UI_HOOKS["devtools"]
        mods = 1 | 2 | 8  # alt, ctrl, shift
        for t in ("rawKeyDown", "keyUp"):
            dev(win, "Input.dispatchKeyEvent", {"type": t, "modifiers": mods, "key": letter, "code": "Key" + letter,
                                                 "windowsVirtualKeyCode": ord(letter), "nativeVirtualKeyCode": ord(letter)})
        return True

    def report_account(self, signed):
        """The watch page saw whether Netflix shows a signed-in member (read inside the browser, nothing sent out)."""
        site = self._s.service
        if site not in SERVICE_AUTH or SERVICE_AUTH[site][2] is not None:
            return False
        with STORE.lock:
            seen = STORE.data.setdefault("stream_signed", {})
            if seen.get(site) != bool(signed):
                seen[site] = bool(signed)
                STORE.save()
                log.info(f"{site}: {'signed in' if signed else 'signed out'} in the watch window")
        return True

    def netflix_data_usage(self, guid, want=None):
        """Read (and with want, change) the watching profile's "data usage per screen" on Netflix's own settings
        page, in a hidden window of the same browser profile."""
        if self._s.service != "Netflix" or "netflix_pref" not in UI_HOOKS:
            return {"error": "Not available here"}
        try:
            return UI_HOOKS["netflix_pref"](str(guid or ""), want)
        except Exception as e:
            log.warning(f"Netflix data usage: {e}")
            return {"error": str(e) or "Couldn't reach Netflix's settings"}

    def go(self, url):
        """Navigate within the service's own site (e.g. Netflix's playback settings)."""
        u = str(url or "")
        if self._s.service == "Netflix" and re.match(r"https://www\.netflix\.com/", u):
            self._s.window.load_url(u)
            return True
        return False

    def set_adblock(self, on):
        with STORE.lock:
            STORE.settings["adblock"] = bool(on)
            STORE.save()
        self._s.reset()
        self._s.window.load_url(self._s.url())
        return bool(on)


PYWEBVIEW_INTERNAL = frozenset({"pywebviewMoveWindow", "pywebviewEventHandler", "pywebviewAsyncCallback",
                                "pywebviewStateUpdate", "pywebviewStateDelete"})


def install_watch_hooks() -> None:
    """Patch pywebview's WebView2 handlers so watch windows block ads, pop-ups and redirects."""
    try:
        from webview.platforms import edgechromium as ec
    except Exception as e:
        log.warning(f"Ad blocking unavailable: {e}")
        return
    orig_bridge = ec.js_bridge_call

    def bridge(window, func_name, param, value_id):
        # pywebview resolves the name with getattr on each dotted part, private ones included: allow only the
        # watch toolbar's own methods, called by their plain name.
        # (pywebview's own messages are handled before the getattr lookup and never reach the js_api object)
        if func_name in PYWEBVIEW_INTERNAL:
            return orig_bridge(window, func_name, param, value_id)
        api = getattr(window, "_js_api", None)
        allowed = getattr(type(api), "EXPOSED", frozenset()) | set(getattr(window, "_functions", {}) or {})
        if not isinstance(func_name, str) or func_name not in allowed or not isinstance(param, list):
            log.warning(f"Blocked a call from a page to {str(func_name)[:80]!r}")
            return None
        return orig_bridge(window, func_name, param, value_id)

    ec.js_bridge_call = bridge
    orig_req = ec.EdgeChrome.on_web_resource_request
    orig_new = ec.EdgeChrome.on_new_window_request
    orig_nav = ec.EdgeChrome.on_navigation_start

    def sess_of(self):
        return WATCH_SESSIONS.get(id(getattr(self, "pywebview_window", None)))

    def on_req(self, sender, args):
        sess = sess_of(self)
        if sess and sess.blocking():
            try:
                host = urllib.parse.urlparse(str(args.Request.Uri)).hostname or ""
                if is_ad_host(host):
                    args.Response = sender.Environment.CreateWebResourceResponse(None, 403, "Blocked", "")
                    sess.blocked["requests"] += 1
                    if sess.blocked["requests"] == 1:
                        log.info(f"Watch window ad-block active (first block: {host})")
                    return
            except Exception as e:
                log.debug(f"ad-block request hook: {e}")
        return orig_req(self, sender, args)

    def on_new(self, sender, args):
        sess = sess_of(self)
        if not sess or sess.direct:
            return orig_new(self, sender, args)  # official services: sign-in pop-ups must work
        args.Handled = True  # never open pop-up windows from the watch page
        if STORE.settings.get("adblock", True):
            sess.blocked["popups"] += 1
        else:
            target = str(args.Uri)
            if target.startswith(("http://", "https://")):
                os.startfile(target)

    def on_nav(self, sender, args):
        sess = sess_of(self)
        if sess and sess.blocking():
            try:
                host = urllib.parse.urlparse(str(args.Uri)).hostname or ""
                if host and not same_site(host, sess.allowed):
                    args.Cancel = True
                    sess.blocked["redirects"] += 1
                    return
            except Exception as e:
                log.debug(f"ad-block navigation hook: {e}")
        return orig_nav(self, sender, args)

    # The player's own fullscreen button only fills the WebView; the window frame stays.
    # Follow WebView2's "element went fullscreen" signal and make the window fullscreen too.
    orig_ready = ec.EdgeChrome.on_webview_ready

    def on_ready(self, sender, args):
        orig_ready(self, sender, args)
        edge = self

        def on_fs_change(core, _):
            sess = sess_of(edge)
            if not sess:
                return
            try:
                on = bool(core.ContainsFullScreenElement)
            except Exception:
                return
            # toggle_fullscreen marshals onto the UI thread; don't block this UI-thread callback
            threading.Thread(target=WatchApi(sess).set_fullscreen, args=(on,), daemon=True).start()

        try:
            sender.CoreWebView2.ContainsFullScreenElementChanged += on_fs_change
        except Exception as e:
            log.warning(f"Video fullscreen hook unavailable: {e}")

    ec.EdgeChrome.on_web_resource_request = on_req
    ec.EdgeChrome.on_new_window_request = on_new
    ec.EdgeChrome.on_navigation_start = on_nav
    ec.EdgeChrome.on_webview_ready = on_ready

    orig_src = ec.EdgeChrome.on_source_changed

    def on_src(self, sender, args):
        orig_src(self, sender, args)
        sess = sess_of(self)
        if not sess:
            return
        try:
            found = sess.episode_from_url(str(sender.Source))
        except Exception as e:
            log.debug(f"watch url parse: {e}")
            return
        if found is None:
            return
        show_id, ep = found
        if not show_id:  # an anime that isn't in the list: no numbers rather than the wrong show's
            if sess.foreign == ep:
                return
            sess.foreign, sess.ep = ep, None
        elif show_id == sess.show_id and sess.foreign is None and str(ep) == str(sess.ep):
            return
        else:
            if show_id != sess.show_id:
                log.info("Watch window moved to another show in the list")
            sess.show_id, sess.ep, sess.foreign = show_id, ep, None
        # the toolbar picks this up on its next poll
        threading.Thread(target=lambda: sess.window.set_title(sess.title()), daemon=True).start()

    ec.EdgeChrome.on_source_changed = on_src


def hang_watchdog() -> None:
    """If an app window stops responding (Windows' "Not responding"), write what every thread is doing to the
    log once, so a hang can be traced afterwards. Checks with a harmless WM_NULL message every few seconds."""
    import traceback
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    pid = os.getpid()
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def our_windows() -> list:
        found = []

        def cb(hwnd, _):
            p = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
            if p.value == pid and user32.IsWindowVisible(hwnd):
                found.append(hwnd)
            return True
        user32.EnumWindows(enum_proc(cb), 0)
        return found

    def title(hwnd) -> str:
        buf = ctypes.create_unicode_buffer(200)
        user32.InternalGetWindowText(hwnd, buf, 200)  # GetWindowText would wait on the hung window itself
        return buf.value

    reported, since = False, None
    while True:
        time.sleep(4)
        try:
            hung = []
            for hwnd in our_windows():
                res = wintypes.DWORD()
                ok = user32.SendMessageTimeoutW(hwnd, 0, 0, 0, 0x0002 | 0x0001, 3000, ctypes.byref(res))  # WM_NULL
                if not ok:
                    hung.append(title(hwnd) or hex(hwnd))
            if not hung:
                if reported:
                    log.warning("App windows are responding again")
                reported, since = False, None
                continue
            since = since or time.time()
            if reported or time.time() - since < 6:
                continue
            reported = True
            names = {t.ident: t.name for t in threading.enumerate()}
            dump = []
            for ident, frame in sys._current_frames().items():
                dump.append(f"--- thread {names.get(ident, ident)} ---\n" + "".join(traceback.format_stack(frame)[-14:]))
            log.error(f"App window not responding ({', '.join(hung)}). What each thread is doing:\n" + "\n".join(dump))
        except Exception as e:
            log.debug(f"hang watchdog: {e}")


def overlay_js() -> str:
    return (RES_DIR / "watch_overlay.js").read_text(encoding="utf-8")


# --- App window + tray (icon) ---

def make_icon_image(size: int = 64):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, size - 3, size - 3), radius=size // 5, fill=(176, 74, 46, 255))
    # stylised play triangle
    s = size
    d.polygon([(s * 0.36, s * 0.26), (s * 0.36, s * 0.74), (s * 0.76, s * 0.5)], fill=(255, 255, 255, 255))
    return img


def _dir_size(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def already_running() -> bool:
    """Single instance: if another copy is running, ask it to show its window."""
    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\AnimeWatcherSingleInstance")
    if ctypes.windll.kernel32.GetLastError() != 183:  # ERROR_ALREADY_EXISTS
        return False
    try:
        info = json.loads(INSTANCE_PATH.read_text())
        req = urllib.request.Request(f"http://127.0.0.1:{info['port']}/api/focus",
                                     headers={"X-Token": info["token"]})
        urllib.request.urlopen(req, timeout=5).read()
    except Exception:
        pass
    return True


def main() -> int:
    global STORE, WATCHER
    if "--server-only" not in sys.argv and already_running():
        return 0

    STORE = Store(DATA_PATH)
    if STORE.first_run:
        legacy = EXE_DIR / "config.json"
        if legacy.exists():
            try:
                import_legacy_config(legacy)
            except Exception as e:
                activity(f"Couldn't import {legacy}: {e}", "error")

    WATCHER = Watcher()
    WATCHER.start()
    threading.Thread(target=library_loop, daemon=True).start()
    threading.Thread(target=stream_links_loop, daemon=True).start()
    threading.Thread(target=anilist_loop, daemon=True).start()
    threading.Thread(target=anilist_backfill, name="anilist-backfill", daemon=True).start()
    unmatched = [x["id"] for x in STORE.shows() if not x.get("anilist_id") and x.get("needs_review")]
    if unmatched:
        threading.Thread(target=_match_imported, args=(unmatched,), daemon=True).start()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Api)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    INSTANCE_PATH.write_text(json.dumps({"port": port, "token": TOKEN}))
    url = f"http://127.0.0.1:{port}/"
    activity(f"{APP_TITLE} started" + (" (dry run)" if DRY_RUN else ""))

    if "--server-only" in sys.argv:  # dev/testing: no window or tray
        print(url, flush=True)
        threading.Event().wait()

    import webview
    import pystray

    load_blocklist()
    install_watch_hooks()

    start_hidden = "--minimized" in sys.argv or STORE.settings.get("start_minimized")
    window = webview.create_window(APP_TITLE, url, width=1440, height=900, min_size=(820, 560),
                                   background_color="#f4ede3", hidden=bool(start_hidden), maximized=True)
    quitting = {"v": False}

    def show_window():
        window.show()
        window.maximize()  # opens filling the screen (restore() would bring back the 1440x900 size, which overhangs smaller screens)

    def pick_file():
        r = window.create_file_dialog(webview.OPEN_DIALOG, allow_multiple=False,
                                      file_types=("JSON config (*.json)", "All files (*.*)"))
        return r[0] if r else None

    def pick_exe():
        r = window.create_file_dialog(webview.OPEN_DIALOG, allow_multiple=False,
                                      file_types=("Programs (*.exe)",))
        return r[0] if r else None

    def pick_folder():
        r = window.create_file_dialog(webview.FileDialog.FOLDER)
        return (r[0] if isinstance(r, (list, tuple)) else r) if r else None

    def clear_web_cache(reason: str):
        """Empty the embedded browser's disk cache (streaming sites fill it with video). Cookies, sign-ins
        and site settings are kept. All windows share one WebView2 profile, so the main window can do it."""
        try:
            from System import Action, Enum
            from Microsoft.Web.WebView2.Core import CoreWebView2BrowsingDataKinds as Kinds
            before = _dir_size(DATA_DIR / "webview")
            kinds = Enum.ToObject(Kinds, int(Kinds.DiskCache) | int(Kinds.CacheStorage))
            form = window.native
            form.Invoke(Action(lambda: form.browser.webview.CoreWebView2.Profile.ClearBrowsingDataAsync(kinds)))
            def report():
                time.sleep(5)
                freed = before - _dir_size(DATA_DIR / "webview")
                if freed > 1_000_000:
                    log.info(f"Cleared browser cache ({reason}): freed {freed / 1e6:.0f} MB")
            threading.Thread(target=report, daemon=True).start()
        except Exception as e:
            log.warning(f"Couldn't clear browser cache: {e}")

    def setup_watch_window(win, sess):
        """Toolbar, restart cover and close handling for a watch window (first one, or a swapped-in one)."""
        def inject(*_):
            try:
                win.evaluate_js(overlay_js())
            except Exception as e:
                log.debug(f"overlay inject failed: {e}")
            if not getattr(win, "_aw_cover", False):
                # the toolbar arrives only after a page has loaded; this small script runs as each page starts,
                # so a restart the toolbar asked for (Netflix quality change) is covered from the first moment
                win._aw_cover = True
                try:
                    from System import Action
                    form = win.native
                    form.Invoke(Action(lambda: form.browser.webview.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(RESTART_COVER_JS)))
                except Exception as e:
                    log.debug(f"restart cover script failed: {e}")

        win.events.loaded += inject

        def on_watch_closed(*_):
            if WATCH_SESSIONS.get(id(win)) is sess and sess.window is win:
                WATCH_SESSIONS.pop(id(win), None)
            if not getattr(win, "_aw_swapped_out", False):  # replaced by a newer window: the session goes on
                clear_web_cache("watch window closed")
        win.events.closed += on_watch_closed

    def open_watch(show_id, ep, direct=None, service=None):
        """Open (or reuse) the watch window for a show / episode, or for an official service's page."""
        sess = next(iter(WATCH_SESSIONS.values()), None)
        if sess and sess.window:
            sess.show_id, sess.ep = show_id, (fmt_ep(float(ep)) if ep is not None else None)
            sess.direct, sess.service = direct, service
            sess.reset()
            sess.window.set_title(sess.title())
            sess.window.load_url(sess.url())
            sess.window.show()
            sess.window.restore()
            return
        sess = WatchSession(show_id, fmt_ep(float(ep)) if ep is not None else None, direct, service)
        url = sess.url()
        win = webview.create_window(sess.title(), url, js_api=WatchApi(sess), width=1280, height=780,
                                    min_size=(640, 400), background_color="#000000")
        sess.window = win
        WATCH_SESSIONS[id(win)] = sess
        setup_watch_window(win, sess)

    def offscreen_xy():
        """Just past the right edge of all monitors (not -32000, which Windows uses for minimised windows)."""
        m = ctypes.windll.user32.GetSystemMetrics
        return m(76) + m(78) + 200, m(77)  # SM_XVIRTUALSCREEN + SM_CXVIRTUALSCREEN, SM_YVIRTUALSCREEN

    def cookies(op, site):
        """Sign-in state of a streaming service in the shared WebView2 profile: "status" -> True/False/None,
        "signout" -> number of cookies removed. Runs the WebView2 calls on the UI thread."""
        from System import Action
        try:
            urls = service_cookie_urls(site)
        except ValueError:
            return None if op == "status" else 0
        form = window.native
        box = {}

        # WebView2 objects (cookies included) may only be touched on the UI thread: reading a cookie's
        # name from this thread blocks forever. So: start on the UI thread, wait here, read and delete there.
        def start():
            cm = form.browser.webview.CoreWebView2.CookieManager
            box["cm"] = cm
            box["tasks"] = [cm.GetCookiesAsync(u) for u in urls]

        def collect():
            uniq = {}
            for t in box["tasks"]:
                if t.IsCompleted and not t.IsFaulted:
                    for c in t.Result:
                        uniq[(str(c.Name), str(c.Domain), str(c.Path))] = c
            box["found"] = uniq
            if op == "signout":
                for c in uniq.values():
                    box["cm"].DeleteCookie(c)
        try:
            form.Invoke(Action(start))
            end = time.time() + 5
            while not all(t.IsCompleted for t in box["tasks"]) and time.time() < end:
                time.sleep(0.05)
            form.Invoke(Action(collect))
        except Exception as e:
            log.warning(f"Cookie check for {site} failed: {e}")
            return None if op == "status" else 0
        keys = box.get("found") or {}
        if op == "status":
            name = SERVICE_AUTH[site][2] if site in SERVICE_AUTH else None
            return any(k[0] == name for k in keys) if name else None
        if op == "names":
            return sorted(f"{n}@{d}" for n, d, _ in keys)
        return len(keys)

    # Netflix's "data usage per screen" options, by the value its playback settings page gives each radio button
    DATA_USAGE = {"Auto": "DEFAULT", "Low": "ECONOMY_STREAMS", "Medium": "NO_HD_STREAMS", "High": "HD_STREAMS"}
    nf_lock = threading.Lock()
    NF_READ_JS = r"""(() => { const r = document.querySelector('input[name=stream-quality]:checked');
        const any = document.querySelectorAll('input[name=stream-quality]').length;
        return JSON.stringify({value: r ? r.value : null, ready: any >= 4, login: /\/login(\/|$)/.test(location.pathname)}) })()"""
    # centre of an element, scrolled into view (viewport coordinates)
    NF_RECT_JS = r"""(() => { const el = %s; if (!el) return 'null'; el.scrollIntoView({block: 'center'});
        const r = el.getBoundingClientRect(); return JSON.stringify({x: r.left + r.width / 2, y: r.top + r.height / 2}) })()"""
    NF_SAVE_EL = r"""[...document.querySelectorAll('button')].find(b => /^\s*save( settings)?\s*$/i.test(b.innerText || '') && !b.disabled)"""

    def devtools(win, method, params):
        """Call a WebView2 DevTools Protocol method on a window (on its UI thread) and wait for it."""
        from System import Action
        form, box = win.native, {}
        form.Invoke(Action(lambda: box.update(t=form.browser.webview.CoreWebView2.CallDevToolsProtocolMethodAsync(
            method, json.dumps(params)))))
        end = time.time() + 5
        while not box["t"].IsCompleted and time.time() < end:
            time.sleep(0.03)

    def real_click(win, el_js):
        """Netflix ignores clicks made by page scripts, so press the mouse for real: DevTools input events are
        trusted, and they go to this window only (nothing else on screen is touched)."""
        pos = json.loads(win.evaluate_js(NF_RECT_JS % el_js) or "null")
        if not pos:
            return False
        time.sleep(0.3)
        x, y = pos["x"], pos["y"]
        devtools(win, "Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        devtools(win, "Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
        devtools(win, "Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})
        return True

    def netflix_pref(guid, want=None):
        """Netflix forbids showing its pages in a frame, so its playback settings page is opened in a hidden window
        (same WebView2 profile, so the same sign-in): read the checked option, click another and Save, read it back."""
        if not re.fullmatch(r"[A-Z0-9]{10,40}", guid):
            raise ValueError("Netflix hasn't said which profile is watching yet")
        if want is not None and want not in DATA_USAGE:
            raise ValueError("unknown option")
        url = f"https://www.netflix.com/settings/playback/{guid}"
        names = {v: k for k, v in DATA_USAGE.items()}

        def read(w, timeout=25):
            end = time.time() + timeout
            while time.time() < end:
                try:
                    r = json.loads(w.evaluate_js(NF_READ_JS) or "{}")
                except Exception:
                    r = {}
                if r.get("login"):
                    raise ValueError("Netflix asked to sign in again")
                if r.get("ready"):
                    return names.get(r.get("value"))
                time.sleep(0.5)
            raise TimeoutError("Couldn't read Netflix's playback settings")

        def hidden_page(fn, clicks=False):
            # reading works in a hidden window; clicking needs a laid-out page, so that window is shown far
            # off-screen and without taking focus for the few seconds it's open
            ox, oy = offscreen_xy()
            opts = dict(x=ox, y=oy, focus=False) if clicks else dict(hidden=True)
            w = webview.create_window("Netflix playback settings", url, width=1000, height=900, **opts)
            try:
                return fn(w)
            finally:
                try:
                    w.destroy()
                except Exception:
                    pass

        def change(w):
            cur = read(w)
            if want is None or want == cur:
                return cur
            if not real_click(w, f"document.querySelector('input[name=stream-quality][value={DATA_USAGE[want]}]')"):
                raise ValueError("Couldn't find that option on Netflix's page")
            time.sleep(2.5)  # the page saves the option itself; a Save button, if there is one, doesn't hurt
            real_click(w, NF_SAVE_EL)
            time.sleep(1.5)
            return None

        with nf_lock:
            cur = hidden_page(read) if want is None else hidden_page(change, clicks=True)
            if cur is not None:
                return {"value": cur}
            now = hidden_page(read)  # read it back from a fresh copy of the page
            if now == want:
                log.info(f"Netflix data usage per screen set to {want}")
            return {"value": now, "ok": now == want}

    def anilist_login(client_id):
        """AniList's own sign-in and approval page in a small window. AniList then shows its 'pin' page with the
        key in the address (#access_token=...); the key is read from there and the window closes."""
        url = ("https://anilist.co/api/v2/oauth/authorize?client_id=" + urllib.parse.quote(client_id)
               + "&response_type=token")
        w = webview.create_window("Connect AniList", url, width=560, height=820, min_size=(420, 600))
        closed = {"v": False}
        w.events.closed += lambda *_: closed.update(v=True)
        end = time.time() + 900
        try:
            while time.time() < end and not closed["v"]:
                time.sleep(0.6)
                try:
                    href = w.get_current_url() or ""
                    if "access_token=" not in href:
                        href = w.evaluate_js("location.href") or ""
                except Exception:
                    continue
                m = re.search(r"[#&?]access_token=([^&]+)", href)
                if m:
                    return urllib.parse.unquote(m.group(1))
            return None
        finally:
            if not closed["v"]:
                try:
                    w.destroy()
                except Exception:
                    pass

    UI_HOOKS.update(show_window=show_window, pick_file=pick_file, pick_exe=pick_exe, pick_folder=pick_folder,
                    open_watch=open_watch, cookies=cookies, netflix_pref=netflix_pref, devtools=devtools,
                    anilist_login=anilist_login)

    def on_closing():
        if not quitting["v"] and STORE.settings.get("close_to_tray", True):
            window.hide()
            return False
        return True

    window.events.closing += on_closing
    # also on startup, in case the app was quit (or crashed) while the watch window was open
    window.events.loaded += lambda *_: None if quitting.get("cleared") else (
        quitting.update(cleared=True), clear_web_cache("startup"))

    def do_quit(icon=None, item=None):
        quitting["v"] = True
        tray.stop()
        for w in list(webview.windows):
            if w is not window:
                w.destroy()
        window.destroy()

    tray = pystray.Icon(APP_NAME, make_icon_image(), APP_TITLE, menu=pystray.Menu(
        pystray.MenuItem("Open", lambda i, it: show_window(), default=True),
        pystray.MenuItem("Check now", lambda i, it: WATCHER.request("all")),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", do_quit),
    ))
    WATCHER.notifier = lambda title, msg: tray.notify(msg, title)
    tray.run_detached()

    threading.Thread(target=hang_watchdog, name="hang-watchdog", daemon=True).start()
    webview.start(private_mode=False, storage_path=str(DATA_DIR / "webview"))
    # window closed for real (quit or close_to_tray disabled)
    try:
        tray.stop()
    except Exception:
        pass
    STORE.save()
    return 0


if __name__ == "__main__":
    sys.exit(main())
