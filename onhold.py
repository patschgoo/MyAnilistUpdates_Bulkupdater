#!/usr/bin/env python3
"""
onhold.py - move everything you're currently reading/watching to "On Hold"
except the titles in keep.txt.

Sites:  AniList (API client OR file mode), MyAnimeList (export file OR API client),
        Kitsu, MangaUpdates.
A title you keep on one site is kept on the others too (linked by MAL ID or
by any of its names). Only uses the Python standard library.

Commands:
  python onhold.py login           sign in to the sites (only needed once)
  python onhold.py list            write current.txt with everything you're currently on
  python onhold.py run             DRY RUN - shows what would move, changes nothing
  python onhold.py run --apply     do it (asks for confirmation first)
  python onhold.py undo            move back everything the last --apply moved

Options:
  --only anilist,mal,kitsu,mu      limit to some sites
  --types anime,manga              limit to anime or manga
  --yes                            skip the confirmation prompt
"""
import argparse
import copy
import difflib
import getpass
import glob
import gzip
import http.server
import json
import os
import re
import secrets
import shutil
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
from datetime import datetime

if getattr(sys, "frozen", False):
    # OnHold.exe (PyInstaller): your files live next to the .exe, bundled files in the unpack folder
    HERE = os.path.dirname(os.path.abspath(sys.executable))
    BUNDLE = getattr(sys, "_MEIPASS", HERE)
else:
    HERE = BUNDLE = os.path.dirname(os.path.abspath(__file__))
CONFIG_EXAMPLE = os.path.join(BUNDLE, "config.example.json")


def set_home(path):
    """Where your files (config, tokens, keep list, backups, import files) are kept."""
    global HERE, CONFIG, TOKENS, KEEP, CURRENT, BACKUPS, UNDO, TITLE_CACHE
    HERE = path
    CONFIG = os.path.join(HERE, "config.json")
    TOKENS = os.path.join(HERE, "tokens.json")
    KEEP = os.path.join(HERE, "keep.txt")
    CURRENT = os.path.join(HERE, "current.txt")
    BACKUPS = os.path.join(HERE, "backups")
    UNDO = os.path.join(BACKUPS, "last_moved.json")
    TITLE_CACHE = os.path.join(BACKUPS, "title_cache.json")


set_home(HERE)
UA = "onhold-script/2.0 (personal list cleanup)"

SITE_NAMES = {"anilist": "AniList", "mal": "MyAnimeList", "kitsu": "Kitsu", "mu": "MangaUpdates"}

for stream in (sys.stdout, sys.stderr):  # never crash on printing Japanese titles
    try:
        stream.reconfigure(errors="replace")
    except Exception:
        pass


class ApiError(Exception):
    pass


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def request(method, url, *, headers=None, json_body=None, form=None,
            content_type="application/json", retries=5):
    headers = dict(headers or {})
    headers.setdefault("User-Agent", UA)
    headers.setdefault("Accept", "application/json")
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = content_type
    elif form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"

    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read().decode("utf-8")
                return json.loads(body) if body.strip() else {}
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                try:
                    wait = int(e.headers.get("Retry-After") or 0)
                except ValueError:
                    wait = 0
                wait = max(wait, 5 * (attempt + 1))
                print(f"    (server answered {e.code}, waiting {wait}s and retrying)")
                time.sleep(wait)
                continue
            raise ApiError(f"{method} {url} -> HTTP {e.code}: {body[:400]}") from None
        except urllib.error.URLError as e:
            if attempt < retries - 1:
                time.sleep(3)
                continue
            raise ApiError(f"{method} {url} -> {e.reason}") from None


def norm(s):
    """lowercase, no spaces/punctuation - 'Attack on Titan!' == 'attackontitan'"""
    s = unicodedata.normalize("NFKC", s or "").casefold()
    return re.sub(r"[\W_]+", "", s)


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path, data):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def make_entry(site, kind, key, media_id, titles, mal_id=None, extra=None):
    titles = [t.strip() for t in dict.fromkeys(titles) if t and t.strip()]
    return {
        "site": site, "kind": kind, "key": key, "media_id": media_id,
        "mal_id": int(mal_id) if mal_id else None,
        "title": titles[0] if titles else f"#{media_id}",
        "titles": titles, "extra": extra or {},
    }


def tag(e):
    return f"[{e['site']} {e['kind']} {e['media_id']}]"


def ask_secret(label, cfg, key, hidden=False):
    val = cfg.get(key)
    if val:
        return val
    return getpass.getpass(f"{label} (hidden): ") if hidden else input(f"{label}: ").strip()


# --------------------------------------------------------------------------- #
# AniList  (GraphQL; token from a free, instant API client)
# --------------------------------------------------------------------------- #
class AniList:
    API = "https://graphql.anilist.co"

    def __init__(self, cfg, tokens):
        self.cfg, self.tokens, self.user_id = cfg, tokens, None

    def login(self, force=False):
        if self.tokens.get("anilist") and not force:
            return
        cid = str(self.cfg.get("client_id", "")).strip()
        if not cid.isdigit():
            raise ApiError("AniList: put your client_id in config.json (README step 2).")
        url = f"https://anilist.co/api/v2/oauth/authorize?client_id={cid}&response_type=token"
        print("\n[AniList] A browser window opens. Click 'Authorize', then copy the long token it shows.")
        print(f"          If nothing opens, go to:\n          {url}")
        webbrowser.open(url)
        token = input("[AniList] Paste the token here: ").strip()
        if not token:
            raise ApiError("AniList: no token pasted.")
        self.tokens["anilist"] = token
        save_json(TOKENS, self.tokens)

    def gql(self, query, variables=None):
        r = request("POST", self.API, headers={"Authorization": f"Bearer {self.tokens['anilist']}"},
                    json_body={"query": query, "variables": variables or {}})
        if r.get("errors"):
            raise ApiError(f"AniList: {r['errors']}")
        time.sleep(1.0)
        return r["data"]

    def whoami(self):
        if self.user_id is None:
            v = self.gql("query { Viewer { id name } }")["Viewer"]
            self.user_id = v["id"]
            print(f"[AniList] logged in as {v['name']}")
        return self.user_id

    def fetch_current(self, kind):
        q = """
        query ($userId: Int, $type: MediaType) {
          MediaListCollection(userId: $userId, type: $type, status_in: [CURRENT]) {
            lists { entries { id status mediaId
              media { idMal title { userPreferred romaji english native } synonyms } } }
          }
        }"""
        data = self.gql(q, {"userId": self.whoami(), "type": kind.upper()})
        seen, out = set(), []
        for lst in data["MediaListCollection"]["lists"] or []:
            for en in lst["entries"] or []:
                if en["id"] in seen or en["status"] != "CURRENT":
                    continue
                seen.add(en["id"])
                m = en["media"]
                t = m["title"]
                titles = [t.get("userPreferred"), t.get("romaji"), t.get("english"), t.get("native")]
                titles += m.get("synonyms") or []
                out.append(make_entry("anilist", kind, en["id"], en["mediaId"], titles, m.get("idMal")))
        return out

    def _set(self, entries, status):
        m = """mutation ($ids: [Int], $status: MediaListStatus) {
                 UpdateMediaListEntries(ids: $ids, status: $status) { id status } }"""
        done = []
        for part in chunks(entries, 50):
            self.gql(m, {"ids": [e["key"] for e in part], "status": status})
            done += part
            print(f"    AniList: {len(done)}/{len(entries)}")
        return done

    def move_to_hold(self, entries):
        return self._set(entries, "PAUSED")

    def move_back(self, entries):
        return self._set(entries, "CURRENT")


# --------------------------------------------------------------------------- #
# AniList, file mode: read your PUBLIC list by username (no client, no login),
# write a MAL-format XML that you upload at anilist.co/settings/import
# --------------------------------------------------------------------------- #
class AniListFile:
    API = "https://graphql.anilist.co"
    IMPORT_PAGE = "https://anilist.co/settings/import"
    STATUS = {"anime": ("Watching", "On-Hold"), "manga": ("Reading", "On-Hold")}

    def __init__(self, cfg, tokens):
        self.cfg = cfg

    def login(self, force=False):
        if not str(self.cfg.get("username", "")).strip():
            raise ApiError("AniList file mode: put your AniList username in config.json.")

    def fetch_current(self, kind):
        q = """
        query ($name: String, $type: MediaType) {
          MediaListCollection(userName: $name, type: $type, status_in: [CURRENT]) {
            lists { entries { id status mediaId progress progressVolumes score(format: POINT_10)
              startedAt { year month day } completedAt { year month day }
              media { idMal title { userPreferred romaji english native } synonyms } } }
          }
        }"""
        r = request("POST", self.API, json_body={"query": q, "variables": {
            "name": self.cfg["username"].strip(), "type": kind.upper()}})
        if r.get("errors"):
            raise ApiError(f"AniList: {r['errors']} - is your list public? (Otherwise use \"mode\": \"api\")")
        time.sleep(1.0)
        seen, out = set(), []
        for lst in r["data"]["MediaListCollection"]["lists"] or []:
            for en in lst["entries"] or []:
                if en["id"] in seen or en["status"] != "CURRENT":
                    continue
                seen.add(en["id"])
                m, t = en["media"], en["media"]["title"]
                titles = [t.get("userPreferred"), t.get("romaji"), t.get("english"), t.get("native")]
                titles += m.get("synonyms") or []
                out.append(make_entry("anilist", kind, en["id"], en["mediaId"], titles, m.get("idMal"), {
                    "progress": en.get("progress") or 0, "volumes": en.get("progressVolumes") or 0,
                    "score": en.get("score") or 0,
                    "started": en.get("startedAt") or {}, "completed": en.get("completedAt") or {}}))
        return out

    @staticmethod
    def _date(d):
        d = d or {}
        return f"{d.get('year') or 0:04d}-{d.get('month') or 0:02d}-{d.get('day') or 0:02d}"

    def _write(self, entries, status_index, suffix):
        usable = [e for e in entries if e["mal_id"]]
        skipped = [e for e in entries if not e["mal_id"]]
        files = []
        for kind in ("anime", "manga"):
            part = [e for e in usable if e["kind"] == kind]
            if not part:
                continue
            root = ET.Element("myanimelist")
            info = ET.SubElement(root, "myinfo")
            ET.SubElement(info, "user_export_type").text = "1" if kind == "anime" else "2"
            for e in part:
                x = e["extra"]
                el = ET.SubElement(root, kind)
                if kind == "anime":
                    ET.SubElement(el, "series_animedb_id").text = str(e["mal_id"])
                    ET.SubElement(el, "series_title").text = e["title"]
                    ET.SubElement(el, "my_watched_episodes").text = str(x.get("progress", 0))
                else:
                    ET.SubElement(el, "manga_mangadb_id").text = str(e["mal_id"])
                    ET.SubElement(el, "manga_title").text = e["title"]
                    ET.SubElement(el, "my_read_volumes").text = str(x.get("volumes", 0))
                    ET.SubElement(el, "my_read_chapters").text = str(x.get("progress", 0))
                ET.SubElement(el, "my_start_date").text = self._date(x.get("started"))
                ET.SubElement(el, "my_finish_date").text = self._date(x.get("completed"))
                ET.SubElement(el, "my_score").text = str(int(round(x.get("score") or 0)))
                ET.SubElement(el, "my_status").text = self.STATUS[kind][status_index]
                ET.SubElement(el, "update_on_import").text = "1"
            ET.indent(root)
            path = os.path.join(HERE, f"anilist_{kind}_{suffix}.xml")
            ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
            files.append(os.path.basename(path))
        return usable, skipped, files

    def move_to_hold(self, entries):
        self._write(entries, 0, "undo")
        usable, skipped, files = self._write(entries, 1, "IMPORT_ME")
        if files:
            print(f"    AniList: wrote {', '.join(files)}")
            print(f"    -> upload at {self.IMPORT_PAGE} (MyAnimeList import). *_undo.xml reverts it.")
        if skipped:
            print("    !! These have no MAL ID, so a file can't carry them - set them to Paused by hand:")
            for e in skipped:
                print(f"       - {e['title']} ({e['kind']})  https://anilist.co/{e['kind']}/{e['media_id']}")
        return usable

    def move_back(self, entries):
        _, _, files = self._write(entries, 0, "undo")
        print(f"    AniList: upload {', '.join(files)} at {self.IMPORT_PAGE} to revert.")
        return entries


# --------------------------------------------------------------------------- #
# MyAnimeList, option A: export file + MAL's own import page (no API client)
# --------------------------------------------------------------------------- #
class MALExport:
    TAGS = {  # kind: (id tag, title tag, active status, on-hold status)
        "anime": ("series_animedb_id", "series_title", "Watching", "On-Hold"),
        "manga": ("manga_mangadb_id", "manga_title", "Reading", "On-Hold"),
    }
    EXPORT_PAGE = "https://myanimelist.net/panel.php?go=export"
    IMPORT_PAGE = "https://myanimelist.net/import.php"

    def __init__(self, cfg, tokens):
        self.cfg = cfg
        self.files = {}     # kind -> (path, root element)
        self.elements = {}  # (kind, id) -> element
        self.jikan_last = 0.0

    def _find_file(self, kind):
        configured = (self.cfg.get("export_files") or {}).get(kind)
        if configured:
            p = configured if os.path.isabs(configured) else os.path.join(HERE, configured)
            return p if os.path.exists(p) else None
        found = glob.glob(os.path.join(HERE, f"{kind}list*.xml*"))
        found = [f for f in found if not f.endswith(("_IMPORT_ME.xml", "_undo.xml"))
                 and not os.path.basename(f).startswith(("mal_", "anilist_"))]
        return max(found, key=os.path.getmtime) if found else None

    def login(self, force=False):
        pass  # nothing to log in to

    def _load(self, kind):
        if kind in self.files:
            return self.files[kind][1]
        path = self._find_file(kind)
        if not path:
            raise ApiError(f"MAL: no {kind} export file found. Export it at {self.EXPORT_PAGE} "
                           f"and put the '{kind}list_....xml.gz' file in this folder.")
        opener = gzip.open if path.lower().endswith(".gz") else open
        with opener(path, "rb") as f:
            root = ET.fromstring(f.read())
        self.files[kind] = (path, root)
        id_tag = self.TAGS[kind][0]
        for el in root.findall(kind):
            self.elements[(kind, int(el.findtext(id_tag) or 0))] = el
        age = (time.time() - os.path.getmtime(path)) / 86400
        print(f"[MyAnimeList] using {os.path.basename(path)}"
              + (f"  (!! {age:.0f} days old - export a fresh one if you changed your list since)" if age > 2 else ""))
        return root

    def fetch_current(self, kind):
        root = self._load(kind)
        id_tag, title_tag, active, _ = self.TAGS[kind]
        out = []
        for el in root.findall(kind):
            if (el.findtext("my_status") or "").strip() not in (active, "1"):
                continue
            mid = int(el.findtext(id_tag) or 0)
            out.append(make_entry("mal", kind, mid, mid, [el.findtext(title_tag)], mid,
                                  {"can_lookup_titles": True}))
        return out

    def more_titles(self, e):
        """Other names via Jikan (free, read-only MAL mirror, no login)."""
        wait = 1.2 - (time.time() - self.jikan_last)
        if wait > 0:
            time.sleep(wait)
        self.jikan_last = time.time()
        try:
            d = request("GET", f"https://api.jikan.moe/v4/{e['kind']}/{e['media_id']}", retries=3)["data"]
        except (ApiError, KeyError, TypeError):
            return []
        titles = [t.get("title") for t in d.get("titles") or []]
        titles += [d.get("title_english"), d.get("title_japanese")] + (d.get("title_synonyms") or [])
        return [t for t in titles if t]

    def _write(self, entries, status_index, suffix):
        written = []
        for kind in ("anime", "manga"):
            part = [e for e in entries if e["kind"] == kind]
            if not part:
                continue
            root = self._load(kind)
            status = self.TAGS[kind][status_index]
            new = ET.Element("myanimelist")
            if root.find("myinfo") is not None:
                new.append(copy.deepcopy(root.find("myinfo")))
            for e in part:
                el = copy.deepcopy(self.elements[(kind, e["media_id"])])
                el.find("my_status").text = status
                upd = el.find("update_on_import")
                if upd is None:
                    upd = ET.SubElement(el, "update_on_import")
                upd.text = "1"  # tells MAL to overwrite the existing entry
                new.append(el)
            ET.indent(new)
            path = os.path.join(HERE, f"mal_{kind}_{suffix}.xml")
            ET.ElementTree(new).write(path, encoding="utf-8", xml_declaration=True)
            written.append(os.path.basename(path))
        return written

    def move_to_hold(self, entries):
        self._write(entries, 2, "undo")
        files = self._write(entries, 3, "IMPORT_ME")
        print(f"    MyAnimeList: wrote {', '.join(files)}")
        print(f"    -> upload at {self.IMPORT_PAGE} ('MyAnimeList Import'). "
              f"The matching *_undo.xml file reverts it.")
        return entries

    def move_back(self, entries):
        files = self._write(entries, 2, "undo")
        print(f"    MyAnimeList: upload {', '.join(files)} at {self.IMPORT_PAGE} to revert.")
        return entries


# --------------------------------------------------------------------------- #
# MyAnimeList, option B: official API (needs a MAL API client)
# --------------------------------------------------------------------------- #
class MALApi:
    API = "https://api.myanimelist.net/v2"
    AUTH = "https://myanimelist.net/v1/oauth2/authorize"
    TOKEN = "https://myanimelist.net/v1/oauth2/token"
    PORT = 8765
    REDIRECT = f"http://localhost:{PORT}/callback"
    ACTIVE = {"anime": "watching", "manga": "reading"}

    def __init__(self, cfg, tokens):
        self.cfg, self.tokens = cfg, tokens

    def _token_request(self, form):
        form = dict(form, client_id=self.cfg["client_id"])
        if self.cfg.get("client_secret"):
            form["client_secret"] = self.cfg["client_secret"]
        r = request("POST", self.TOKEN, form=form)
        self.tokens["mal"] = {"access_token": r["access_token"], "refresh_token": r.get("refresh_token"),
                              "expires_at": time.time() + int(r.get("expires_in", 3600)) - 60}
        save_json(TOKENS, self.tokens)

    def _wait_for_code(self, url, state):
        result = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                result.update({k: v[0] for k, v in q.items()})
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"<h2>Done - close this tab and go back to the script.</h2>")

            def log_message(self, *a):
                pass

        try:
            server = http.server.HTTPServer(("localhost", self.PORT), Handler)
        except OSError:
            server = None
        webbrowser.open(url)
        if server:
            server.timeout = 5
            deadline = time.time() + 300
            print("[MAL] Waiting for you to click 'Allow' in the browser (5 min)...")
            while "code" not in result and "error" not in result and time.time() < deadline:
                server.handle_request()
            server.server_close()
        if "code" not in result:
            pasted = input("[MAL] Paste the full address from the browser after clicking Allow: ").strip()
            result = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(pasted).query).items()}
        if result.get("error"):
            raise ApiError(f"MAL: authorization refused ({result['error']})")
        if result.get("state") and result["state"] != state:
            raise ApiError("MAL: state mismatch, try again.")
        if not result.get("code"):
            raise ApiError("MAL: no authorization code received.")
        return result["code"]

    def login(self, force=False):
        tok = self.tokens.get("mal")
        if tok and not force:
            if time.time() < tok.get("expires_at", 0):
                return
            if tok.get("refresh_token"):
                try:
                    self._token_request({"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]})
                    return
                except ApiError:
                    pass
        cid = str(self.cfg.get("client_id", "")).strip()
        if not cid or "PUT_" in cid:
            raise ApiError("MAL api mode: put your client_id in config.json, or set mode to \"export\".")
        verifier = secrets.token_urlsafe(96)[:128]
        state = secrets.token_urlsafe(16)
        url = self.AUTH + "?" + urllib.parse.urlencode({
            "response_type": "code", "client_id": cid, "code_challenge": verifier,
            "code_challenge_method": "plain", "state": state, "redirect_uri": self.REDIRECT})
        print("\n[MAL] A browser window opens. Log in if needed and click 'Allow'.")
        print(f"      If nothing opens, go to:\n      {url}")
        code = self._wait_for_code(url, state)
        self._token_request({"grant_type": "authorization_code", "code": code,
                             "code_verifier": verifier, "redirect_uri": self.REDIRECT})
        print("[MAL] logged in.")

    def _h(self):
        self.login()
        return {"Authorization": f"Bearer {self.tokens['mal']['access_token']}"}

    def fetch_current(self, kind):
        url = f"{self.API}/users/@me/{kind}list?" + urllib.parse.urlencode({
            "status": self.ACTIVE[kind], "limit": 1000, "nsfw": "true",
            "fields": "list_status,alternative_titles"})
        out = []
        while url:
            r = request("GET", url, headers=self._h())
            for item in r.get("data", []):
                n = item["node"]
                alt = n.get("alternative_titles") or {}
                titles = [n.get("title"), alt.get("en"), alt.get("ja")] + (alt.get("synonyms") or [])
                out.append(make_entry("mal", kind, n["id"], n["id"], titles, n["id"]))
            url = (r.get("paging") or {}).get("next")
            time.sleep(0.5)
        return out

    def _set(self, entries, status_for):
        done = []
        for i, e in enumerate(entries, 1):
            request("PATCH", f"{self.API}/{e['kind']}/{e['key']}/my_list_status",
                    headers=self._h(), form={"status": status_for(e["kind"])})
            done.append(e)
            if i % 10 == 0 or i == len(entries):
                print(f"    MyAnimeList: {i}/{len(entries)}")
            time.sleep(0.6)
        return done

    def move_to_hold(self, entries):
        return self._set(entries, lambda k: "on_hold")

    def move_back(self, entries):
        return self._set(entries, lambda k: self.ACTIVE[k])


# --------------------------------------------------------------------------- #
# Kitsu  (JSON:API; email + password, no client needed)
# --------------------------------------------------------------------------- #
class Kitsu:
    def __init__(self, cfg, tokens):
        self.cfg, self.tokens = cfg, tokens
        self.base = (cfg.get("base_url") or "https://kitsu.app").rstrip("/")
        self.user_id = None

    def _token(self, form):
        r = request("POST", f"{self.base}/api/oauth/token", form=form)
        self.tokens["kitsu"] = {"access_token": r["access_token"], "refresh_token": r.get("refresh_token"),
                                "expires_at": time.time() + int(r.get("expires_in", 86400)) - 300}
        save_json(TOKENS, self.tokens)

    def login(self, force=False):
        tok = self.tokens.get("kitsu")
        if tok and not force:
            if time.time() < tok.get("expires_at", 0):
                return
            if tok.get("refresh_token"):
                try:
                    self._token({"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]})
                    return
                except ApiError:
                    pass
        email = ask_secret("[Kitsu] Email", self.cfg, "email")
        pw = ask_secret("[Kitsu] Password", self.cfg, "password", hidden=True)
        self._token({"grant_type": "password", "username": email, "password": pw})
        print("[Kitsu] logged in.")

    def _h(self):
        self.login()
        return {"Authorization": f"Bearer {self.tokens['kitsu']['access_token']}",
                "Accept": "application/vnd.api+json"}

    def whoami(self):
        if self.user_id is None:
            r = request("GET", f"{self.base}/api/edge/users?filter[self]=true", headers=self._h())
            if not r.get("data"):
                raise ApiError("Kitsu: couldn't find your user.")
            self.user_id = r["data"][0]["id"]
            print(f"[Kitsu] user: {r['data'][0]['attributes'].get('name')}")
        return self.user_id

    def fetch_current(self, kind):
        url = f"{self.base}/api/edge/library-entries?" + urllib.parse.urlencode({
            "filter[userId]": self.whoami(), "filter[kind]": kind, "filter[status]": "current",
            "include": f"{kind},{kind}.mappings", "page[limit]": 100})
        out = []
        while url:
            r = request("GET", url, headers=self._h())
            inc = {(i["type"], i["id"]): i for i in r.get("included") or []}
            for en in r.get("data") or []:
                rel = ((en.get("relationships") or {}).get(kind) or {}).get("data") or {}
                media = inc.get((rel.get("type"), rel.get("id"))) or {}
                a = media.get("attributes") or {}
                titles = [a.get("canonicalTitle")] + list((a.get("titles") or {}).values())
                titles += a.get("abbreviatedTitles") or []
                mal = None
                maps = ((media.get("relationships") or {}).get("mappings") or {}).get("data") or []
                for mref in maps:
                    ma = (inc.get((mref["type"], mref["id"])) or {}).get("attributes") or {}
                    if ma.get("externalSite") == f"myanimelist/{kind}" and str(ma.get("externalId", "")).isdigit():
                        mal = int(ma["externalId"])
                out.append(make_entry("kitsu", kind, en["id"], int(rel.get("id") or 0), titles, mal))
            url = (r.get("links") or {}).get("next")
            time.sleep(0.5)
        return out

    def _set(self, entries, status):
        done = []
        for i, e in enumerate(entries, 1):
            request("PATCH", f"{self.base}/api/edge/library-entries/{e['key']}", headers=self._h(),
                    json_body={"data": {"type": "libraryEntries", "id": str(e["key"]),
                                        "attributes": {"status": status}}},
                    content_type="application/vnd.api+json")
            done.append(e)
            if i % 10 == 0 or i == len(entries):
                print(f"    Kitsu: {i}/{len(entries)}")
            time.sleep(0.5)
        return done

    def move_to_hold(self, entries):
        return self._set(entries, "on_hold")

    def move_back(self, entries):
        return self._set(entries, "current")


# --------------------------------------------------------------------------- #
# MangaUpdates  (username + password)
# --------------------------------------------------------------------------- #
class MangaUpdates:
    API = "https://api.mangaupdates.com/v1"

    def __init__(self, cfg, tokens):
        self.cfg, self.session = cfg, None
        self.reading_id = int(cfg.get("reading_list_id", 0))
        self.hold_id = int(cfg.get("on_hold_list_id", 4))

    def login(self, force=False):
        if self.session and not force:
            return
        user = ask_secret("[MangaUpdates] Username", self.cfg, "username")
        pw = ask_secret("[MangaUpdates] Password", self.cfg, "password", hidden=True)
        r = request("PUT", f"{self.API}/account/login", json_body={"username": user, "password": pw})
        try:
            self.session = r["context"]["session_token"]
        except (KeyError, TypeError):
            raise ApiError(f"MangaUpdates: login failed: {r}")
        print(f"[MangaUpdates] logged in as {user}")

    def _h(self):
        self.login()
        return {"Authorization": f"Bearer {self.session}"}

    def fetch_current(self, kind):
        if kind != "manga":
            return []
        out, page = [], 1
        while True:
            r = request("POST", f"{self.API}/lists/{self.reading_id}/search",
                        headers=self._h(), json_body={"page": page, "perpage": 100})
            results = r.get("results") or []
            for item in results:
                rec = item.get("record", item)
                s = rec.get("series") or {}
                if s.get("id"):
                    out.append(make_entry("mu", "manga", s["id"], s["id"], [s.get("title")], None,
                                          {"status": rec.get("status"), "can_lookup_titles": True}))
            if not results or page * 100 >= int(r.get("total_hits") or 0):
                break
            page += 1
            time.sleep(0.5)
        return out

    def more_titles(self, e):
        try:
            s = request("GET", f"{self.API}/series/{e['media_id']}", retries=3)
        except ApiError:
            return []
        time.sleep(0.5)
        return [s.get("title")] + [a.get("title") for a in s.get("associated") or []]

    def _move(self, entries, list_id):
        done = []
        for part in chunks(entries, 50):
            body = []
            for e in part:
                item = {"series": {"id": e["key"]}, "list_id": list_id}
                if e["extra"].get("status"):
                    item["status"] = e["extra"]["status"]  # keep chapter/volume progress
                body.append(item)
            request("POST", f"{self.API}/lists/series/update", headers=self._h(), json_body=body)
            done += part
            print(f"    MangaUpdates: {len(done)}/{len(entries)}")
            time.sleep(1.0)
        return done

    def move_to_hold(self, entries):
        return self._move(entries, self.hold_id)

    def move_back(self, entries):
        return self._move(entries, self.reading_id)


# --------------------------------------------------------------------------- #
# keep.txt + matching across sites
# --------------------------------------------------------------------------- #
KEEP_TEMPLATE = """\
# Titles you are ACTIVELY reading/watching - these stay where they are.
# Everything else that's currently Reading/Watching gets moved to On Hold.
#
# One title per line. Any name works (romaji, English, Japanese); case, spaces
# and punctuation don't matter. A title kept on one site is kept on the others too.
# Easiest: run "python onhold.py list", then copy lines from current.txt into here.
# Lines starting with # are ignored.

"""
TAG_RE = re.compile(r"^(.*?)\s*\[(anilist|mal|kitsu|mu)\s+(anime|manga)\s+(\d+)\]\s*$", re.I)


class Keep:
    def __init__(self):
        self.lines = []  # (raw, normalized title, (site, kind, id) or None)
        if not os.path.exists(KEEP):
            with open(KEEP, "w", encoding="utf-8") as f:
                f.write(KEEP_TEMPLATE)
        with open(KEEP, encoding="utf-8-sig") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                m = TAG_RE.match(line)
                if m:
                    self.lines.append((line, norm(m.group(1)),
                                       (m.group(2).lower(), m.group(3).lower(), int(m.group(4)))))
                else:
                    self.lines.append((line, norm(line), None))
        self.matched = set()

    def keeps(self, e):
        ident = (e["site"], e["kind"], e["media_id"])
        names = {norm(t) for t in e["titles"]} - {""}
        hit = False
        for raw, n, i in self.lines:
            if (i and i == ident) or (n and n in names):
                self.matched.add(raw)
                hit = True
        return hit

    def unmatched(self):
        return [raw for raw, _, _ in self.lines if raw not in self.matched]


def decide(entries, keep, sites, lookup_limit=300):
    """Mark entries e['keep'] = 'list' (in keep.txt), 'linked' (same title / MAL id
    as a kept entry on another site) or None (-> On Hold)."""
    for e in entries:
        e["keep"] = "list" if keep.keeps(e) else None

    def link():
        while True:
            kept = [e for e in entries if e["keep"]]
            mal = {(e["kind"], e["mal_id"]) for e in kept if e["mal_id"]}
            names = {(e["kind"], norm(t)) for e in kept for t in e["titles"] if norm(t)}
            changed = False
            for e in entries:
                if e["keep"]:
                    continue
                if (e["kind"], e["mal_id"]) in mal or any((e["kind"], norm(t)) in names for t in e["titles"]):
                    e["keep"] = "linked"
                    changed = True
            if not changed:
                return

    link()
    # Still keep.txt lines without a match? Look up other names of the remaining
    # entries (MAL export via Jikan, MangaUpdates via its own API) until they're found.
    todo = [e for e in entries if not e["keep"] and e["extra"].get("can_lookup_titles")
            and hasattr(sites.get(e["site"]), "more_titles")]
    if keep.unmatched() and todo and lookup_limit > 0:
        print(f"\nSome keep.txt lines didn't match yet - looking up other names "
              f"(up to {min(len(todo), lookup_limit)} entries, stops as soon as all are found)...")
        cache = load_json(TITLE_CACHE, {})
        for i, e in enumerate(todo[:lookup_limit], 1):
            if not keep.unmatched():
                break
            ck = f"{e['site']}:{e['kind']}:{e['media_id']}"
            if ck not in cache:
                cache[ck] = sites[e["site"]].more_titles(e)
                if i % 10 == 0:
                    save_json(TITLE_CACHE, cache)
            e["titles"] = list(dict.fromkeys(e["titles"] + [t.strip() for t in cache[ck] if t and t.strip()]))
            if keep.keeps(e):
                e["keep"] = "list"
                link()
            if i % 20 == 0:
                print(f"    checked {i}...")
        save_json(TITLE_CACHE, cache)
    link()


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #
def load_config():
    if not os.path.exists(CONFIG):
        if os.path.exists(CONFIG_EXAMPLE):
            shutil.copy(CONFIG_EXAMPLE, CONFIG)
        print("I created config.json - open it, fill it in (see README.md), then run again.")
        sys.exit(1)
    return load_json(CONFIG, {})


def build_sites(cfg, only):
    tokens = load_json(TOKENS, {})
    sites = {}
    al = cfg.get("anilist", {})
    if al.get("enabled"):
        sites["anilist"] = (AniListFile if al.get("mode", "api") == "file" else AniList)(al, tokens)
    mal = cfg.get("myanimelist", {})
    if mal.get("enabled"):
        sites["mal"] = (MALApi if mal.get("mode", "export") == "api" else MALExport)(mal, tokens)
    if cfg.get("kitsu", {}).get("enabled"):
        sites["kitsu"] = Kitsu(cfg["kitsu"], tokens)
    if cfg.get("mangaupdates", {}).get("enabled"):
        sites["mu"] = MangaUpdates(cfg["mangaupdates"], tokens)
    if only:
        sites = {k: v for k, v in sites.items() if k in only}
    if not sites:
        print("No sites enabled. Check config.json (and --only).")
        sys.exit(1)
    return sites


def fetch_all(sites, types):
    entries = []
    for key, site in sites.items():
        try:
            site.login()
            for kind in types:
                got = site.fetch_current(kind)
                if got or key != "mu":
                    print(f"[{SITE_NAMES[key]}] {len(got)} {kind} currently in progress")
                entries += got
        except ApiError as e:
            print(f"\n!! {SITE_NAMES[key]} failed: {e}\n   Skipping this site.\n")
    return entries


def cmd_login(sites):
    for key, site in sites.items():
        try:
            site.login(force=True)
            if hasattr(site, "whoami"):
                site.whoami()
        except ApiError as e:
            print(f"!! {SITE_NAMES[key]}: {e}")


def cmd_list(sites, types):
    entries = fetch_all(sites, types)
    with open(CURRENT, "w", encoding="utf-8") as f:
        f.write("# Everything you're currently reading/watching.\n"
                "# Copy the lines you want to KEEP active into keep.txt\n"
                "# (one site is enough - the same title on other sites is kept automatically).\n\n")
        for key in sites:
            for kind in types:
                group = sorted((e for e in entries if e["site"] == key and e["kind"] == kind),
                               key=lambda e: e["title"].casefold())
                if group:
                    f.write(f"# ===== {SITE_NAMES[key]} - {kind} ({len(group)}) =====\n")
                    for e in group:
                        f.write(f"{e['title']}  {tag(e)}\n")
                    f.write("\n")
    print(f"\nWrote {len(entries)} entries to {CURRENT}")


def apply_moves(sites, entries, move):
    """Move the given entries to On Hold, site by site. Saves a backup + undo file."""
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    save_json(os.path.join(BACKUPS, f"before-{ts}.json"), entries)
    moved = []
    for key, site in sites.items():
        todo = [e for e in move if e["site"] == key]
        if not todo:
            continue
        print(f"[{SITE_NAMES[key]}] moving {len(todo)} to On Hold...")
        try:
            moved += site.move_to_hold(todo)
        except ApiError as e:
            print(f"!! {SITE_NAMES[key]} stopped with an error: {e}")
        finally:
            save_json(UNDO, {"time": ts, "entries": moved})
    return moved, ts


def undo_moves(sites):
    data = load_json(UNDO, None)
    if not data or not data.get("entries"):
        return [], []
    entries = [e for e in data["entries"] if e["site"] in sites]
    restored = []
    for key, site in sites.items():
        todo = [e for e in entries if e["site"] == key]
        if todo:
            print(f"[{SITE_NAMES[key]}] moving {len(todo)} back...")
            try:
                site.login()
                restored += site.move_back(todo)
            except ApiError as e:
                print(f"!! {SITE_NAMES[key]}: {e}")
    left = [e for e in data["entries"] if e not in restored]
    save_json(UNDO, {"time": data["time"], "entries": left})
    return restored, left


def cmd_run(sites, types, apply, yes):
    keep = Keep()
    if not keep.lines:
        print(f"keep.txt is empty - that would put EVERYTHING on hold.\n"
              f"Add the titles you're actively on to {KEEP} first (tip: python onhold.py list).")
        if apply:
            return
    entries = fetch_all(sites, types)
    decide(entries, keep, sites)
    move = [e for e in entries if not e["keep"]]

    print()
    for key in sites:
        group = [e for e in entries if e["site"] == key]
        if not group:
            continue
        s = sorted((e for e in group if e["keep"]), key=lambda e: e["title"].casefold())
        m = sorted((e for e in group if not e["keep"]), key=lambda e: e["title"].casefold())
        print(f"===== {SITE_NAMES[key]}: keep {len(s)}, move to On Hold {len(m)} =====")
        for e in s:
            note = "   (same as a kept title on another site)" if e["keep"] == "linked" else ""
            print(f"  KEEP  {e['title']}  ({e['kind']}){note}")
        for e in m:
            print(f"  HOLD  {e['title']}  ({e['kind']})")
        print()

    missing = keep.unmatched()
    if missing:
        all_titles = list({t for e in entries for t in e["titles"]})
        print("!! These keep.txt lines didn't match anything you're currently reading/watching:")
        for raw in missing:
            close = difflib.get_close_matches(TAG_RE.sub(r"\1", raw), all_titles, n=2, cutoff=0.6)
            print(f"   - {raw}" + (f"   (did you mean: {' / '.join(close)}?)" if close else ""))
        print()

    if not apply:
        print(f"DRY RUN - nothing changed. {len(move)} entries would go On Hold.")
        print("If this looks right, run:  python onhold.py run --apply")
        return
    if not move:
        print("Nothing to move.")
        return
    if not yes and input(f"Move {len(move)} entries to On Hold? Type yes to continue: ").strip().lower() != "yes":
        print("Cancelled, nothing changed.")
        return

    moved, ts = apply_moves(sites, entries, move)
    print(f"\nDone: {len(moved)} handled. Backup in backups/. Undo: python onhold.py undo")
    if isinstance(sites.get("mal"), MALExport) and any(e["site"] == "mal" for e in moved):
        print("Don't forget: MyAnimeList only changes once you upload the mal_*_IMPORT_ME.xml file(s).")
    if isinstance(sites.get("anilist"), AniListFile) and any(e["site"] == "anilist" for e in moved):
        print("Don't forget: AniList only changes once you upload the anilist_*_IMPORT_ME.xml file(s).")


def cmd_undo(sites, yes):
    data = load_json(UNDO, None)
    if not data or not data.get("entries"):
        print("Nothing to undo.")
        return
    print(f"Undo the run from {data['time']}: move {len(data['entries'])} entries back to Reading/Watching.")
    if not yes and input("Type yes to continue: ").strip().lower() != "yes":
        print("Cancelled.")
        return
    restored, left = undo_moves(sites)
    print(f"Restored {len(restored)}." + (f" {len(left)} still in the undo file." if left else ""))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["login", "list", "run", "undo"])
    p.add_argument("--apply", action="store_true", help="actually make changes (run)")
    p.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    p.add_argument("--only", help="comma list: anilist,mal,kitsu,mu")
    p.add_argument("--types", help="comma list: anime,manga")
    a = p.parse_args()

    cfg = load_config()
    only = [s.strip().lower() for s in a.only.split(",")] if a.only else None
    types = [t.strip().lower() for t in (a.types.split(",") if a.types else cfg.get("types", ["anime", "manga"]))]
    types = [t for t in types if t in ("anime", "manga")] or ["anime", "manga"]
    sites = build_sites(cfg, only)
    try:
        {"login": lambda: cmd_login(sites),
         "list": lambda: cmd_list(sites, types),
         "run": lambda: cmd_run(sites, types, a.apply, a.yes),
         "undo": lambda: cmd_undo(sites, a.yes)}[a.command]()
    except KeyboardInterrupt:
        print("\nStopped.")
    except ApiError as e:
        print(f"\n!! {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
