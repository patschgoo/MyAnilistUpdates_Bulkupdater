#!/usr/bin/env python3
"""
OnHold app - a window for onhold.py that opens in your browser.
Everything runs on your own PC; nothing is sent anywhere except to the list sites.

  python onhold_app.py            start the app
  python onhold_app.py --demo     try it with made-up sample data (changes nothing)
  python onhold_app.py --lan      also reachable from your phone on the same Wi-Fi
"""
import argparse
import gzip
import http.server
import json
import mimetypes
import os
import queue
import random
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
import types
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime

import onhold as oh

APP_DIR = os.path.join(oh.BUNDLE, "app")
SITE_URL = {
    "anilist": "https://anilist.co/{kind}/{id}",
    "mal": "https://myanimelist.net/{kind}/{id}",
    "kitsu": "https://kitsu.app/{kind}/{id}",
}


# --------------------------------------------------------------------------- #
# background job + prompts (passwords, tokens) shown as a dialog in the app
# --------------------------------------------------------------------------- #
class Job:
    def __init__(self):
        self.name, self.running, self.done = "", False, False
        self.log, self.prompt, self.error, self.result = [], None, None, None
        self.answers = queue.Queue()


JOB = Job()
STATE = {"entries": None, "sites": None, "applied": None}
LOCK = threading.Lock()


class LogWriter:
    def write(self, s):
        if s:
            JOB.log.append(s)
            if sys.__stdout__:
                sys.__stdout__.write(s)

    def flush(self):
        pass


def ask(text, hidden=False):
    JOB.prompt = {"id": time.time(), "text": text.strip(), "hidden": hidden}
    value = JOB.answers.get()
    JOB.prompt = None
    if value is None:
        raise oh.ApiError("Cancelled.")
    return value


oh.input = lambda text="": ask(text)                                    # used by onhold.py
oh.getpass = types.SimpleNamespace(getpass=lambda text="": ask(text, True))


def start_job(name, fn):
    global JOB
    if JOB.running:
        return False
    JOB = Job()
    JOB.name, JOB.running = name, True

    def run():
        sys.stdout = LogWriter()
        try:
            JOB.result = fn()
        except SystemExit:
            JOB.error = "Turn on at least one site under 'Connect sites'."
        except oh.ApiError as e:
            JOB.error = str(e)
        except Exception as e:  # show anything unexpected instead of hanging
            JOB.error = f"{type(e).__name__}: {e}"
        finally:
            sys.stdout = sys.__stdout__
            JOB.running, JOB.done = False, True

    threading.Thread(target=run, daemon=True).start()
    return True


# --------------------------------------------------------------------------- #
# logic
# --------------------------------------------------------------------------- #
def get_config():
    if not os.path.exists(oh.CONFIG):
        shutil.copy(oh.CONFIG_EXAMPLE, oh.CONFIG)
    return oh.load_json(oh.CONFIG, {})


def types_from(cfg):
    t = [x for x in cfg.get("types", ["anime", "manga"]) if x in ("anime", "manga")]
    return t or ["anime", "manga"]


def group_entries(entries):
    """Same work on several sites -> one row (linked by MAL id or a shared name)."""
    parent = list(range(len(entries)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen = {}
    for i, e in enumerate(entries):
        keys = [(e["kind"], "mal", e["mal_id"])] if e["mal_id"] else []
        keys += [(e["kind"], "t", oh.norm(t)) for t in e["titles"] if oh.norm(t)]
        for k in keys:
            if k in seen:
                parent[find(i)] = find(seen[k])
            else:
                seen[k] = i
    groups = {}
    for i in range(len(entries)):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def b36(n):
    s, chars = "", "0123456789abcdefghijklmnopqrstuvwxyz"
    while n:
        n, r = divmod(n, 36)
        s = chars[r] + s
    return s or "0"


def entry_url(e):
    if e["site"] == "mu":
        return f"https://www.mangaupdates.com/series/{b36(int(e['media_id']))}"
    return SITE_URL[e["site"]].format(kind=e["kind"], id=e["media_id"])


def site_method(key, site):
    if isinstance(site, (oh.MALExport, oh.AniListFile)):
        return "file"
    return "direct"


def match_keep(entries, sites, lookups=False):
    """Mark which entries stay active; returns the keep-list lines that match nothing, with suggestions."""
    keep = oh.Keep()
    oh.decide(entries, keep, sites, lookup_limit=300 if lookups else 0)
    unmatched = keep.unmatched()
    all_titles = list({t for e in entries for t in e["titles"]})
    import difflib
    suggest = {raw: difflib.get_close_matches(oh.TAG_RE.sub(r"\1", raw), all_titles, n=2, cutoff=0.6)
               for raw in unmatched}
    return {"unmatched": unmatched, "suggest": suggest}


def redecide(lookups=False):
    if STATE["entries"] is not None:
        STATE.update(match_keep(STATE["entries"], STATE["sites"], lookups))


def do_scan():
    cfg = get_config()
    sites = oh.build_sites(cfg, None)
    entries = oh.fetch_all(sites, types_from(cfg))
    matched = match_keep(entries, sites, lookups=True)  # before the app can see the new rows
    with LOCK:
        STATE.update(entries=entries, sites=sites, applied=None, **matched)
    print(f"\nLoaded {len(entries)} entries.")


def do_apply():
    entries, sites = STATE["entries"], STATE["sites"]
    move = [e for e in entries if not e["keep"]]
    moved, ts = oh.apply_moves(sites, entries, move)
    STATE["applied"] = {"time": ts, "count": len(moved),
                        "by_site": {k: sum(1 for e in moved if e["site"] == k) for k in sites}}
    print(f"\nDone: {len(moved)} handled.")


def do_undo():
    cfg = get_config()
    sites = oh.build_sites(cfg, None)
    restored, left = oh.undo_moves(sites)
    print(f"\nRestored {len(restored)}." + (f" {len(left)} still in the undo file." if left else ""))
    STATE["entries"] = None


def do_login():
    oh.cmd_login(oh.build_sites(get_config(), None))
    print("\nSign-in finished.")


# --------------------------------------------------------------------------- #
# updates: the release workflow stamps VERSION; the app checks GitHub's latest release
# --------------------------------------------------------------------------- #
VERSION = "dev"
REPO = "patschgoo/MyAnilistUpdates_Bulkupdater"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
INSTALL_UPDATE = None  # the Android app sets this to its own installer
UPDATE_INFO = {}


def version_tuple(v):
    try:
        return tuple(int(x) for x in v.lstrip("v").split("."))
    except ValueError:
        return (0,)


def update_asset():
    """Which release file updates this copy of OnHold, or None if it can't update itself."""
    if ANDROID:
        return "OnHold.apk"
    if getattr(sys, "frozen", False) and sys.platform == "win32":
        return "OnHold-demo.exe" if "demo" in os.path.basename(sys.executable).lower() else "OnHold.exe"
    return None


def check_update():
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                                 headers={"User-Agent": oh.UA, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        rel = json.load(r)
    tag = rel.get("tag_name", "")
    want = update_asset()
    asset = next((a for a in rel.get("assets", []) if a["name"] == want), None)
    newer = VERSION == "dev" or version_tuple(tag) > version_tuple(VERSION)
    UPDATE_INFO.clear()
    UPDATE_INFO.update({"current": VERSION, "latest": tag, "newer": newer, "page": rel.get("html_url") or RELEASES_PAGE,
                        "can_install": bool(asset), "url": asset and asset["browser_download_url"],
                        "size": asset and asset["size"]})
    return dict(UPDATE_INFO)


def do_update():
    info = check_update()
    if not info["newer"]:
        print(f"You already have the latest version ({VERSION}).")
        return
    if not info["can_install"]:
        raise oh.ApiError("This copy can't update itself. Download the new version from the releases page.")
    name = update_asset()
    path = os.path.join(oh.HERE, name + ".download")
    print(f"Downloading {name} {info['latest']}...")
    req = urllib.request.Request(info["url"], headers={"User-Agent": oh.UA})
    with urllib.request.urlopen(req, timeout=60) as r, open(path, "wb") as f:
        total, done, step = info["size"] or 0, 0, 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if total and done * 10 // total > step:
                step = done * 10 // total
                print(f"  {step * 10}%")
    if info["size"] and os.path.getsize(path) != info["size"]:
        os.remove(path)
        raise oh.ApiError("The download was incomplete. Try again.")
    oh.save_json(os.path.join(oh.HERE, "update_pending.json"), {"version": info["latest"]})
    print("Installing...")
    if INSTALL_UPDATE:
        INSTALL_UPDATE(path)
    else:
        swap_exe(path)


def swap_exe(path):
    """Windows: a running .exe can be renamed but not overwritten, so move it aside and restart."""
    exe = sys.executable
    old = exe + ".old"
    if os.path.exists(old):
        os.remove(old)
    os.replace(exe, old)
    os.replace(path, exe)
    print("Updated. OnHold restarts in a new window; you can close this one.")
    # A fresh, independent OnHold: PyInstaller would otherwise reuse this run's unpack folder,
    # and its job object would close the new process together with this one.
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    try:
        subprocess.Popen([exe] + sys.argv[1:], env=env,
                         creationflags=flags | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0))
    except OSError:
        subprocess.Popen([exe] + sys.argv[1:], env=env, creationflags=flags)
    threading.Timer(1.5, lambda: os._exit(0)).start()


def updated_note():
    """'Updated to vX' once, the first time the new version runs."""
    p = os.path.join(oh.HERE, "update_pending.json")
    pending = oh.load_json(p, None)
    if not pending:
        return None
    os.remove(p)
    if getattr(sys, "frozen", False) and os.path.exists(sys.executable + ".old"):
        try:
            os.remove(sys.executable + ".old")
        except OSError:
            pass
    return pending["version"] if pending.get("version") == VERSION else None


def toggle(group_ids):
    """Flip a whole row (one work on all its sites) between 'stays active' and 'on hold'."""
    entries = STATE["entries"]
    group = [entries[i] for i in group_ids]
    with open(oh.KEEP, encoding="utf-8-sig") as f:
        lines = f.read().splitlines()
    if any(e["keep"] for e in group):
        idents = {(e["site"], e["kind"], e["media_id"]) for e in group}
        names = {oh.norm(t) for e in group for t in e["titles"]}

        def matches(line):
            s = line.strip()
            if not s or s.startswith("#"):
                return False
            m = oh.TAG_RE.match(s)
            if m and (m.group(2).lower(), m.group(3).lower(), int(m.group(4))) in idents:
                return True
            return oh.norm(m.group(1) if m else s) in names

        lines = [l for l in lines if not matches(l)]
    else:
        e = group[0]
        lines.append(f"{e['title']}  {oh.tag(e)}")
    with open(oh.KEEP, "w", encoding="utf-8") as f:
        f.write("\n".join(lines).rstrip("\n") + "\n")
    redecide()


def list_files():
    out = []
    for name in sorted(os.listdir(oh.HERE)):
        if name.endswith(("_IMPORT_ME.xml", "_undo.xml")):
            site = "AniList" if name.startswith("anilist_") else "MyAnimeList"
            out.append({"name": name, "site": site, "undo": name.endswith("_undo.xml"),
                        "kind": "anime" if "_anime_" in name else "manga",
                        "import_page": oh.AniListFile.IMPORT_PAGE if site == "AniList" else oh.MALExport.IMPORT_PAGE,
                        "time": datetime.fromtimestamp(os.path.getmtime(os.path.join(oh.HERE, name))).strftime("%d %b, %H:%M")})
    return out


def state():
    cfg = get_config()
    with open(oh.KEEP, "a+", encoding="utf-8") as f:
        pass
    keep_lines = [l.strip() for l in open(oh.KEEP, encoding="utf-8-sig") if l.strip() and not l.strip().startswith("#")]
    rows, entries, sites = [], STATE["entries"], STATE["sites"] or {}
    if entries is not None:
        for ids in group_entries(entries):
            g = [entries[i] for i in ids]
            first = sorted(g, key=lambda e: ["anilist", "kitsu", "mal", "mu"].index(e["site"]))[0]
            names = list(dict.fromkeys(t for e in g for t in e["titles"]))
            rows.append({
                "ids": ids, "title": first["title"], "kind": first["kind"],
                "alt": [n for n in names if n != first["title"]][:2],
                "keep": "list" if any(e["keep"] == "list" for e in g) else ("linked" if any(e["keep"] for e in g) else None),
                "sites": [{"site": e["site"], "url": entry_url(e), "keep": e["keep"]} for e in g],
            })
        rows.sort(key=lambda r: r["title"].casefold())
    per_site = {}
    if entries is not None:
        for k, s in sites.items():
            mine = [e for e in entries if e["site"] == k]
            per_site[k] = {"name": oh.SITE_NAMES[k], "method": site_method(k, s),
                           "keep": sum(1 for e in mine if e["keep"]), "hold": sum(1 for e in mine if not e["keep"])}
    undo = oh.load_json(oh.UNDO, None)
    return {
        "config": cfg, "keep_lines": keep_lines, "rows": rows if entries is not None else None,
        "per_site": per_site, "unmatched": STATE.get("unmatched", []), "suggest": STATE.get("suggest", {}),
        "applied": STATE["applied"], "files": list_files(),
        "undo": {"time": undo["time"], "count": len(undo["entries"])} if undo and undo.get("entries") else None,
        "job": job_view(), "demo": DEMO, "android": ANDROID, "version": VERSION, "updated": UPDATED,
    }


def job_view():
    return {"name": JOB.name, "running": JOB.running, "done": JOB.done, "error": JOB.error,
            "log": "".join(JOB.log)[-6000:], "prompt": JOB.prompt}


# --------------------------------------------------------------------------- #
# web server
# --------------------------------------------------------------------------- #
class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _file(self, path, download=False):
        if not os.path.isfile(path):
            return self._send(404, {"error": "not found"})
        with open(path, "rb") as f:
            data = f.read()
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{os.path.basename(path)}"')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/":
            return self._file(os.path.join(APP_DIR, "index.html"))
        if path.startswith("/fonts/"):
            return self._file(os.path.join(APP_DIR, "fonts", os.path.basename(path)))
        if path.startswith("/files/"):
            name = os.path.basename(urllib.parse.unquote(path))
            if any(f["name"] == name for f in list_files()):
                return self._file(os.path.join(oh.HERE, name), download=True)
            return self._send(404, {"error": "not found"})
        if path == "/api/state":
            with LOCK:
                return self._send(200, state())
        if path == "/api/job":
            return self._send(200, job_view())
        if path == "/api/update":
            try:
                return self._send(200, check_update())
            except Exception as e:
                return self._send(502, {"error": f"Couldn't check for updates: {e}", "page": RELEASES_PAGE})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        jobs = {"/api/scan": ("scan", do_scan), "/api/apply": ("apply", do_apply),
                "/api/undo": ("undo", do_undo), "/api/login": ("login", do_login),
                "/api/update": ("update", do_update)}
        if path in jobs:
            if path == "/api/apply" and STATE["entries"] is None:
                return self._send(400, {"error": "Load your lists first."})
            ok = start_job(*jobs[path])
            return self._send(200 if ok else 409, job_view())
        if path == "/api/diag":  # test hook: the Android smoke test reads page measurements from the log
            print("DIAG", json.dumps(body), flush=True)
            return self._send(200, {"ok": True})
        if path == "/api/answer":
            JOB.answers.put(body.get("value"))
            return self._send(200, {"ok": True})
        with LOCK:
            if path == "/api/config":
                cfg = get_config()
                for k, v in (body.get("config") or {}).items():
                    cfg[k] = {**cfg.get(k, {}), **v} if isinstance(v, dict) else v
                oh.save_json(oh.CONFIG, cfg)
                return self._send(200, state())
            if path == "/api/toggle" and STATE["entries"] is not None:
                toggle(body["ids"])
                return self._send(200, state())
            if path == "/api/keep":
                lines = [l.strip() for l in body.get("lines", []) if l.strip()]
                with open(oh.KEEP, "w", encoding="utf-8") as f:
                    f.write(oh.KEEP_TEMPLATE + "\n".join(lines) + "\n")
                redecide()
                return self._send(200, state())
        self._send(404, {"error": "not found"})


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


# --------------------------------------------------------------------------- #
# demo mode: sample data, nothing touches the real sites
# --------------------------------------------------------------------------- #
DEMO = False
ANDROID = False  # set by the Android app (android/onhold_android)
UPDATED = None  # version just updated to, shown once
DEMO_AL = {
    "ANIME": [("Sousou no Frieren", "Frieren: Beyond Journey's End", "葬送のフリーレン", 52991, 154587),
              ("ONE PIECE", "ONE PIECE", "ワンピース", 21, 21),
              ("Dandadan", "DAN DA DAN", "ダンダダン", 57334, 171018),
              ("Kaijuu 8-gou", "Kaiju No. 8", "怪獣８号", 52588, 163132),
              ("Ore dake Level Up na Ken", "Solo Leveling", "俺だけレベルアップな件", 52299, 151807),
              ("Blue Lock", "Blue Lock", "ブルーロック", 49596, 137822),
              ("Kusuriya no Hitorigoto", "The Apothecary Diaries", "薬屋のひとりごと", 54492, 161645),
              ("Dr. STONE", "Dr. STONE", "ドクターストーン", 38691, 105333),
              ("Boku no Hero Academia", "My Hero Academia", "僕のヒーローアカデミア", 31964, 21459),
              ("Mushoku no Tensei", "Mushoku Tensei: Jobless Reincarnation", "無職転生", 39535, 108465)],
    "MANGA": [("Chainsaw Man", "Chainsaw Man", "チェンソーマン", 116778, 105778),
              ("Kagurabachi", "Kagurabachi", "カグラバチ", 160219, 158927),
              ("Berserk", "Berserk", "ベルセルク", 2, 30002),
              ("Vagabond", "Vagabond", "バガボンド", 656, 30656),
              ("Sakamoto Days", "Sakamoto Days", "サカモトデイズ", 131334, 131334),
              ("Tongari Boushi no Atelier", "Witch Hat Atelier", "とんがり帽子のアトリエ", 97489, 97489),
              ("Ao no Hako", "Blue Box", "アオのハコ", 133565, 132029)],
}
DEMO_MU = [("Chainsaw Man", 1), ("Kagurabachi", 2), ("Berserk", 3), ("Vagabond", 4),
           ("Oyasumi Punpun", 5), ("Tongari Boushi no Atelier", 6), ("Blame!", 7), ("Ao no Hako", 8),
           ("Dungeon Meshi", 9), ("Houseki no Kuni", 10), ("Akane-banashi", 11)]


def setup_demo():
    global DEMO
    DEMO = True
    d = os.path.join(oh.HERE, "demo")
    os.makedirs(d, exist_ok=True)
    oh.set_home(d)
    oh.save_json(oh.CONFIG, {
        "types": ["anime", "manga"],
        "anilist": {"enabled": True, "mode": "api", "client_id": "12345", "username": "ShelfReader"},
        "myanimelist": {"enabled": True, "mode": "export", "export_files": {}, "client_id": "", "client_secret": ""},
        "kitsu": {"enabled": True, "email": "you@example.com", "password": ""},
        "mangaupdates": {"enabled": True, "username": "ShelfReader", "password": "demo", "reading_list_id": 0, "on_hold_list_id": 4},
    })
    oh.save_json(oh.TOKENS, {"anilist": "demo", "kitsu": {"access_token": "demo", "expires_at": 9e12}})
    with open(oh.KEEP, "w", encoding="utf-8") as f:
        f.write(oh.KEEP_TEMPLATE + "Frieren: Beyond Journey's End\nChainsaw Man\nKagurabachi\nDAN DA DAN\nGoodnight Punpun\nWitch Hat Atelier\nSpy x Family\n")
    for f in os.listdir(d):
        if f.endswith(".xml"):
            os.remove(os.path.join(d, f))
    if os.path.exists(oh.UNDO):
        os.remove(oh.UNDO)
    # MAL export files (MAL ids from the AniList sample + a couple of extras)
    for kind, key, tagid, ttag, active in [("anime", "ANIME", "series_animedb_id", "series_title", "Watching"),
                                            ("manga", "MANGA", "manga_mangadb_id", "manga_title", "Reading")]:
        items = "".join(
            f"<{kind}><{tagid}>{mal}</{tagid}><{ttag}><![CDATA[{rom}]]></{ttag}><my_status>{active}</my_status>"
            f"<update_on_import>0</update_on_import></{kind}>"
            for rom, en, ja, mal, alid in DEMO_AL[key][:-2])
        with gzip.open(os.path.join(d, f"{kind}list_1765700000_-_12345.xml.gz"), "wb") as f:
            f.write(f"<?xml version='1.0'?><myanimelist><myinfo><user_name>ShelfReader</user_name></myinfo>{items}</myanimelist>".encode())

    def fake(method, url, headers=None, json_body=None, form=None, content_type=None, retries=5):
        time.sleep(random.uniform(0.08, 0.25))
        if "graphql" in url:
            q = json_body["query"]
            if "Viewer" in q:
                return {"data": {"Viewer": {"id": 1, "name": "ShelfReader"}}}
            if "Update" in q:
                return {"data": {}}
            t = json_body["variables"]["type"]
            return {"data": {"MediaListCollection": {"lists": [{"entries": [
                {"id": 1000 + i, "status": "CURRENT", "mediaId": alid, "progress": 3,
                 "media": {"idMal": mal, "title": {"userPreferred": rom, "romaji": rom, "english": en, "native": ja}, "synonyms": []}}
                for i, (rom, en, ja, mal, alid) in enumerate(DEMO_AL[t])]}]}}}
        if "jikan" in url:
            return {"data": {"titles": []}}
        if "kitsu" in url:
            if "users?" in url:
                return {"data": [{"id": "1", "attributes": {"name": "ShelfReader"}}]}
            if "library-entries?" in url:
                kind = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["filter[kind]"][0]
                src = DEMO_AL["ANIME" if kind == "anime" else "MANGA"][1:6]
                data, inc = [], []
                for i, (rom, en, ja, mal, alid) in enumerate(src):
                    data.append({"id": str(5000 + i), "relationships": {kind: {"data": {"type": kind, "id": str(9000 + i)}}}})
                    inc.append({"type": kind, "id": str(9000 + i), "attributes": {"canonicalTitle": en, "titles": {"en_jp": rom}},
                                "relationships": {"mappings": {"data": [{"type": "mappings", "id": f"m{kind}{i}"}]}}})
                    inc.append({"type": "mappings", "id": f"m{kind}{i}", "attributes": {"externalSite": f"myanimelist/{kind}", "externalId": str(mal)}})
                return {"data": data, "included": inc, "links": {}}
            return {}
        if "mangaupdates" in url:
            if "login" in url:
                return {"context": {"session_token": "demo"}}
            if "/search" in url:
                return {"total_hits": len(DEMO_MU), "results": [
                    {"record": {"series": {"id": 70000000000 + i, "title": t}, "status": {"chapter": 10}}} for t, i in DEMO_MU]}
            if "/series/" in url and "/lists/series/update" not in url:
                sid = int(url.rsplit("/", 1)[1]) - 70000000000
                return {"title": "", "associated": [{"title": "Goodnight Punpun"}] if sid == 5 else []}
            return {}
        return {}

    oh.request = fake


# --------------------------------------------------------------------------- #
def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "your-pc-ip"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--demo", action="store_true", help="sample data, changes nothing")
    p.add_argument("--lan", action="store_true", help="allow phones on the same Wi-Fi")
    p.add_argument("--port", type=int, default=8770)
    p.add_argument("--no-browser", action="store_true")
    a = p.parse_args()
    if getattr(sys, "frozen", False) and "demo" in os.path.basename(sys.executable).lower():
        a.demo = True  # OnHold-demo.exe
    if a.demo:
        setup_demo()
    global UPDATED
    UPDATED = updated_note()
    host = "0.0.0.0" if a.lan else "127.0.0.1"
    for port in range(a.port, a.port + 20):
        try:
            srv = Server((host, port), Handler)
            break
        except OSError:
            continue
    else:
        sys.exit("No free port found.")
    url = f"http://127.0.0.1:{port}/"
    print(f"OnHold is running at {url}" + ("   (DEMO - sample data)" if a.demo else ""))
    if a.lan:
        print(f"On your phone (same Wi-Fi): http://{lan_ip()}:{port}/   - only use this on your home network.")
    print("Keep this window open while you use the app. Close it to stop.")
    if not a.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
