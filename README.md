# playlist-analyzer

**Will this playlist flow?** playlist-analyzer reads real DJ libraries, local audio folders, playlists, and streaming tabs, then tells you:

- which **keys** and **tempos** the playlist lives in,
- how its **energy** rises and falls from track to track,
- which back-to-back tracks **mix well** and which **clash**, using the Camelot wheel,
- and an **order that would flow better**, with before/after scores and direct export back to Rekordbox XML, M3U8, or Spotify.

It is a **zero-dependency** Python 3 package (standard library only), paired with a **Chrome / Edge Manifest V3 browser extension** for Spotify Web and YouTube Music plus an offline **static browser demo** that shares the exact same analysis engine.

![A walk around the Camelot wheel](assets/music-chapter-figure.svg)

## Why it matters

When one song blends into the next, for a few seconds you hear both at once. If their keys share most of their notes and their tempos are close, the blend sounds like one piece of music. If not, you get a sour clash or a lurching gear change. DJs avoid this with *harmonic mixing* and *beatmatching*. The same ideas make any playlist better: a workout mix, a dinner party, a road trip. Most people never see the keys and tempos of their songs, so they can't tell why a playlist feels bumpy. This tool reads your existing DJ software exports, local audio tags, or streaming tabs directly, explains the theory in plain English, and writes back an improved order.

## Direct connectors (no manual JSON prep required)

1. **Rekordbox XML (`playlist_analyzer/importers/rekordbox.py`)**: Reads real Rekordbox `DJ_PLAYLISTS` XML exports (`Name`, `Artist`, `AverageBpm`, `Tonality` in Camelot, musical, or Open Key notation, `TotalTime`, `Genre`, `Rating`, `Comments` energy tags, `Location`), analyzes and reorders the set, and writes back a valid Rekordbox XML with a new reordered playlist node ready to re-import into Rekordbox.
2. **M3U / M3U8 + Local Audio Folder Scanner (`playlist_analyzer/importers/m3u.py`, `audio_tags.py`)**: Scans `.m3u`/`.m3u8` playlists or directories of `.mp3`, `.flac`, and `.m4a` files, reading embedded ID3v2 (`TIT2`, `TPE1`, `TBPM`, `TKEY`, `TCON`, `TLEN`, `COMM`, `TXXX`, `POPM`), ID3v1, FLAC `STREAMINFO` + `VORBIS_COMMENT`, and MP4/M4A `mvhd`/`ilst`/`tmpo`/freeform atoms in pure Python (zero external dependencies). Exports a reordered `.m3u8` playlist preserving exact file paths.
3. **Spotify Web API Connector (`playlist_analyzer/importers/spotify.py`)**: Accepts `https://open.spotify.com/playlist/...` URLs and `spotify:playlist:...` URIs, supports OAuth 2.0 PKCE or bearer tokens (`--spotify-token` / `SPOTIFY_ACCESS_TOKEN`), fetches paginated tracks and audio features, handles Spotify's HTTP 403 `/v1/audio-features` restriction cleanly (with `--metadata-file` overlay support for local Rekordbox XML / CSV / JSON libraries), and supports `--apply-spotify` to reorder the live Spotify playlist in place via `PUT /v1/playlists/{id}/tracks` with `snapshot_id` chaining.
4. **Chrome / Edge Manifest V3 Browser Extension (`extension/`)**: Works directly on `open.spotify.com/playlist/*` and `music.youtube.com/playlist*`. Scrapes visible tracks from the active tab, runs the exact same JavaScript flow and reorder engine synced from `docs/app.js`, lets you edit key/BPM/energy inline or load a local Rekordbox XML / CSV / JSON metadata file, and renders the reordered tracklist right inside the Spotify or YouTube Music tab.

## Quick start

You only need Python 3 (developed and tested on Python 3.12). Run directly with `python3 -m playlist_analyzer`, or install the `playlist-analyzer` command via `pyproject.toml`:

```bash
# optional editable install to expose the `playlist-analyzer` CLI script
pip install --no-build-isolation --no-deps -e .

# analyze a Rekordbox XML export and write a reordered XML back for Rekordbox
playlist-analyzer analyze examples/rekordbox-sample.xml --write-rekordbox reordered.xml

# scan a local folder of tagged MP3 / FLAC / M4A files and export a reordered M3U8
playlist-analyzer analyze ~/Music/FridayCrate --write-m3u8 ~/Music/friday-reordered.m3u8

# analyze an existing M3U8 playlist and write back a reordered copy preserving file paths
playlist-analyzer analyze ~/Music/set.m3u8 --write-m3u8 ~/Music/set-reordered.m3u8

# analyze a Spotify playlist URL and apply the suggested order live
SPOTIFY_ACCESS_TOKEN=... playlist-analyzer analyze https://open.spotify.com/playlist/<id> --apply-spotify

# if your Spotify app receives HTTP 403 on /v1/audio-features, pair it with local tags
SPOTIFY_ACCESS_TOKEN=... playlist-analyzer analyze https://open.spotify.com/playlist/<id> \
  --metadata-file ~/Music/rekordbox.xml --apply-spotify

# classic CSV / JSON / quick-paste workflows still work identically
python3 -m playlist_analyzer examples/sunset-drive.csv
python3 -m playlist_analyzer analyze examples/mixed-bag.json --json > report.json
python3 -m playlist_analyzer analyze examples/mixed-bag.json --report html -o mixed-bag-report.html
python3 -m playlist_analyzer reorder examples/mixed-bag.json

# look up a key, or check a single move between two keys
python3 -m playlist_analyzer key "F# minor"
python3 -m playlist_analyzer key 8A 10A

# read from stdin in the quick-paste format
printf 'Mara Vey - Coastline Static | Am | 100 | 4\nJuniper Atlas - Paper Lanterns | 9A | 102 | 4\n' \
  | python3 -m playlist_analyzer analyze - --format text
```

Options for `analyze` and `reorder`:

| Option | Meaning |
|---|---|
| `-f, --format auto\|csv\|json\|text\|rekordbox\|m3u\|m3u8\|folder\|spotify` | Input format. `auto` (default) guesses from URL, directory, file extension, or content. |
| `-r, --report text\|json\|html` | Report type for `analyze` (default `text`). |
| `--json` | Output JSON (`analyze` shorthand for `--report json`; also works on `reorder`). |
| `-o, --output FILE` | Write the report to a file instead of stdout. |
| `--name NAME` | Playlist name shown in reports (default: from playlist metadata or file name). |
| `--lenient` | Skip invalid rows or untagged files instead of failing. Every skipped item is listed as a warning. |
| `--no-reorder` | Skip the suggested-order step (`analyze` only). |
| `--rekordbox-playlist NAME` | Select a specific playlist node inside a Rekordbox XML file. |
| `--spotify-token TOKEN` | Spotify OAuth bearer token (falls back to `SPOTIFY_ACCESS_TOKEN`). |
| `--metadata-file FILE` | Local Rekordbox XML, CSV, or JSON metadata file used to match missing key/BPM/energy tags. |
| `--no-recursive` | When scanning a local audio folder, only read top-level files. |
| `--write-rekordbox FILE` | Write the reordered playlist to a Rekordbox `DJ_PLAYLISTS` XML file. |
| `--write-m3u8 FILE` | Write the reordered playlist to a UTF-8 `.m3u8` file preserving file paths. |
| `--apply-spotify` | Apply the reordered track order directly to the live Spotify playlist via API. |

Exit codes: `0` success, `1` file not found / no command, `2` invalid input or connector error (with details on stderr).

### Chrome / Edge Browser Extension

Load the Manifest V3 extension unpacked directly from `extension/`:

1. Open `chrome://extensions` (Chrome) or `edge://extensions` (Edge) and enable **Developer mode**.
2. Click **Load unpacked** and select the [`extension/`](extension/) folder.
3. Open any playlist on **Spotify Web** (`https://open.spotify.com/playlist/...`) or **YouTube Music** (`https://music.youtube.com/playlist?list=...`) and click the **Playlist Analyzer** toolbar icon.
4. The popup scrapes the visible tracks from the active tab. Attach your local **Rekordbox XML / CSV / JSON** file (fuzzy-matched by artist and title) or enter/edit Key, BPM, and Energy inline, click **Analyze Flow**, and click **Show in Page** to display the reordered tracklist right inside the Spotify or YouTube Music tab (or **Export M3U8**).

`extension/engine.js` is synced verbatim from `docs/app.js` via `python3 tools/sync_demo.py`, so the extension runs the exact same harmonic and reorder engine as the CLI and static demo.

### Static Browser Demo

Open [`docs/index.html`](docs/index.html) directly in a browser (a `file://` open works) or serve `docs/` with GitHub Pages. Paste CSV or JSON, open a file, or click **Sunset Drive** / **Mixed Bag** to load an example in one click. The demo is vanilla JavaScript in a single `app.js`: no build step, no external assets, no network requests. It is a line-for-line port of the Python package, and the test suite runs it under Node to check that it produces **byte-identical** analysis and report markup.

## Input formats

**Rekordbox XML**: Standard Rekordbox collection export (`File -> Export Collection in xml format`). Reads `Name`, `Artist`, `AverageBpm`, `Tonality` (Camelot, musical, or Open Key `1m`/`1d`), `TotalTime`, `Genre`, `Location`, `Rating`, and `Comments` (explicit `Energy 7` / `E8` / `7/10` tags, falling back cleanly to `Rating` or BPM heuristics with an explicit import note).

**M3U / M3U8 & Local Audio Folders**: Reads `.m3u`/`.m3u8` files and folders of `.mp3`, `.flac`, and `.m4a`/`.mp4` files using a built-in pure-Python binary tag reader (ID3v2.2/2.3/2.4, ID3v1, FLAC `STREAMINFO` + `VORBIS_COMMENT`, MP4/M4A `mvhd` + `udta/meta/ilst`).

**Spotify Web API**: Accepts `open.spotify.com/playlist/...` URLs and `spotify:playlist:...` URIs. Pairs with OAuth PKCE (`playlist_analyzer.importers.spotify.authenticate_pkce`) or a bearer token.

**CSV** with a header row. Required columns: `title, artist, key, bpm, energy`. Optional: `duration` (`3:45`, seconds, or a `duration_ms` column) and `genre`. Real exports are messy, so it also handles:

- extra columns (ignored), any column order, and common header aliases (`Track Name`, `Initial Key`, `Tempo`, `Camelot`, `Energy Level`, `Length`...);
- quoted fields with commas and `""` escapes, a UTF-8 BOM, CRLF line endings, blank lines;
- `,` `;` or tab delimiters, and decimal commas (`98,5`) with `;`-separated files;
- keys written as `8A`, `08a`, `A minor`, `Am`, `a min`, `C major`, `C`, `Cmaj`, `F#m`, `F♯ minor`, `E flat minor`, `Bbm`, `1A`...;
- energy on a 0-10, 0-1 or 0-100 scale (detected per playlist and rescaled to 0-10, with a note in the report).

**JSON**: a list of track objects with the same fields, or `{"name": "...", "tracks": [...]}`. Artist lists (`"artists": ["A", "B"]`) are joined.

**Plain text**, for quick pasting, one track per line:

```
# lines starting with # are comments
Juniper Atlas - Paper Lanterns | 9A | 102 | 4
Halcyon Freight - Mile Marker 9 | E minor | 104 | 5
```

**Errors are specific and never silent.** Bad rows are reported with their row number and every problem in them:

```
$ printf 'title,artist,key,bpm,energy\nA,B,8A,120,5\nC,D,Q,fast,\n' | python3 -m playlist_analyzer analyze - -f csv
error: 1 invalid row(s) in csv input
  - row 3: unrecognised key 'Q' (expected e.g. '8A', 'A minor', 'Am', 'C'); bpm 'fast' is not a number; energy is missing
```

## Example output

`python3 -m playlist_analyzer examples/mixed-bag.json` (excerpt):

```
PLAYLIST ANALYSIS: Mixed Bag
============================
14 tracks | from json
Flow score: 25/100

TEMPO (BPM)
-----------
min 76  max 140  mean 114.86  median 123
       <90  ████████████          3
    90-100                        0
   100-110  ████                  1
   110-120  ████████              2
   120-130  ████████████████████  5
      130+  ████████████          3

TRANSITIONS
-----------
2 compatible, 2 energy boost, 0 energy drop, 9 clash  |  tempo: 1 smooth, 2 tricky, 10 hard
   1->2   8A -> 10A  Energy boost      +6 BPM
         Velvet Arcade - Static Bloom  ->  The Cardboard Kings - Thunder in …
   2->3  10A -> 11A  Compatible       -42 BPM  [HARD JUMP]
         The Cardboard Kings - Thunder in …  ->  Nina Okafor-Lind - Lullaby for Ro…
   3->4  11A -> 8B   Clash            +38 BPM  [HARD JUMP]
   ...

SUGGESTED ORDER
---------------
Flow score 25 -> 70 (+45); energy shape becomes peak-and-valley.
   1. (was  5)   3A     76 BPM  E3    Moss & Marrow - Rain on Tin
   2. (was 11)   7A     84 BPM  E3    Nina Okafor-Lind - Slow Orbit
   3. (was 13)   6A    114 BPM  E5    The Cardboard Kings - Quiet Engine
   4. (was  1)   8A    124 BPM  E6    Velvet Arcade - Static Bloom
   ...
```

The well-built `sunset-drive.csv` scores **100/100**: every transition is compatible, no tempo step is over 4 BPM, and the energy climbs to a peak at track 9 of 14 before easing off. The analyzer leaves its order alone.

The HTML report shows the same analysis as summary tiles, a shaded Camelot wheel with a key table, a tempo histogram, the energy curve (with hover tooltips and peak/low labels), a transition table with labelled badges (never colour alone), and the suggested order with its own energy curve. It follows the system's light or dark mode.

## The theory in one page

The full beginner's guide, with worked examples, is in **[docs/theory.md](docs/theory.md)**. The short version:

- **Circle of fifths.** Arrange the 12 keys so each is a fifth (7 semitones) above the last. Neighbours differ by just one note (C major and G major share 6 of 7), so they blend smoothly. Keys across the circle share almost nothing and clash.
- **Camelot wheel.** The same circle, relabelled: numbers **1-12** for the position, **A** for minor (inner ring), **B** for major (outer ring). 8A is A minor, 8B is C major (its relative major, same notes).
- **Mixing rules implemented here, exactly:**
  - *compatible*: same code (8A→8A), ±1 with the same letter (8A→7A/9A, wrapping 12↔1), or the letter swap (8A→8B);
  - *energy boost*: +2 with the same letter (8A→10A, up a whole tone);
  - *energy drop*: −2 with the same letter (8A→6A);
  - *clash*: everything else, including diagonals like 8A→9B.
- **Tempo.** Beatmatching means nudging one track's speed so the beats line up. A gap of up to **6 BPM** is smooth; **over 6** is tricky; **over 10** is flagged as a hard jump.
- **Energy curve.** Energy (0-10) in playlist order, summarised as *rising*, *falling*, *flat* (range under 2) or *peak-and-valley*, with the peak, the low point and the biggest jumps. Sets, workouts and road trips each want a different shape; random order gives a jagged one.
- **Flow score (0-100).** For each consecutive pair: `0.5 × key + 0.3 × tempo + 0.2 × energy`, where key = 1 compatible / 0.75 boost or drop / 0 clash; tempo = 1 (≤ 6 BPM) / 0.5 (≤ 10) / 0; energy = 1 (change ≤ 2) / 0.5 (≤ 4) / 0. Average × 100, rounded.
- **Suggested order.** A greedy walk around the wheel. From each possible starting track it repeatedly picks the next track that best balances transition quality against a target energy arc (peak about 70% of the way through). It keeps the best walk, never returns an order that scores lower than yours, and never drops or duplicates a track. Details in [theory.md §7](docs/theory.md#7-how-the-flow-score-and-the-reorder-work).

## Honest limitations

- **Reads embedded tags, not raw audio DSP.** Local folder and M3U8 scanning extracts embedded ID3v2/Vorbis/MP4 key, BPM, and energy tags (written by Rekordbox, Serato, Traktor, or Mixed In Key), rather than performing FFT/pitch detection on audio waveforms. Untrusted or missing tags are reported explicitly rather than silently guessed.
- **Spotify `/v1/audio-features` restriction.** Spotify restricted `/v1/audio-features` for newer developer apps (HTTP 403). When that happens, the connector stops with an actionable message and lets you pair the live Spotify playlist with a local `--metadata-file` (Rekordbox XML, CSV, or JSON) or analyze directly in the browser extension.
- **Virtualised web lists.** Spotify Web and YouTube Music virtualise long playlists in the DOM; scrolling through a long playlist ensures all rows are visible to the browser extension content script.
- **It cannot play music** or preview a transition.
- Tempo is compared as raw BPM. A half/double-time move (70 → 140) is flagged as a hard jump even though a DJ could make it work.
- Energy scale detection is a per-playlist heuristic (all ≤ 1 → 0-1 scale; any > 10 → 0-100). A 0-10 playlist whose every value happens to be ≤ 1 would be misread as 0-1.
- The reorder is greedy: fast, repeatable and explainable, but not guaranteed optimal. When the tracks are far apart in key and tempo (like `mixed-bag.json`), it improves the flow a lot (25 → 70) but cannot make every transition compatible.
- The rules describe what usually sounds smooth, not what is good. A deliberate clash can be a great creative choice.

## Running the tests

```bash
python3 -m unittest discover -s tests -v
```

The suite covers key parsing (every spelling, all 24 keys, enharmonics, bad input), Camelot rules, transition classification, tempo flags, histogram buckets, energy-curve shapes, the flow-score formula, the reorder algorithm, CSV/JSON/text parsers, Rekordbox XML round-trips, pure-Python binary ID3v2/FLAC/M4A tag fixtures, M3U8 and local audio folder round-trips, mocked Spotify Web API (pagination, PKCE, 403 fallback, live reorder), the CLI, the static browser demo, and the Chrome/Edge Manifest V3 extension (manifest validation, DOM extraction, metadata merging, overlay rendering, and scoring parity under Node).

## Project layout

```
playlist_analyzer/         Python package (standard library only)
  keys.py                  key parsing, Camelot wheel, mixing rules
  parsers.py               CSV / JSON / text import with row-level errors
  importers/               real-world library & playlist connectors
    rekordbox.py           Rekordbox DJ_PLAYLISTS XML reader & writer
    audio_tags.py          pure-Python ID3v2/v1, FLAC Vorbis, M4A/MP4 tag reader
    m3u.py                 M3U/M3U8 reader & writer + local audio folder scanner
    spotify.py             Spotify Web API connector, PKCE auth, live reorder
  analysis.py              key distribution, tempo histogram, energy curve, transitions, flow score
  reorder.py               greedy Camelot walk with energy-arc target
  reports.py               text, JSON and self-contained HTML reports
  style.css                report stylesheet (shared with the demo)
  cli.py, __main__.py      playlist-analyzer / python3 -m playlist_analyzer
extension/                 Chrome / Edge Manifest V3 extension (Spotify Web & YouTube Music)
  manifest.json            MV3 manifest
  engine.js                exact analysis engine synced from docs/app.js
  extractor.js             Spotify & YouTube Music DOM scraper + Rekordbox/CSV matcher
  content.js, overlay.css  in-page reordered tracklist overlay
  popup.html, popup.js     extension popup UI & inline metadata editor
  icons/                   16/48/128px Camelot wheel PNG icons
docs/
  index.html, app.js       static browser demo (GitHub Pages / file://)
  theory.md                the music theory, for beginners
  index.template.html      source for index.html (see tools/sync_demo.py)
examples/                  sunset-drive.csv, mixed-bag.json, quick-paste.txt, rekordbox-sample.xml
tests/                     unittest suite (Python + Node parity/extension checks)
tools/sync_demo.py         re-embeds style.css/examples into docs/ and syncs extension/engine.js
pyproject.toml             PEP 621 package metadata & `playlist-analyzer` console script
assets/                    music-chapter-figure.svg
```

The sample playlists are fictional: invented titles and artists, not anyone's real tracklist.
