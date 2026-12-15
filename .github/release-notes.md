First release of OnHold: moves everything you're currently Reading/Watching to On Hold on AniList, MyAnimeList, MangaUpdates and Kitsu, except the titles you keep.

**Download `onhold.zip` below**, unzip it, and double-click `OnHold.bat` (or `OnHold demo.bat` to try it with made-up data). Needs Python 3.9+, nothing else.

- Local app with 4 steps: connect sites, choose what stays, review and apply, undo
- Command-line script with dry run, backup and undo
- MyAnimeList works without an API client (export file + MAL's import page)
- AniList API mode or file mode; Kitsu with email/password; MangaUpdates with your normal login
- One keep line per title covers all sites (matched by MAL ID and alternative titles)

⚠️ Only tested against mock versions of the sites so far. Start with the dry run, and try the import-file modes on a few entries first.
