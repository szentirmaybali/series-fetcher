# series-fetcher

Type a **show title (optionally with a season)** or paste a series/season page
URL, and let this small web UI find the episodes, resolve their video player
links and queue the downloads in MeTube.

It was built for `jobbmintatv.pro`, where each episode is a separate page and
the actual video is embedded from `videa.hu` or `indavideo.hu`. yt-dlp alone
cannot expand those index pages, so this project does the expansion and hands
plain video URLs to MeTube.

## Features

- Searches `jobbmintatv.pro` by title (accents are stripped automatically) and
  lets you pick the right candidate; the season page is resolved for you.
- Falls back to `videa.hu` individual videos when no series page is found.
- Crawls series/season index pages, follows pagination, deduplicates episodes.
- Resolves the embedded player URL for each episode (`videa.hu`, `indavideo.hu`).
- Windows-1250 / UTF-8 pages are decoded correctly.
- Preview the episode list before queueing anything.
- One-click **select all / clear selection** toggle with a dynamic label.
- Skips videos already present in MeTube's history or already queued.
- Optional target folder and filename prefix per batch.
- Ships with its **own pinned MeTube instance** — no existing stack required.
- No Python dependencies: the fetcher is a single stdlib script in a pinned
  `python:3.14-alpine` image.

## Quick start

```bash
git clone https://github.com/szentirmaybali/series-fetcher.git
cd series-fetcher
./install.sh
```

The installer creates the data directories, copies `.env.example` to `.env`
(mode `600`), pulls the pinned images and starts both containers. Docker is
installed automatically if missing; the sudo password is typed by you.

Then open:

- Fetcher UI: <http://localhost:3000/>
- MeTube UI: <http://localhost:8086/>

Change ports in `.env` (`FETCHER_PORT`, `METUBE_PORT`) and run
`docker compose up -d` again.

## Usage

### By title

1. Open the fetcher UI and type a title into **Search by title**, e.g.
   `Távoli város 99. évad` (or simply `Távoli város 99`). Accents are removed
   automatically because the site search only matches ASCII.
2. A list of candidates appears. **Nothing is downloaded until you click one.**
   The matching season page URL and season number are filled in for you.
3. Click **Find episodes** to preview, then **Send to MeTube**.

The primary source is the `jobbmintatv.pro` own search. If it returns nothing,
the `videa.hu` individual-video search is used as a fallback; those results
appear as a single episode in the preview.

### By URL

1. Paste a series or season URL, e.g.
   `https://jobbmintatv.pro/online/Tavoli_varos/99_evad/`.
2. Optionally set a season filter, a MeTube folder (`Show/Season 1`) and a
   filename prefix.
3. Click **Find episodes** to preview the list.
4. Uncheck anything you do not want, then click **Send to MeTube**.

Already downloaded or queued episodes are marked `SKIPPED`.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `FETCHER_PORT` | `3000` | Host port of the web UI. |
| `METUBE_PORT` | `8086` | Host port of the bundled MeTube. |
| `DOWNLOAD_DIR` | `./downloads` | Where finished videos land. |
| `PUID` / `PGID` | `1000` | MeTube file ownership. |
| `TZ` | `Europe/Budapest` | Timezone. |
| `MAX_PAGES` | `12` | Max index pages crawled per search. |
| `FETCH_WORKERS` | `4` | Parallel episode-page requests. |

## Adding another site

The URL patterns live at the top of `app.py`:

- `EP_RE` — episode page (`/<season>_evad/<episode>_resz/`)
- `SEASON_RE` — season index page
- `PAGE_RE` — pagination
- `source_info()` — maps an embedded player URL to a downloadable URL
- `search_jobbmintatv()` / `search_videa()` — title search sources

Add your patterns there, then `docker compose restart fetcher`. The video host
must be supported by the yt-dlp version inside the pinned MeTube image.

## Security note

Neither service has authentication. Keep them on a trusted LAN or behind your
VPN/reverse proxy; do not expose these ports directly to the internet.

## Files

```
app.py             fetcher + web UI (stdlib only)
docker-compose.yml bundled MeTube + fetcher
install.sh         idempotent installer
.env.example       configuration template
downloads/         finished files (gitignored)
metube-state/      MeTube queue/history (gitignored)
fetcher-state/     seen.json (gitignored)
```

## Stopping / removing

```bash
docker compose down        # keeps downloaded files and state
docker compose down -v     # also removes anonymous Docker volumes
```

Magyar leírás: [README.hu.md](README.hu.md).
