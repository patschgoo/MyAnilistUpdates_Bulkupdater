OnHold moves everything you're currently Reading/Watching to On Hold on AniList, MyAnimeList, MangaUpdates and Kitsu, except the titles you keep.

### Download

- **Windows: `OnHold.exe`** below. Nothing to install. Put it in its own folder (for example `Documents\OnHold`) and double-click it. Your settings, keep list, backups and import files are saved in that folder.
- **Android: `OnHold.apk`** below. Open it on your phone, allow installing from your browser when Android asks, and tap Install (Android 10+).
- **Try it first:** `OnHold-demo.exe` runs the same app with made-up data and changes nothing.
- **macOS / Linux, or if you have Python:** `onhold.zip`, then run `python3 onhold_app.py` (Windows: `OnHold.bat`). Needs Python 3.9+.

Already on v1.0.3 or newer? Just tap **Update** in the app. Older versions install this release by hand once.

The first time, Windows may show "Windows protected your PC" because the file isn't code-signed. Click **More info → Run anyway**.

### What it does

- Local app with 4 steps: connect sites, choose what stays, review and apply, undo
- Command-line script with dry run, backup and undo
- MyAnimeList works without an API client (export file + MAL's import page)
- AniList API mode or file mode; Kitsu with email/password; MangaUpdates with your normal login
- One keep line per title covers all sites (matched by MAL ID and alternative titles)
- **Update** button: checks for a new release and installs it (Windows exe and Android)
- Made for phones too: fits the screen, steps in a tab bar at the bottom, and follows dark mode on phone and PC

⚠️ Only tested against mock versions of the sites so far. Start with the dry run, and try the import-file modes on a few entries first.
