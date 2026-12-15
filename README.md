# OnHold: bulk-pause your anime and manga lists

Moves everything you're currently **Reading / Watching** to **On Hold** on
AniList, MyAnimeList, MangaUpdates and Kitsu, except the titles you choose to
keep. Comes as a small local app and a command-line script. Python 3.9+ only,
no extra packages.

> **Status: early, untested on real accounts.** It has only been tested
> against mock versions of the sites. Always start with the dry run (the app's
> review step, or `python onhold.py run`), and try the import-file modes on a
> couple of entries first: it's not yet confirmed that MAL's and AniList's
> import pages overwrite entries already on your list.

## Download

**Windows:** download **`OnHold.exe`** from the
[latest release](../../releases/latest). Nothing to install, no Python needed.
Put it in its own folder (for example `Documents\OnHold`) and double-click it.
Your settings, keep list, backups and import files are saved next to it.
`OnHold-demo.exe` is the same app with made-up data, so you can look around
first.

The first time, Windows may say "Windows protected your PC" because the file
isn't code-signed. Click **More info → Run anyway**.

**Android:** download **`OnHold.apk`** from the same release on your phone and
open it. Android asks once to allow installing apps from your browser; allow
it, then tap *Install* (Android 10 or newer). The app works the same as on the
PC. For MyAnimeList export mode, tap *Choose export files* after exporting your
lists, and *Save to Downloads* puts the import files in `Downloads/OnHold`.

**macOS / Linux (or Windows with Python):** download `onhold.zip`, unzip it,
and run `python3 onhold_app.py` (on Windows you can double-click `OnHold.bat`).
Needs Python 3.9+.

To build the exe yourself: `pip install pyinstaller` then
`pyinstaller OnHold.spec` (the result is `dist/OnHold.exe`). The APK is built
with BeeWare Briefcase from `pyproject.toml` (`briefcase package android -p apk`).

## The app (easiest)

Double-click **`OnHold.exe`** (or `OnHold.bat` from the zip). A small window
opens in your browser; keep the black console window open while you use it. To
look around first with made-up data, double-click **`OnHold-demo.exe`** (or
`OnHold demo.bat`). Demo mode changes nothing.

**Updates:** the *Update* button next to the name checks for a new release.
It turns orange when there is one; tap it to download and install it. On
Android 12+ updates install without asking after the first one; on Windows the
exe replaces itself and reopens.

1. **Connect sites**: switch the sites on, pick how each connects, then
   click *Save and sign in*.
2. **Choose what stays**: click *Load my lists*. A series that's on several
   sites is one row, so one switch covers all of them. Switch on what you're
   actually still reading or watching.
3. **Review and apply**: check what goes on hold on each site, then click
   *Put … on hold*. For file modes (MAL export, AniList import file) you get
   files to download, plus a link to the import page.
4. **Undo**: moves the last batch back.

Passwords and tokens are asked for in a dialog when they're needed. Everything
runs on your PC; the app only talks to the list sites.
(`python onhold_app.py --lan` makes it reachable from your phone on the same
Wi-Fi. Only do that on your home network.)

The same features are available from the command line, as described below.

---

Moves everything you're currently **Reading / Watching** to **On Hold**, except
the titles in `keep.txt`. It always runs a dry run first, saves a backup and
can undo.

| Site | How it connects | Setup effort |
|---|---|---|
| AniList, **api mode** | free API client, approved instantly | 2 min |
| AniList, **file mode** | public list + AniList's import page | none |
| MyAnimeList, **export mode** (default) | your list export file + MAL's import page | none |
| MyAnimeList, **api mode** | MAL API client | form + approval |
| Kitsu | email + password | none |
| MangaUpdates | username + password | none |

**Matching across sites:** you only need to list a title once. If it's kept on
one site, the same title is kept on every other site too. Entries are linked by
MAL ID (AniList, Kitsu and MAL all know it) or by any of the title's names
(romaji, English, Japanese, synonyms). If a `keep.txt` line still doesn't match,
the script looks up more names: for MAL entries through Jikan (a free, read-only
MAL mirror, no login) and for MangaUpdates through its own API.

Needs Python 3.9+ (python.org). No extra packages.

## Setup

1. Unzip the release, e.g. to `C:\Tools\onhold`. Run `python onhold.py list` once; it
   creates `config.json`. Open that file and set `"enabled"` to `true` or
   `false` for each site.

2. **AniList (file mode, no client):** set `"mode": "file"` and your
   `username`. Your list has to be public. `--apply` writes
   `anilist_anime_IMPORT_ME.xml` / `anilist_manga_IMPORT_ME.xml`; upload them at
   https://anilist.co/settings/import. Entries without a MAL ID can't go in a
   file, so the script lists those for you to pause by hand.
   **AniList (api mode):** go to https://anilist.co/settings/developer and click
   **Create New Client**. Use any name, and set the redirect URL to
   `https://anilist.co/api/v2/oauth/pin`. Put the client **ID** (a number) in
   `anilist.client_id`.

3. **MyAnimeList (export mode, no client):**
   go to https://myanimelist.net/panel.php?go=export and export the **anime
   list** and the **manga list**. Put both `.xml.gz` files in this folder. The
   newest ones are picked up automatically. Re-export before each run, because
   the file is a snapshot.
   *(api mode instead: set `"mode": "api"` and add a client ID from
   https://myanimelist.net/apiconfig with redirect URL
   `http://localhost:8765/callback`.)*

4. **Kitsu / MangaUpdates:** fill in your email or username. Leave the
   password empty and the script asks for it without showing it.

## Use

```
python onhold.py login          # once: signs in to the sites
python onhold.py list           # writes current.txt: everything you're on right now
```
Copy the lines for the titles you're **actually still reading/watching** from
`current.txt` into `keep.txt`, or just type titles, one per line.

```
python onhold.py run            # DRY RUN: KEEP / HOLD per site, nothing changes
python onhold.py run --apply    # do it (asks "yes" first)
python onhold.py undo           # move the last batch back
```
For MAL in export mode, `--apply` writes `mal_anime_IMPORT_ME.xml` and
`mal_manga_IMPORT_ME.xml`. Upload each one at https://myanimelist.net/import.php
using **MyAnimeList Import**. They only contain the entries being moved. To
undo, upload the `mal_..._undo.xml` files the same way.

Options: `--only anilist,mal,kitsu,mu` and `--types anime` or `--types manga`.

## Notes

- Only Reading/Watching entries are touched. Completed, Planning, Dropped and
  rewatching entries are left alone. Your progress is kept.
- In the dry run, "(same as a kept title on another site)" means the entry is
  kept because of cross-site matching, not because of its own keep.txt line.
- If you sync AniList and MAL with another tool, clean up only one of them
  (`--only anilist`) and let the sync tool copy it over.
- `tokens.json` holds your logins. Don't share it.

## Credits

Bundled font: Fira Sans, under the SIL Open Font License (`app/fonts/OFL.txt`).
