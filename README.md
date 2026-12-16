# OnHold: bulk-pause your anime and manga lists

Moves everything you're currently **Reading / Watching** to **On Hold** on
AniList, MyAnimeList, MangaUpdates and Kitsu, except the titles you choose to
keep. It runs on your own PC or phone and only talks to the list sites.

> **Status: early, untested on real accounts.** It has only been tested
> against mock versions of the sites. Always look at the review step (or the
> dry run, `python onhold.py run`) before applying, and try the import-file
> modes on a couple of entries first: it's not yet confirmed that MAL's and
> AniList's import pages overwrite entries already on your list.

## Install

Everything is on the [latest release](../../releases/latest) page.

### Windows: `OnHold.exe`

1. Download **`OnHold.exe`**. Nothing to install, no Python needed.
2. Put it in its own folder (for example `Documents\OnHold`). Your settings,
   keep list, backups and import files are saved in that folder.
3. Double-click it. The first time, Windows may say **"Windows protected your
   PC"** because the file isn't code-signed. Click **More info**, then
   **Run anyway**.
4. The app opens in your browser. Keep the black console window open while you
   use it; closing it stops the app.

Want to look around first? `OnHold-demo.exe` is the same app with made-up
data. It changes nothing.

### Android: `OnHold.apk`

1. Open the release page on your phone and download **`OnHold.apk`**.
2. Open the file. Android asks once to allow installing apps from your
   browser; allow it, then tap **Install**. Needs Android 10 or newer.
3. Open OnHold from your app drawer. It works the same as on the PC.

For MyAnimeList in export mode, tap **Choose export files** after exporting
your lists. **Save to Downloads** puts the import files in `Downloads/OnHold`.

### macOS / Linux, or Windows with Python: `onhold.zip`

Unzip it and run `python3 onhold_app.py` (on Windows you can double-click
`OnHold.bat`, or `OnHold demo.bat` for the demo). Needs Python 3.9+, no extra
packages. This is also where the command-line script lives (see below).

## Updating

The **Update** button next to the OnHold name checks for a new release. When
there is one it turns orange and shows the new version; tap it to download and
install it.

- **Windows:** the exe replaces itself and opens again in a new browser tab.
- **Android:** Android asks you to confirm the install. On Android 12 and newer,
  later updates install without asking.
- **Python / zip:** the button opens the release page so you can download the
  new zip yourself.

Versions 1.0.2 and older have no Update button. Install the latest release by
hand once (on Android, just install the new APK over the old one); after that,
the button takes care of it.

## Using the app

The app has four steps. On a phone they're in the tab bar at the bottom; on a
PC they're on the left. It follows your system's light or dark mode.

1. **Connect sites**: choose *Anime* and/or *Manga*, switch on the sites you
   use, pick how each one connects (see the table below), then click
   **Save and sign in**.
2. **Choose what stays**: click **Load my lists**. A series that's on several
   sites is one row, so one switch covers all of them. Switch on what you're
   actually still reading or watching. Search and filters help with long lists.
3. **Review and apply**: check what goes on hold on each site, then click
   **Put … on hold**. A backup is saved first. Sites connected directly change
   right away. For file modes (MAL export, AniList import file) you get files
   to download, plus a link to the site's import page where you upload them.
4. **Undo**: moves the last batch back to Reading/Watching (with undo files to
   upload for file modes).

Passwords are asked for in a dialog when they're needed, unless you saved them.

### How each site connects

| Site | How it connects | Setup effort |
|---|---|---|
| AniList, **API client** | free API client, approved instantly | 2 min |
| AniList, **import file** | public list + AniList's import page | none |
| MyAnimeList, **export file** (default) | your list export + MAL's import page | none |
| MyAnimeList, **API client** | MAL API client | form + approval |
| Kitsu | email + password | none |
| MangaUpdates | username + password | none |

- **AniList, API client:** go to https://anilist.co/settings/developer, click
  **Create New Client**, use any name and set the redirect URL to
  `https://anilist.co/api/v2/oauth/pin`. Paste the client **ID** (a number)
  into OnHold.
- **AniList, import file:** enter your username; your list has to be public.
  Applying writes `anilist_anime_IMPORT_ME.xml` / `anilist_manga_IMPORT_ME.xml`
  to upload at https://anilist.co/settings/import. Entries without a MAL ID
  can't go in a file, so OnHold lists those for you to pause by hand.
- **MyAnimeList, export file:** export the **anime list** and the **manga
  list** at https://myanimelist.net/panel.php?go=export. On the PC put both
  `.xml.gz` files in the OnHold folder (the newest ones are used); on Android
  tap *Choose export files*. Re-export before each run, because the export is a
  snapshot. Upload the resulting `mal_..._IMPORT_ME.xml` files at
  https://myanimelist.net/import.php using **MyAnimeList Import**. They only
  contain the entries being moved.
- **MyAnimeList, API client:** create a client at
  https://myanimelist.net/apiconfig with redirect URL
  `http://localhost:8765/callback`.
- **Kitsu / MangaUpdates:** enter your email or username. Leave the password
  empty to be asked each time.

**Matching across sites:** you only need to keep a title once. If it's kept on
one site, the same title is kept on every other site too. Entries are linked by
MAL ID (AniList, Kitsu and MAL all know it) or by any of the title's names
(romaji, English, Japanese, synonyms). If that still doesn't match, OnHold
looks up more names: for MAL entries through Jikan (a free, read-only MAL
mirror, no login) and for MangaUpdates through its own API.

## Command line

The zip also contains `onhold.py`, which does the same as the app from a
terminal. Run `python onhold.py list` once; it creates `config.json`. Open it
and set `"enabled"` and `"mode"` for each site (`"api"` or `"file"` for
AniList, `"export"` or `"api"` for MAL), plus the IDs and usernames described
above.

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

Options: `--only anilist,mal,kitsu,mu`, `--types anime` or `--types manga`,
and `--yes` to skip the confirmation. To undo a file-mode run, upload the
`..._undo.xml` files on the import page the same way.

`python onhold_app.py --lan` makes the app reachable from a phone on the same
Wi-Fi (only do that on your home network). With the APK you don't need this.

## Notes

- Only Reading/Watching entries are touched. Completed, Planning, Dropped and
  rewatching entries are left alone. Your progress is kept.
- In the dry run, "(same as a kept title on another site)" means the entry is
  kept because of cross-site matching, not because of its own keep.txt line.
- If you sync AniList and MAL with another tool, clean up only one of them
  (`--only anilist`, or switch the other site off in the app) and let the sync
  tool copy it over.
- `tokens.json` holds your logins and `config.json` may hold passwords. Don't
  share them.

## Building it yourself

- **Windows exe:** `pip install pyinstaller`, then `pyinstaller OnHold.spec`
  (the result is `dist/OnHold.exe`).
- **Android APK:** built with BeeWare Briefcase from `pyproject.toml`
  (`briefcase package android -p apk`).
- **Releases:** pushing a `v*` tag, or running the *Release* workflow from the
  Actions tab, builds the exe, APK and zip and publishes them.

## Credits

Bundled font: Fira Sans, under the SIL Open Font License (`app/fonts/OFL.txt`).
